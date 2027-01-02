"""영역 하나만 이미지 편집 모델로 보내 글자를 지우는 AI 지우기(영역 모드)의 순수 계산.

쪽 전체를 보내는 AI 지우기와 달리 선택한 영역 둘레의 크롭만 보내고, 받은 결과는 그 영역의
글자 획 주변 화소에만 합성한다. 다른 영역·다른 화소는 건드리지 않아 영역별로 따로 확정·해제할 수 있다.
"""

from __future__ import annotations

import json
import cv2
import numpy as np

from pipeline.background_restore import is_page_fixture

ERASE_PROMPT = (
    "Remove ALL Japanese text from this image, including small furigana above words. If the text sits on a "
    "semi-transparent box, keep the box with its tint and rounded corners exactly, and restore the artwork or "
    "background behind the text naturally. Keep everything else exactly the same. "
    "Do not add any text, letters or new objects."
)
ERASE_MIN_PIXELS = 700_000  # 모델 최소(655,360)에 16배수 덧대기 여유를 더한 값
ERASE_MAX_RATIO = 2.8
ERASE_MARGIN = 60
STROKE_DILATE = 8
# 확정한 패치를 쪽 재분석 뒤에도 남길지 정할 때, 영역이 패치 대상 사각형과 이 비율 이상 겹치면 같은 자리로 본다
PATCH_KEEP_OVERLAP = 0.3
# run_page_flow.py가 한국어 제목(draws) 합성 마스크를 좌우로 넓히는 비율과 맞춘다
DRAW_MASK_SPREAD = 0.2


# 효과음 다시 그리기: 한국어가 일본어보다 길어질 수 있어 합성 범위를 좌우로 이만큼(영역 너비 대비) 넓힌다
REDRAW_SPREAD = 0.15


# 다시 그리기 프롬프트 공통 부분: 화풍, 한글 가독성, 원문 지우기
_REDRAW_STYLE = (
    "Match the original lettering style: stroke weight, outline, color, slant, perspective, size and position, so it looks "
    "drawn by the same artist. The Korean must stay clearly legible as exactly those syllables: keep every jamo complete "
    "and recognizable even when stylized or slanted (ㅇ stays a clearly open round ring, never flattened into a line or "
    "dash; ㅊ keeps its short top stroke; double consonants only where written). Erase every stroke of the Japanese lettering, including small dots and dashes, and restore "
    "the artwork, screentone and lines behind it naturally. If the Korean is longer, keep it inside roughly the same area. "
)


def _area_text(rect: list[int], crop: list[int]) -> str:
    x, y, w, h = rect
    cx, cy, cw, ch = crop
    return f"left {round((x - cx) / cw * 100)}%, top {round((y - cy) / ch * 100)}%, width {round(w / cw * 100)}%, height {round(h / ch * 100)}%"


def _redraw_target(korean: str) -> str:
    if korean.strip():
        return f'the Korean sound effect "{korean.strip()}". Use exactly these Korean characters, no other letters'
    return "a natural Korean onomatopoeia with the same meaning and rhythm, written in Hangul only"


def redraw_prompt(rects: list[list[int]], crop: list[int], korean: str, original: str = "", layout: str = "") -> str:
    """선택한 효과음 글자를 같은 자리·같은 화풍의 한국어 의성어로 다시 그리게 하는 프롬프트. 사각형이 여러 개면 한 효과음으로 본다.

    korean이 비어 있으면 모델이 원문을 자연스러운 한국어 의성어로 옮기게 한다(번역 전 영역)."""
    boxes = "; ".join(_area_text(rect, crop) for rect in rects)
    source = f' (original reads "{original.strip()}")' if original.strip() else ""
    return (
        "This is a crop of a manga page. Replace the hand-drawn Japanese sound-effect lettering (onomatopoeia) "
        f"in {'this area' if len(rects) == 1 else 'these areas, which together form one sound effect'} ({boxes}){source} with {_redraw_target(korean)}. "
        + _REDRAW_STYLE
        + "Keep everything outside that area exactly the same. Do not add any other text, letters or objects."
        + (f" Layout instruction from the translator (Korean): {layout.strip()}" if layout.strip() else "")
    )


