"""원본 일본어 글자의 서체 종류와 굵기를 판정한다(AI 없음).

OCR이 읽은 글자를 일본어 기준 글꼴로 그려 원본의 같은 글자와 겹쳐 본다. 세로쓰기는 글자 간격이 일정해서
줄 상자와 글자 수만으로 각 글자의 자리를 알 수 있다. 확실하지 않으면 종류를 `unknown`으로 둔다.
기준 글꼴(macOS의 히라기노, `Fonts/reference/`의 Shippori Antique)이 없으면 아무것도 판정하지 않는다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from pipeline.font_sets import FONTS_DIR

VERSION = 3  # 2: 글자 크기(glyph_px)도 남긴다. 3: 고딕을 가는 것과 중간 굵기로 나눈다
KINDS = ("gothic", "gothic_medium", "antique", "mincho", "heavy", "unknown")
SYSTEM_FONT_DIR = Path("/System/Library/Fonts")
MAX_CHARS = 14  # 한 글에서 비교할 글자 수
MIN_CHARS = 3  # 고딕·앤틱을 가르는 데 필요한 글자 수. 굵기는 한두 글자로도 잰다
# 글자 칸 대비 획 두께. 보통 글은 0.09, 굵은 글은 0.145 부근에 모인다. 고딕은 그 사이(0.115)에 "조금 굵은" 대사가 있어 기준을 낮춘다.
HEAVY_STROKE = 0.123
HEAVY_STROKE_GOTHIC = 0.113
# 네모칸 독백에 쓰는 중간 굵기 고딕은 0.095-0.10, 메신저 글 같은 가는 고딕은 0.085 아래에 모인다.
MEDIUM_STROKE_GOTHIC = 0.088
MIN_SCORE = 0.78
MIN_MARGIN = 0.03
_COMPARABLE = re.compile("[ぁ-んァ-ヶ一-龠]")
_SMALL = set("ぁぃぅぇぉっゃゅょァィゥェォッャュョヵヶ")


@lru_cache(maxsize=1)
def reference_fonts() -> dict[str, tuple[str, int]]:
    """기준 글꼴 이름 → (파일, 묶음 안 번호). 하나라도 없으면 빈 dict."""
    try:
        system = {unicodedata.normalize("NFC", name): str(SYSTEM_FONT_DIR / name) for name in os.listdir(SYSTEM_FONT_DIR)}
        fonts = {f"gothic{w}": (system[f"ヒラギノ角ゴシック W{w}.ttc"], 0) for w in (3, 5, 6, 8)}
        fonts["gothic_round"] = (system["ヒラギノ丸ゴ ProN W4.ttc"], 0)
        fonts["mincho3"] = (system["ヒラギノ明朝 ProN.ttc"], 0)
        fonts["mincho6"] = (system["ヒラギノ明朝 ProN.ttc"], 2)
    except (OSError, KeyError):
        return {}
    antique = FONTS_DIR / "reference" / "ShipporiAntique-Regular.ttf"
    if not antique.exists():
        return {}
    fonts["antique"] = (str(antique), 0)
    return fonts


@lru_cache(maxsize=30000)
def _glyph(name: str, char: str, size: int) -> tuple[np.ndarray, float, float]:
    """글자 그림(흰 글자)과, 전각 칸의 가운데에서 그림 왼쪽 위까지의 거리."""
    path, index = reference_fonts()[name]
    font = ImageFont.truetype(path, size * 2, index=index)
    left, top, right, bottom = font.getbbox(char, anchor="mm")
    image = Image.new("L", (int(right - left) + 4, int(bottom - top) + 4))
    ImageDraw.Draw(image).text((2 - left, 2 - top), char, font=font, fill=255, anchor="mm")
    half = cv2.resize(np.array(image), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    half = cv2.GaussianBlur(cv2.copyMakeBorder(half, 2, 2, 2, 2, cv2.BORDER_CONSTANT), (3, 3), 0).astype(np.float32)
    return half, (left - 2) / 2 - 2, (top - 2) / 2 - 2


def _slots(line: str) -> tuple[list[str], int]:
    """줄을 전각 칸 단위로 나눈다. 느낌표 묶음과 두 자리 숫자는 한 칸에 들어간다. 공백 수는 따로 센다."""
    text = unicodedata.normalize("NFKC", line).replace("...", "…").strip()
    parts = re.findall(r"[!?]{1,3}|\d{1,2}|[A-Za-z]+|\s|.", text)
    return parts, sum(part.isspace() for part in parts)


def _cell(gray: np.ndarray, cx: float, cy: float, half: float) -> np.ndarray | None:
    x0, x1, y0, y1 = int(cx - half), int(cx + half), int(cy - half), int(cy + half)
    if x0 < 0 or y0 < 0 or x1 > gray.shape[1] or y1 > gray.shape[0]:
        return None
    cell = gray[y0:y1, x0:x1]
    if min(cell.shape) < 14:
        return None
    ink = cell if np.median(cell) < 110 else 255 - cell  # 어두운 바탕의 흰 글자는 그대로 쓴다
    return cv2.GaussianBlur(ink, (3, 3), 0).astype(np.float32)


def _match(cell: np.ndarray, name: str, char: str, pitch: float, scales: tuple[float, ...]) -> tuple[float, float, float, tuple[int, int, int, int]]:
    best = (0.0, 0.0, 0.0, (0, 0, 0, 0))
    for scale in scales:
        glyph, off_x, off_y = _glyph(name, char, max(8, round(pitch * scale)))
        if glyph.shape[0] > cell.shape[0] or glyph.shape[1] > cell.shape[1]:
            continue
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(cell, glyph, cv2.TM_CCOEFF_NORMED))
        if score > best[0]:
            center = cell.shape[0] / 2
            best = (float(score), x - off_x - center, y - off_y - center, (x, y, glyph.shape[1], glyph.shape[0]))
    return best


def _stroke_px(cell: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """글자 한 개의 획 두께(px). 획 가운데 선에서 잰 값의 중앙값."""
    x, y, w, h = box
    big = cv2.resize(cell[y:y + h, x:x + w], None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
    if big.size == 0 or big.max() < 60:
        return 0.0
    mask = (big > big.max() / 2).astype(np.uint8)
    distance = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    ridge = distance[(distance > 1) & (distance >= cv2.dilate(distance, np.ones((3, 3))) - 1e-3)]
    return float(np.median(ridge)) * 2 / 4 if ridge.size else 0.0


def _walk(gray: np.ndarray, box: list[int], parts: list[str], space: float, vertical: bool, names: tuple[str, ...],
          scales: tuple[float, ...], limit: int) -> tuple[list[dict[str, float]], list[float], float]:
    """줄을 따라가며 글자마다 기준 글꼴별 점수를 낸다. 찾은 자리로 다음 글자의 위치를 바로잡는다."""
    x, y, w, h = box
    length, across = (h, x + w / 2) if vertical else (w, y + h / 2)
    units = sum(space if part.isspace() else 1.0 for part in parts)
    pitch = length / max(0.9, units - 0.08)
    scores: list[dict[str, float]] = []
    strokes: list[float] = []
    if not 12 <= pitch <= 160:
        return scores, strokes, pitch
    cursor, drift, side = (y if vertical else x) - 0.04 * pitch, 0.0, 0.0
    for part in parts:
        advance = (space if part.isspace() else 1.0) * pitch
        if len(part) == 1 and _COMPARABLE.match(part) and part not in _SMALL:
            along = cursor + advance / 2 + drift
            cx, cy = (across + side, along) if vertical else (along, across + side)
            cell = _cell(gray, cx, cy, pitch * 0.72)
            if cell is not None:
                found = {name: _match(cell, name, part, pitch, scales) for name in names}
                top = max(found.values(), key=lambda item: item[0])
                scores.append({name: item[0] for name, item in found.items()})
                if top[0] > 0.6:
                    shift = (top[2], top[1]) if vertical else (top[1], top[2])
                    drift += shift[0] * 0.6
                    side += shift[1] * 0.4
                    strokes.append(_stroke_px(cell, top[3]) / pitch)
                if len(scores) >= limit:
                    break
        cursor += advance
    return scores, strokes, pitch


def _line_boxes(cluster: dict[str, Any], groups: dict[int, dict[str, Any]]) -> list[list[int]]:
    ids = {int(value) for value in cluster.get("matched_cluster") or [] if value is not None}
    ref = str(cluster.get("source_region_ref") or "")
    if ref.startswith("tg:"):
        ids |= {int(value) for value in re.findall(r"\d+", ref.split("/")[0])}
    area = cluster.get("source_region_rect") or cluster.get("bounding_rect")
    boxes = []
    for group_id in sorted(ids):
        for line in (groups.get(group_id) or {}).get("lines") or []:
            box = line.get("bbox")
            if not box or min(box[2:]) < 8:
                continue
            if area:
                cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
                if not (area[0] - 4 <= cx <= area[0] + area[2] + 4 and area[1] - 4 <= cy <= area[1] + area[3] + 4):
                    continue
            boxes.append([int(value) for value in box])
    return boxes


def measure_cluster(gray: np.ndarray, cluster: dict[str, Any], groups: dict[int, dict[str, Any]]) -> dict[str, Any] | None:
    """글 하나의 기준 글꼴별 평균 점수와 획 두께(글자 칸 대비). 비교할 글자가 모자라면 None."""
    names = tuple(reference_fonts())
    lines = [_slots(line) for line in str(cluster.get("text") or "").split("\n") if line.strip()]
    boxes = _line_boxes(cluster, groups)
    if not names or not lines or not boxes:
        return None
    scores: list[dict[str, float]] = []
    strokes: list[float] = []
    pitches: list[tuple[float, int]] = []
    free = list(range(len(boxes)))
    for parts, spaces in lines:
        # OCR의 줄과 검출된 줄 상자는 수가 다를 수 있어, 글자가 실제로 맞는 상자를 고른다.
        best: tuple[float, int, float] | None = None
        for index in free:
            vertical = boxes[index][3] >= boxes[index][2] if len(parts) > 1 else cluster.get("orientation") != "horizontal"
            for space in ((1.0, 0.5) if spaces else (1.0,)):
                probe, _, _ = _walk(gray, boxes[index], parts, space, vertical, ("gothic5", "antique"), (0.96, 1.04), 4)
                if probe:
                    value = float(np.mean([max(item.values()) for item in probe]))
                    if best is None or value > best[0]:
                        best = (value, index, space)
        if best is None or best[0] < 0.55:
            continue
        free.remove(best[1])
        box = boxes[best[1]]
        vertical = box[3] >= box[2] if len(parts) > 1 else cluster.get("orientation") != "horizontal"
        found, widths, pitch = _walk(gray, box, parts, best[2], vertical, names, (0.9, 0.95, 1.0, 1.05, 1.1), MAX_CHARS - len(scores))
        scores += found
        strokes += widths
        if len(parts) >= 2:  # 한 글자 줄은 상자 여백이 그대로 크기 오차가 된다
            pitches.append((pitch, len(parts)))
        if len(scores) >= MAX_CHARS:
            break
    if not scores or not strokes:
        return None
    return {
        "scores": {name: float(np.mean([item[name] for item in scores])) for name in names},
        "stroke": float(np.median(strokes)),
        "chars": len(scores),
        "glyph_px": float(np.median(np.repeat(*zip(*pitches)))) if pitches else None,
    }


def classify(measured: dict[str, Any] | None) -> dict[str, Any]:
    """측정값을 서체 종류로 바꾼다. 확실하지 않으면 `unknown`."""
    if not measured:
        return {"kind": "unknown", "version": VERSION}
    scores = measured["scores"]
    result = {"version": VERSION, "stroke": round(measured["stroke"], 3), "chars": measured["chars"]}
    if measured.get("glyph_px"):
        result["glyph_px"] = round(measured["glyph_px"], 1)
    top = max(scores.values())
    best = max(scores, key=scores.get)
    if measured["stroke"] >= (HEAVY_STROKE_GOTHIC if best.startswith("gothic") or best == "mincho6" else HEAVY_STROKE):
        return {**result, "kind": "heavy" if top >= 0.7 else "unknown", "score": round(top, 3)}
    families = {
        "gothic": max(value for name, value in scores.items() if name.startswith("gothic") and name != "gothic8"),
        "antique": scores["antique"],
        "mincho": scores["mincho3"],
    }
    ranked = sorted(families.items(), key=lambda item: -item[1])
    margin = ranked[0][1] - ranked[1][1]
    sure = measured["chars"] >= MIN_CHARS and ranked[0][1] >= MIN_SCORE and margin >= MIN_MARGIN
    kind = ranked[0][0] if sure else "unknown"
    if kind == "gothic" and measured["stroke"] >= MEDIUM_STROKE_GOTHIC:
        kind = "gothic_medium"
    return {**result, "kind": kind, "score": round(ranked[0][1], 3), "margin": round(margin, 3)}


# 종류 → 글자 스타일. "auto"는 기존 자동 판정을 따른다. Round는 자동 스타일에서 Serif로 바뀌므로 고를 수 없다.
STYLE_CHOICES = ("normal", "medium", "bold", "impact", "serif_bold", "gungseo", "handwritten")
DEFAULT_STYLES = {"gothic": "normal", "gothic_medium": "medium", "antique": "normal", "mincho": "serif_bold", "heavy": "bold", "unknown": "auto"}


def styles_for(saved: Any) -> dict[str, str]:
    """프로젝트에 저장한 대응표에 기본값을 채운다. 모르는 값은 버린다."""
    styles = dict(DEFAULT_STYLES)
    if isinstance(saved, dict):
        styles.update({kind: style for kind, style in saved.items() if kind in KINDS and (style in STYLE_CHOICES or (kind == "unknown" and style == "auto"))})
    return styles


def needs_match(integrated: Any) -> bool:
    clusters = integrated.get("clusters") if isinstance(integrated, dict) else None
    return any((cluster.get("source_font") or {}).get("version") != VERSION for cluster in clusters or [])


def match_page(image_path: str | Path, groups: Any, clusters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """페이지의 글마다 서체 종류를 돌려준다(clusters와 같은 순서)."""
    gray = cv2.imdecode(np.fromfile(str(image_path), np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None or not reference_fonts():
        return []
    by_id = {int(group["text_group_id"]): group for group in groups or [] if group.get("text_group_id") is not None}
    return [{**classify(measure_cluster(gray, cluster, by_id)), "page_h": gray.shape[0]} for cluster in clusters]


def apply_styles(integrated: dict[str, Any], styles: dict[str, str]) -> bool:
    """판정한 종류에 맞춰 자동 스타일(render_hint_final)을 정한다. 사용자가 고른 스타일은 overlay_guidance에 따로 있어 영향이 없다."""
    changed = False
    for cluster in integrated.get("clusters") or []:
        kind = (cluster.get("source_font") or {}).get("kind")
        if kind not in KINDS:
            continue
        base = cluster.setdefault("render_hint_auto", cluster.get("render_hint_final") or cluster.get("render_hint") or "normal")
        style = styles[kind]
        if style == "auto":
            # 예전 판정의 내레이션(바탕체)은 대부분 고딕을 잘못 본 것이라 쓰지 않는다. 말풍선 안 짧은 외침은 효과음 글꼴 대신 Bold로 그린다.
            style = "normal" if base == "memory_serif" else base
            if base in {"serif_emphasis", "sfx", "efx"} and cluster.get("processing_basis") == "boundary_based":
                style = "bold"
        if cluster.get("render_hint_final") != style:
            cluster["render_hint_final"] = style
            changed = True
    return changed


def page_sizes_pt(integrated: Any) -> list[float]:
    """쪽의 글마다 잰 원본 글자 크기(세로 1920px 기준 pt). 간격을 못 잰 글은 뺀다."""
    clusters = integrated.get("clusters") if isinstance(integrated, dict) else None
    fonts = [cluster.get("source_font") or {} for cluster in clusters or []]
    return [font["glyph_px"] * 1920 / font["page_h"] for font in fonts if font.get("glyph_px") and font.get("page_h")]


def apply_sizes(integrated: dict[str, Any], body_pt: float) -> bool:
    """렌더러가 쓸 원본 크기와 책 본문 크기를 글마다 적는다. body_pt가 0이면 지운다."""
    changed = False
    for cluster in integrated.get("clusters") or []:
        font = cluster.get("source_font") or {}
        size = {"px": font.get("glyph_px"), "body_px": round(body_pt * font["page_h"] / 1920, 1)} if body_pt and font.get("page_h") else None
        if cluster.get("source_size") != size:
            changed = True
            if size:
                cluster["source_size"] = size
            else:
                cluster.pop("source_size", None)
    return changed


def _match_job(job: dict[str, str]) -> dict[str, Any]:
    cv2.setNumThreads(1)
    try:
        integrated = json.loads(Path(job["integrated"]).read_text(encoding="utf-8"))
        groups = json.loads(Path(job["groups"]).read_text(encoding="utf-8"))
        clusters = integrated.get("clusters") or []
        return {"id": job["id"], "texts": [c.get("text") for c in clusters], "fonts": match_page(job["image"], groups, clusters)}
    except Exception as exc:  # 한 쪽의 파일이 깨져도 나머지 쪽은 판정한다
        return {"id": job["id"], "error": str(exc)}


def main() -> None:
    """표준 입력으로 받은 쪽 목록(JSON)을 여러 프로세스로 판정해 한 줄에 한 쪽씩 내보낸다."""
    from multiprocessing import Pool

    jobs = json.load(sys.stdin)
    with Pool(min(4, max(1, (os.cpu_count() or 2) - 2))) as pool:
        for result in pool.imap(_match_job, jobs, 2):
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
