# 말풍선 후보 판정에 쓰는 텍스트 기반 필터 정책
from __future__ import annotations

from typing import Any

try:
    from pipeline.geometry import as_rect
except ImportError:
    from geometry import as_rect


JP_PUNCT = frozenset("\u30fb\u3002\u3001\u300c\u300d\u300e\u300f\u3010\u3011\u3014\u3015\u2026\u2025\u301c\uff5e\uff01\uff1f\uff1a\uff1b\u30fc\u2015\u2014")
FORBIDDEN_TEXT_PATTERNS = {
    "rawnet",
    "dlrawnet",
    "netradl",
}


def is_forbidden_text(text: str) -> bool:
    """출처/워터마크 텍스트를 정규화해서 판별한다."""
    normalized = "".join(ch.lower() for ch in str(text or "") if ch.isalnum())
    if not normalized:
        return False
    return any(pattern in normalized for pattern in FORBIDDEN_TEXT_PATTERNS)


def is_japanese_char(ch: str) -> bool:
    """히라가나/카타카나/한자 문자인지 판별한다. 구두점은 제외한다."""
    if ch in JP_PUNCT:
        return False
    return "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff"


def text_stats(text: str) -> dict[str, int]:
    """텍스트에서 일본어/영숫자/기호 문자 수를 집계한다."""
    jp = sum(1 for ch in text if is_japanese_char(ch))
    alnum = sum(1 for ch in text if ch.isalnum())
    symbols = sum(1 for ch in text if not ch.isspace() and not ch.isalnum() and not is_japanese_char(ch))
    return {"jp_chars": jp, "alnum_chars": alnum, "symbol_chars": symbols}


def is_textless_detector_group(group: dict[str, Any] | None) -> bool:
    """문자열 없이 위치(bbox)만 제공하는 로컬 검출기(CTD 등) TG인지 판별한다."""
    if not isinstance(group, dict):
        return False
    detector = str(group.get("detector") or "").strip().lower()
    return detector.startswith("ctd")


def cluster_text(cluster: dict[str, Any]) -> str:
    if cluster.get("text"):
        return str(cluster.get("text", ""))
    return "".join(line.get("text", "") for line in cluster.get("lines", []))


def strip_and_stats(text: str) -> tuple[str, dict[str, int]]:
    """공백 제거 + text_stats 계산을 한 번에 수행한다."""
    stripped = "".join(ch for ch in text if not ch.isspace())
    return stripped, text_stats(stripped)


def is_symbol_only_text(text: str) -> bool:
    """기호/공백만으로 이루어진 텍스트를 판별한다."""
    if is_forbidden_text(text):
        return True
    _, stats = strip_and_stats(text)
    return stats["jp_chars"] == 0 and stats["alnum_chars"] == 0


def is_ellipsis_dots_only_bubble(gray, mask) -> bool:
    """CV가 글자를 못 잡은 말풍선에서 내부 잉크가 말줄임표 점(……/…………) 일렬 패턴만인지 보수적으로 판별한다.

    글자가 한 글자라도 섞여 있으면(예: ……う) 최대 성분 크기·면적 비율·충실도 조건에서 즉시 탈락한다.
    """
    import cv2
    import numpy as np

    if gray is None or mask is None or mask.size == 0 or gray.shape[:2] != mask.shape[:2]:
        return False
    ys, xs = np.nonzero(mask > 0)
    if len(xs) == 0:
        return False
    bw = int(xs.max() - xs.min() + 1)
    bh = int(ys.max() - ys.min() + 1)
    erode_r = max(5, min(11, int(round(min(bw, bh) * 0.08))))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_r * 2 + 1, erode_r * 2 + 1))
    eroded = cv2.erode((mask > 0).astype(np.uint8) * 255, kernel)
    if not np.any(eroded):
        return False

    ink = ((gray < 160) & (eroded > 0)).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(ink, connectivity=8)
    comps = []
    for i in range(1, count):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < 4:
            continue
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        cx, cy = float(centroids[i][0]), float(centroids[i][1])
        comps.append((area, w, h, cx, cy))

    if len(comps) < 3:
        return False
    img_short = min(gray.shape[:2])
    max_dot_dim = max(12, int(round(img_short * 0.008)))
    areas = [c[0] for c in comps]
    dims = [max(c[1], c[2]) for c in comps]
    med_area = float(np.median(areas))
    med_dim = float(np.median(dims))
    if max(dims) > max_dot_dim:
        return False
    if max(areas) / max(1.0, med_area) > 2.4:
        return False
    for area, w, h, _, _ in comps:
        aspect = max(w, h) / max(1, min(w, h))
        fill = area / max(1, w * h)
        if aspect > 1.65 or fill < 0.50:
            return False

    xs_c = [c[3] for c in comps]
    ys_c = [c[4] for c in comps]
    x_spread = max(xs_c) - min(xs_c)
    y_spread = max(ys_c) - min(ys_c)
    tol = max(12.0, med_dim * 2.0)
    span = max(15.0, med_dim * 2.5)
    return (x_spread <= tol and y_spread >= span) or (y_spread <= tol and x_spread >= span)