# 통번역된 쪽에서 덜 된 곳만 다시 그릴 때 앞에 붙인다. 지정한 곳은 일본어가 남았을 수도, 틀린 한국어일 수도 있다
_TRANSLATED_PAGE = (
    "This page has already been translated into Korean, but the lettering in the area(s) given below was left in Japanese or is wrong. "
    "Redraw only that lettering, whichever language it is in now. All other Korean lettering is final: keep every other letter exactly as it is.\n"
)


def areas_redraw_prompt(items: list[dict], crop: list[int], translated: bool = False) -> str:
    """위치마다 그릴 한국어가 정해진 효과음들({rect, korean, original, layout})을 한 번에 다시 그리게 하는 프롬프트.

    translated는 보내는 그림이 원본이 아니라 AI 통번역 이미지일 때 켠다."""
    if translated:
        return _TRANSLATED_PAGE + areas_redraw_prompt(items, crop)
    if len(items) == 1:
        item = items[0]
        return redraw_prompt([item["rect"]], crop, item["korean"], item["original"], item["layout"])
    lines = []
    for number, item in enumerate(items, start=1):
        source = f' (original reads "{item["original"]}")' if item["original"] else ""
        layout = f" Layout instruction from the translator (Korean): {item['layout']}" if item["layout"] else ""
        lines.append(f"{number}. In the area at {_area_text(item['rect'], crop)}{source}: draw {_redraw_target(item['korean'])}.{layout}")
    return (
        f"This is a crop of a manga page with {len(items)} separate hand-drawn Japanese sound effects (onomatopoeia). "
        "Replace each one with its own Korean text, in its own area. Never swap, merge, repeat or move the texts between areas.\n"
        + "\n".join(lines) + "\n"
        + _REDRAW_STYLE
        + "Keep everything outside these areas exactly the same, including speech bubbles and their text. "
        "Do not add any other text, letters or objects."
    )


def spread_rect(rect: list[int], page_w: int, page_h: int, ratio: float = REDRAW_SPREAD) -> list[int]:
    """좌우를 영역 너비의 ratio만큼 넓힌 사각형(쪽 밖은 자른다)."""
    x, y, w, h = rect
    grow = int(w * ratio)
    x1, x2 = max(0, x - grow), min(page_w, x + w + grow)
    return [x1, y, x2 - x1, h]


def region_erase_rect(region: dict) -> list[int] | None:
    """영역 데이터에서 글자를 지우는 사각형. 텍스트 기반은 unboxed/erase 사각형이 bubble 사각형보다 글자에 가깝다."""
    for key in ("unboxed_rect", "erase_rect", "bubble_rect"):
        rect = region.get(key)
        if isinstance(rect, (list, tuple)) and len(rect) >= 4 and int(rect[2]) > 0 and int(rect[3]) > 0:
            return [int(v) for v in rect[:4]]
    return None


def union_rect(rects: list[list[int]]) -> list[int]:
    """사각형들을 모두 감싸는 사각형."""
    x1 = min(r[0] for r in rects)
    y1 = min(r[1] for r in rects)
    x2 = max(r[0] + r[2] for r in rects)
    y2 = max(r[1] + r[3] for r in rects)
    return [x1, y1, x2 - x1, y2 - y1]


def context_rect(rect: list[int], page_w: int, page_h: int) -> list[int]:
    """영역을 감싸되 모델 최소 크기·비율을 만족하도록 넓힌 크롭 사각형."""
    x, y, w, h = rect
    x1, y1, x2, y2 = x - ERASE_MARGIN, y - ERASE_MARGIN, x + w + ERASE_MARGIN, y + h + ERASE_MARGIN
    cw, ch = x2 - x1, y2 - y1
    if cw > ch * ERASE_MAX_RATIO:
        grow = int(cw / ERASE_MAX_RATIO - ch)
        y1, y2 = y1 - grow // 2, y2 + grow - grow // 2
    elif ch > cw * ERASE_MAX_RATIO:
        grow = int(ch / ERASE_MAX_RATIO - cw)
        x1, x2 = x1 - grow // 2, x2 + grow - grow // 2
    while (x2 - x1) * (y2 - y1) < ERASE_MIN_PIXELS:
        x1, y1, x2, y2 = x1 - 20, y1 - 20, x2 + 20, y2 + 20
    # 페이지 밖으로 나가면 반대쪽으로 민다(크기는 유지)
    dx = max(0, -x1) - max(0, x2 - page_w)
    dy = max(0, -y1) - max(0, y2 - page_h)
    x1, x2, y1, y2 = x1 + dx, x2 + dx, y1 + dy, y2 + dy
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(page_w, x2), min(page_h, y2)
    return [x1, y1, x2 - x1, y2 - y1]


