"""원본 글자 크기로 번역문 글자 크기의 상한을 정한다.

말풍선은 "들어가는 한 가장 크게" 고르면 원본보다 1.6배쯤 커져 꽉 찬 느낌이 난다(2026-12-04 모브사제 14화-2 실측,
경계 기반 중앙값 1.6배·텍스트 기반 1.0배). 그래서 원본 글줄 폭(세로쓰기) 또는 높이(가로쓰기)를 글자 크기로 보고,
그 배수(SOURCE_FONT_SCALE)를 넘지 않게 한다. 영역마다 원본 크기를 따르므로 작은 대사와 큰 대사의 차이는 남는다.

글줄 상자는 Cloud Vision과 로컬 CTD 모두 text_groups.json의 lines[].bbox로 들어온다. CTD는 검출 영역을 바깥으로
넓혀 한두 글자뿐인 짧은 줄을 크게 잡으므로, 줄이 하나뿐인 영역은 페이지 대사 크기의 중앙값 쪽으로 당긴다.
페이지 대사보다 훨씬 큰 글자(효과음 등)는 이 규칙에서 뺀다.
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

# 원본 글자 크기에 곱하는 기본 배수. 1.1은 상용 번역본에 가까운 여백이다.
SOURCE_FONT_SCALE = 1.1
# 프로젝트 설정(project.json의 overlay_font_scale_preset)에서 고르는 배수. None은 상한 없이 말풍선을 채우는 예전 방식이다.
FONT_SCALE_PRESETS: dict[str, dict[str, Any]] = {
    "compact": {"label": "작게", "scale": 0.9, "note": "원본 글자 크기의 0.9배. 말풍선 여백이 넉넉합니다."},
    "commercial": {"label": "상용본 느낌", "scale": 1.1, "note": "원본 글자 크기의 1.1배. 여백이 원본과 비슷합니다."},
    "mobile": {"label": "모바일 최적화", "scale": 1.3, "note": "원본 글자 크기의 1.3배. 작은 화면에서 읽기 편합니다."},
    "fill": {"label": "말풍선 채우기", "scale": None, "note": "예전 방식. 말풍선에 들어가는 가장 큰 크기로 그립니다."},
}
DEFAULT_FONT_SCALE_PRESET = "commercial"


# 프리셋 도입(커밋 ce72e3b, 2026-12-04 22:45) 전에 만든 프로젝트는 '말풍선 채우기'로 그렸고,
# 사람이 그 크기를 기준으로 박스를 손봤다. 프리셋을 고른 적이 없으면 그 방식을 유지해야
# 박스 하나를 고칠 때 페이지 전체 글자가 상한에 걸려 작아지지 않는다(사망플래그 2권 90쪽 중 338개 축소 확인).
FONT_SCALE_PRESET_INTRODUCED_AT = "2026-12-04T22:45:00"
LEGACY_FONT_SCALE_PRESET = "fill"


def effective_font_scale_preset(session: dict[str, Any] | None) -> str:
    """프로젝트에 실제로 적용할 프리셋 id. 저장값이 있으면 그것, 없으면 만든 시점으로 예전/기본을 고른다."""
    session = session or {}
    preset = session.get("overlay_font_scale_preset")
    if preset in FONT_SCALE_PRESETS:
        return preset
    created = str(session.get("created_at") or "")
    if not created or created < FONT_SCALE_PRESET_INTRODUCED_AT:
        return LEGACY_FONT_SCALE_PRESET
    return DEFAULT_FONT_SCALE_PRESET


def font_scale_for_preset(preset: str | None) -> float | None:
    """프리셋 id의 배수. 모르는 값이면 기본 프리셋을 쓴다. 'fill'이면 None(상한 없음)."""
    entry = FONT_SCALE_PRESETS.get(preset or "") or FONT_SCALE_PRESETS[DEFAULT_FONT_SCALE_PRESET]
    return entry["scale"]


# 대표 글자 크기(project.json의 overlay_body_font_pt, 세로 1920px 기준 pt). 영역별 추정에는 줄 상자 오차가 섞여
# 같은 대사도 28-45로 흩어진다(7권 실측). 자동 크기가 대표값의 이 비율 안이면 대표값으로 맞추고, 벗어나면
# 작은 혼잣말·큰 외침으로 보고 그대로 둔다.
BODY_FONT_RANGE = 0.2
BODY_FONT_PT_LIMITS = (12, 120)


def body_font_pt(session: dict[str, Any] | None) -> int | None:
    """프로젝트에 저장한 대표 글자 크기(pt). 없거나 범위를 벗어난 값이면 None(맞추지 않음).

    알맞은 크기는 작품과 판형마다 다르므로 공통 기본값을 두지 않고, 첫 글자 입히기에서 정한 값만 쓴다."""
    try:
        value = int((session or {}).get("overlay_body_font_pt") or 0)
    except (TypeError, ValueError):
        return None
    low, high = BODY_FONT_PT_LIMITS
    return value if low <= value <= high else None


def snaps_to_body_font(font_size: float, body_px: float | None) -> bool:
    """자동으로 정한 크기가 대표 크기와 다르지만 맞출 만큼 가까운지."""
    return bool(body_px) and font_size != body_px and abs(font_size - body_px) <= body_px * BODY_FONT_RANGE


# ── 책 본문 기준 크기 ─────────────────────────────────────────────────────
# 줄 상자의 폭은 후리가나와 검출 여백이 섞여 같은 대사도 크기가 흩어진다. 원본 서체를 판정할 때 재는 글자 간격
# (source_font.glyph_px)은 그런 오차가 없어, 책 전체에서 가장 많은 크기를 본문으로 보고 글마다 본문의 몇 배인지 구한다.
# 번역문은 본문 크기 × 배율로 그리고, 본문과 비슷한 글은 하나로 맞추며, 큰 외침은 원본 비율만큼 키운다.
# 조금 작은 독백도 본문에 맞춘다(1권에서 사용자는 0.8배로 쓰인 글을 모두 본문 크기 이상으로 골랐다).
SMALL_TEXT_RATIO = 0.7


def body_glyph_pt(sizes: list[float]) -> float | None:
    """글자 크기(pt) 목록에서 가장 많이 모인 크기. 목록이 비면 None."""
    if not sizes:
        return None
    ordered = sorted(sizes)
    near = max(([other for other in ordered if abs(other - size) <= size * 0.04] for size in ordered), key=len)
    return round(float(statistics.median(near)), 1)


def source_target_px(glyph_px: float, body_px: float, base_px: float, minimum: int = 16) -> int:
    """본문을 base_px로 그릴 때 이 글의 목표 크기."""
    ratio = glyph_px / body_px
    if ratio <= 1 + BODY_FONT_RANGE:
        ratio = 1.0 if ratio >= SMALL_TEXT_RATIO else SMALL_TEXT_RATIO
    return max(minimum, int(round(base_px * ratio)))


# 같은 글묶음 안에서 가장 넓은 줄의 이 비율보다 좁은 줄은 후리가나·문장부호 줄로 보고 뺀다.
_NARROW_LINE_RATIO = 0.6
# 줄이 하나뿐인 영역의 추정값을 페이지 중앙값의 이 범위 안으로 당긴다.
_SINGLE_LINE_CLAMP = (0.75, 1.35)
# 페이지 대사 중앙값의 이 배수를 넘으면 효과음·제목 같은 큰 글자로 보고 상한을 걸지 않는다.
_LARGE_TEXT_RATIO = 2.0


def _line_glyph_px(bbox: list[Any], orientation: str | None) -> float:
    x, y, w, h = (float(v) for v in bbox[:4])
    if w <= 0 or h <= 0:
        return 0.0
    vertical = orientation == "vertical" if orientation else h >= w
    return w if vertical else h


def text_group_glyph_px(group: dict[str, Any]) -> tuple[float, int]:
    """글묶음 하나의 원본 글자 크기(px)와 쓴 줄 수. 줄이 없으면 (0, 0)."""
    orientation = group.get("orientation")
    sizes = [
        _line_glyph_px(line["bbox"], orientation)
        for line in group.get("lines", [])
        if isinstance(line.get("bbox"), list) and len(line["bbox"]) >= 4
    ]
    sizes = [s for s in sizes if s > 0]
    if not sizes:
        return 0.0, 0
    widest = max(sizes)
    body = [s for s in sizes if s >= widest * _NARROW_LINE_RATIO]
    return float(statistics.median(body)), len(body)


def _resolve_groups_path(regions_json_path: Path, stored: str | None) -> Path | None:
    if not stored:
        return None
    candidate = Path(stored)
    if candidate.is_absolute():
        return candidate if candidate.exists() else None
    # 프로젝트 JSON은 프로젝트 폴더 기준 상대 경로를 저장한다. regions.json의 위쪽 폴더에서 차례로 찾는다.
    for base in [regions_json_path.parent, *regions_json_path.parents]:
        resolved = base / candidate
        if resolved.exists():
            return resolved
    return None


def source_glyph_px_by_anchor(regions_json_path: Path | None) -> dict[int, float]:
    """영역 anchor(TG id)별 원본 글자 크기(px). 큰 글자·추정 불가 영역은 넣지 않는다."""
    if regions_json_path is None or not Path(regions_json_path).exists():
        return {}
    regions_json_path = Path(regions_json_path)
    try:
        data = json.loads(regions_json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    groups_path = _resolve_groups_path(regions_json_path, data.get("clusters"))
    if groups_path is None:
        return {}
    try:
        groups = json.loads(groups_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    by_tg = {}
    for index, group in enumerate(groups if isinstance(groups, list) else [], start=1):
        tg_id = int(group.get("text_group_id", index))
        by_tg[tg_id] = text_group_glyph_px(group)

    region_sizes: list[tuple[list[int], float, int]] = []
    for region in data.get("regions", []):
        anchors = [int(a) for a in region.get("anchor_ids") or [] if int(a) in by_tg]
        measured = [by_tg[a] for a in anchors if by_tg[a][0] > 0]
        if not measured:
            continue
        size = float(statistics.median(px for px, _ in measured))
        lines = sum(n for _, n in measured)
        region_sizes.append((anchors, size, lines))
    if not region_sizes:
        return {}

    page_median = float(statistics.median(size for _, size, _ in region_sizes))
    result: dict[int, float] = {}
    for anchors, size, lines in region_sizes:
        if size > page_median * _LARGE_TEXT_RATIO:
            continue
        if lines <= 1:
            low, high = _SINGLE_LINE_CLAMP
            size = min(max(size, page_median * low), page_median * high)
        for anchor in anchors:
            result[anchor] = size
    return result


def source_font_cap(glyph_px: float | None, scale: float = SOURCE_FONT_SCALE, minimum: int = 16) -> int | None:
    """원본 글자 크기에서 번역문 글자 크기 상한을 구한다. 추정값이 없으면 None(상한 없음)."""
    if not glyph_px or glyph_px <= 0:
        return None
    return max(minimum, int(round(glyph_px * scale)))