def uncovered_glyph_ink_px(gray, mask, covered_rects, pad: int = 6) -> int:
    """말풍선 안쪽에서 TG 사각형 밖에 있는 글자 크기 잉크의 픽셀 수.

    Cloud Vision이 말풍선 글자를 거의 못 읽고 기호 하나(예: 「かしこまり…」를 「(」로)만 잡으면 그 영역이
    기호뿐인 말풍선으로 판정돼 원본 유지가 된다(20261107_232046 00041). TG 밖에 글자 크기 잉크가 남아 있으면
    CV가 글자를 놓친 것이다. 말줄임표 점처럼 작은 성분은 세지 않는다.
    """
    import cv2
    import numpy as np

    if gray is None or mask is None or mask.size == 0 or gray.shape[:2] != mask.shape[:2]:
        return 0
    ys, xs = np.nonzero(mask > 0)
    if len(xs) == 0:
        return 0
    bw = int(xs.max() - xs.min() + 1)
    bh = int(ys.max() - ys.min() + 1)
    erode_r = max(5, min(11, int(round(min(bw, bh) * 0.08))))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_r * 2 + 1, erode_r * 2 + 1))
    inside = cv2.erode((mask > 0).astype(np.uint8) * 255, kernel) > 0
    img_h, img_w = gray.shape[:2]
    for rect in covered_rects or []:
        if not rect or len(rect) < 4:
            continue
        x, y, w, h = (int(v) for v in rect[:4])
        inside[max(0, y - pad):min(img_h, y + h + pad), max(0, x - pad):min(img_w, x + w + pad)] = False
    ink = ((gray < 160) & inside).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    max_dot_dim = max(12, int(round(min(img_h, img_w) * 0.008)))
    total = 0
    for i in range(1, count):
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        if max(w, h) > max_dot_dim:
            total += int(stats[i, cv2.CC_STAT_AREA])
    return total


def is_short_non_japanese_noise_text(text: str) -> bool:
    """일본어 없이 짧은 숫자/영문/기호만 있는 CV 노이즈인지 판단한다."""
    if is_forbidden_text(text):
        return True
    stripped, stats = strip_and_stats(text)
    if not stripped:
        return True
    return stats["jp_chars"] == 0 and len(stripped) <= 5


def is_english_only_text(text: str) -> bool:
    """일본어 글자가 전혀 없고 영숫자가 있는 텍스트인지 판단한다."""
    if is_forbidden_text(text):
        return True
    stripped, stats = strip_and_stats(text)
    if not stripped:
        return False
    return stats["jp_chars"] == 0 and stats["alnum_chars"] > 0


def is_large_single_glyph_sfx_like(cluster: dict[str, Any], rect: list[int]) -> bool:
    """큰 단일 일본어 glyph는 효과음/손글씨 후보로 보고 flood 이전에 제외한다."""
    stripped, stats = strip_and_stats(cluster_text(cluster))
    lines = cluster.get("lines") or []
    if len(stripped) != 1 or stats["jp_chars"] != 1:
        return False
    if stats["alnum_chars"] > stats["jp_chars"] or stats["symbol_chars"] > 0:
        return False
    if len(lines) > 1:
        return False
    _x, _y, w, h = as_rect(rect)
    area = w * h
    return area >= 3500 and max(w, h) >= 55


def is_large_short_kana_sfx_like(cluster: dict[str, Any], rect: list[int]) -> bool:
    """큰 짧은 kana TG는 효과음/손글씨 후보로 보고 flood/OCR 이전에 제외한다."""
    stripped, stats = strip_and_stats(cluster_text(cluster))
    if not (2 <= len(stripped) <= 4):
        return False
    kana = sum(1 for ch in stripped if "぀" <= ch <= "ヿ")
    if kana != len(stripped) or stats["symbol_chars"] > 0:
        return False
    lines = cluster.get("lines") or []
    if not lines or len(lines) > 3:
        return False
    line_texts = [str(line.get("text", "")).strip() for line in lines]
    if not all(1 <= len(text) <= 4 for text in line_texts):
        return False
    _x, _y, w, h = as_rect(rect)
    area = w * h
    max_dim = max(w, h)
    aspect = w / max(h, 1)
    char_step = max_dim / max(len(stripped), 1)
    if area < 25000 or max_dim < 150:
        return False
    return 0.55 <= aspect <= 1.45 and char_step >= 45