def region_patch_mask(page: np.ndarray, rect: list[int], crop: list[int]) -> np.ndarray:
    """크롭 좌표계의 합성 마스크: 영역 사각형 안의 글자 획 주변만 255."""
    from pipeline.background_restore import MaskParams, build_text_stroke_mask

    page_h, page_w = page.shape[:2]
    stroke = build_text_stroke_mask(page, [{"rect": rect, "fragments": []}], MaskParams(dilate_px=STROKE_DILATE))
    inside = np.zeros((page_h, page_w), dtype=np.uint8)
    x, y, w, h = rect
    inside[y:y + h, x:x + w] = 255
    cx, cy, cw, ch = crop
    return cv2.bitwise_and(stroke, inside)[cy:cy + ch, cx:cx + cw]


def all_regions_patch_mask(page: np.ndarray, regions: list[dict], extra_rects: list[list[int]] | None = None) -> np.ndarray:
    """쪽 크기 합성 마스크: 모든 영역(R) 사각형 안의 글자 획 주변만 255. 영역 밖 글자는 건드리지 않는다.

    extra_rects(효과음 찾기로 찾은 박스)는 박스 안의 굵은 획 둘레만 칠한다(`sfx_stroke_mask`). 박스 전체를 바꾸면 모델이 다시 그린
    점 톤 무늬가 사각형 모양으로 달라 보이기 때문이다. 굵은 획을 못 찾으면 박스 전체를 칠한다."""
    from pipeline.background_restore import MaskParams, build_text_stroke_mask

    page_h, page_w = page.shape[:2]
    seeds = [{"rect": rect, "fragments": []} for rect in (region_erase_rect(r) for r in regions) if rect]
    if seeds:
        stroke = build_text_stroke_mask(page, seeds, MaskParams(dilate_px=STROKE_DILATE))
        inside = np.zeros((page_h, page_w), dtype=np.uint8)
        for seed in seeds:
            x, y, w, h = seed["rect"]
            inside[max(0, y):y + h, max(0, x):x + w] = 255
        mask = cv2.bitwise_and(stroke, inside)
    else:
        mask = np.zeros((page_h, page_w), dtype=np.uint8)
    for rect in extra_rects or []:
        mask = cv2.bitwise_or(mask, sfx_stroke_mask(page, rect))
    return mask


SFX_DARK_LEVEL = 110       # 이보다 어두운 화소를 획 후보로 본다
SFX_OPEN_PX = 7            # 이보다 얇은 것(점 톤의 점, 가는 선)은 지우고 굵은 획만 남긴다(9로 하면 효과음의 얇은 가로획이 떨어져 나간다)
SFX_TIP_PX = 31            # 굵은 획에서 이 거리 안의 어두운 화소는 획 끝으로 보고 되살린다
SFX_BORDER_SPAN = 0.9      # 획 덩어리가 박스 가로·세로의 이 비율 이상을 가로지르면서 가늘면 컷 테두리로 보고 뺀다
SFX_BORDER_THIN = 0.14
SFX_PAD_PX = 33            # 굵은 획 둘레로 넓히는 폭(획 끝과 글자 둘레의 흰 테두리까지 덮는다)
SFX_MIN_COVER = 0.02       # 굵은 획이 박스 면적의 이 비율 미만이면 못 찾은 것으로 보고 박스 전체를 칠한다


def sfx_stroke_mask(page: np.ndarray, rect: list[int]) -> np.ndarray:
    """효과음 박스 안의 굵은 획 둘레만 255인 쪽 크기 마스크. 굵은 획을 못 찾으면 박스 전체를 칠한다."""
    page_h, page_w = page.shape[:2]
    x, y, w, h = (int(v) for v in rect[:4])
    x1, y1, x2, y2 = max(0, x), max(0, y), min(page_w, x + w), min(page_h, y + h)
    mask = np.zeros((page_h, page_w), dtype=np.uint8)
    if x2 <= x1 or y2 <= y1:
        return mask
    gray = cv2.cvtColor(page[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    dark = (gray < SFX_DARK_LEVEL).astype(np.uint8) * 255
    strokes = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (SFX_OPEN_PX, SFX_OPEN_PX)))
    # 컷 테두리 같은 길고 가는 덩어리는 효과음 획이 아니므로 뺀다
    count, labels, stats, _ = cv2.connectedComponentsWithStats(strokes)
    bh, bw = strokes.shape
    for lab in range(1, count):
        cw, ch = stats[lab, cv2.CC_STAT_WIDTH], stats[lab, cv2.CC_STAT_HEIGHT]
        if (cw >= SFX_BORDER_SPAN * bw and ch <= SFX_BORDER_THIN * bh) or (ch >= SFX_BORDER_SPAN * bh and cw <= SFX_BORDER_THIN * bw):
            strokes[labels == lab] = 0
    if np.count_nonzero(strokes) < SFX_MIN_COVER * strokes.size:
        mask[y1:y2, x1:x2] = 255
        return mask
    # 획 끝은 가늘게 빠져서 열기에 잘려 나가므로, 굵은 획 가까이에 있는 어두운 화소(끝부분)를 되살린 뒤 넓힌다
    near = cv2.dilate(strokes, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (SFX_TIP_PX, SFX_TIP_PX)))
    strokes = cv2.bitwise_or(strokes, cv2.bitwise_and(dark, near))
    grown = cv2.dilate(strokes, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (SFX_PAD_PX, SFX_PAD_PX)))
    mask[y1:y2, x1:x2] = grown
    return mask


def sfx_erase_prompt(base_prompt: str, sfx_items: list[dict], page_w: int, page_h: int) -> str:
    """쪽 전체 지우기 프롬프트에 효과음 지시를 덧붙인다. 기본 프롬프트는 대사·설명글만 지우라고 해서 모델이 큰 효과음을
    그림으로 보고 남기기 때문에, 찾은 효과음의 읽기와 위치(쪽 대비 %)를 알려 그 글자도 지우게 한다."""
    areas = []
    for item in sfx_items:
        x, y, w, h = (int(v) for v in item["rect"][:4])
        reading = f' (reads "{item["text"]}")' if item.get("text") else ""
        areas.append(
            f"left {round(x / page_w * 100)}%, top {round(y / page_h * 100)}%, width {round(w / page_w * 100)}%, height {round(h / page_h * 100)}%{reading}"
        )
    return (
        base_prompt
        + " ALSO remove the large sound-effect lettering (onomatopoeia) drawn over the artwork in these areas: "
        + "; ".join(f"({a})" for a in areas)
        + ". Erase every stroke of that lettering, including its small dots and slash marks, and restore the halftone pattern, "
        "screentone and fabric lines behind it naturally. Do not draw any new text there."
    )


def overlap_ratio(rect: list[int], other: list[int]) -> float:
    """rect 면적 대비 other와 겹치는 면적 비율."""
    x1, y1 = max(rect[0], other[0]), max(rect[1], other[1])
    x2, y2 = min(rect[0] + rect[2], other[0] + other[2]), min(rect[1] + rect[3], other[1] + other[3])
    area = max(1, rect[2] * rect[3])
    return max(0, x2 - x1) * max(0, y2 - y1) / area


def stale_patch_ids(patches: list[dict], region_rects: list[list[int]]) -> list[str]:
    """영역 모드로 확정한 패치 중 현재 어느 영역과도 겹치지 않는(영역이 지워진) 패치 id."""
    stale = []
    for patch in patches:
        # 여러 영역을 한 번에 지운 패치는 그중 하나라도 남아 있으면 유지한다.
        targets = patch.get("region_rects") or ([patch["region_rect"]] if patch.get("region_rect") else [])
        if patch.get("engine") != "ai-erase" or not targets or is_page_fixture(patch):
            continue
        # AI가 글씨까지 그린 그림은 영역이 아니라 그림에 속한다. 효과음이 말풍선으로 잘못 잡혀 그 영역만 지웠을 때
        # 그림까지 사라지면 안 된다(전생 엘프 1권 8p 「쫑긋쫑긋」). 그림을 없애려면 AI 지우기 목록에서 되돌린다.
        if patch.get("redraw_text"):
            continue
        if not any(
            overlap_ratio([int(v) for v in target], rect) >= PATCH_KEEP_OVERLAP
            for target in targets for rect in region_rects
        ):
            stale.append(str(patch["id"]))
    return stale


YIELD_COVER, YIELD_SHARE = 0.5, 0.2


def yield_to_new_regions(patches: list[dict], previous: list[dict], current: list[dict]) -> bool:
    """AI가 그린 글씨 위에 사람이 텍스트 기반 영역을 새로 잡으면 그 그림을 끈다. 바뀐 것이 있으면 True.

    그림이 마음에 안 들어 앱 글자로 바꾸려는 경우다. 그대로 두면 그림과 앱 글자가 겹친다. 그림은 지우지 않고
    꺼 두므로 영역을 지우면 돌아온다. 영역이 먼저 있던 그림과, 큰 영역 안의 작은 효과음은 건드리지 않는다.
    """
    def rects(items: list[dict]) -> dict[str, list[int]]:
        found = {str(i.get("id")): _valid_rect(i.get("unboxed_rect")) for i in items or [] if isinstance(i, dict) and i.get("type") == "unboxed"}
        return {**{key: rect for key, rect in found.items() if rect}, **_edge_boxes(items)}

    before, now = rects(previous), rects(current)
    changed = False
    for patch in patches:
        if patch.get("yielded_to") and patch["yielded_to"] not in now:
            patch.pop("yielded_to")
            patch.pop("enabled", None)
            changed = True
        target = _valid_rect((patch.get("region_rect") or (patch.get("area_rects") or [None])[0]))
        if not patch.get("redraw_text") or patch.get("enabled") is False or not target:
            continue
        for key, rect in now.items():
            if key not in before and overlap_ratio(target, rect) >= YIELD_COVER and overlap_ratio(rect, target) >= YIELD_SHARE:
                patch["enabled"], patch["yielded_to"] = False, key
                changed = True
                break
    return changed


def yield_fixed_fills(patches: list[dict], previous: dict, current: dict, regions: list[dict]) -> bool:
    """고정 보정 조각(글자 자리를 미리 메워 둔 것) 위에 사람이 영역을 새로 잡거나 지우는 방식을 바꾸면 그 자리만 비킨다.

    앱 파이프라인이 맨 위 층이고 AI 그림과 고정 보정은 바닥 그림이라는 규칙이다.
    조각은 맨 위에 얹히므로 그대로 두면 영역을 어떻게 고쳐도 화면이 안 바뀐다(전생 엘프 1권 12p). 편집을 되돌리면 조각도 돌아온다.
    """
    before, now = _edited_rects(previous, regions), _edited_rects(current, regions)
    changed = False
    for patch in patches:
        if patch.get("fixed") is not True and not patch.get("redraw_text"):
            continue
        target = _valid_rect(patch.get("rect"))
        old = patch.get("yield_rects") or {}
        kept = {key: now[key] for key in old if key in now}
        for key, rect in now.items():
            if key not in before and target and overlap_ratio(rect, target) > 0:
                kept[key] = rect
        if kept != old:
            changed = True
            if kept:
                patch["yield_rects"] = kept
            else:
                patch.pop("yield_rects")
    return changed


def _edge_boxes(walls: list[dict] | None) -> dict[str, list[int]]:
    """Edge 박스는 변 네 개(`virtual_walls`)로 저장된다. 같은 `box_id`끼리 모아 사각형으로 돌려준다."""
    points: dict[str, list] = {}
    for wall in walls or []:
        if isinstance(wall, dict) and wall.get("box_id"):
            points.setdefault(str(wall["box_id"]), []).extend(wall.get("line") or [])
    found = {}
    for key, corners in points.items():
        xs, ys = [p[0] for p in corners], [p[1] for p in corners]
        if corners and (rect := _valid_rect([min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)])):
            found[key] = rect
    return found


TOOL_BOX_FIRST = 71  # 작업 스크립트가 만든 자유 글상자는 free:71부터 쓴다. 사람이 그린 상자(free:1부터)는 옮기지 않는다


def fold_tool_boxes(state: dict, refs: dict, previous: dict, current: dict, regions: list[dict]) -> bool:
    """사람이 영역을 새로 잡으면, 작업 스크립트가 그 자리에 넣어 둔 글상자의 글을 그 영역으로 옮긴다. 바뀐 것이 있으면 True.

    그대로 두면 영역의 번역과 글상자가 겹쳐 글이 두 번 나온다(전생 엘프 1권 100p). 영역을 지우면 글상자로 돌아온다.
    """
    before, now = _edited_rects(previous, regions), _edited_rects(current, regions)
    moved = state.get("moved_boxes") or {}
    changed = False
    for name in [name for name, item in moved.items() if item["edit"] not in now]:
        item = moved.pop(name)
        refs.pop(item["ref"], None)
        if item.get("previous"):
            refs[item["ref"]] = item["previous"]
        refs.setdefault(name, item["value"])
        changed = True
    fresh = {key: rect for key, rect in now.items() if key not in before}
    spots = {}
    for region in regions:
        ref, rect = region.get("region_ref"), _valid_rect(region.get("unboxed_rect") or region.get("bubble_rect"))
        edit = next((key for key, box in fresh.items() if rect and overlap_ratio(rect, box) >= 0.5), None)
        if ref and edit:
            spots[ref] = (rect, edit)
    for name in [name for name in refs if name.startswith("free:") and name[5:].isdigit() and int(name[5:]) >= TOOL_BOX_FIRST]:
        box = _valid_rect(refs[name].get("safe_text_rect"))
        scores = {ref: overlap_ratio(box, rect) for ref, (rect, _edit) in spots.items()} if box else {}
        ref = max(scores, key=scores.get, default=None)
        if ref is None or scores[ref] <= 0.1 or any(item["ref"] == ref for item in moved.values()):
            continue
        value = {key: item for key, item in refs.pop(name).items() if key != "_anchor"}
        moved[name] = {"edit": spots[ref][1], "ref": ref, "value": value, "previous": refs.get(ref)}
        refs[ref] = {key: item for key, item in value.items()}
        changed = True
    if moved:
        state["moved_boxes"] = moved
    else:
        state.pop("moved_boxes", None)
    return changed


def _edited_rects(guidance: dict, regions: list[dict]) -> dict[str, list[int]]:
    """사람이 손댄 자리들. 사각형이나 지우는 방식이 바뀌면 키도 바뀌어 새 편집으로 본다."""
    found: dict[str, list[int] | None] = {}
    for item in guidance.get("manual_regions") or []:
        rect = _valid_rect(item.get("unboxed_rect"))
        found[f"region:{item.get('id')}:{rect}"] = rect
    found.update({f"edge:{key}:{rect}": rect for key, rect in _edge_boxes(guidance.get("virtual_walls")).items()})
    for item in guidance.get("inpaint_engine_overrides") or []:
        try:
            rect = _valid_rect(json.loads(item.get("target_key") or "[]")[-1])
        except (ValueError, IndexError, TypeError):
            continue
        found[f"engine:{item.get('target_key')}:{item.get('engine')}"] = rect
    for item in guidance.get("manual_seed_points") or []:
        x, y = (item.get("point") or [-1, -1])[:2]
        boxes = [rect for rect in (_valid_rect(r.get("bubble_rect")) for r in regions) if rect and rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]]
        found[f"seed:{item.get('id')}"] = min(boxes, key=lambda r: r[2] * r[3]) if boxes else None
    return {key: rect for key, rect in found.items() if rect}


def _valid_rect(raw: object) -> list[int] | None:
    if isinstance(raw, (list, tuple)) and len(raw) >= 4:
        x, y, w, h = (int(round(float(v))) for v in raw[:4])
        if w > 0 and h > 0:
            return [x, y, w, h]
    return None


def collect_ai_erase_allowed_rects(
    regions_payload: object,
    manual_guidance: object = None,
    ai_draw_payload: object = None,
) -> list[list[int]]:
    """영역 기반 AI 지우기 패치를 합성할 때 허용되는 현재 영역 사각형 목록.

    - 현재 `regions.json`의 영역(R) 사각형
    - 현재 `manual_guidance.json`의 수동 영역(`manual_regions`) 사각형(단, 제외된 수동 영역은 건너뜀)
    - `ai_draw.json`의 AI 직접 그리기(`draws`, 좌우 `DRAW_MASK_SPREAD` 확장) 사각형
    """
    rects: list[list[int]] = []
    regions = regions_payload.get("regions", []) if isinstance(regions_payload, dict) else (regions_payload if isinstance(regions_payload, list) else [])
    for region in regions:
        if not isinstance(region, dict):
            continue
        if region.get("preserve_original") is True:
            continue
        for key in ("unboxed_rect", "erase_rect", "bubble_rect"):
            rect = _valid_rect(region.get(key))
            if rect is not None:
                rects.append(rect)

    if isinstance(manual_guidance, dict):
        suppressed_origins = {
            str(item.get("instance_ref", "")).split("|", 1)[0]
            for item in (manual_guidance.get("suppressed_regions") or [])
            if isinstance(item, dict) and item.get("instance_ref")
        }
        for guide in manual_guidance.get("manual_regions") or []:
            if not isinstance(guide, dict):
                continue
            gid = guide.get("id")
            if gid and str(gid) in suppressed_origins:
                continue
            for key in ("unboxed_rect", "bubble_rect", "rect"):
                rect = _valid_rect(guide.get(key))
                if rect is not None:
                    rects.append(rect)
                    break

    draws = ai_draw_payload if isinstance(ai_draw_payload, list) else (ai_draw_payload.get("draws", []) if isinstance(ai_draw_payload, dict) else [])
    for item in draws:
        if not isinstance(item, dict):
            continue
        rect = _valid_rect(item.get("rect"))
        if rect is None:
            continue
        x, y, w, h = rect
        gx = int(w * DRAW_MASK_SPREAD)
        rects.append([max(0, x - gx), y, w + gx * 2, h])

    return rects


def deleted_region_rects(prev_rects: list[list[int]], curr_rects: list[list[int]]) -> list[list[int]]:
    """이전 영역 목록에서 사라진(현재 어느 영역과도 충분히 겹치지 않는) 사각형들."""
    deleted: list[list[int]] = []
    for raw in prev_rects:
        rect = _valid_rect(raw)
        if rect is None:
            continue
        if not any(overlap_ratio(rect, curr) >= PATCH_KEEP_OVERLAP for curr in curr_rects):
            deleted.append(rect)
    return deleted


def sync_patch_excluded_rects(
    existing_excluded: list[list[int]] | None,
    prev_rects: list[list[int]],
    curr_rects: list[list[int]],
) -> list[list[int]]:
    """쪽 전체 AI 지우기 패치의 제외 영역 목록을 최신 영역 목록에 맞춰 갱신한다.

    - 사용자가 다시 살린(현재 영역과 겹치는) 사각형은 제외 목록에서 뺀다.
    - 이번에 새로 삭제된 영역 사각형은 중복 없이 제외 목록에 더한다.
    """
    kept: list[list[int]] = []
    for raw in existing_excluded or []:
        rect = _valid_rect(raw)
        if rect is None:
            continue
        if any(overlap_ratio(rect, curr) >= PATCH_KEEP_OVERLAP for curr in curr_rects):
            continue
        kept.append(rect)
    for rect in deleted_region_rects(prev_rects, curr_rects):
        if not any(overlap_ratio(rect, old) >= 0.8 and overlap_ratio(old, rect) >= 0.8 for old in kept):
            kept.append(rect)
    return kept
