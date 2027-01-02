# 만화 번역 텍스트 오버레이 렌더링 모듈 (DP 줄바꿈 + 페이지 폰트 조화)
#!/usr/bin/env python3

import argparse
from collections import Counter
import json
import logging
import math
import re
import threading
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger(__name__)

try:
    from pipeline.ai_erase_region import collect_ai_erase_allowed_rects
    from pipeline.background_restore import apply_restore_patches, bubble_shapes
    from pipeline.bubble_text_filters import is_symbol_only_text
    from pipeline.font_sets import (
        DEFAULT_FONT_SET,
        auto_style_for_set,
        font_path_for_set_style,
        is_builtin_set_normal_font,
        normalize_font_set_id,
        scaled_truetype_size,
        true_bold_variant_for_path,
        visual_scale_for_font,
    )
    from pipeline.region_types import TEXT_BASED, region_processing_basis
    from pipeline.text_group_lines import exclusive_line_rects, groups_are_apart, reading_order, union_rect
    from pipeline.text_spans import baseline_offsets, styled_runs_for_lines
    from pipeline.source_font_size import SOURCE_FONT_SCALE, snaps_to_body_font, source_font_cap, source_glyph_px_by_anchor, source_target_px
    from pipeline.region_refs import (
        SCHEME as REGION_REF_SCHEME,
        annotate_regions,
        format_overlay_key,
        is_free_box_key,
        normalize_overlay_guidance,
        parse_ref,
        piece_texts_by_ref,
        reconcile_overlay_guidance,
        resolve_cluster_refs,
        segment_index_by_ref,
        tg_digest,
    )
except ImportError:
    from ai_erase_region import collect_ai_erase_allowed_rects
    from background_restore import apply_restore_patches, bubble_shapes
    from bubble_text_filters import is_symbol_only_text
    from font_sets import (
        DEFAULT_FONT_SET,
        auto_style_for_set,
        font_path_for_set_style,
        is_builtin_set_normal_font,
        normalize_font_set_id,
        scaled_truetype_size,
        true_bold_variant_for_path,
        visual_scale_for_font,
    )
    from region_types import TEXT_BASED, region_processing_basis
    from text_group_lines import exclusive_line_rects, groups_are_apart, reading_order, union_rect
    from text_spans import baseline_offsets, styled_runs_for_lines
    from source_font_size import SOURCE_FONT_SCALE, snaps_to_body_font, source_font_cap, source_glyph_px_by_anchor, source_target_px
    from region_refs import (
        SCHEME as REGION_REF_SCHEME,
        annotate_regions,
        format_overlay_key,
        is_free_box_key,
        normalize_overlay_guidance,
        parse_ref,
        piece_texts_by_ref,
        reconcile_overlay_guidance,
        resolve_cluster_refs,
        segment_index_by_ref,
        tg_digest,
    )

# 번역 시점에 있던 대사가 현재 영역에서 완전히 사라졌을 때(TG 비활성화·영역 제외) 그 번역 조각을 그릴지.
# False면 그리지 않는다. 예전에는 사용자가 번호 키에 빈 text_override를 걸어 숨겨야 했다.
RENDER_VANISHED_GROUP_CLUSTERS = False


# 기본 폰트는 기본 세트(DEFAULT_FONT_SET)의 normal이다.
_FONTS_DIR = Path(__file__).resolve().parent.parent / "Fonts"
GLYPH_FALLBACK_FONT_PATHS = (
    _FONTS_DIR / "Pretendard-Medium.otf",
    _FONTS_DIR / "NotoEmoji.ttf",
)
# 어느 글꼴에도 없는 코드포인트. 이 글자들과 모양이 같으면 .notdef(두부)로 본다.
_NOTDEF_PROBES = ("\u0378", "\U000F0000", "\uFFFF")

# render_hint 별 폰트 매핑
def _first_existing_font(*paths: str) -> Path:
    for path in paths:
        candidate = Path(path)
        if candidate.exists():
            return candidate
    return Path(paths[0])


FONT_PATH = font_path_for_set_style(DEFAULT_FONT_SET, "normal")
_FONT_NORMAL_DIALOGUE  = font_path_for_set_style(DEFAULT_FONT_SET, "normal")
_FONT_LIGHT            = font_path_for_set_style(DEFAULT_FONT_SET, "light")
_FONT_SEMIBOLD         = font_path_for_set_style(DEFAULT_FONT_SET, "semibold")
_FONT_BOLD             = font_path_for_set_style(DEFAULT_FONT_SET, "bold")
_FONT_IMPACT           = font_path_for_set_style(DEFAULT_FONT_SET, "impact")
_FONT_GUNGSEO          = font_path_for_set_style(DEFAULT_FONT_SET, "gungseo")
_FONT_SERIF_EMPHASIS   = font_path_for_set_style(DEFAULT_FONT_SET, "serif_emphasis")
_FONT_MEMORY_SERIF     = font_path_for_set_style(DEFAULT_FONT_SET, "memory_serif")
_FONT_MEMORY_SERIF_BOLD = font_path_for_set_style(DEFAULT_FONT_SET, "serif_bold")
_FONT_HANDWRITTEN      = font_path_for_set_style(DEFAULT_FONT_SET, "handwritten")
# 활성 프로젝트 폰트 세트. apply_text_overlay가 _RENDER_LOCK 안에서 설정하고 종료 시 기본값으로 되돌린다.
_ACTIVE_FONT_SET: str = DEFAULT_FONT_SET


def set_active_font_set(font_set: str | None) -> str:
    """현재 렌더에 사용할 폰트 세트를 지정한다."""
    global _ACTIVE_FONT_SET
    _ACTIVE_FONT_SET = normalize_font_set_id(font_set)
    return _ACTIVE_FONT_SET


def active_font_set() -> str:
    return _ACTIVE_FONT_SET


MIN_FIT_FONT_SIZE = 16
VERTICAL_ELLIPSIS = "⋮"
VERTICAL_DOT_CHARS = frozenset({".", "･", "・"})
# 세로쓰기에서 글리프를 90도 돌려 그리는 가로 획 기호. 대시·장음 기호는 세로쓰기에서 세로 막대여야 한다
# (2026-12-06 3권 00066 R6 「—뭐」의 —가 가로로 그려졌다). 한글 자모 ㅡ는 「ㅡㅡ」 같은 이모티콘에도 쓰여 넣지 않는다.
VERTICAL_ROTATED_GLYPHS = frozenset({"~", "～", "〜", "—", "―", "–", "‒", "-", "－", "ー", "ｰ", "─", "━"})

_FONT_TRACKING: dict[str, int] = {
    "SCoreDreamCond-2ExtraLight": 0,
    "SCoreDreamCond-3Light":   0,
    "SCoreDreamCond-4Regular": 0,
    "SCoreDreamCond-5Medium":  0,
    "SCoreDreamCond-6Bold":    0,
    "SourceHanSerifKCond-SemiBold": 0,
    "SourceHanSerifKCond-Bold": 0,
    "ChosunGs":                0,
    "Cafe24Dongdong":          0,
    "Freesentation-5Medium": 0,
    "Freesentation-6SemiBold": 0,
    "Freesentation-7Bold": 0,
    "Freesentation-4Regular": 0,
    "Pretendard-Black":        0,
    "RIDIBatang":              0,
    "SourceHanSerifK-Medium":  0,
    "NanumSquareRoundR":       0,
    "NanumSquareRoundB":       0,
    "SqRoundCondR":            0,
    "SqRoundCondB":            0,
}

_GLOBAL_TRACKING_OFFSET: int = 0
# 외곽선이 두꺼운 박스는 이웃 글자의 외곽선이 획을 덮지 않게 자간을 (두께 // 2)px 넓힌다. 박스마다 레이아웃 계산과
# 그리기 직전에 set_stroke_tracking으로 맞추며, 기본 두께 1이면 0이라 기존 렌더와 같다.
_STROKE_TRACKING_EXTRA: int = 0

UNBOXED_MAX_FONT_SIZE = 38
UNBOXED_TG_FALLBACK_FONT_SCALE = 0.90
SPLIT_PARENT_FONT_CAP_RATIO = 1.20
# 외곽선 기본 두께(2026-12-28): 밝은 배경은 없음, 어두운 배경이나 어두운 그림에 걸친 글자는 흰 외곽선 3.
# 어두운 배경 두께는 dark_stroke_px가 페이지 해상도에 맞춘다. 박스별로 바꿀 수 있다.
TEXT_STROKE_WIDTH = 0
DARK_TEXT_STROKE_WIDTH = 3

# 해상도 정규화(2026-12-06): 글자 크기·외곽선의 고정 px 기준값은 세로 1920px 페이지 기준이다.
# 페이지마다 set_page_scale(세로 px)로 배율을 정해 아래 전역값을 바꾼다. 1920px 페이지는 배율 1이라 결과가 같다.
# 렌더는 _RENDER_LOCK으로 한 장씩 돌아 다른 스레드의 페이지 배율과 섞이지 않는다.
REFERENCE_PAGE_HEIGHT = 1920
_BASE_MIN_FIT_FONT_SIZE = MIN_FIT_FONT_SIZE
_BASE_UNBOXED_MAX_FONT_SIZE = UNBOXED_MAX_FONT_SIZE
_BASE_TEXT_STROKE_WIDTH = TEXT_STROKE_WIDTH
_BASE_DARK_TEXT_STROKE_WIDTH = DARK_TEXT_STROKE_WIDTH
_PAGE_SCALE: float = 1.0
_RENDER_LOCK = threading.RLock()


def page_scale_for_height(page_height: int | float | None) -> float:
    try:
        height = float(page_height or 0)
    except (TypeError, ValueError):
        return 1.0
    return height / REFERENCE_PAGE_HEIGHT if height > 0 else 1.0


def scaled_px(value: float) -> int:
    """세로 1920px 기준 px 값을 지금 페이지 해상도 px로 바꾼다(최소 1)."""
    return max(1, int(round(value * _PAGE_SCALE)))


def scaled_stroke_px(width_at_reference: float) -> int:
    """세로 1920px 기준 외곽선 두께를 지금 페이지 px로 바꾼다. 0은 0(외곽선 없음).

    외곽선 가장자리는 안티앨리어싱으로 해상도와 상관없이 약 1px가 덜 굵어 보인다. 비율대로만 줄이면 저해상도에서
    눈에 띄게 가늘어지므로(3권 1080px에서 기준 4가 2px로 줄어 2권의 3-4보다 얇아 보임) 1px는 고정하고 그 위만 비율로 줄인다.
    """
    if width_at_reference <= 0:
        return 0
    return max(1, int(round(_PAGE_SCALE * (width_at_reference - 1) + 1)))


def dark_stroke_px() -> int:
    """어두운 배경의 기본 외곽선 px. 세로 1920px 이하는 3px로 고정하고 그보다 큰 페이지만 비율로 키운다.

    저해상도까지 비율로 줄이면 반올림 때문에 1536px은 3, 1600px은 4처럼 튀고 1080px은 얇아져 글자가 묻힌다."""
    return max(_BASE_DARK_TEXT_STROKE_WIDTH, scaled_stroke_px(_BASE_DARK_TEXT_STROKE_WIDTH))


def set_page_scale(page_height: int | float | None) -> float:
    """이 페이지의 해상도 배율을 정하고 고정 px 기준값들을 그 배율로 맞춘다."""
    global _PAGE_SCALE, MIN_FIT_FONT_SIZE, UNBOXED_MAX_FONT_SIZE, TEXT_STROKE_WIDTH, DARK_TEXT_STROKE_WIDTH
    _PAGE_SCALE = page_scale_for_height(page_height)
    MIN_FIT_FONT_SIZE = max(8, scaled_px(_BASE_MIN_FIT_FONT_SIZE))
    UNBOXED_MAX_FONT_SIZE = scaled_px(_BASE_UNBOXED_MAX_FONT_SIZE)
    TEXT_STROKE_WIDTH = scaled_stroke_px(_BASE_TEXT_STROKE_WIDTH)
    DARK_TEXT_STROKE_WIDTH = dark_stroke_px()
    return _PAGE_SCALE
# 글자 자리의 글자를 지운 배경 밝기(0-255 중앙값)가 이 값보다 낮으면 어두운 배경으로 보고 흰 외곽선을 DARK_TEXT_STROKE_WIDTH로 둔다.
DARK_BACKGROUND_LUMA = 100
# 밝은 배경 글자라도 한 줄이 놓인 자리의 어두운 픽셀이 이 비율 이상이면 어두운 그림에 걸친 것으로 보고 외곽선을 둔다.
DARK_SPILL_LINE_RATIO = 0.15


@dataclass
class Layout:
    font_size: int
    lines: list[str]
    inner_rect: tuple[int, int, int, int]
    line_height: int
    measured_width: int
    measured_height: int
    target_lines: int
    # 여러 열 세로쓰기: 열마다 글자 수(오른쪽 열부터). lines는 그 순서로 펼친 글자다. None이면 한 열/가로.
    columns: list[int] | None = None
    # 사용자가 가로쓰기를 골랐다. 줄이 한 글자씩이어도 말줄임표를 세로로 세우지 않는다.
    horizontal: bool = False


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def load_clusters(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return data.get("clusters", [])
    if isinstance(data, list):
        return data
    return []


def load_overlay_guidance(path: Path | None) -> dict:
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    from pipeline.project_paths import runtime_json
    from pipeline.region_refs import legacy_digest

    result = runtime_json(path, data)
    # 구형 번호 키(regions)의 지문(legacy_digest)은 저장된 모양으로 계산돼 있다. 경로 값(font_path의 `@repo/…`)을
    # 절대 경로로 바꾸면 지문이 어긋나 "롤백 뒤 구형이 이김"으로 판정되고, 번역 없는 영역의 번호 키(현재 R 번호)가
    # 번역 번호로 읽혀 다른 영역에 붙는다(2권 00097 시뮬레이션). 저장 시점에 맞았던 지문은 바꾼 뒤에도 맞게 둔다.
    if (
        isinstance(result, dict)
        and isinstance(data.get("regions"), dict)
        and data.get("legacy_digest") == legacy_digest(data["regions"])
        and isinstance(result.get("regions"), dict)
    ):
        result["legacy_digest"] = legacy_digest(result["regions"])
    return result


def overlay_region_overrides(overlay_guidance: dict) -> dict[str, dict]:
    regions = overlay_guidance.get("regions") if isinstance(overlay_guidance, dict) else {}
    if (
        isinstance(overlay_guidance, dict)
        and overlay_guidance.get("key_scheme") == REGION_REF_SCHEME
        and "regions" not in overlay_guidance
    ):
        # 메모리 형식(build_ref_context가 만든 것): 영역 참조 키만 담고 있다.
        regions = overlay_guidance.get("regions_by_ref")
    if not isinstance(regions, dict):
        return {}
    result: dict[str, dict] = {}
    for key, value in regions.items():
        if not isinstance(value, dict):
            continue
        result[str(key)] = value
    return result


def build_ref_context(
    clusters: list[dict],
    regions_json_path: Path | None,
    overlay_guidance: dict | None,
    overlay_newer_than_integrated: bool = True,
    overlay_newer_than_regions: bool = False,
    manual_guidance: dict | None = None,
    text_groups: list | None = None,
) -> dict | None:
    """번역 조각·수동값을 R 번호가 아니라 현재 영역의 region_ref에 붙인다. regions.json을 못 읽으면 None(구형 번호 경로).

    반환: clusters(overlay_ref 등을 붙인 사본, 사라진 대사는 제외), overlay_guidance(regions_by_ref만 가진 메모리 형식),
    region_info_by_ref, suppressed_refs.
    """
    if regions_json_path is None or not Path(regions_json_path).exists():
        return None
    try:
        data = json.loads(Path(regions_json_path).read_text(encoding="utf-8"))
    except Exception:
        return None
    raw_regions = data.get("regions") if isinstance(data, dict) else None
    deleted = [item for item in ((manual_guidance or {}).get("suppressed_regions") or []) if isinstance(item, dict)]
    if not isinstance(raw_regions, list) or not (raw_regions or deleted):
        return None
    # 앱 projection과 같은 참조를 쓰도록 guidance(가이드 id 파생)를 함께 넘긴다.
    regions = annotate_regions([r for r in raw_regions if isinstance(r, dict)], manual_guidance)
    integrated = {"clusters": clusters}
    digest = tg_digest(text_groups) if isinstance(text_groups, list) and text_groups else None
    refs = resolve_cluster_refs(integrated, regions, digest)
    region_by_ref = {r["region_ref"]: r for r in regions}
    ref_counts: dict[str, int] = {}
    for info in refs:
        if info["ref"]:
            ref_counts[info["ref"]] = ref_counts.get(info["ref"], 0) + 1
    annotated: list[dict] = []
    deleted_refs = {str(item.get("instance_ref") or "").partition("|")[2] for item in deleted}
    for cluster, info in zip(clusters, refs):
        # 나눈 조각(자기 TG가 없음)과 영역을 모두 지운 쪽(견줄 영역이 없음)은 대사가 사라졌는지를 삭제 기록으로 안다
        if info["ref"] not in region_by_ref and (info["source_ref"] in deleted_refs or str(info["source_ref"]).split("/")[0] in deleted_refs):
            info = {**info, "ref": None, "vanished": True}
        item = dict(cluster)
        item["overlay_ref_mode"] = True
        item["overlay_ref"] = info["ref"]
        item["region_vanished"] = info["vanished"]
        region = region_by_ref.get(info["ref"]) if info["ref"] else None
        item["current_region_id"] = region.get("region_id") if region else None
        if not RENDER_VANISHED_GROUP_CLUSTERS and info["vanished"]:
            continue
        if region is not None and cluster_region_is_stale(item, region):
            item = rebase_cluster_on_region(item, region, ref_counts.get(info["ref"], 0) > 1)
        annotated.append(item)
    v1, _report = normalize_overlay_guidance(
        overlay_guidance if isinstance(overlay_guidance, dict) else {},
        integrated,
        regions,
        overlay_newer_than_integrated,
        overlay_newer_than_regions,
    )
    v1, _report = reconcile_overlay_guidance(
        v1, regions, digest, segments=segment_index_by_ref(integrated, regions, digest), piece_texts=piece_texts_by_ref(integrated, regions),
    )
    return {
        "clusters": annotated,
        "overlay_guidance": v1,
        "region_info_by_ref": region_by_ref,
        "suppressed_refs": overlay_suppressed_refs(v1),
    }


# 번역 시점 영역 넓이 중 현재 영역 안에 든 비율이 이 값보다 작으면, 영역을 다시 분석한 뒤 번역이 따라오지 못한 것으로 본다.
# 현재 영역이 옛 영역을 감싸며 넓어진 경우(Edge 박스로 키움 등)는 옛 위치가 원문 자리라 그대로 쓴다.
STALE_REGION_CONTAINMENT = 0.5
# 같은 영역을 여러 조각이 나눠 쓰는 텍스트 기반 영역에서 조각 박스로 쓸 원문 글자 bbox 여백(px)
REBASED_SEGMENT_PAD = 8


def _rect_contained_ratio(inner: list[int], outer: list[int]) -> float:
    """inner 넓이 중 outer 안에 든 비율."""
    x1, y1 = max(inner[0], outer[0]), max(inner[1], outer[1])
    x2, y2 = min(inner[0] + inner[2], outer[0] + outer[2]), min(inner[1] + inner[3], outer[1] + outer[3])
    area = inner[2] * inner[3]
    return max(0, x2 - x1) * max(0, y2 - y1) / area if area > 0 else 0.0


def _current_region_rect(region: dict) -> list[int] | None:
    rect = region.get("bubble_rect") or region.get("unboxed_rect") or region.get("erase_rect")
    return [int(v) for v in rect[:4]] if isinstance(rect, (list, tuple)) and len(rect) >= 4 else None


def cluster_region_is_stale(cluster: dict, region: dict) -> bool:
    """번역(integrated)에 적힌 영역이 현재 영역 밖으로 크게 벗어났는지(예: 옛 영역이 패널 전체였는데 지금은 글자 하나)."""
    current = _current_region_rect(region)
    source = cluster.get("source_region_rect")
    if current is None or not isinstance(source, (list, tuple)) or len(source) < 4:
        return False
    return _rect_contained_ratio([int(v) for v in source[:4]], current) < STALE_REGION_CONTAINMENT


def rebase_cluster_on_region(cluster: dict, region: dict, shares_region: bool) -> dict:
    """낡은 번역 조각의 위치 정보를 현재 영역으로 바꾼다. 번역문·스타일 정보는 그대로 둔다.

    영역을 다시 분석했는데 OCR·번역을 다시 돌리지 않으면 integrated에는 옛 영역 사각형이 남는다.
    그대로 쓰면 박스가 옛 영역 크기로 잡혀(예: 패널 전체) 겹친다.
    """
    current = _current_region_rect(region)
    item = dict(cluster)
    text_based = region_processing_basis(region) == TEXT_BASED
    item["location"] = "unboxed" if text_based else "bubble"
    box = current
    if text_based and shares_region:
        text_rect = _union_rect([
            detail.get("bounding_rect")
            for detail in cluster.get("matched_cluster_details") or []
            if isinstance(detail, dict)
        ])
        if text_rect is not None:
            pad = REBASED_SEGMENT_PAD
            box = [text_rect[0] - pad, text_rect[1] - pad, text_rect[2] + pad * 2, text_rect[3] + pad * 2]
    item["unboxed_rect"] = box if text_based else None
    item["erase_rect"] = region.get("erase_rect") if text_based else None
    for key in ("union_bbox", "bounding_rect", "source_region_rect"):
        item[key] = box
    item.pop("overlay_rect", None)
    item["region_rebased"] = True
    return item


def overlay_ref_key_for_cluster(cluster: dict) -> str | None:
    """영역 참조 방식의 수동값 키(`tg:3`, `tg:3#2`). 참조 방식 cluster가 아니거나 영역을 못 찾았으면 None."""
    if not cluster.get("overlay_ref_mode"):
        return None
    ref = cluster.get("overlay_ref")
    if not ref:
        return None
    try:
        segment = int(cluster["source_segment_index"]) if cluster.get("source_segment_index") is not None else None
    except (TypeError, ValueError):
        segment = None
    return format_overlay_key(ref, segment)


def overlay_suppressed_refs(overlay_guidance: dict | None) -> set[str]:
    """빈 text_override가 걸린 영역 참조. 해당 영역의 렌더와 원본 복원을 끈다."""
    suppressed: set[str] = set()
    for key, value in overlay_region_overrides(overlay_guidance or {}).items():
        if isinstance(value.get("text_override"), str) and not value["text_override"].strip():
            suppressed.add(str(key).split("#", 1)[0])
    return suppressed


def overlay_manual_text_keys(overlay_guidance: dict | None) -> set[str]:
    """사용자가 직접 글자(text_override)를 입력한 영역 키(참조 또는 번호). 번역 조각이 없어도 원본을 복원하지 않는다."""
    keys: set[str] = set()
    for key, value in overlay_region_overrides(overlay_guidance or {}).items():
        text = value.get("text_override")
        if isinstance(text, str) and text.strip():
            keys.add(str(key).split("#", 1)[0])
    return keys


def layout_writing_mode(lines: list[str] | None) -> str:
    """배치된 줄로 쓰기 방향을 판정한다. 한 글자씩 쌓은 줄이 대부분이면 세로, 아니면 가로.

    자동 판정은 상자 모양과 글 길이에 따라 렌더가 고르므로, 결과를 layout에 적어 두어 편집기가
    "자동"이라는 모호한 상태 대신 확정된 방향을 보여 주고 첫 편집 때 저장하게 한다.
    """
    rows = [str(line).strip() for line in (lines or []) if str(line).strip()]
    if len(rows) < 2:
        return "horizontal"
    single = sum(1 for row in rows if len(row) <= 1)
    return "vertical" if single / len(rows) >= 0.6 else "horizontal"


def drawn_as_dotted_column(layout: Layout) -> bool:
    """「뭐…」처럼 줄은 가로인데 말줄임표를 세워 한 열로 그리는 자동 배치인지. 편집기에는 세로쓰기로 알린다."""
    if layout_columns(layout) or not any("…" in line or has_dot_ellipsis_run(line) for line in layout.lines) or not layout_uses_vertical_dot_runs(layout):
        return False
    return all(len(re.sub(r"[\s.…･・⋮!?！？]+", "", line)) <= 1 for line in layout.lines)


def build_region_info_by_id_from_regions_json(regions_json_path: Path | None) -> dict[int, dict]:
    """regions.json에서 overlay 수동 렌더 fallback용 region 정보를 만든다."""
    if regions_json_path is None or not regions_json_path.exists():
        return {}
    try:
        data = json.loads(regions_json_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    regions = data.get("regions", []) if isinstance(data, dict) else []
    result: dict[int, dict] = {}
    for region in regions:
        if not isinstance(region, dict):
            continue
        try:
            region_id = int(region.get("region_id"))
        except (TypeError, ValueError):
            continue
        result[region_id] = region
    return result


def overlay_eraser_rects(overlay_guidance: dict | None) -> list[list[int]]:
    """overlay 수동 지우개 rect 목록을 정수 bbox로 정규화한다."""
    rects = overlay_guidance.get("eraser_rects") if isinstance(overlay_guidance, dict) else []
    if not isinstance(rects, list):
        return []
    result: list[list[int]] = []
    for rect in rects:
        if not isinstance(rect, list) or len(rect) < 4:
            continue
        try:
            x, y, w, h = [int(round(float(v))) for v in rect[:4]]
        except (TypeError, ValueError):
            continue
        if w <= 0 or h <= 0:
            continue
        result.append([x, y, w, h])
    return result


def apply_overlay_eraser_rects(
    image: np.ndarray,
    rects: list[list[int]],
    fill: tuple[int, int, int] = (255, 255, 255),
) -> int:
    """수동 지우개 rect를 흰색으로 채운다."""
    img_h, img_w = image.shape[:2]
    applied = 0
    for rect in rects:
        x, y, w, h = [int(v) for v in rect[:4]]
        x1 = max(0, min(img_w, x))
        y1 = max(0, min(img_h, y))
        x2 = max(0, min(img_w, x + w))
        y2 = max(0, min(img_h, y + h))
        if x2 <= x1 or y2 <= y1:
            continue
        image[y1:y2, x1:x2] = fill
        applied += 1
    return applied


def overlay_key_for_cluster(cluster: dict, flood_info_by_anchor: dict[int, dict]) -> str | None:
    """overlay override/layout에서 사용할 cluster 단위 key를 반환한다."""
    region_id = region_id_for_cluster(cluster, flood_info_by_anchor)
    if region_id is None:
        return None
    segment_index = cluster.get("source_segment_index")
    try:
        if segment_index is not None:
            return f"{region_id}:{int(segment_index)}"
    except (TypeError, ValueError):
        pass
    return str(region_id)


def overlay_override_for_cluster(
    cluster: dict,
    flood_info_by_anchor: dict[int, dict],
    overlay_overrides: dict[str, dict],
) -> dict:
    if cluster.get("overlay_ref_mode"):
        # 영역 참조 방식: 번호·sentence_id·anchor로 찾지 않는다. 짝이 없으면 수동값 없음.
        ref_key = overlay_ref_key_for_cluster(cluster)
        return (overlay_overrides.get(ref_key) or {}) if ref_key else {}
    cluster_key = overlay_key_for_cluster(cluster, flood_info_by_anchor)
    if cluster_key:
        for key in (cluster_key, cluster_key.replace(":", "-") if ":" in cluster_key else None):
            if not key:
                continue
            override = overlay_overrides.get(key)
            if override:
                return override
    try:
        sentence_id = cluster.get("sentence_id")
        if sentence_id is not None:
            override = overlay_overrides.get(f"s:{int(sentence_id)}")
            if override:
                return override
    except (TypeError, ValueError):
        pass
    if cluster.get("source_segment_index") is not None:
        return {}
    try:
        source_region_id = cluster.get("source_region_id")
        if source_region_id is not None:
            # 번역 뒤 영역이 바뀌어 번호가 다시 매겨졌으면 앵커로 찾은 현재 번호가 다른 말풍선의 수동값을 가리킨다.
            # 번역 조각이 자기 번호를 갖고 있으면 그 번호의 수동값만 쓴다.
            return overlay_overrides.get(str(int(source_region_id))) or {}
    except (TypeError, ValueError):
        pass
    for raw_anchor_id in cluster.get("matched_cluster", []):
        try:
            anchor_id = int(raw_anchor_id)
        except (TypeError, ValueError):
            continue
        region_id = flood_info_by_anchor.get(anchor_id, {}).get("region_id")
        if region_id is None:
            continue
        try:
            override = overlay_overrides.get(str(int(region_id)))
        except (TypeError, ValueError):
            override = None
        if override:
            return override
    return {}


def overlay_segment_mode_for_cluster(cluster: dict, region_id: int | None, overlay_overrides: dict[str, dict]) -> str | None:
    """참조 방식 cluster는 자기 영역 참조의 수동값에서, 아니면 번호로 segment_mode를 찾는다."""
    if cluster.get("overlay_ref_mode"):
        ref = cluster.get("overlay_ref")
        override = overlay_overrides.get(str(ref)) if ref else None
        mode = override.get("segment_mode") if isinstance(override, dict) else None
        return mode if mode in {"merge", "split"} else None
    return overlay_segment_mode_for_region(region_id, overlay_overrides)


def overlay_segment_mode_for_region(region_id: int | None, overlay_overrides: dict[str, dict]) -> str | None:
    """같은 region 안 segment를 overlay에서 강제 merge/split할지 반환한다."""
    if region_id is None:
        return None
    override = overlay_overrides.get(str(region_id))
    if not isinstance(override, dict):
        return None
    mode = override.get("segment_mode")
    return mode if mode in {"merge", "split"} else None


def overlay_override_text_align(override: dict | None) -> str:
    """safe_text_rect 내부 텍스트 좌/중/우 정렬 값을 반환한다."""
    value = str((override or {}).get("text_align") or "center").lower()
    return value if value in {"left", "center", "right"} else "center"


def overlay_override_has_font_size_delta(override: dict | None) -> bool:
    """수동 font size 조절이 있는지 판정한다."""
    try:
        return int((override or {}).get("font_size_delta", 0) or 0) != 0
    except (TypeError, ValueError):
        return False


def overlay_override_has_font_size(override: dict | None) -> bool:
    """절대 font size 지정이 있는지 판정한다."""
    try:
        return int((override or {}).get("font_size", 0) or 0) > 0
    except (TypeError, ValueError):
        return False


def overlay_override_rotation_deg(override: dict | None) -> float:
    """overlay override의 회전 각도를 -45~45도로 정규화한다."""
    try:
        value = float((override or {}).get("rotation_deg", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value):
        return 0.0
    return max(-45.0, min(45.0, value))


def overlay_override_text_tremble(override: dict | None) -> float:
    """overlay override의 글자 떨림 강도(px, 1920 기준)를 0~1.5로 정규화한다."""
    try:
        value = float((override or {}).get("text_tremble", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value) or value <= 0.0:
        return 0.0
    return max(0.0, min(1.5, value))


def overlay_override_char_size_jitter(override: dict | None) -> float:
    """overlay override의 글자 크기 변주 비율(0~0.35)을 정규화한다."""
    try:
        value = float((override or {}).get("char_size_jitter", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(value) or value <= 0.0:
        return 0.0
    return max(0.0, min(0.35, value))


def overlay_override_font_bold(override: dict | None) -> bool:
    """overlay override의 굵게(B) 토글 여부."""
    return bool(isinstance(override, dict) and override.get("font_bold") is True)


def overlay_override_font_italic(override: dict | None) -> bool:
    """overlay override의 기울임(I) 토글 여부."""
    return bool(isinstance(override, dict) and override.get("font_italic") is True)


def normalized_font_weight_value(value: object) -> int | None:
    """font weight 숫자값을 100~1000 범위로 정규화한다."""
    try:
        weight = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return None
    if weight <= 0:
        return None
    return max(100, min(1000, weight))


def overlay_override_font_weight(override: dict | None) -> int | None:
    """etc style의 variable font weight override를 정규화한다."""
    if not isinstance(override, dict):
        return None
    if override.get("font_style") != "etc":
        return None
    return normalized_font_weight_value(override.get("font_weight"))


def cluster_has_dark_flags(cluster: dict) -> bool:
    flags = cluster.get("quality_flags") or []
    return (
        cluster.get("source_method") == "dark_flood"
        or "dark_flood_success" in " ".join(str(flag) for flag in flags)
        or "dark_background" in flags
    )


def cluster_on_dark_background(cluster: dict, background: np.ndarray | None) -> bool:
    """글자가 놓일 자리의 배경이 어두운지. 검출 단계 표시가 없어도 글자를 지운 배경(masked)의 원문 자리 밝기로 판단한다."""
    if cluster_has_dark_flags(cluster):
        return True
    if background is None:
        return False
    rects = [
        detail.get("bounding_rect")
        for detail in cluster.get("matched_cluster_details") or []
        if isinstance(detail, dict) and isinstance(detail.get("bounding_rect"), (list, tuple)) and len(detail["bounding_rect"]) >= 4
    ] or [cluster.get("unboxed_rect") or cluster.get("bounding_rect")]
    img_h, img_w = background.shape[:2]
    values: list[np.ndarray] = []
    for rect in rects:
        if not isinstance(rect, (list, tuple)) or len(rect) < 4:
            continue
        x, y, w, h = [int(v) for v in rect[:4]]
        x1, y1, x2, y2 = max(0, x), max(0, y), min(img_w, x + w), min(img_h, y + h)
        if x2 > x1 and y2 > y1:
            crop = background[y1:y2, x1:x2]
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
            values.append(gray.reshape(-1))
    if not values:
        return False
    return float(np.median(np.concatenate(values))) < DARK_BACKGROUND_LUMA


def default_stroke_width(cluster: dict, background: np.ndarray | None) -> int:
    """수동 외곽선 두께가 없을 때의 기본값: 어두운 배경이면 굵은 흰 외곽선."""
    return DARK_TEXT_STROKE_WIDTH if cluster_on_dark_background(cluster, background) else TEXT_STROKE_WIDTH


def layout_text_rects(layout: Layout, bbox: list[int] | tuple[int, ...], font_path: Path, is_unboxed: bool) -> list[tuple[float, float, float, float]]:
    """줄(세로쓰기는 글자·열 묶음)이 놓일 자리의 근사 사각형. 가운데 정렬 기준이다."""
    ix, iy, iw, ih = layout.inner_rect
    cx = ix + iw / 2
    cy = bbox[1] + bbox[3] / 2 if is_unboxed else iy + ih / 2
    if layout.columns or not layout.lines:
        return [(cx - layout.measured_width / 2, cy - layout.measured_height / 2, layout.measured_width, layout.measured_height)]
    font = load_font(font_path, layout.font_size)
    top = cy - layout.line_height * len(layout.lines) / 2
    rects = []
    for index, line in enumerate(layout.lines):
        width = font.getlength(line)
        rects.append((cx - width / 2, top + index * layout.line_height, width, layout.line_height))
    return rects


def text_spills_onto_dark(
    layout: Layout, bbox: list[int] | tuple[int, ...], font_path: Path, is_unboxed: bool, background: np.ndarray | None
) -> bool:
    """배치된 글자가 어두운 그림에 걸치는지. 원문 자리가 밝아도 한글이 말풍선 밖으로 나가면 묻힐 수 있다."""
    if background is None:
        return False
    img_h, img_w = background.shape[:2]
    for x, y, w, h in layout_text_rects(layout, bbox, font_path, is_unboxed):
        x1, y1, x2, y2 = max(0, int(x)), max(0, int(y)), min(img_w, int(x + w)), min(img_h, int(y + h))
        if x2 <= x1 or y2 <= y1:
            continue
        crop = background[y1:y2, x1:x2]
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        if float((gray < DARK_BACKGROUND_LUMA).mean()) >= DARK_SPILL_LINE_RATIO:
            return True
    return False


def apply_draw_stroke(
    override: dict | None, cluster: dict, background: np.ndarray | None,
    layout: Layout, bbox: list[int] | tuple[int, ...], font_path: Path, is_unboxed: bool,
) -> int:
    """그릴 외곽선 두께를 정하고 자간 보정을 맞춘다. 최종 이미지와 PSD가 함께 쓴다."""
    default_width = default_stroke_width(cluster, background)
    width = overlay_override_stroke_width(override, default_width)
    # 자간은 배치를 계산할 때 쓴 두께로 맞춘다. 걸친 글자에 외곽선을 더해도 줄 폭이 바뀌지 않는다.
    set_stroke_tracking(width)
    if width == default_width == TEXT_STROKE_WIDTH and overlay_override_stroke_width(override, -1) == -1:
        if text_spills_onto_dark(layout, bbox, font_path, is_unboxed, background):
            return DARK_TEXT_STROKE_WIDTH
    return width


def overlay_override_stroke_width(override: dict | None, default_width: int) -> int:
    """수동 outline/stroke 두께를 0~30px 범위로 정규화한다(고해상도 페이지의 pt 환산값까지 받는다)."""
    if not isinstance(override, dict):
        return default_width
    raw_value = override.get("stroke_width", override.get("text_stroke_width"))
    if raw_value is None:
        return default_width
    try:
        width = int(round(float(raw_value)))
    except (TypeError, ValueError):
        return default_width
    return max(0, min(30, width))


def _override_hex_color(override: dict | None, key: str, default_color: tuple[int, int, int]) -> tuple[int, int, int]:
    value = str((override or {}).get(key) or "").strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return default_color
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))


def overlay_override_font_color(override: dict | None, default_color: tuple[int, int, int]) -> tuple[int, int, int]:
    """수동 글자색(#RRGGBB)을 RGB로 바꾼다. 형식이 맞지 않으면 기본색을 쓴다."""
    return _override_hex_color(override, "font_color", default_color)


def overlay_override_stroke_color(override: dict | None, default_color: tuple[int, int, int]) -> tuple[int, int, int]:
    """수동 외곽선색(#RRGGBB)을 RGB로 바꾼다. 형식이 맞지 않으면 기본색을 쓴다."""
    return _override_hex_color(override, "stroke_color", default_color)


def overlay_override_has_manual_layout(override: dict | None) -> bool:
    """split sibling 자동 보정에서 분리해야 하는 수동 layout override인지 판정한다."""
    if not isinstance(override, dict):
        return False
    if overlay_override_has_font_size_delta(override) or overlay_override_has_font_size(override):
        return True
    if overlay_override_rotation_deg(override):
        return True
    if overlay_override_text_tremble(override) or overlay_override_char_size_jitter(override):
        return True
    if overlay_override_font_bold(override) or overlay_override_font_italic(override):
        return True
    if "text_override" in override or "safe_text_rect" in override:
        return True
    if override.get("force_vertical") or override.get("force_horizontal"):
        return True
    if (
        override.get("font_style")
        or override.get("font_path")
        or override.get("custom_font_path")
        or overlay_override_font_weight(override)
    ):
        return True
    return False


def overlay_override_disables_automatic_fallback(override: dict | None) -> bool:
    """최종 overlay 수동 수정이 있으면 preserve/restore 계열 자동 fallback을 폐기한다."""
    return bool(override)


def overlay_suppressed_region_ids(overlay_guidance: dict | None) -> set[int]:
    """빈 text_override는 해당 region 렌더/원본 복원을 명시적으로 끄는 신호다."""
    regions = overlay_guidance.get("regions") if isinstance(overlay_guidance, dict) else {}
    if not isinstance(regions, dict):
        return set()
    suppressed: set[int] = set()
    for key, value in regions.items():
        if not isinstance(value, dict):
            continue
        if not isinstance(value.get("text_override"), str):
            continue
        if value.get("text_override", "").strip():
            continue
        try:
            region_key = str(key).split(":", 1)[0].split("-", 1)[0]
            suppressed.add(int(region_key))
        except (TypeError, ValueError):
            continue
    return suppressed


def region_id_for_cluster(cluster: dict, flood_info_by_anchor: dict[int, dict]) -> int | None:
    """cluster anchor가 속한 flood/dialogue region id를 반환한다."""
    try:
        source_region_id = cluster.get("source_region_id")
        if source_region_id is not None:
            return int(source_region_id)
    except (TypeError, ValueError):
        pass
    for raw_anchor_id in cluster.get("matched_cluster", []):
        try:
            anchor_id = int(raw_anchor_id)
        except (TypeError, ValueError):
            continue
        region_id = flood_info_by_anchor.get(anchor_id, {}).get("region_id")
        if region_id is None:
            continue
        try:
            return int(region_id)
        except (TypeError, ValueError):
            return None
    return None


def overlay_layout_summary(
    prepared: list,
    flood_info_by_anchor: dict[int, dict],
    draw_records: dict[int, dict] | None = None,
) -> dict:
    """실제 렌더러가 선택한 region별 기본 텍스트 배치 정보를 JSON으로 만든다.

    draw_records(id(cluster) → 실제로 그린 줄 위치)가 있으면 "draw"로 함께 기록한다.
    편집기가 렌더 결과와 같은 자리에 글자를 겹쳐 편집하는 데 쓴다(출력 전용, 레이아웃에 영향 없음).
    """
    regions: dict[str, dict] = {}
    for item in prepared:
        cluster, text, bbox, bbox_source, layout, _src_lc, cluster_font_path, *_ = item
        free_box = bool(cluster.get("overlay_free_box"))
        region_id = None if free_box else region_id_for_cluster(cluster, flood_info_by_anchor)
        if (region_id is None and not free_box) or layout is None:
            continue
        # 자유 텍스트 박스는 영역 번호가 없으니 자기 키("free:1")를 그대로 쓴다.
        key = str(cluster["overlay_ref"]) if free_box else (overlay_key_for_cluster(cluster, flood_info_by_anchor) or str(region_id))
        ref_mode = bool(cluster.get("overlay_ref_mode"))
        if ref_mode and key in regions and regions[key].get("overlay_ref_key") != overlay_ref_key_for_cluster(cluster):
            # 키는 번역 번호인데, 번역 없이 직접 입력한 영역(합성 cluster)은 현재 R 번호를 쓴다. 두 번호 공간이 겹치면
            # 앞 항목을 덮어써 그 영역의 배치·글자 크기가 화면에서 사라진다(3권 00107: 새 R1 직접 입력이 번역 1번 = R2를 덮음).
            # 편집기는 region_ref로 영역을 찾으므로 겹친 쪽에만 꼬리표를 붙인다.
            base_key, suffix = key, 2
            while key in regions:
                key = f"{base_key}~{suffix}"
                suffix += 1
        current_region_id = cluster.get("current_region_id") if ref_mode else None
        inner_w = int(layout.inner_rect[2])
        inner_h = int(layout.inner_rect[3])
        is_overflow = bool(layout.measured_width > inner_w + 1 or layout.measured_height > inner_h + 1)
        is_min_font = bool(int(layout.font_size) <= MIN_FIT_FONT_SIZE)
        dotted_column = drawn_as_dotted_column(layout)
        if layout_columns(layout):
            text_layout = "\n".join("".join(column) for column in layout_columns(layout))
        else:
            text_layout = ("" if dotted_column else "\n").join(layout.lines)
        regions[key] = {
            # 참조 방식 cluster의 region_id는 현재 regions.json 번호(표시용)다. dict 키는 이중 기록 기간 동안 번역 번호 키를 유지한다.
            "region_id": current_region_id if current_region_id is not None else region_id,
            "region_ref": cluster.get("overlay_ref") if ref_mode else None,
            "overlay_ref_key": overlay_ref_key_for_cluster(cluster),
            "overlay_key": key,
            "sentence_id": cluster.get("sentence_id"),
            "source_segment_index": cluster.get("source_segment_index"),
            "matched_cluster": cluster.get("matched_cluster", []),
            "text_source": text,
            # 여러 열 세로쓰기는 열마다 한 줄(편집기·첫 편집 고정이 열 구조를 그대로 쓴다)
            "text_layout": text_layout,
            "lines": layout.lines,
            "writing_mode": "vertical" if dotted_column else layout_writing_mode(layout.lines),
            "bbox": [int(v) for v in bbox[:4]],
            "bbox_source": bbox_source,
            "inner_rect": [int(v) for v in layout.inner_rect],
            "font_size": int(layout.font_size),
            "font_path": str(cluster_font_path),
            "overflow": is_overflow,
            "min_font_clamped": is_min_font,
        }
        # 원문 글자 크기(px). 화면이 번역문 크기를 "원문 ×배율"로 함께 보여 준다.
        glyphs = [
            float(flood_info_by_anchor.get(int(aid), {}).get("source_glyph_px") or 0)
            for aid in source_size_anchor_ids(cluster)
        ]
        glyphs = [value for value in glyphs if value > 0]
        if glyphs:
            regions[key]["source_glyph_px"] = round(max(glyphs), 2)
        record = (draw_records or {}).get(id(cluster))
        if record:
            regions[key]["draw"] = record
    # 화면이 글자 크기·외곽선을 세로 1920px 기준 값(pt)으로 환산하는 데 쓴다.
    return {"regions": regions, "page_scale": round(_PAGE_SCALE, 6), "reference_page_height": REFERENCE_PAGE_HEIGHT}


def _resolve_normal_font_path(default_font_path: Path | None, font_set: str | None = None) -> Path:
    """normal 스타일 폰트를 결정한다. 사용자가 기본 폰트 세트가 아닌 커스텀 폰트를 지정했으면 이를 우선한다."""
    if default_font_path is not None and not is_builtin_set_normal_font(default_font_path):
        return default_font_path
    set_id = normalize_font_set_id(font_set if font_set is not None else _ACTIVE_FONT_SET)
    resolved = font_path_for_set_style(set_id, "normal")
    if resolved.exists():
        return resolved
    return default_font_path or FONT_PATH


def _cluster_font_hint(cluster: dict) -> str:
    """자동 글꼴을 정하는 render_hint. 효과음과 큰 제목은 serif_emphasis로 본다."""
    render_hint = cluster.get("render_hint_final") or cluster.get("render_hint", "")
    if render_hint in {"sfx", "efx"} or should_force_serif_for_large_title_style(cluster):
        return "serif_emphasis"
    return render_hint


def font_path_for_cluster(cluster: dict, default_font_path: Path, font_set: str | None = None) -> Path:
    """render_hint 단일 필드로 폰트를 결정한다."""
    render_hint = _cluster_font_hint(cluster)

    if render_hint == "medium":  # Normal보다 한 단계 굵게. Normal에 B를 켠 것과 같은 글꼴이다
        normal_path = _resolve_normal_font_path(default_font_path, font_set=font_set)
        return true_bold_variant_for_path(normal_path) or normal_path

    if render_hint in {"impact", "memory_serif", "serif_bold", "semibold", "bold", "serif_emphasis", "light", "gungseo", "handwritten"}:
        render_hint = auto_style_for_set(font_set if font_set is not None else _ACTIVE_FONT_SET, render_hint)
        return font_path_for_style(render_hint, default_font_path, font_set=font_set)

    return _resolve_normal_font_path(default_font_path, font_set=font_set)


def font_path_for_style(font_style: str | None, default_font_path: Path, font_set: str | None = None) -> Path:
    """수동 overlay style 값으로 폰트를 결정한다."""
    normal_path = _resolve_normal_font_path(default_font_path, font_set=font_set)
    if not font_style or font_style == "normal":
        return normal_path
    set_id = normalize_font_set_id(font_set if font_set is not None else _ACTIVE_FONT_SET)

    style_key = font_style
    if style_key == "serif":
        style_key = "memory_serif"
    elif style_key in {"efx", "sfx"}:
        style_key = "serif_emphasis"

    if style_key in {"light", "impact", "gungseo", "memory_serif", "serif_bold", "semibold", "bold", "serif_emphasis", "handwritten"}:
        candidate = font_path_for_set_style(set_id, style_key)
        if candidate.exists():
            return candidate
        if style_key == "serif_bold":
            bold_candidate = font_path_for_set_style(set_id, "bold")
            return bold_candidate if bold_candidate.exists() else normal_path
        if style_key == "serif_emphasis":
            impact_candidate = font_path_for_set_style(set_id, "impact")
            return impact_candidate if impact_candidate.exists() else normal_path
        if style_key == "bold":
            semi_candidate = font_path_for_set_style(set_id, "semibold")
            return semi_candidate if semi_candidate.exists() else normal_path
    return normal_path


def resolve_overlay_font(override: dict | None, default_font_path: Path, cluster: dict) -> tuple[Path, bool]:
    """overlay override에서 최종 폰트 경로와 자체 소프트 볼드 필요 여부(needs_faux_bold)를 함께 돌려준다.

    font_bold가 켜졌을 때 같은 패밀리의 진짜 Bold 폰트 파일이 있으면 그 파일로 교체(needs_faux_bold=False)하고,
    단일 웨이트 폰트처럼 진짜 Bold 파일이 없으면 원본 폰트를 유지한 채 needs_faux_bold=True를 반환한다.
    """
    if isinstance(override, dict):
        font_style = override.get("font_style")
        if not font_style:
            if isinstance(override.get("font_bold"), bool) and _cluster_font_hint(cluster) == "medium":
                # 자동 Medium은 "Normal에 B가 켜진 상태"다. B 값이 있으면 Normal에서 시작해야 두 단계 굵어지지 않는다.
                base_path = _resolve_normal_font_path(default_font_path)
            else:
                base_path = font_path_for_cluster(cluster, default_font_path)
        elif font_style == "etc":
            raw_path = override.get("font_path") or override.get("custom_font_path")
            base_path = default_font_path
            if raw_path:
                raw_text = str(raw_path)
                if raw_text.startswith("@repo/"):
                    from pipeline.paths import REPO_ROOT

                    candidate = REPO_ROOT / raw_text[6:]
                else:
                    candidate = Path(raw_text)
                if candidate.exists():
                    base_path = candidate
        else:
            base_path = font_path_for_style(font_style, default_font_path)
    else:
        base_path = font_path_for_cluster(cluster, default_font_path)

    if overlay_override_font_bold(override):
        true_bold = true_bold_variant_for_path(base_path)
        if true_bold is not None:
            return true_bold, False
        return base_path, True
    return base_path, False


def font_path_from_overlay_override(override: dict | None, default_font_path: Path, cluster: dict) -> Path:
    """region overlay override에서 직접 폰트 지정이 있으면 우선 적용한다."""
    resolved, _ = resolve_overlay_font(override, default_font_path, cluster)
    return resolved


@lru_cache(maxsize=128)
def _font_has_weight_axis(font_path_str: str) -> bool:
    try:
        axes = ImageFont.truetype(font_path_str, 24).get_variation_axes()
    except Exception:
        return False
    return any("weight" in font_axis_name(a) or "wght" in font_axis_name(a) for a in (axes or []))


def font_axis_name(axis: dict) -> str:
    """Pillow variable font axis 이름을 비교 가능한 문자열로 변환한다."""
    raw_name = axis.get("name", "")
    if isinstance(raw_name, bytes):
        return raw_name.decode("utf-8", errors="ignore").lower()
    return str(raw_name).lower()


@lru_cache(maxsize=512)
def cached_truetype_font(font_path: str, font_size: int) -> ImageFont.FreeTypeFont:
    """반복 layout 탐색에서 같은 폰트를 계속 여는 비용을 줄인다."""
    return ImageFont.truetype(font_path, int(font_size))


def load_font(font_path: Path, font_size: int, font_weight: int | None = None) -> ImageFont.FreeTypeFont:
    """폰트를 로드하고 시각 크기 정규화 및 variable weight axis를 적용한다."""
    physical_size = scaled_truetype_size(font_path, int(font_size))
    weight = normalized_font_weight_value(font_weight)
    if weight is None:
        return cached_truetype_font(str(font_path), physical_size)
    font = ImageFont.truetype(str(font_path), physical_size)
    try:
        axes = font.get_variation_axes()
    except Exception:
        return font
    if not axes:
        return font
    values: list[float] = []
    changed = False
    for axis in axes:
        try:
            minimum = float(axis.get("minimum", 0))
            default = float(axis.get("default", minimum))
            maximum = float(axis.get("maximum", default))
        except (TypeError, ValueError):
            values.append(0)
            continue
        if "weight" in font_axis_name(axis) or "wght" in font_axis_name(axis):
            values.append(clamp(float(weight), minimum, maximum))
            changed = True
        else:
            values.append(default)
    if not changed:
        return font
    try:
        font.set_variation_by_axes(values)
    except Exception:
        return font
    # 측정 캐시는 (path, size)의 기본 weight 인스턴스로 재므로, weight를 적용한 폰트는 캐시에서 빼도록 표시한다.
    font._overlay_variation_weight = weight
    return font


def should_force_serif_for_large_title_style(cluster: dict) -> bool:
    """CV상 초대형 짧은 제목형 텍스트는 OCR hint와 무관하게 serif 강조 폰트로 렌더한다."""
    features = cluster.get("style_features") or {}
    line_features = features.get("line_style_features") or features
    try:
        font_size_estimate = float(line_features.get("font_size_estimate", 0.0) or 0.0)
        char_count = int(line_features.get("char_count", 999) or 999)
        line_count = int(line_features.get("line_count", 999) or 999)
    except (TypeError, ValueError):
        return False
    short_label = bool(line_features.get("short_label_candidate")) or (char_count <= 10 and line_count <= 3)
    return short_label and font_size_estimate >= 80 and char_count <= 10 and line_count <= 3


def should_try_vertical_title_layout(cluster: dict, text: str) -> bool:
    """CV상 큰 제목/효과문 후보는 가로 배치 후 세로 후보도 비교한다."""
    normalized = re.sub(r"\s+", "", text or "")
    if not normalized or weighted_len(normalized) > 12:
        return False
    features = cluster.get("style_features") or {}
    line_features = features.get("line_style_features") or features
    try:
        font_size_estimate = float(line_features.get("font_size_estimate", 0.0) or 0.0)
        char_count = int(line_features.get("char_count", 999) or 999)
        line_count = int(line_features.get("line_count", 999) or 999)
    except (TypeError, ValueError):
        font_size_estimate = 0.0
        char_count = 999
        line_count = 999
    render_hint = cluster.get("render_hint_final") or cluster.get("render_hint")
    if render_hint in {"sfx", "efx"}:
        render_hint = "serif_emphasis"
    style_large_title = should_force_serif_for_large_title_style(cluster)
    impact_like = render_hint in {"impact", "serif_emphasis"} and font_size_estimate >= 70
    return (style_large_title or impact_like) and char_count <= 10 and line_count <= 3


def should_soften_unboxed_tg_bbox_layout(cluster: dict, bbox_source: str) -> bool:
    """TG bbox 기반 unboxed fallback은 실제 글자 영역이 빡빡하므로 폰트만 살짝 낮춘다."""
    if cluster.get("location") != "unboxed" or bbox_source != "unboxed_rect":
        return False

    quality_flags = {str(flag) for flag in (cluster.get("quality_flags") or [])}
    source_method = str(cluster.get("source_method") or "")
    source_region_type = str(cluster.get("source_region_type") or "")

    # 어두운 배경 효과음은 이미 별도 배경/폰트 처리 대상이라 여기서 누르지 않는다.
    if source_method == "dark_flood" or "dark_background" in quality_flags:
        return False

    return (
        source_method in {"bbox_fallback", "unboxed_consolidated"}
        or source_region_type in {"bbox_fallback", "unboxed_consolidated"}
        or "unboxed_consolidated_tg_cluster" in quality_flags
    )


def softened_unboxed_tg_bbox_font_cap(font_size: int) -> int:
    """U TG fallback 폰트 상한. 최저 렌더 가능 크기 아래로는 내리지 않는다."""
    return max(MIN_FIT_FONT_SIZE, int(math.floor(font_size * UNBOXED_TG_FALLBACK_FONT_SCALE)))


def split_parent_font_cap(reference_font_size: int) -> int:
    """같은 원본 bubble에서 split된 항목의 큰 폰트만 완만하게 누르는 상한."""
    return max(MIN_FIT_FONT_SIZE, int(math.ceil(reference_font_size * SPLIT_PARENT_FONT_CAP_RATIO)))


def vertical_cap_for(
    max_font_size: int | None,
    is_unboxed: bool,
    strict_max_font_size: bool = False,
) -> int | None:
    """세로쓰기 후보의 max font를 결정한다."""
    if max_font_size is None:
        return None
    if is_unboxed or strict_max_font_size:
        return max_font_size
    return max_font_size + scaled_px(8)


def weighted_len(text: str) -> float:
    total = 0.0
    for ch in text:
        if ch.isspace():
            total += 0.45
        elif ch in ".,!?…。．、，·":
            total += 0.35
        elif re.match(r"[A-Za-z0-9]", ch):
            total += 0.65
        else:
            total += 1.0
    return max(total, 1.0)


def token_weight(token: str) -> float:
    return weighted_len(token)


def tokenize(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text.strip())
    # 닫힌 따옴표/괄호 類(」』)）)를 별도 그룹으로 분리 → 앞 토큰에 suffix로 합침
    # 단일 dash도 별도 그룹으로 잡아야 findall에서 누락되지 않는다.
    pattern = r"\s+|[—―-]{2,}|\.{2,}[?!?]*|…+[?!?]*|[!?]+|[.,。．、，·]+|[」』)）]+|[—―-]|[^\s.…!?.,。．、，·」』)）—―-]+"
    raw_tokens = re.findall(pattern, text.strip())
    if not raw_tokens:
        return [text.strip()] if text.strip() else []
    tokens: list[str] = []
    pending_space = False
    for token in raw_tokens:
        if token.isspace():
            pending_space = True
            continue
        # 일반 마침/느낌/물음/말줄임표 + 닫힌 괄호 類: 앞 토큰에 suffix로 붙임
        if re.fullmatch(r"[.,!?。．、，·…」』)）]+", token) and tokens:
            tokens[-1] = tokens[-1].rstrip() + token
            pending_space = False
            continue
        # 공백 없이 붙은 단일 dash는 앞 토큰에 붙여 줄 끝 dash가 단어와 같은 줄에 남게 한다.
        if token in {"-", "—", "―"} and tokens and not pending_space:
            tokens[-1] += token
            continue
        if pending_space and token[0] not in set(".,!?…。．、，·」』)）") and tokens:
            tokens.append(" " + token)
        else:
            tokens.append(token)
        pending_space = False
    return tokens


def join_tokens(tokens: Iterable[str]) -> str:
    text = "".join(tokens).strip()
    text = re.sub(r"\s+([.,!?…。．、，·])", r"\1", text)
    text = re.sub(r"([….])\s+", r"\1", text)
    return text


def ellipsis_to_periods(ellipsis: str) -> str:
    """세로 렌더용 말줄임표 글리프를 period run으로 정규화한다."""
    if set(ellipsis) <= {"…"}:
        return "." * (len(ellipsis) * 3)
    return "." * len(ellipsis)


# 줄을 따로 둘 수 있는 말줄임표 덩어리: 「……」, 「…?」, 「...!?」
ELLIPSIS_TAIL = r"(?:\.{2,}|…+)[?!？！」』)）\"'”’]*"


def split_trailing_ellipsis_tokens(tokens: list[str]) -> list[str]:
    """단어 끝에 붙은 말줄임표를 별도 줄 후보로 분리한다. 뒤따르는 물음표·느낌표·닫는 따옴표는 말줄임표와 함께 둔다."""
    result: list[str] = []
    for token in tokens:
        match = re.match(rf"^(\s*)(.*?)({ELLIPSIS_TAIL})$", token)
        body = match.group(2).strip() if match else ""
        if not match or not body:
            result.append(token)
            continue
        prefix, head, ellipsis = match.groups()
        result.append(prefix + head)
        result.append(ellipsis)
    return result


def expand_vertical_ellipsis_to_periods(text: str) -> str:
    """세로쓰기에서 말줄임표를 점 3개 단위로 펼친다."""
    return re.sub(r"\.{2,}|…+", lambda m: ellipsis_to_periods(m.group(0)), text)


def chunk_korean_text(text: str, chunk_size: int = 2) -> list[str]:
    """긴 한글 단일 구절을 2~3글자 단위로 나눈다."""
    compact = re.sub(r"\s+", "", text or "")
    if not re.fullmatch(r"[가-힣]+", compact):
        return []
    chunks: list[str] = []
    i = 0
    while i < len(compact):
        remaining = len(compact) - i
        if remaining <= chunk_size + 1:
            chunks.append(compact[i:])
            break
        chunks.append(compact[i:i + chunk_size])
        i += chunk_size
    return chunks


def split_overlong_vertical_ellipsis_text(text: str) -> list[str]:
    """말줄임표 때문에 과하게 길어진 짧은 세로문을 2줄 구절 후보로 나눈다."""
    compact = re.sub(r"\s+", "", text or "")
    match = re.fullmatch(r"(?P<lead>\.{2,}|…+)?(?P<body>[가-힣]{4,8})(?P<trail>\.{2,}|…+)?(?P<punct>[!?？！?]*)", compact)
    if not match:
        return []
    lead = ellipsis_to_periods(match.group("lead") or "")
    body = match.group("body")
    trail = ellipsis_to_periods(match.group("trail") or "")
    punct = match.group("punct") or ""
    if not lead and not trail:
        return []

    split_at = math.ceil(len(body) / 2)
    if len(body) - split_at < 2 and len(body) >= 4:
        split_at = len(body) - 2
    return [lead + body[:split_at], body[split_at:] + trail + punct]


def should_preserve_korean_token(clean: str) -> bool:
    return bool(re.search(r"스[은는이가을를의]$", clean) and len(clean) >= 5)


def split_korean_particle_compound(clean: str) -> list[str] | None:
    """긴 한글 복합어가 조사로 끝나면 의미 단위에 가깝게 둘로 나눈다.

    7자 이하 어간은 분리하지 않는다.
    - 사람 이름 오분리 방지("호시가사키를", "하나미츠지보다는")
    - 외래어 음차("시나리오는" → 어간 4자) 오분리 방지
    - "할아버지가" → 어간 4자 → 분리 안 함
    """
    if len(clean) < 5 or clean[-1] not in "이가은는을를":
        return None
    stem = clean[:-1]
    if len(stem) < 8:
        return None
    split_at = len(stem) // 2
    return [clean[:split_at], clean[split_at:]]


def split_korean_token(token: str) -> list[str]:
    clean = token.strip()
    prefix = token[:len(token) - len(token.lstrip())]
    trailing_punct = ""
    punct_match = re.search(r"[…—\-\.!?。．、，·]+$", clean)
    if punct_match:
        trailing_punct = punct_match.group(0)
        clean = clean[:-len(trailing_punct)]
    if not re.fullmatch(r"[가-힣~]+", clean):
        return [token]
    if should_preserve_korean_token(clean):
        return [prefix + clean + trailing_punct]
    particle_compound = split_korean_particle_compound(clean)
    if particle_compound is not None:
        return [prefix + particle_compound[0], particle_compound[1] + trailing_punct]

    suffixes = [
        "드립니다", "습니다", "습니까", "입니다", "입니까",
        "만으로도", "으로도", "이구나", "구나", "이잖아", "잖아", "는데요", "군요", "네요", "나요",
        "에서", "인가", "라고", "처럼", "까지", "부터", "이고", "로서",
        "님", "군", "씨",
    ]
    for suffix in suffixes:
        if clean.endswith(suffix) and len(clean) - len(suffix) >= 2:
            head = clean[:-len(suffix)]
            return [prefix + head, suffix + trailing_punct]

    # 인식된 형태소 경계가 없으면 분리하지 않는다.
    # 무조건 중간 분리("해롤드의"→["해롤","드의"])는 고유명사·일반어를 망가뜨린다.
    return [prefix + clean + trailing_punct]


def explode_long_tokens(tokens: list[str]) -> list[str]:
    result: list[str] = []
    for token in tokens:
        if token.startswith(("…", ".")):
            result.append(token)
        else:
            split = split_korean_token(token)
            if (
                split == [token]
                and weighted_len(token.strip()) > 8.0  # 9자 이상 초장음절어만 글자단위 fallback
                and re.fullmatch(r"[가-힣~]+", token.strip())
                and not should_preserve_korean_token(token.strip())
            ):
                result.extend(list(token))
            else:
                result.extend(split)
    return result


def is_synthetic_vertical_ellipsis(text: str) -> bool:
    """폰트 fallback 없이 직접 렌더할 세로 말줄임표인지 판단한다."""
    return text.strip() == VERTICAL_ELLIPSIS


def is_synthetic_vertical_dot(text: str) -> bool:
    """세로쓰기 말줄임표용 단독 점을 직접 렌더할지 판단한다."""
    return text.strip() in VERTICAL_DOT_CHARS


def is_vertical_rotated_glyph(text: str) -> bool:
    """세로쓰기에서 글리프만 90도 회전해 그릴 문자."""
    return text.strip() in VERTICAL_ROTATED_GLYPHS


def normalize_inline_dot_ellipsis(text: str) -> str:
    """글자와 섞인 halfwidth 점 run은 폰트 baseline을 타는 말줄임표로 바꾼다."""
    def replace(match: re.Match) -> str:
        count = max(1, math.ceil(len(match.group(0)) / 3))
        return "…" * count

    return re.sub(r"[.･・]{2,}", replace, str(text or ""))


def has_dot_ellipsis_run(text: str) -> bool:
    return bool(re.search(r"[.･・]{2,}", str(text or "")))


def split_trailing_dot_ellipsis(text: str) -> tuple[str, str] | None:
    """본문 뒤 말줄임표 run을 본문과 점 run으로 분리한다."""
    match = re.match(r"^(?P<body>.*?)(?P<dots>[.…･・⋮]+)$", str(text or ""))
    if not match:
        return None
    body = match.group("body")
    dots = match.group("dots")
    if not body.strip() or dot_ellipsis_unit_count(dots) < 2:
        return None
    return body, dots


def is_dot_ellipsis_only_text(text: str) -> bool:
    return bool(re.fullmatch(r"[\s.…･・⋮]+", str(text or ""))) and dot_ellipsis_unit_count(text) >= 2


def dot_ellipsis_unit_count(text: str) -> int:
    total = 0
    for ch in str(text or ""):
        if ch in {"…", VERTICAL_ELLIPSIS}:
            total += 3
        elif ch in VERTICAL_DOT_CHARS:
            total += 1
    return total


def dot_ellipsis_vertical_lines(text: str) -> list[str]:
    compact = re.sub(r"\s+", "", str(text or ""))
    return [compact] if compact else []


def synthetic_vertical_dot_run_size(
    font_size: int,
    count: int,
    font: ImageFont.FreeTypeFont | None = None,
) -> tuple[int, int]:
    """말줄임표 dot run 전체의 논리 크기."""
    radius = synthetic_dot_radius_for_font(font=font, font_size=font_size)
    diameter = radius * 2
    step = max(diameter + 2, int(round(font_size * 0.34)))
    height = diameter + step * max(0, count - 1)
    return diameter, height


def synthetic_vertical_dot_size(font_size: int) -> tuple[int, int]:
    """세로쓰기 단독 점의 논리 크기."""
    radius = synthetic_dot_radius_for_font(font_size=font_size)
    diameter = radius * 2
    return diameter, diameter


def draw_synthetic_vertical_dot(
    draw: ImageDraw.ImageDraw,
    position: tuple[float, float],
    font_size: int,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
    font: ImageFont.FreeTypeFont | None = None,
) -> None:
    """세로쓰기 말줄임표용 단독 점을 폰트 glyph 대신 직접 그린다."""
    x, y = position
    radius = synthetic_dot_radius_for_font(font=font, font_size=font_size)
    outer_radius = radius + max(0, int(stroke_width))
    cx = x + radius
    cy = y + radius
    if stroke_width > 0:
        outline_fill = stroke_fill if stroke_fill is not None else fill
        draw.ellipse(
            (cx - outer_radius, cy - outer_radius, cx + outer_radius, cy + outer_radius),
            fill=outline_fill,
        )
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=fill)


def draw_synthetic_vertical_dot_run(
    draw: ImageDraw.ImageDraw,
    position: tuple[float, float],
    font_size: int,
    count: int,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
    font: ImageFont.FreeTypeFont | None = None,
) -> None:
    """말줄임표 dot run을 끊김 없는 균일 간격 원형 점으로 그린다."""
    x, y = position
    radius = synthetic_dot_radius_for_font(font=font, font_size=font_size)
    diameter, height = synthetic_vertical_dot_run_size(font_size, count, font=font)
    step = (height - diameter) / max(1, count - 1)
    cx = x + diameter / 2
    outer_radius = radius + max(0, int(stroke_width))
    for idx in range(count):
        cy = y + radius + step * idx
        if stroke_width > 0:
            outline_fill = stroke_fill if stroke_fill is not None else fill
            draw.ellipse(
                (cx - outer_radius, cy - outer_radius, cx + outer_radius, cy + outer_radius),
                fill=outline_fill,
            )
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=fill)


def synthetic_vertical_ellipsis_size(font_size: int) -> tuple[int, int]:
    """세로 말줄임표를 직접 그릴 때 사용할 논리 크기."""
    radius = synthetic_dot_radius_for_font(font_size=font_size)
    diameter = radius * 2
    step = max(diameter + 2, int(round(font_size * 0.24)))
    return diameter, diameter + step * 2


def draw_synthetic_vertical_ellipsis(
    draw: ImageDraw.ImageDraw,
    position: tuple[float, float],
    font_size: int,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
    font: ImageFont.FreeTypeFont | None = None,
) -> None:
    """폰트에 없는 U+22EE 대신 원형 점 3개를 직접 그린다."""
    x, y = position
    radius = synthetic_dot_radius_for_font(font=font, font_size=font_size)
    diameter, height = synthetic_vertical_ellipsis_size(font_size)
    cx = x + diameter / 2
    step = (height - diameter) / 2
    outer_radius = radius + max(0, int(stroke_width))
    for idx in range(3):
        cy = y + radius + step * idx
        if stroke_width > 0:
            outline_fill = stroke_fill if stroke_fill is not None else fill
            draw.ellipse(
                (cx - outer_radius, cy - outer_radius, cx + outer_radius, cy + outer_radius),
                fill=outline_fill,
            )
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=fill)


@lru_cache(maxsize=8192)
def font_has_glyph(font_path: str, ch: str) -> bool:
    """글꼴이 ch를 실제 모양으로 그리는지. 잉크가 없거나 .notdef와 같으면 없는 것으로 본다."""
    if not ch or ch.isspace():
        return True
    font = cached_truetype_font(font_path, 48)

    def signature(text: str) -> tuple:
        mask = font.getmask(text)
        return mask.size, bytes(mask)

    sig = signature(ch)
    if not any(sig[1]):
        return False
    return all(sig != signature(probe) for probe in _NOTDEF_PROBES)


def glyph_font(font: ImageFont.FreeTypeFont, ch: str) -> ImageFont.FreeTypeFont:
    """ch를 그릴 글꼴. 고른 글꼴에 없으면 시각 크기를 맞춘 대체 글꼴을, 어디에도 없으면 고른 글꼴을 돌려준다."""
    path = getattr(font, "path", None)
    if not path or font_has_glyph(str(path), ch):
        return font
    size = int(getattr(font, "size", MIN_FIT_FONT_SIZE))
    base_scale = visual_scale_for_font(path) or 1.0
    logical_size = size / base_scale
    for fallback in GLYPH_FALLBACK_FONT_PATHS:
        if fallback.exists() and font_has_glyph(str(fallback), ch):
            return cached_truetype_font(str(fallback), scaled_truetype_size(fallback, logical_size))
    return font


def needs_glyph_fallback(font: ImageFont.FreeTypeFont, text: str) -> bool:
    return any(glyph_font(font, ch) is not font for ch in text)


def glyph_baseline_shift(font: ImageFont.FreeTypeFont, glyph: ImageFont.FreeTypeFont) -> float:
    """대체 글꼴 글자를 고른 글꼴과 같은 기준선에 놓기 위한 y 보정값."""
    if glyph is font:
        return 0.0
    return float(font.getmetrics()[0] - glyph.getmetrics()[0])


def fallback_text_box(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    text: str,
    stroke_width: int = 0,
) -> tuple[float, float, float, float]:
    """글자마다 글꼴을 골라 draw_tracked_text와 같은 방식으로 이어 그렸을 때의 bbox(자간 제외)."""
    x = 0.0
    left = top = float("inf")
    right = bottom = float("-inf")
    for ch in text:
        glyph = glyph_font(font, ch)
        shift = glyph_baseline_shift(font, glyph)
        box = draw.textbbox((0, 0), ch, font=glyph, stroke_width=stroke_width)
        left = min(left, x + box[0])
        right = max(right, x + box[2])
        top = min(top, box[1] + shift)
        bottom = max(bottom, box[3] + shift)
        x += draw.textbbox((0, 0), ch, font=glyph)[2]
    if left == float("inf"):
        return 0.0, 0.0, 0.0, 0.0
    return left, top, right, bottom


def font_cache_key(font: ImageFont.FreeTypeFont) -> tuple[str, int] | None:
    # variable weight를 적용한 폰트는 (path, size) 캐시로 재면 기본 weight로 측정되므로 캐시하지 않는다.
    if getattr(font, "_overlay_variation_weight", None) is not None:
        return None
    path = getattr(font, "path", None)
    size = getattr(font, "size", None)
    if not path or not size:
        return None
    return str(path), int(size)


@lru_cache(maxsize=20000)
def cached_text_bbox(font_path: str, font_size: int, text: str, stroke_width: int = 0) -> tuple[int, int, int, int]:
    font = cached_truetype_font(font_path, int(font_size))
    return font.getbbox(text, stroke_width=stroke_width)


def font_text_bbox(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    text: str,
    stroke_width: int = 0,
) -> tuple[int, int, int, int]:
    key = font_cache_key(font)
    if key is None:
        return draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    return cached_text_bbox(key[0], key[1], text, int(stroke_width))


def rotated_vertical_glyph_size(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    text: str,
    stroke_width: int = 0,
) -> tuple[int, int]:
    """가로 glyph를 90도 회전했을 때의 논리 크기."""
    font = glyph_font(font, text.strip() or text)  # 글꼴에 없는 「ー」가 네모로 그려지지 않게 한다
    box = font_text_bbox(draw, font, text, stroke_width=stroke_width)
    return max(1, box[3] - box[1]), max(1, box[2] - box[0])


def draw_rotated_vertical_glyph(
    draw: ImageDraw.ImageDraw,
    position: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
) -> None:
    """세로쓰기용 회전 glyph를 현재 draw target에 합성한다."""
    font = glyph_font(font, text.strip() or text)  # 글꼴에 없는 「ー」가 네모로 그려지지 않게 한다
    box = font_text_bbox(draw, font, text, stroke_width=stroke_width)
    src_w = max(1, box[2] - box[0])
    src_h = max(1, box[3] - box[1])
    pad = max(2, int(stroke_width) + 2)
    src = Image.new("RGBA", (src_w + pad * 2, src_h + pad * 2), (0, 0, 0, 0))
    src_draw = ImageDraw.Draw(src)
    src_draw.text(
        (pad - box[0], pad - box[1]),
        text,
        font=font,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=stroke_fill if stroke_fill is not None else fill,
    )
    rotated = src.rotate(90, expand=True, resample=Image.Resampling.BICUBIC)
    x, y = position
    target = draw._image
    paste_xy = (int(round(x - pad)), int(round(y - pad)))
    if target.mode == "RGBA":
        target.alpha_composite(rotated, paste_xy)
    else:
        target.paste(rotated.convert(target.mode), paste_xy, rotated)


# 직접 친 줄 앞 공백. 자동 줄바꿈이 남기는 보통 공백과 구별해 이 글자만 자리를 차지하게 한다.
KEPT_SPACE = "\u00a0"
_KEPT_SPACES = KEPT_SPACE + "\u3000"


def split_kept_indent(font: ImageFont.FreeTypeFont, text: str) -> tuple[int, str]:
    """(줄 앞 공백의 폭, 나머지 글). 직접 친 공백이 없으면 폭은 0이다."""
    rest = text.lstrip(_KEPT_SPACES)
    if rest == text:
        return 0, text
    tracking = tracking_for_font(font)
    space = int(round(font.getlength(" ")))
    return sum((int(font.size) if ch == "\u3000" else space) + tracking for ch in text[:len(text) - len(rest)]), rest


def text_size(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    text: str,
    vertical_dot_run: bool = True,
) -> tuple[int, int]:
    if not text:
        return 0, 0
    indent, rest = split_kept_indent(font, text)
    if indent:
        width, height = text_size(draw, font, rest, vertical_dot_run=vertical_dot_run)
        return indent + width, height
    if vertical_dot_run and is_dot_ellipsis_only_text(text):
        return synthetic_vertical_dot_run_size(
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(text),
            font=font,
        )
    trailing_dot = split_trailing_dot_ellipsis(text) if vertical_dot_run else None
    if trailing_dot is not None:
        body, dots = trailing_dot
        body_w, body_h = text_size(draw, font, body, vertical_dot_run=vertical_dot_run)
        dot_w, dot_h = synthetic_vertical_dot_run_size(
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(dots),
            font=font,
        )
        gap = max(3, int(round(getattr(font, "size", MIN_FIT_FONT_SIZE) * 0.22)))
        return max(body_w, dot_w), body_h + gap + dot_h
    if vertical_dot_run and is_synthetic_vertical_ellipsis(text):
        return synthetic_vertical_ellipsis_size(getattr(font, "size", MIN_FIT_FONT_SIZE))
    if vertical_dot_run and is_synthetic_vertical_dot(text):
        return synthetic_vertical_dot_size(getattr(font, "size", MIN_FIT_FONT_SIZE))
    if vertical_dot_run and is_vertical_rotated_glyph(text):
        return rotated_vertical_glyph_size(draw, font, text)
    if has_dot_ellipsis_run(text):
        text = normalize_inline_dot_ellipsis(text)
    # 앞/뒤 dash run은 draw_tracked_text가 최소 0.9em 선으로 그리므로 폭도 같은 방식으로 잰다.
    decorative_width = decorative_line_text_width(draw, font, text, vertical_dot_run=vertical_dot_run)
    if vertical_dot_run and any(is_synthetic_vertical_ellipsis(ch) for ch in text):
        tracking = tracking_for_font(font)
        widths = [text_size(draw, font, ch, vertical_dot_run=vertical_dot_run)[0] for ch in text]
        heights = [text_size(draw, font, ch, vertical_dot_run=vertical_dot_run)[1] for ch in text]
        width = sum(widths) + tracking * max(0, len(text) - 1)
        if decorative_width is not None:
            width = decorative_width
        return max(0, int(round(width))), max(heights, default=0)
    box = fallback_text_box(draw, font, text) if needs_glyph_fallback(font, text) else font_text_bbox(draw, font, text)
    tracking = tracking_for_font(font)
    width = box[2] - box[0] + tracking * max(0, len(text) - 1)
    if decorative_width is not None:
        width = decorative_width
    return max(0, int(round(width))), box[3] - box[1]


def text_visual_y_bounds(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    text: str,
    stroke_width: int = 0,
    vertical_dot_run: bool = True,
) -> tuple[float, float]:
    """텍스트를 실제로 그렸을 때의 y 기준 상하단을 반환한다."""
    text = text.lstrip(_KEPT_SPACES)
    if not text:
        return 0.0, 0.0
    if vertical_dot_run and is_dot_ellipsis_only_text(text):
        _, height = synthetic_vertical_dot_run_size(
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(text),
            font=font,
        )
        return 0.0, float(height)
    trailing_dot = split_trailing_dot_ellipsis(text) if vertical_dot_run else None
    if trailing_dot is not None:
        body, dots = trailing_dot
        body_top, body_bottom = text_visual_y_bounds(
            draw,
            font,
            body,
            stroke_width=stroke_width,
            vertical_dot_run=vertical_dot_run,
        )
        _, dot_h = synthetic_vertical_dot_run_size(
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(dots),
            font=font,
        )
        gap = max(3.0, getattr(font, "size", MIN_FIT_FONT_SIZE) * 0.22)
        return body_top, body_bottom + gap + dot_h
    if vertical_dot_run and is_synthetic_vertical_ellipsis(text):
        _, height = synthetic_vertical_ellipsis_size(getattr(font, "size", MIN_FIT_FONT_SIZE))
        return 0.0, float(height)
    if vertical_dot_run and is_synthetic_vertical_dot(text):
        _, height = synthetic_vertical_dot_size(getattr(font, "size", MIN_FIT_FONT_SIZE))
        return 0.0, float(height)
    if vertical_dot_run and is_vertical_rotated_glyph(text):
        _, height = rotated_vertical_glyph_size(draw, font, text, stroke_width=stroke_width)
        return 0.0, float(height)
    if has_dot_ellipsis_run(text):
        text = normalize_inline_dot_ellipsis(text)
    if vertical_dot_run and any(is_synthetic_vertical_ellipsis(ch) for ch in text):
        tops: list[float] = []
        bottoms: list[float] = []
        for ch in text:
            top, bottom = text_visual_y_bounds(
                draw,
                font,
                ch,
                stroke_width=stroke_width,
                vertical_dot_run=vertical_dot_run,
            )
            tops.append(top)
            bottoms.append(bottom)
        return min(tops, default=0.0), max(bottoms, default=0.0)
    if needs_glyph_fallback(font, text):
        box = fallback_text_box(draw, font, text, stroke_width=stroke_width)
    else:
        box = font_text_bbox(draw, font, text, stroke_width=stroke_width)
    return float(box[1]), float(box[3])


def layout_visual_y_bounds(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    layout: Layout,
    stroke_width: int = 0,
    vertical_dot_run: bool = True,
) -> tuple[float, float]:
    """layout y=0 기준으로 실제 잉크 bbox의 상하단을 계산한다."""
    offsets = (
        vertical_line_offsets(layout.lines, layout.line_height, layout.font_size, draw, font)
        if vertical_dot_run
        else [idx * layout.line_height for idx in range(len(layout.lines))]
    )
    top: float | None = None
    bottom: float | None = None
    keep_blank = any(line.strip() for line in layout.lines)
    for idx, line in enumerate(layout.lines):
        if keep_blank and not line:
            line = "가"  # 빈 줄도 글자가 있는 줄만큼 자리를 차지한다
        offset = offsets[idx] if idx < len(offsets) else idx * layout.line_height
        line_top, line_bottom = text_visual_y_bounds(
            draw,
            font,
            line,
            stroke_width=stroke_width,
            vertical_dot_run=vertical_dot_run,
        )
        actual_top = offset + line_top
        actual_bottom = offset + line_bottom
        top = actual_top if top is None else min(top, actual_top)
        bottom = actual_bottom if bottom is None else max(bottom, actual_bottom)
    if top is None or bottom is None:
        return 0.0, float(layout.measured_height)
    return top, bottom


def centered_draw_y_for_visual_bounds(
    target_top: float,
    target_height: float,
    visual_top: float,
    visual_bottom: float,
) -> float:
    """target 영역 안에서 실제 잉크 bbox 중심이 오도록 draw y를 계산한다."""
    visual_height = max(0.0, visual_bottom - visual_top)
    return target_top + (target_height - visual_height) / 2.0 - visual_top


def clamp_draw_y_to_visual_bounds(
    y: float,
    target_top: float,
    target_height: float,
    visual_top: float,
    visual_bottom: float,
) -> float:
    """잉크 bbox가 target 영역을 벗어나지 않게 draw y를 제한한다."""
    low = target_top - visual_top
    high = target_top + target_height - visual_bottom
    if high < low:
        return (low + high) / 2.0
    return clamp(y, low, high)


def layout_with_blank_lines(layout: Layout, override: dict, horizontal: bool) -> Layout:
    """직접 친 빈 줄(Enter)과 줄 앞 공백을 자리로 되살린다. 줄 끝 공백은 줄을 나눌 때 남는 것이라 버린다. 배치는 글이 있는 줄만으로 끝낸 뒤라 글자 크기는 바뀌지 않는다.

    예전에는 빈 줄을 버렸으므로, 편집기가 `blank_lines`를 남긴 글에만 적용해 이미 만든 쪽이 밀리지 않게 한다.
    """
    text = override.get("text_override")
    if override.get("blank_lines") is not True or not isinstance(text, str) or layout.columns:
        return layout
    rows = [row.strip() for row in text.split("\n")]
    if [row for row in rows if row] != layout.lines or layout_uses_vertical_dot_runs(replace(layout, horizontal=horizontal)):
        return layout  # 자동으로 줄을 다시 나눴거나 세로쓰기다(세로쓰기의 줄은 열이다).
    added = len(rows) - len(layout.lines)
    lines = []
    for typed, row in zip(text.split("\n"), rows):
        indent = typed[:len(typed) - len(typed.lstrip())] if row else ""
        lines.append("".join(ch if ch == "\u3000" else KEPT_SPACE for ch in indent) + row)
    return replace(layout, lines=lines, measured_height=layout.measured_height + layout.line_height * added)


def layout_uses_vertical_dot_runs(layout: Layout) -> bool:
    """현재 layout이 세로쓰기 성격일 때만 말줄임표를 세로 dot run으로 그린다. 직접 고른 가로쓰기가 줄 모양 짐작보다 먼저다."""
    if layout.horizontal:
        return False
    text_lines = [line.strip() for line in layout.lines if line.strip()]
    non_dot_lines = [line for line in text_lines if not is_dot_ellipsis_only_text(line)]
    if not non_dot_lines:
        return True
    short_count = sum(weighted_len(line) <= 1.5 for line in non_dot_lines)
    return short_count / max(1, len(non_dot_lines)) >= 0.6


def layout_with_font_size_delta(
    draw: ImageDraw.ImageDraw,
    layout: Layout,
    font_path: Path,
    delta_steps: int,
    pixels_per_step: int = 2,
) -> Layout:
    """수동 font size offset을 실제 렌더 크기에 직접 반영한다."""
    if not delta_steps:
        return layout
    next_size = max(MIN_FIT_FONT_SIZE, int(layout.font_size + delta_steps * pixels_per_step))
    if next_size == layout.font_size:
        return layout
    font = load_font(font_path, int(next_size))
    line_widths = [text_size(draw, font, line, vertical_dot_run=False)[0] for line in layout.lines]
    line_heights = [text_size(draw, font, line, vertical_dot_run=False)[1] for line in layout.lines]
    line_height = max(int(round(next_size * 1.14)), max(line_heights, default=next_size))
    measured_height = line_height * max(0, len(layout.lines) - 1) + max(line_heights, default=next_size)
    return Layout(
        font_size=next_size,
        lines=layout.lines,
        inner_rect=layout.inner_rect,
        line_height=line_height,
        measured_width=max(line_widths, default=0),
        measured_height=measured_height,
        target_lines=layout.target_lines,
    )


def layout_from_manual_lines_with_font_size(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    inner_rect: tuple[int, int, int, int],
    font_path: Path,
    font_size: int,
    target_lines: int | None = None,
    horizontal: bool = False,
) -> Layout:
    """수동 줄바꿈과 font size가 있으면 fit 탐색 없이 그대로 Layout을 만든다."""
    next_size = max(MIN_FIT_FONT_SIZE, int(font_size))
    font = load_font(font_path, int(next_size))
    clean_lines = [line.strip() for line in lines if line.strip()]
    if not clean_lines:
        clean_lines = [""]
    line_widths = [text_size(draw, font, line, vertical_dot_run=False)[0] for line in clean_lines]
    line_heights = [text_size(draw, font, line, vertical_dot_run=False)[1] for line in clean_lines]
    line_height = max(int(round(next_size * 1.14)), max(line_heights, default=next_size))
    candidate = Layout(
        font_size=next_size,
        lines=clean_lines,
        inner_rect=inner_rect,
        line_height=line_height,
        measured_width=max(line_widths, default=0),
        measured_height=0,
        target_lines=target_lines or len(clean_lines),
        horizontal=horizontal,
    )
    if layout_uses_vertical_dot_runs(candidate):
        # 글자마다 한 줄인 세로쓰기에서 공백 줄은 띄어쓰기 칸이다(vertical_units와 같은 " " 칸, 연속은 하나).
        spaced: list[str] = []
        for line in lines:
            if line.strip():
                spaced.append(line.strip())
            elif line and spaced and spaced[-1] != " ":
                spaced.append(" ")
        while spaced and spaced[-1] == " ":
            spaced.pop()
        clean_lines = spaced or clean_lines
        offsets = vertical_line_offsets(clean_lines, line_height, next_size, draw, font)
        measured_height = int(round((offsets[-1] if offsets else 0.0) + max(line_heights, default=next_size)))
    else:
        measured_height = line_height * max(0, len(clean_lines) - 1) + max(line_heights, default=next_size)
    return Layout(
        font_size=next_size,
        lines=clean_lines,
        inner_rect=inner_rect,
        line_height=line_height,
        measured_width=max(line_widths, default=0),
        measured_height=measured_height,
        target_lines=target_lines or len(clean_lines),
    )


@lru_cache(maxsize=256)
def _font_tracking_base(font_path: str) -> int:
    # 글자마다 불리므로 Path(...).stem 계산을 폰트 경로별로 한 번만 한다.
    return _FONT_TRACKING.get(Path(font_path).stem, 0)  # 예: 'Freesentation-5Medium'


def stroke_tracking_extra(stroke_width: int | float | None) -> int:
    """외곽선 두께에 따른 추가 자간(px). 두께의 절반(내림)이라 1까지는 0, 2·3은 1, 4는 2다.

    예전 (두께 - 1)은 두께 3-4에서 자간이 너무 벌어졌다(2026-12-06 사용자 판단). 글꼴 자체 글자 사이 여백이
    외곽선 일부를 받아 주므로 절반만 넓혀도 두께 4에서 획이 붙지 않는다(Freesentation·나눔스퀘어라운드 36px 비교)."""
    try:
        return max(0, int(stroke_width) // 2)
    except (TypeError, ValueError):
        return 0


def set_stroke_tracking(stroke_width: int | float | None) -> int:
    """이후 측정·그리기에 쓸 외곽선 자간 보정을 정한다."""
    global _STROKE_TRACKING_EXTRA
    _STROKE_TRACKING_EXTRA = stroke_tracking_extra(stroke_width)
    return _STROKE_TRACKING_EXTRA


def tracking_for_font(font: ImageFont.FreeTypeFont) -> int:
    """폰트 이름에서 stem을 추출해 tracking 오프셋(px) 반환."""
    try:
        return _font_tracking_base(font.path) + _GLOBAL_TRACKING_OFFSET + _STROKE_TRACKING_EXTRA
    except Exception:
        return _GLOBAL_TRACKING_OFFSET + _STROKE_TRACKING_EXTRA


def synthetic_dot_radius_for_font(font: ImageFont.FreeTypeFont | None = None, font_size: int | None = None) -> int:
    """폰트 굵기에 맞춰 직접 렌더 점의 반지름을 결정한다."""
    size = int(font_size or getattr(font, "size", MIN_FIT_FONT_SIZE))
    ratio = 0.050
    try:
        stem = Path(getattr(font, "path", "")).stem
    except Exception:
        stem = ""
    if stem in {"Freesentation-6SemiBold", "Freesentation-7Bold", "Pretendard-Black", "HanGothicCond-Heavy"}:
        ratio = 0.070
    elif stem in {Path(_FONT_SERIF_EMPHASIS).stem, Path(_FONT_MEMORY_SERIF).stem}:
        ratio = 0.060
    return max(1, int(round(size * ratio)))


def draw_tracked_text(
    draw: ImageDraw.ImageDraw,
    position: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
    vertical_dot_run: bool = True,
) -> None:
    indent, text = split_kept_indent(font, text)
    position = (position[0] + indent, position[1])
    if vertical_dot_run and is_dot_ellipsis_only_text(text):
        draw_synthetic_vertical_dot_run(
            draw,
            position,
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(text),
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
            font=font,
        )
        return
    if vertical_dot_run and is_synthetic_vertical_ellipsis(text):
        draw_synthetic_vertical_ellipsis(
            draw,
            position,
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
            font=font,
        )
        return
    if vertical_dot_run and is_synthetic_vertical_dot(text):
        draw_synthetic_vertical_dot(
            draw,
            position,
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )
        return
    if vertical_dot_run and is_vertical_rotated_glyph(text):
        draw_rotated_vertical_glyph(
            draw,
            position,
            text.strip(),
            font,
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
        )
        return
    x, y = position
    trailing_dot = split_trailing_dot_ellipsis(text) if vertical_dot_run else None
    if trailing_dot is not None:
        body, dots = trailing_dot
        body_w, _body_h = text_size(draw, font, body, vertical_dot_run=vertical_dot_run)
        dot_w, _dot_h = synthetic_vertical_dot_run_size(
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(dots),
            font=font,
        )
        total_w = max(body_w, dot_w)
        body_x = x + (total_w - body_w) / 2.0
        dot_x = x + (total_w - dot_w) / 2.0
        body_top, body_bottom = text_visual_y_bounds(
            draw,
            font,
            body,
            stroke_width=stroke_width,
            vertical_dot_run=vertical_dot_run,
        )
        gap = max(3.0, getattr(font, "size", MIN_FIT_FONT_SIZE) * 0.22)
        draw_tracked_text(
            draw,
            (body_x, y),
            body,
            font,
            fill,
            stroke_width,
            stroke_fill,
            vertical_dot_run=vertical_dot_run,
        )
        draw_synthetic_vertical_dot_run(
            draw,
            (dot_x, y + body_bottom + gap),
            getattr(font, "size", MIN_FIT_FONT_SIZE),
            dot_ellipsis_unit_count(dots),
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
            font=font,
        )
        return
    # text_size와 같은 조건으로 점 run을 말줄임표로 바꾼다.
    # Freesentation에는 U+FF65/U+30FB 글리프가 없어 그대로 그리면 점이 보이지 않는다.
    if has_dot_ellipsis_run(text):
        text = normalize_inline_dot_ellipsis(text)
    tracking = tracking_for_font(font)
    leading_line = split_leading_horizontal_decorative_line(text)
    if leading_line:
        prefix, suffix = leading_line
        prefix_w = horizontal_rule_width(draw, font, prefix)
        middle, line_width = horizontal_rule_metrics(font)
        mid_y = int(round(y + middle))
        draw.line((int(round(x)), mid_y, int(round(x + prefix_w)), mid_y), fill=fill, width=line_width)
        x += prefix_w + max(tracking, 0)
        if suffix:
            draw_tracked_text(draw, (x, y), suffix, font, fill, stroke_width, stroke_fill, vertical_dot_run=vertical_dot_run)
        return
    trailing_line = split_trailing_horizontal_decorative_line(text)
    if trailing_line:
        prefix, suffix = trailing_line
        if prefix:
            draw_tracked_text(draw, (x, y), prefix, font, fill, stroke_width, stroke_fill, vertical_dot_run=vertical_dot_run)
            x += text_size(draw, font, prefix, vertical_dot_run=vertical_dot_run)[0] + max(tracking, 0)
        suffix_w = horizontal_rule_width(draw, font, suffix)
        middle, line_width = horizontal_rule_metrics(font)
        mid_y = int(round(y + middle))
        draw.line((int(round(x)), mid_y, int(round(x + suffix_w)), mid_y), fill=fill, width=line_width)
        return
    for ch in text:
        if vertical_dot_run and is_synthetic_vertical_dot(ch):
            draw_synthetic_vertical_dot(
                draw,
                (x, y),
                getattr(font, "size", MIN_FIT_FONT_SIZE),
                fill,
                stroke_width=stroke_width,
                stroke_fill=stroke_fill,
                font=font,
            )
            x += text_size(draw, font, ch, vertical_dot_run=vertical_dot_run)[0] + tracking
            continue
        if vertical_dot_run and is_synthetic_vertical_ellipsis(ch):
            draw_synthetic_vertical_ellipsis(
                draw,
                (x, y),
                getattr(font, "size", MIN_FIT_FONT_SIZE),
                fill,
                stroke_width=stroke_width,
                stroke_fill=stroke_fill,
                font=font,
            )
            x += text_size(draw, font, ch, vertical_dot_run=vertical_dot_run)[0] + tracking
            continue
        if vertical_dot_run and is_vertical_rotated_glyph(ch):
            draw_rotated_vertical_glyph(
                draw,
                (x, y),
                ch,
                font,
                fill,
                stroke_width=stroke_width,
                stroke_fill=stroke_fill,
            )
            x += text_size(draw, font, ch, vertical_dot_run=vertical_dot_run)[0] + tracking
            continue
        glyph = glyph_font(font, ch)
        draw.text(
            (x, y + glyph_baseline_shift(font, glyph)),
            ch,
            font=glyph,
            fill=fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill if stroke_fill is not None else fill,
        )
        x += draw.textbbox((0, 0), ch, font=glyph)[2] + tracking


_DECORATIVE_VERTICAL_LINE_CHARS = frozenset("|｜│┃║⏐∣❘❙❚︱丨")
_DECORATIVE_HORIZONTAL_LINE_CHARS = frozenset("-‐‑‒–—―─━_＿")


def split_trailing_horizontal_decorative_line(text: str) -> tuple[str, str] | None:
    """대사 뒤에 붙은 dash run을 분리한다. 텍스트 뒤 단일 '-'도 보이는 선으로 렌더한다."""
    chars = list(str(text or ""))
    idx = len(chars) - 1
    tail: list[str] = []
    while idx >= 0:
        ch = chars[idx]
        if ch.isspace():
            idx -= 1
            continue
        if ch in _DECORATIVE_HORIZONTAL_LINE_CHARS:
            tail.append(ch)
            idx -= 1
            continue
        break
    prefix = "".join(chars[: idx + 1]).rstrip()
    if len(tail) < 2 and not prefix:
        return None
    if len(tail) < 1:
        return None
    return prefix, "".join(reversed(tail))


def split_leading_horizontal_decorative_line(text: str) -> tuple[str, str] | None:
    """대사 앞에 붙은 dash run을 분리한다. 텍스트 앞 단일 '-'도 보이는 선으로 렌더한다."""
    chars = list(str(text or ""))
    idx = 0
    head: list[str] = []
    while idx < len(chars):
        ch = chars[idx]
        if ch.isspace():
            idx += 1
            continue
        if ch in _DECORATIVE_HORIZONTAL_LINE_CHARS:
            head.append(ch)
            idx += 1
            continue
        break
    suffix = "".join(chars[idx:]).lstrip()
    if len(head) < 2 and not suffix:
        return None
    if len(head) < 1:
        return None
    return "".join(head), suffix


def horizontal_rule_width(draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont, dash_run: str) -> int:
    """앞/뒤 dash run을 가로 선으로 그릴 때의 폭. 최소 0.9em을 보장한다."""
    box = font_text_bbox(draw, font, dash_run)
    glyph_w = max(0, int(round(box[2] - box[0] + tracking_for_font(font) * max(0, len(dash_run) - 1))))
    return max(int(round(getattr(font, "size", MIN_FIT_FONT_SIZE) * 0.9)), glyph_w)


def horizontal_rule_metrics(font: ImageFont.FreeTypeFont) -> tuple[float, int]:
    """앞/뒤 dash를 그릴 (줄 위에서 선 가운데까지 px, 선 굵기 px).

    글꼴마다 글자 위 여백이 달라(본고딕·본명조는 크다) 높이는 한글 「가」의 세로 가운데에 맞춘다."""
    size = getattr(font, "size", MIN_FIT_FONT_SIZE)
    try:
        box = font.getbbox("가")
        middle = (box[1] + box[3]) / 2.0
        heavy = Path(font.path).stem == "HanGothicCond-Heavy"
    except Exception:
        middle, heavy = size * 0.55, False
    return middle, max(2, int(round(size * (0.13 if heavy else 0.08))))


def decorative_line_text_width(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    text: str,
    vertical_dot_run: bool = True,
) -> int | None:
    """draw_tracked_text의 앞/뒤 dash 선 분기와 같은 방식으로 그려지는 폭을 잰다. 해당 없으면 None."""
    tracking = tracking_for_font(font)
    leading_line = split_leading_horizontal_decorative_line(text)
    if leading_line:
        prefix, suffix = leading_line
        width = horizontal_rule_width(draw, font, prefix)
        if suffix:
            width += max(tracking, 0) + text_size(draw, font, suffix, vertical_dot_run=vertical_dot_run)[0]
        return width
    trailing_line = split_trailing_horizontal_decorative_line(text)
    if trailing_line:
        prefix, suffix = trailing_line
        width = 0
        if prefix:
            width += text_size(draw, font, prefix, vertical_dot_run=vertical_dot_run)[0] + max(tracking, 0)
        return width + horizontal_rule_width(draw, font, suffix)
    return None


def decorative_line_kind(lines: list[str]) -> str | None:
    """선 문자만 2개 이상인 텍스트를 장식선 렌더 대상으로 분류한다."""
    compact = "".join(re.sub(r"\s+", "", str(line or "")) for line in lines)
    if len(compact) < 2:
        return None
    chars = set(compact)
    if chars and chars <= _DECORATIVE_VERTICAL_LINE_CHARS:
        return "vertical"
    if chars and chars <= _DECORATIVE_HORIZONTAL_LINE_CHARS:
        return "horizontal"
    return None


def is_vertical_decorative_line_text(text: str) -> bool:
    """한 줄 전체가 세로 장식선 문자 1개 이상인지 판정한다."""
    compact = re.sub(r"\s+", "", str(text or ""))
    return bool(compact) and set(compact) <= _DECORATIVE_VERTICAL_LINE_CHARS


def draw_decorative_line(
    draw: ImageDraw.ImageDraw,
    layout: Layout,
    kind: str,
    fill: tuple[int, int, int],
) -> None:
    """폰트 glyph 대신 safe rect 안에 끊김 없는 선을 직접 그린다."""
    ix, iy, iw, ih = layout.inner_rect
    line_width = max(2, int(round(layout.font_size * 0.10)))
    inset = max(1, int(round(line_width * 0.8)))
    if kind == "vertical":
        x = int(round(ix + iw / 2))
        draw.line(
            (x, int(round(iy + inset)), x, int(round(iy + ih - inset))),
            fill=fill,
            width=line_width,
        )
        return
    if kind == "horizontal":
        y = int(round(iy + ih / 2))
        draw.line(
            (int(round(ix + inset)), y, int(round(ix + iw - inset)), y),
            fill=fill,
            width=line_width,
        )


def draw_decorative_vertical_line_span(
    draw: ImageDraw.ImageDraw,
    x: float,
    y1: float,
    y2: float,
    font_size: int,
    fill: tuple[int, int, int],
) -> None:
    """연속된 | 줄을 하나의 끊김 없는 세로선으로 그린다. 굵기는 가로 줄표(horizontal_rule_metrics)와 같은 비율이다."""
    line_width = max(2, int(round(font_size * 0.08)))
    draw.line(
        (int(round(x)), int(round(y1)), int(round(x)), int(round(y2))),
        fill=fill,
        width=line_width,
    )


def _parse_round_score(quality_flags: list) -> float:
    """quality_flags 문자열 리스트에서 round 점수를 파싱해 반환. 없으면 -1.0."""
    for flag in quality_flags or []:
        m = re.search(r"(?<![a-z_])round=([0-9.]+)", str(flag))
        if m:
            return float(m.group(1))
    return -1.0


def inner_rect_for(
    bbox: list[int],
    image_size: tuple[int, int],
    is_unboxed: bool = False,
    is_split_rect: bool = False,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
) -> tuple[int, int, int, int]:
    """내부 텍스트 배치 영역을 계산한다.

    split_order >= 0 인 split region 에는 수평 bias 를 적용한다:
      split_order == 0: 우측 조각 → ix 를 +8% 우측 시프트
      split_order >= 1: 좌측 조각 → ix 를 -8% 좌측 시프트
    이렇게 하면 인접한 두 split region 의 텍스트 중심이 서로 멀어져
    물리적 오버랩 없이 읽기 자연스럽게 배치된다.

    mask_centroid 가 있으면 bbox 기하 중심 대비 편차의 50% 만큼 ix, iy 를 보정한다.
    삐죽 튀어나온 말풍선 꼬리 등으로 인해 bbox 중심이 실제 글자 공간에서 벗어날 때 유효.
    split_order bias 이후에 적용되므로 두 보정이 독립적으로 누적된다.

    round_score < 0.45: 직사각형 버블(나레이션박스·세로줄 효과음 등) → 패딩 축소.
    """
    img_w, img_h = image_size
    x, y, w, h = [int(v) for v in bbox]
    x = max(0, min(x, img_w - 1))
    y = max(0, min(y, img_h - 1))
    w = max(1, min(w, img_w - x))
    h = max(1, min(h, img_h - y))

    # round_score < 0.45: 직사각형/비원형 버블 → 패딩 축소 (split_rect 모드와 동일)
    is_rectangular = (0.0 <= round_score < 0.45)

    if is_unboxed:
        # unboxed fallback: bbox 그대로 사용 (패딩 없음)
        pad_x = 0
        pad_y = 0
    elif is_split_rect or is_rectangular:
        # split region 또는 직사각형 버블: 패딩 축소
        aspect = h / max(w, 1)
        if aspect >= 1.8:
            pad_x = clamp(w * 0.09, 8, 22)
            pad_y = clamp(h * 0.05, 8, 28)
        elif aspect <= 0.65:
            pad_x = clamp(w * 0.05, 6, 22)
            pad_y = clamp(h * 0.09, 6, 18)
        else:
            pad_x = clamp(w * 0.07, 6, 18)
            pad_y = clamp(h * 0.07, 6, 20)
    else:
        aspect = h / max(w, 1)
        if aspect >= 1.8:
            pad_x = clamp(w * 0.17, 16, 42)
            pad_y = clamp(h * 0.10, 18, 58)
        elif aspect <= 0.65:
            pad_x = clamp(w * 0.10, 14, 44)
            pad_y = clamp(h * 0.17, 12, 36)
        else:
            pad_x = clamp(w * 0.13, 14, 38)
            pad_y = clamp(h * 0.13, 12, 44)

    if w - pad_x * 2 < 32:
        pad_x = max(4, (w - 32) / 2)
    if h - pad_y * 2 < 28:
        pad_y = max(4, (h - 28) / 2)

    ix = int(round(x + pad_x))
    iy = int(round(y + pad_y))
    iw = int(round(w - pad_x * 2))
    ih = int(round(h - pad_y * 2))

    # split_order 기반 수평 bias (split region 전용)
    # split_order == 0: 우측 조각이므로 우측으로 치우침
    # split_order >= 1: 좌측 조각이므로 좌측으로 치우침
    if is_split_rect and split_order >= 0:
        bias_x = int(w * 0.08)
        if split_order == 0:
            # 우측 치우침: ix 증가, 단 bubble 우측 경계(x+w)를 벗어나지 않도록
            ix = min(ix + bias_x, x + w - iw)
        else:
            # 좌측 치우침: ix 감소, 단 bubble 좌측 경계(x)를 벗어나지 않도록
            ix = max(ix - bias_x, x)

    # mask_centroid 기반 수평·수직 보정 (unboxed 및 split 제외)
    # bbox 기하 중심과 실제 마스크 픽셀 무게중심의 차이 50% 만큼 ix, iy 를 이동
    # → 꼬리가 튀어나온 말풍선에서 텍스트 중심이 실제 버블 공간으로 당겨짐
    if not is_unboxed and not is_split_rect and mask_centroid is not None:
        bbox_cx = x + w / 2
        bbox_cy = y + h / 2
        cx_offset = int((mask_centroid[0] - bbox_cx) * 0.5)
        cy_offset = int((mask_centroid[1] - bbox_cy) * 0.5)
        ix = int(clamp(ix + cx_offset, x, x + w - iw))
        iy = int(clamp(iy + cy_offset, y, y + h - ih))

    return ix, iy, max(1, iw), max(1, ih)


def estimate_target_lines(text: str, inner_w: int, inner_h: int) -> int:
    weight = weighted_len(text)
    aspect = inner_h / max(inner_w, 1)
    raw = math.sqrt(weight * aspect) * 0.92
    target = int(round(raw))

    if aspect <= 1.15 and weight <= 7:
        target = 1
    elif aspect > 2.1 and weight >= 7:
        target = max(target, 4)
    elif aspect > 1.6 and weight >= 5:
        target = max(target, 3)

    if aspect < 1.5 and weight >= 18:
        target = min(target, 5)
    elif aspect < 1.5 and weight < 14:
        target = min(target, 3)

    if weight <= 4:
        if aspect >= 2.0:
            target = max(target, 2)
        target = min(target, 2)
    elif aspect >= 2.0 and weight <= 14:
        target = min(target, 4)
    elif aspect >= 2.0 and weight <= 20:
        target = min(target, 5)

    max_lines = max(1, int(inner_h / 24))

    # 매우 좁지만 세로로 길지 않은 버블 + 짧은 텍스트: 줄 수 과추정 방지
    if inner_w < 70 and aspect < 2.0 and weight <= 12:
        target = min(target, 2)

    return max(1, min(target, max_lines, 8))


BAD_STANDALONE_LINES = {
    "이",
    "안",
    "되는",
    "거야",
    "그가",
    "수는",
    "할 수",
    "한",
    "건",
    "것",
    "수",
    "년간",
}


BAD_PREFIX_FRAGMENTS = {
    "스토",
}

BAD_SUFFIX_FRAGMENTS = {
    "크스는",
    "크스가",
}


BAD_TRAILING_SINGLE_WORDS = {
    "이",
    "그",
    "저",
    "몇",
    "한",
}


def line_has_unsplit_particle_compound(line: str) -> bool:
    for word in re.findall(r"[가-힣]+", line):
        if should_preserve_korean_token(word):
            continue
        if split_korean_particle_compound(word) is not None:
            return True
    return False


def lines_have_unsplit_particle_compound(lines: list[str]) -> bool:
    return any(line_has_unsplit_particle_compound(line.strip()) for line in lines)


def line_penalty(line: str, ideal_weight: float, line_index: int, line_count: int) -> float:
    weight = weighted_len(line)
    penalty = (weight - ideal_weight) ** 2
    if line_count >= 3 and line_index in (0, line_count - 1):
        penalty += max(0.0, weight - ideal_weight * 1.05) ** 2 * 1.4
    stripped = line.strip()
    if weight < 1.2 and not re.fullmatch(r"(\.{2,}|…+)[?!?]*", stripped):
        penalty += 6.0
    if line_count >= 3 and re.fullmatch(r"[가-힣]", stripped):
        penalty += 90.0
    if stripped in BAD_PREFIX_FRAGMENTS or stripped in BAD_SUFFIX_FRAGMENTS:
        penalty += 260.0
    if (
        re.search(r"\s+(" + "|".join(BAD_TRAILING_SINGLE_WORDS) + r")$", stripped)
        and not re.match(r"^[이가은는을를]\s+", stripped)
    ):
        penalty += 180.0
    if stripped.startswith("잘 "):
        penalty += 140.0
    if line_has_unsplit_particle_compound(stripped):
        penalty += 420.0
    if re.match(r"^(바|수|것|건)\s+", stripped):
        penalty += 180.0
    if re.search(r"\s+[이가은는을를]$", stripped):
        penalty += 180.0
    if stripped in BAD_STANDALONE_LINES:
        penalty += 240.0
    if stripped.startswith("수는 "):
        penalty += 220.0
    if stripped.startswith("수 "):
        penalty += 180.0
    if stripped.endswith(" 나는"):
        penalty += 160.0
    # 교차절 조사 패턴: 부사격조사(으로/로/에서/에게 등)로 끝나는 성분 + 격조사(을/를/이/가/은/는)로 끝나는 성분이
    # 한 줄에 고립 → 서로 다른 절 성분이 한 줄에 묶여 읽기 어색 (예: "피로로 방을", "집에서 손을")
    if re.search(r"[가-힣]+(?:으로서?|로서?|에서|에게서?|에게|에)\s+[가-힣]+(?:을|를|이|가|은|는)$", stripped):
        penalty += 200.0
    # 행 끝 관형격 '의': 수식 대상이 다음 줄로 넘어가는 경우 (예: "열등종의", "목적의")
    if re.search(r"[가-힣]{2,}의$", stripped):
        penalty += 140.0
    # 행 시작 비교·범위 조사: 앞 절 없이 홀로 시작하면 어색 (예: "보다", "만큼", "처럼", "부터", "까지")
    if re.match(r"^(?:보다|만큼|처럼|부터|까지)(?:\s|$)", stripped):
        penalty += 180.0
    if line_count >= 4 and line_index not in (0, line_count - 1):
        penalty += max(0.0, weight - ideal_weight * 1.45) ** 2 * 0.25
    return penalty


def layout_line_quality_score(lines: list[str], target_lines: int, aspect: float) -> float:
    """줄 후보의 의미 단위와 시각 균형을 비교하기 위한 공통 점수."""
    if not lines:
        return float("inf")
    total_weight = sum(weighted_len(line) for line in lines)
    ideal = total_weight / max(1, len(lines))
    score = sum(line_penalty(line, ideal, idx, len(lines)) for idx, line in enumerate(lines))
    score += abs(len(lines) - target_lines) * 30.0

    weights = [weighted_len(line) for line in lines]
    if len(weights) >= 3:
        avg = sum(weights) / len(weights)
        score += sum((weight - avg) ** 2 for weight in weights) * 0.18
        if aspect >= 1.6:
            first, last = weights[0], weights[-1]
            score += max(0.0, first - avg * 1.25) ** 2 * 0.45
            score += max(0.0, last - avg * 1.25) ** 2 * 0.45

    return score


def should_prefer_layout_by_quality(candidate: Layout, current: Layout, target_lines: int, aspect: float) -> bool:
    """폰트 크기 손실이 작다면 의미 단위가 더 좋은 후보로 교체한다."""
    if has_bad_line_break(candidate.lines):
        return False
    if candidate.font_size < current.font_size - 2:
        return False

    current_score = layout_line_quality_score(current.lines, target_lines, aspect)
    candidate_score = layout_line_quality_score(candidate.lines, target_lines, aspect)
    current_has_unsplit = lines_have_unsplit_particle_compound(current.lines)
    candidate_has_unsplit = lines_have_unsplit_particle_compound(candidate.lines)

    if current_has_unsplit and not candidate_has_unsplit:
        return candidate_score <= current_score + 90.0
    return candidate_score + 25.0 < current_score


def has_awkward_short_line(lines: list[str]) -> bool:
    if len(lines) < 3:
        return False
    for line in lines:
        stripped = line.strip()
        if re.fullmatch(r"[가-힣]", stripped):
            return True
        if stripped in BAD_PREFIX_FRAGMENTS or stripped in BAD_SUFFIX_FRAGMENTS:
            return True
    return False


def has_bad_line_break(lines: list[str]) -> bool:
    if has_awkward_short_line(lines):
        return True
    for line in lines:
        stripped = line.strip()
        if stripped in BAD_STANDALONE_LINES:
            return True
        # 단어 하나만 있는 줄은 줄 안에서 더 나눌 방법이 없으므로 검사 제외
        if len(lines) >= 4 and " " in stripped and line_has_unsplit_particle_compound(stripped):
            return True
        if re.search(r"\s+[이가은는을를]$", stripped):
            return True
        if re.match(r"^(바|수|것|건)\s+", stripped):
            return True
        if stripped.startswith("수는 "):
            return True
        if stripped.endswith(" 나는"):
            return True
        # 교차절 조사 패턴: 부사격조사 + 격조사가 한 줄에 고립 (예: "피로로 방을")
        if re.search(r"[가-힣]+(?:으로서?|로서?|에서|에게서?|에게|에)\s+[가-힣]+(?:을|를|이|가|은|는)$", stripped):
            return True
        # 행 시작 비교·범위 조사
        if re.match(r"^(?:보다|만큼|처럼|부터|까지)(?:\s|$)", stripped):
            return True
    return False


def allowed_line_width(inner_w: int, inner_h: int, is_unboxed: bool) -> int:
    """좁고 긴 텍스트 영역에서는 줄바꿈 판단 폭을 소폭 완화한다."""
    aspect = inner_h / max(inner_w, 1)
    if aspect < 2.0 or inner_w > 110:
        return inner_w
    if is_unboxed:
        overflow = int(round(clamp(inner_w * 0.18, 10, 24)))
    else:
        overflow = int(round(clamp(inner_w * 0.10, 6, 14)))
    return inner_w + overflow


def has_ellipsis(text: str) -> bool:
    return bool(re.search(r"\.{2,}|…+", text or ""))


# 세로쓰기 띄어쓰기 한 칸의 높이(글줄 높이 대비)
VERTICAL_SPACE_RATIO = 0.5
# 세로쓰기에서 위아래 글자의 획 사이에 남길 최소 간격(글자 크기 대비). 본문 글꼴은 기본 간격이 이미 이보다 넓다.
VERTICAL_MIN_INK_GAP_RATIO = 0.04


def vertical_line_offsets(
    lines: list[str],
    line_height: int,
    font_size: int,
    draw: ImageDraw.ImageDraw | None = None,
    font: ImageFont.FreeTypeFont | None = None,
) -> list[float]:
    """세로쓰기 줄별 y offset. 연속 말줄임표 점은 정사각형에 가깝게 압축한다.

    점은 직접 원형 렌더이므로 일반 글자 아래에 붙을 때만 충분한 여백을 둔다.
    draw와 font를 주면 획의 실제 높이를 재서, 기본 간격으로는 겹치는 글자만 더 내린다.
    손글씨 글꼴은 글자마다 높이와 위치가 달라 고정 간격으로는 위아래 글자가 겹친다.
    """
    offsets: list[float] = []
    y = 0.0
    dot_lead_step = max(line_height, font_size * 1.08)  # 일반 char → 첫 번째 점
    dot_step = max(4.0, font_size * 0.34)            # 점 → 다음 점 (연속)
    dot_to_char_step = max(4.0, font_size * 0.22)   # 마지막 점 → 일반 글자 (glyph top 여백 보정)
    dot_to_punct_step = max(4.0, font_size * 0.62)  # 마지막 점 → !? 구두점
    dot_run_to_char_step = max(0.0, font_size * 0.06)
    compact_char_step = max(4.0, font_size * 0.94)

    def _is_compact_vertical_char(line: str) -> bool:
        text = line.strip()
        return len(text) == 1 and bool(re.match(r"[\w가-힣]", text))

    prev: str | None = None
    pending_space = False
    for line in lines:
        cur = line.strip()
        if not cur:
            # 띄어쓰기 칸: 높이 없이 자리만 표시하고, 다음 글자를 반 칸 더 내린다.
            offsets.append(y)
            pending_space = prev is not None
            continue
        if prev is None:
            offsets.append(y)
            prev = cur
            continue
        prev_y = y
        space = line_height * VERTICAL_SPACE_RATIO if pending_space else 0.0
        pending_space = False
        if is_synthetic_vertical_dot(cur):
            y += dot_step if is_synthetic_vertical_dot(prev) else dot_lead_step
        elif is_synthetic_vertical_dot(prev) and re.search(r"[!?！？]", cur):
            y += dot_to_punct_step
        elif is_synthetic_vertical_dot(prev):
            y += dot_to_char_step
        elif is_vertical_decorative_line_text(prev):
            decorative_units = max(1, len(re.sub(r"\s+", "", prev)))
            y += line_height * decorative_units
        elif is_dot_ellipsis_only_text(prev) and not is_dot_ellipsis_only_text(cur):
            _, dot_run_height = synthetic_vertical_dot_run_size(font_size, dot_ellipsis_unit_count(prev))
            y += dot_run_height + dot_run_to_char_step
        elif cur == VERTICAL_ELLIPSIS:
            y += line_height + max(2.0, font_size * 0.12)
        elif _is_compact_vertical_char(prev) and _is_compact_vertical_char(cur):
            y += compact_char_step
        else:
            y += line_height
        if (
            draw is not None and font is not None
            and not is_synthetic_vertical_dot(prev) and not is_dot_ellipsis_only_text(prev)
            and not is_vertical_decorative_line_text(prev) and not is_vertical_decorative_line_text(cur)
        ):
            prev_bottom = text_visual_y_bounds(draw, font, prev)[1]
            cur_top = text_visual_y_bounds(draw, font, cur)[0]
            y = max(y, prev_y + prev_bottom - cur_top + font_size * VERTICAL_MIN_INK_GAP_RATIO)
        y += space
        offsets.append(y)
        prev = cur
    return offsets


def text_weight_without_ellipsis(text: str) -> float:
    stripped = re.sub(r"\.{2,}|…+", "", text or "")
    return weighted_len(re.sub(r"\s+", " ", stripped.strip()))


def wrap_tokens(
    draw: ImageDraw.ImageDraw,
    font: ImageFont.FreeTypeFont,
    tokens: list[str],
    inner_w: int,
    target_lines: int,
    min_line_count_override: int | None = None,
    max_line_w: int | None = None,
) -> list[str] | None:
    n = len(tokens)
    if n == 0:
        return []

    line_cache: dict[tuple[int, int], tuple[str, int]] = {}
    line_limit = max_line_w if max_line_w is not None else inner_w
    for i in range(n):
        for j in range(i + 1, n + 1):
            line = join_tokens(tokens[i:j])
            # 가로 줄바꿈 판단은 실제 가로 렌더 폭으로 측정한다(세로 점 run 측정 금지).
            width, _ = text_size(draw, font, line, vertical_dot_run=False)
            if width > line_limit:
                # 같은 시작점에서 토큰을 더 붙인 줄은 더 넓어지므로 더 볼 필요가 없다.
                break
            line_cache[(i, j)] = (line, width)

    if not line_cache:
        return None

    max_lines = min(n, max(1, target_lines))
    best: tuple[float, list[str]] | None = None
    total_weight = sum(token_weight(t) for t in tokens)

    if min_line_count_override is None:
        min_line_count = min(max_lines, max(1, target_lines - 1))
    else:
        min_line_count = min(max_lines, max(1, min_line_count_override))
    for line_count in range(1, max_lines + 1):
        if line_count < min_line_count:
            continue
        ideal = total_weight / line_count
        dp: list[dict[int, tuple[float, list[str]]]] = [dict() for _ in range(line_count + 1)]
        dp[0][0] = (0.0, [])
        for used_lines in range(line_count):
            for start, (cost, lines) in list(dp[used_lines].items()):
                min_left = line_count - used_lines - 1
                for end in range(start + 1, n - min_left + 1):
                    cached = line_cache.get((start, end))
                    if cached is None:
                        continue
                    line = cached[0]
                    add = line_penalty(line, ideal, used_lines, line_count)
                    next_cost = cost + add
                    old = dp[used_lines + 1].get(end)
                    if old is None or next_cost < old[0]:
                        dp[used_lines + 1][end] = (next_cost, lines + [line])

        candidate = dp[line_count].get(n)
        if candidate is None:
            continue
        line_count_cost = abs(line_count - target_lines) * 30.0
        cost = candidate[0] + line_count_cost
        if best is None or cost < best[0]:
            best = (cost, candidate[1])

    return best[1] if best else None


# 세로쓰기에서 한 칸에 가로로 나란히 놓는 종결부호: !!! 와 두 글자 조합(!!, !?, ?!, ??)
_VERTICAL_MARK_RUN_RE = re.compile(r"([!！]{3}(?![!！?？])|[!！?？]{2})")


def vertical_units(text: str) -> list[str]:
    """세로쓰기 한 열에 위에서 아래로 놓을 글자 단위. 말줄임표 점은 각각 한 칸이고, 이어진 종결부호(!!, !?)는 함께 한 칸이다.

    줄바꿈은 버리고, 띄어쓰기는 " " 한 칸으로 남긴다(연속 공백은 하나, 앞뒤 공백은 버림).
    " " 칸은 그리지 않고 vertical_line_offsets가 반 칸 간격으로 둔다.
    """
    # 세로쓰기 말줄임표는 글자 간격 제어를 위해 period 3개 단위로 펼친다.
    text = expand_vertical_ellipsis_to_periods(text)
    # U+2015 HORIZONTAL BAR → U+2014 EM DASH (폰트에서 h=0으로 보이지 않음)
    text = text.replace("―", "—")
    text = re.sub(r"[—-]{2,}", "｜", text)
    # 모양이 같은 괘선(─)·장음(ー) 등이 이어져도 한 선으로 잇는다. 칸 수를 그대로 두어 글자 크기가 바뀌지 않게 하고,
    # 이어진 「｜」는 그릴 때 한 선이 된다.
    text = re.sub(r"[–‒－ー─━]{2,}", lambda run: "｜" * len(run.group()), text)
    # !! · !? 같은 종결부호 조합은 한 칸에 나란히 둔다(일본어 세로쓰기와 같은 모양).
    text = re.sub(r"\s+", " ", text.replace("\r", "").replace("\n", "")).strip()
    chars: list[str] = []
    for part in _VERTICAL_MARK_RUN_RE.split(text):
        if len(part) >= 2 and _VERTICAL_MARK_RUN_RE.fullmatch(part):
            # 전각 부호를 그대로 붙이면 두 칸 너비가 되므로 반각으로 바꿔 한 칸에 넣는다.
            chars.append(part.replace("！", "!").replace("？", "?"))
        else:
            chars.extend(part)
    return chars


def join_vertical_marks(units: list[str]) -> list[str]:
    """줄이 갈려 따로 들어온 종결부호를 모아 한 칸에 나란히 놓을 단위로 다시 묶는다(「!」「!」 → 「!!」)."""
    joined: list[str] = []
    run = ""
    for unit in [*units, None]:
        if unit is not None and re.fullmatch(r"[!！?？]+", unit.strip()):
            run += unit.strip()
            continue
        if run:
            joined.extend(vertical_units(run))
            run = ""
        if unit is not None:
            joined.append(unit)
    return joined


# 예전 세로쓰기 저장 형식(글자마다 한 줄)의 줄: 한 글자, 또는 점·종결부호만 있는 줄.
_LEGACY_VERTICAL_ROW_RE = re.compile(r"[.．・…‥·!?！？]+")
# 여러 열 세로쓰기의 열 사이 간격(글자 크기 대비)
VERTICAL_COLUMN_GAP_RATIO = 0.3


def vertical_text_columns(text: str) -> list[list[str]] | None:
    """세로쓰기 글을 열로 나눈다. 줄 하나가 열 하나이고, 화면에서는 첫 줄이 가장 오른쪽 열이다.
    점·종결부호만 있는 줄은 새 열이 아니라 앞 열에 이어 붙인다.

    모든 줄이 한 글자(또는 점·종결부호)인 예전 형식은 한 열로 보고 None을 돌려준다.
    """
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if len(lines) < 2:
        return None
    if all(len(re.sub(r"\s+", "", line)) <= 1 or _LEGACY_VERTICAL_ROW_RE.fullmatch(re.sub(r"\s+", "", line)) for line in lines):
        return None
    columns: list[list[str]] = []
    for line in lines:
        units = vertical_units(line)
        if not units:
            continue
        # 점·종결부호만 있는 줄은 앞 열의 끝에 붙인다(「죽어도/싫어/./././!」가 열 6개가 되지 않게).
        if columns and _LEGACY_VERTICAL_ROW_RE.fullmatch(re.sub(r"\s+", "", line)):
            columns[-1] = join_vertical_marks(columns[-1] + units)
        else:
            columns.append(units)
    return columns if len(columns) >= 2 else None


def _vertical_columns_metrics(draw: ImageDraw.ImageDraw, columns: list[list[str]], font_path: Path, font_size: int):
    font = load_font(font_path, int(font_size))
    units = [unit for column in columns for unit in column]
    widths = [text_size(draw, font, unit)[0] for unit in units]
    heights = [text_size(draw, font, unit)[1] for unit in units]
    line_height = max(int(round(font_size * 1.05)), max(heights, default=font_size))
    col_w = max(widths, default=font_size)
    gap = int(round(font_size * VERTICAL_COLUMN_GAP_RATIO))
    max_unit_h = max(heights, default=font_size)
    col_offsets = [vertical_line_offsets(column, line_height, font_size, draw, font) for column in columns]
    col_heights = [int(round((offsets[-1] if offsets else 0) + max_unit_h)) for offsets in col_offsets]
    total_w = len(columns) * col_w + (len(columns) - 1) * gap
    return line_height, col_w, gap, col_offsets, col_heights, total_w


def vertical_columns_layout(
    draw: ImageDraw.ImageDraw,
    columns: list[list[str]],
    inner: tuple[int, int, int, int],
    font_path: Path,
    font_size: int | None = None,
    max_font_size: int | None = None,
) -> Layout:
    """여러 열 세로쓰기 레이아웃. font_size가 있으면 그 크기 그대로, 없으면 inner에 들어가는 가장 큰 크기."""
    _, _, inner_w, inner_h = inner

    def build(size: int) -> Layout:
        line_height, _col_w, _gap, _offsets, col_heights, total_w = _vertical_columns_metrics(draw, columns, font_path, size)
        return Layout(
            font_size=size,
            lines=[unit for column in columns for unit in column],
            inner_rect=tuple(int(v) for v in inner),
            line_height=line_height,
            measured_width=int(total_w),
            measured_height=max(col_heights, default=size),
            target_lines=sum(len(column) for column in columns),
            columns=[len(column) for column in columns],
        )

    if font_size:
        return build(max(MIN_FIT_FONT_SIZE, int(font_size)))
    start = max(MIN_FIT_FONT_SIZE, int(max_font_size) if max_font_size else scaled_px(72))
    for size in range(start, MIN_FIT_FONT_SIZE - 1, -1):
        layout = build(size)
        if layout.measured_width <= inner_w and layout.measured_height <= inner_h:
            return layout
    return build(MIN_FIT_FONT_SIZE)


def layout_columns(layout: Layout) -> list[list[str]] | None:
    """Layout.columns(열마다 글자 수)로 펼친 글자를 다시 열로 묶는다."""
    if not layout.columns or len(layout.columns) < 2:
        return None
    columns: list[list[str]] = []
    start = 0
    for count in layout.columns:
        columns.append(layout.lines[start:start + count])
        start += count
    return columns


def _try_vertical_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: list[int],
    image_size: tuple[int, int],
    font_path: Path,
    is_unboxed: bool = False,
    is_split_rect: bool = False,
    max_font_size: int | None = None,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
    allow_overflow: bool = False,
) -> Layout | None:
    """세로쓰기 레이아웃 — 글자 하나씩 한 줄로 쌓아 올림.

    allow_overflow: 최소 크기로도 inner에 안 들어가면 None 대신 최소 크기 세로 레이아웃을 돌려준다
    (사용자가 세로쓰기를 직접 골랐을 때 가로로 몰래 돌아가지 않게, 2026-12-06 3권 00011 R6).

    - 폰트 크기는 inner_w 기준으로 결정 (bbox height 채우기 시도 안 함)
    - 말줄임표(…/...)는 앞 글자에 붙이지 않고 별도 항목으로 분리
    - max_font_size: 페이지 밴드 상한 (+leeway 적용 후 전달) — loop 시작점을 제한해
      font_size와 line_height를 항상 일관되게 유지 (cap 후 line_height 불일치 방지)
    """
    inner = inner_rect_for(bbox, image_size, is_unboxed=is_unboxed, is_split_rect=is_split_rect, split_order=split_order, mask_centroid=mask_centroid, round_score=round_score)
    _, _, inner_w, inner_h = inner

    if is_dot_ellipsis_only_text(text):
        lines = dot_ellipsis_vertical_lines(text)
        max_font = max_font_size if max_font_size is not None else scaled_px(72)
        font_start = max(MIN_FIT_FONT_SIZE, min(int(inner_w * 0.90), max_font))
        for font_size in range(font_start, MIN_FIT_FONT_SIZE - 1, -1):
            font = load_font(font_path, int(font_size))
            widths = [text_size(draw, font, line)[0] for line in lines]
            heights = [text_size(draw, font, line)[1] for line in lines]
            line_height = max(int(round(font_size * 1.14)), max(heights, default=font_size))
            offsets = vertical_line_offsets(lines, line_height, font_size, draw, font)
            measured_height = (offsets[-1] if offsets else 0.0) + max(heights, default=font_size)
            measured_width = max(widths, default=0)
            if measured_width <= allowed_line_width(inner_w, inner_h, is_unboxed) and measured_height <= inner_h:
                return Layout(
                    font_size=font_size,
                    lines=lines,
                    inner_rect=inner,
                    line_height=line_height,
                    measured_width=measured_width,
                    measured_height=int(round(measured_height)),
                    target_lines=len(lines),
                )
        return None

    chars = vertical_units(text)
    if not chars:
        return None

    # 폰트 시작값: inner_w 의 90% 이하, max_font_size 상한 모두 적용
    _width_cap = int(inner_w * 0.90)
    _max_cap = max_font_size if max_font_size is not None else scaled_px(72)
    font_start = max(MIN_FIT_FONT_SIZE, min(_width_cap, _max_cap))
    for font_size in range(font_start, MIN_FIT_FONT_SIZE - 1, -1):
        font = load_font(font_path, int(font_size))
        char_widths = [text_size(draw, font, c)[0] for c in chars]
        char_heights = [text_size(draw, font, c)[1] for c in chars]
        # 세로쓰기 글자 간격은 일반 폰트 ascender/descender 여유를 포함해 안정적으로 둔다.
        line_height = max(int(round(font_size * 1.05)), max(char_heights))
        offsets = vertical_line_offsets(chars, line_height, font_size, draw, font)
        total_h = int(round((offsets[-1] if offsets else 0) + max(char_heights, default=font_size)))
        max_w = max(char_widths)
        candidate = Layout(
            font_size=font_size,
            lines=chars,
            inner_rect=inner,
            line_height=line_height,
            measured_width=max_w,
            measured_height=total_h,
            target_lines=len(chars),
        )
        if max_w <= inner_w and total_h <= inner_h:
            return candidate
    return candidate if allow_overflow else None


def _try_fixed_lines_layout(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    bbox: list[int],
    image_size: tuple[int, int],
    font_path: Path,
    min_font_size: int | None = None,
    max_font_size: int | None = None,
    is_unboxed: bool = False,
    is_split_rect: bool = False,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
    allow_overflow: bool = False,
) -> Layout | None:
    """이미 정한 짧은 줄 묶음을 다시 합치지 않고 fit만 평가한다."""
    if min_font_size is None:
        min_font_size = scaled_px(20)
    if not lines:
        return None
    inner = inner_rect_for(bbox, image_size, is_unboxed=is_unboxed, is_split_rect=is_split_rect, split_order=split_order, mask_centroid=mask_centroid, round_score=round_score)
    _, _, inner_w, inner_h = inner
    line_w_limit = allowed_line_width(inner_w, inner_h, is_unboxed)
    font_start = max(MIN_FIT_FONT_SIZE, max_font_size if max_font_size is not None else scaled_px(56))
    font_floor = min(min_font_size, font_start)
    smallest: Layout | None = None
    for font_size in range(font_start, font_floor - 1, -1):
        font = load_font(font_path, int(font_size))
        line_widths = [text_size(draw, font, line, vertical_dot_run=False)[0] for line in lines]
        line_heights = [text_size(draw, font, line, vertical_dot_run=False)[1] for line in lines]
        line_height = max(int(round(font_size * 1.14)), max(line_heights, default=font_size))
        measured_height = line_height * max(0, len(lines) - 1) + max(line_heights, default=font_size)
        measured_width = max(line_widths, default=0)
        smallest = Layout(
            font_size=font_size,
            lines=lines,
            inner_rect=inner,
            line_height=line_height,
            measured_width=measured_width,
            measured_height=measured_height,
            target_lines=len(lines),
        )
        if measured_width <= line_w_limit and measured_height <= inner_h:
            return smallest
    return smallest if allow_overflow else None


def _manual_explicit_lines_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: list[int],
    image_size: tuple[int, int],
    font_path: Path,
    max_font_size: int | None = None,
    is_unboxed: bool = False,
    is_split_rect: bool = False,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
) -> Layout | None:
    explicit_lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if len(explicit_lines) <= 1:
        return None
    return _try_fixed_lines_layout(
        draw,
        explicit_lines,
        bbox,
        image_size,
        font_path,
        min_font_size=10,
        max_font_size=max_font_size,
        is_unboxed=is_unboxed,
        is_split_rect=is_split_rect,
        split_order=split_order,
        mask_centroid=mask_centroid,
        round_score=round_score,
        allow_overflow=True,
    )


def _try_overlong_vertical_ellipsis_chunk_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: list[int],
    image_size: tuple[int, int],
    font_path: Path,
    vertical_layout: Layout,
    min_font_size: int | None = None,
    max_font_size: int | None = None,
    is_unboxed: bool = False,
    is_split_rect: bool = False,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
) -> Layout | None:
    """세로 1열이 말줄임표 때문에 꽉 찰 때 짧은 구절 2줄 후보를 시도한다."""
    if min_font_size is None:
        min_font_size = scaled_px(20)
    _, _, _inner_w, inner_h = vertical_layout.inner_rect
    if len(vertical_layout.lines) < 9:
        return None
    if vertical_layout.measured_height / max(1, inner_h) < 0.82:
        return None

    chunk_lines = split_overlong_vertical_ellipsis_text(text)
    if len(chunk_lines) < 2:
        return None

    candidate = _try_fixed_lines_layout(
        draw,
        chunk_lines,
        bbox,
        image_size,
        font_path,
        min_font_size=min(MIN_FIT_FONT_SIZE, min_font_size),
        max_font_size=max_font_size,
        is_unboxed=is_unboxed,
        is_split_rect=is_split_rect,
        split_order=split_order,
        mask_centroid=mask_centroid,
        round_score=round_score,
    )
    if candidate is None:
        return None
    if candidate.font_size < vertical_layout.font_size:
        return None
    if candidate.measured_height > vertical_layout.measured_height * 0.72:
        return None
    return candidate


# 낱말을 온전히 둔 글자가 상한의 이 비율보다 작고, 나누면 이 배수 이상 커질 때만 낱말을 줄 중간에서 나눈다
WORD_SPLIT_FONT_RATIO = 0.7
WORD_SPLIT_GAIN = 1.3
# 폭이 모자라 글자가 작아졌을 때, 말줄임표를 다음 줄로 내려 이 배수 이상 커지면 내린다
ELLIPSIS_LINE_GAIN = 1.1


def _choose_layout_raw(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: list[int],
    image_size: tuple[int, int],
    font_path: Path,
    min_font_size: int | None = None,
    max_font_size: int | None = None,
    is_unboxed: bool = False,
    is_split_rect: bool = False,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
    source_min_lines: int = 0,
    preserve_explicit_lines: bool = False,
    prefer_explicit_lines_when_reasonable: bool = False,
    allow_overestimated_font_size: bool = False,
) -> Layout:
    """세로쓰기 보정 없이 순수 가로쓰기 레이아웃만 결정."""
    if min_font_size is None:
        min_font_size = scaled_px(20)
    # 정규화 전에 명시적 줄바꿈 수 저장 (Gemini가 넣은 \n을 target_lines 하한으로 활용)
    raw_text = text
    explicit_min_lines = text.strip().count("\n") + 1
    if preserve_explicit_lines and explicit_min_lines > 1:
        fixed = _manual_explicit_lines_layout(
            draw,
            text,
            bbox,
            image_size,
            font_path,
            max_font_size=max_font_size,
            is_unboxed=is_unboxed,
            is_split_rect=is_split_rect,
            split_order=split_order,
            mask_centroid=mask_centroid,
            round_score=round_score,
        )
        if fixed is not None:
            return fixed
    text = re.sub(r"\s+", " ", text.strip())
    # U+2015 HORIZONTAL BAR → U+2014 EM DASH
    # Freesentation 폰트에서 U+2015는 h=0 (0px 높이)이라 사실상 보이지 않음
    text = text.replace("―", "—")
    inner = inner_rect_for(bbox, image_size, is_unboxed=is_unboxed, is_split_rect=is_split_rect, split_order=split_order, mask_centroid=mask_centroid, round_score=round_score)
    _, _, inner_w, inner_h = inner
    line_w_limit = allowed_line_width(inner_w, inner_h, is_unboxed)
    source_min_lines = source_min_lines if 2 <= source_min_lines <= 3 else 0
    target_lines = max(estimate_target_lines(text, inner_w, inner_h), explicit_min_lines, source_min_lines)
    tokens = tokenize(text)

    estimated_max = int(clamp(math.sqrt(inner_w * inner_h / weighted_len(text)) * 0.68 + 16, 24, 56))
    if max_font_size is not None and allow_overestimated_font_size:
        max_size = max_font_size
    else:
        max_size = min(estimated_max, max_font_size) if max_font_size is not None else estimated_max
    min_size = min(min_font_size, max_size)

    def find_layout(
        candidate_tokens: list[str],
        search_min_size: int = min_size,
        max_size_override: int | None = None,
        min_line_count_override: int | None = None,
        line_target: int = target_lines,
        accept: Callable[[list[str]], bool] | None = None,
    ) -> tuple[Layout | None, Layout | None]:
        _max = max_size_override if max_size_override is not None else max_size
        best_overflow: Layout | None = None
        for font_size in range(_max, search_min_size - 1, -1):
            font = load_font(font_path, int(font_size))
            lines = wrap_tokens(
                draw,
                font,
                candidate_tokens,
                inner_w,
                line_target,
                min_line_count_override,
                max_line_w=line_w_limit,
            )
            if lines is None or (accept is not None and not accept(lines)):
                continue

            line_widths = [text_size(draw, font, line, vertical_dot_run=False)[0] for line in lines]
            line_heights = [text_size(draw, font, line, vertical_dot_run=False)[1] for line in lines]
            line_height = max(int(round(font_size * 1.14)), max(line_heights, default=font_size))
            measured_height = line_height * max(0, len(lines) - 1) + max(line_heights, default=font_size)
            measured_width = max(line_widths, default=0)

            layout = Layout(
                font_size=font_size,
                lines=lines,
                inner_rect=inner,
                line_height=line_height,
                measured_width=measured_width,
                measured_height=measured_height,
                target_lines=target_lines,
            )
            if measured_width <= line_w_limit and measured_height <= inner_h:
                if has_bad_line_break(lines):
                    continue
                return layout, best_overflow
            if best_overflow is None or measured_height < best_overflow.measured_height:
                best_overflow = layout
        return None, best_overflow

    def find_ellipsis_line_layout(base: Layout | None) -> Layout | None:
        """말줄임표만 다음 줄로 내린 배치. 폭이 모자라 작아졌던 글자가 충분히 커질 때만 돌려준다."""
        split_tokens = split_trailing_ellipsis_tokens(tokens)
        if len(split_tokens) == len(tokens) or (base is not None and base.font_size >= max_size):
            return None
        if len(tokens) <= 2 and re.match(r"\.{2,}|…", tokens[0]):
            return None  # 「……있을……」처럼 앞뒤가 모두 말줄임표인 짧은 말은 세로쓰기 판단에 맡긴다

        def accept(lines: list[str]) -> bool:
            # 내린 말줄임표 뒤에 다음 말이 이어 붙은 줄(「…… 오늘은」)은 쓰지 않는다
            tails = [line for line in lines[1:] if re.match(r"\.{2,}|…", line)]
            return bool(tails) and all(re.fullmatch(ELLIPSIS_TAIL, line) for line in tails)

        candidate, _ = find_layout(
            split_tokens,
            min_line_count_override=source_min_lines or 2,
            line_target=target_lines + 1,
            accept=accept,
        )
        if candidate is None or (base is not None and candidate.font_size < base.font_size * ELLIPSIS_LINE_GAIN):
            return None
        return candidate

    layout: Layout | None = None
    best_overflow: Layout | None = None
    if source_min_lines:
        # 일반 토큰 우선 — explode_long_tokens는 한국어 단어를 글자 단위로 분해해
        # "그렇다면" → "그렇 / 다면대략" 같은 괴상한 줄바꿈을 유발하므로 fallback으로만 사용
        layout, best_overflow = find_layout(tokens, min_line_count_override=source_min_lines)
        if layout is None:
            layout, best_overflow = find_layout(
                explode_long_tokens(tokens),
                min_line_count_override=source_min_lines,
            )
    if layout is None:
        layout, best_overflow = find_layout(tokens, min_line_count_override=source_min_lines or None)
    if layout is not None:
        aspect = inner_h / max(inner_w, 1)
        if prefer_explicit_lines_when_reasonable and not preserve_explicit_lines and explicit_min_lines > 1:
            explicit_layout = _manual_explicit_lines_layout(
                draw,
                raw_text,
                bbox,
                image_size,
                font_path,
                max_font_size=max_font_size,
                is_unboxed=is_unboxed,
                is_split_rect=is_split_rect,
                split_order=split_order,
                mask_centroid=mask_centroid,
                round_score=round_score,
            )
            if (
                explicit_layout is not None
                and explicit_layout.measured_height <= inner_h
                and explicit_layout.font_size >= max(MIN_FIT_FONT_SIZE, int(layout.font_size * 0.45))
            ):
                return explicit_layout
        ellipsis_line_layout = find_ellipsis_line_layout(layout)
        if ellipsis_line_layout is not None:
            return ellipsis_line_layout
        # 낱말을 온전히 둔 배치가 있으면 그대로 쓴다. 글자가 아주 작아질 때만 낱말을 나눈 배치와 견준다
        if layout.font_size < max_size * WORD_SPLIT_FONT_RATIO:
            split_layout, _ = find_layout(explode_long_tokens(tokens))
            if split_layout is not None and split_layout.font_size >= layout.font_size * WORD_SPLIT_GAIN:
                return split_layout
        exploded_tokens = tokens
        ellipsis_tokens = split_trailing_ellipsis_tokens(tokens)
        exploded_ellipsis_tokens = ellipsis_tokens
        if aspect >= 1.4 and has_ellipsis(text) and len(ellipsis_tokens) > len(tokens):
            ellipsis_layout, _ = find_layout(
                exploded_ellipsis_tokens,
                min_line_count_override=max(source_min_lines + 1, min(target_lines, len(exploded_ellipsis_tokens))),
            )
            if (
                ellipsis_layout is not None
                and len(ellipsis_layout.lines) > len(layout.lines)
                and re.fullmatch(r"\.{2,}|…+", ellipsis_layout.lines[-1].strip())
                and ellipsis_layout.font_size >= layout.font_size - 3
            ):
                return ellipsis_layout
        if len(layout.lines) < target_lines and len(exploded_tokens) > len(tokens):
            strict_exploded_layout, _ = find_layout(
                exploded_tokens,
                min_line_count_override=target_lines,
            )
            if (
                strict_exploded_layout is not None
                and len(strict_exploded_layout.lines) > len(layout.lines)
                and not has_awkward_short_line(strict_exploded_layout.lines)
                and strict_exploded_layout.font_size >= layout.font_size - 2
            ):
                return strict_exploded_layout
        if has_awkward_short_line(layout.lines) and len(exploded_tokens) > len(tokens):
            strict_exploded_layout, _ = find_layout(
                exploded_tokens,
                min_line_count_override=target_lines,
            )
            if (
                strict_exploded_layout is not None
                and not has_awkward_short_line(strict_exploded_layout.lines)
                and strict_exploded_layout.font_size >= layout.font_size - 2
            ):
                return strict_exploded_layout
            exploded_layout, _ = find_layout(exploded_tokens)
            if (
                exploded_layout is not None
                and not has_awkward_short_line(exploded_layout.lines)
                and exploded_layout.font_size >= layout.font_size - 2
            ):
                return exploded_layout
        if len(exploded_tokens) > len(tokens):
            strict_exploded_layout, _ = find_layout(
                exploded_tokens,
                min_line_count_override=target_lines,
            )
            if (
                strict_exploded_layout is not None
                and should_prefer_layout_by_quality(strict_exploded_layout, layout, target_lines, aspect)
            ):
                return strict_exploded_layout
            exploded_layout, _ = find_layout(exploded_tokens)
            if (
                exploded_layout is not None
                and should_prefer_layout_by_quality(exploded_layout, layout, target_lines, aspect)
            ):
                return exploded_layout
            if lines_have_unsplit_particle_compound(layout.lines) and layout.font_size > MIN_FIT_FONT_SIZE:
                smaller_exploded_layout, _ = find_layout(
                    exploded_tokens,
                    search_min_size=max(MIN_FIT_FONT_SIZE, layout.font_size - 2),
                    max_size_override=layout.font_size - 1,
                    min_line_count_override=target_lines,
                )
                if (
                    smaller_exploded_layout is not None
                    and should_prefer_layout_by_quality(smaller_exploded_layout, layout, target_lines, aspect)
                ):
                    return smaller_exploded_layout
        if aspect >= 1.25 and 4.5 <= weighted_len(text) <= 8 and len(exploded_tokens) > len(tokens):
            exploded_layout, _ = find_layout(exploded_tokens)
            if exploded_layout is not None and len(exploded_layout.lines) > len(layout.lines):
                return exploded_layout
        if aspect >= 2.0 and layout.font_size <= 22:
            exploded_layout, _ = find_layout(exploded_tokens)
            if (
                exploded_layout is not None
                and exploded_layout.font_size >= layout.font_size + 4
                and len(exploded_layout.lines) > len(layout.lines)
            ):
                return exploded_layout

        # ── 66% 줄 채움률 강제 보정 ──────────────────────────────────────────
        # actual_lines / target_lines < 0.66 이고 target_lines >= 3인 경우:
        # exploded 토큰 + 폰트 상한 70%로 재시도해 버블을 더 꽉 채움.
        if target_lines >= 3 and len(layout.lines) / target_lines < 0.66:
            reduced_max = max(MIN_FIT_FONT_SIZE, int(max_size * 0.70))
            aggressive_tokens = tokens
            min_aggressive_lines = None
            if aspect >= 2.0 and is_unboxed:
                min_aggressive_lines = min(target_lines, len(aggressive_tokens))
            aggressive_layout, _ = find_layout(
                aggressive_tokens,
                max_size_override=reduced_max,
                min_line_count_override=min_aggressive_lines,
            )
            if (
                aggressive_layout is not None
                and len(aggressive_layout.lines) > len(layout.lines)
                and len(aggressive_layout.lines) / target_lines >= 0.50  # 최소 50%는 만족
            ):
                return aggressive_layout

        if aspect >= 2.0 and target_lines >= 4 and len(layout.lines) < target_lines:
            strict_layout, _ = find_layout(
                tokens,
                min_line_count_override=target_lines,
            )
            if strict_layout is not None and len(strict_layout.lines) > len(layout.lines):
                return strict_layout

        return layout

    ellipsis_line_layout = find_ellipsis_line_layout(None)
    if ellipsis_line_layout is not None:
        # 줄 수를 줄이면 말줄임표를 붙인 채로도 비슷한 크기로 들어가는 글은 그쪽을 쓴다
        whole_layout, _ = find_layout(tokens, min_line_count_override=2)
        if whole_layout is not None and ellipsis_line_layout.font_size < whole_layout.font_size * ELLIPSIS_LINE_GAIN:
            return whole_layout
        return ellipsis_line_layout

    if min_size > MIN_FIT_FONT_SIZE:
        natural_small_layout, natural_small_overflow = find_layout(tokens, MIN_FIT_FONT_SIZE)
        if natural_small_layout is not None:
            aspect = inner_h / max(inner_w, 1)
            if aspect >= 2.0 and natural_small_layout.font_size <= 22:
                exploded_small_layout, _ = find_layout(explode_long_tokens(tokens), MIN_FIT_FONT_SIZE)
                if (
                    exploded_small_layout is not None
                    and exploded_small_layout.font_size >= natural_small_layout.font_size + 4
                    and len(exploded_small_layout.lines) > len(natural_small_layout.lines)
                ):
                    return exploded_small_layout
            return natural_small_layout
        if best_overflow is None:
            best_overflow = natural_small_overflow

    exploded_layout, exploded_overflow = find_layout(explode_long_tokens(tokens))
    if exploded_layout is not None:
        return exploded_layout

    if min_size > MIN_FIT_FONT_SIZE:
        exploded_small_layout, exploded_small_overflow = find_layout(explode_long_tokens(tokens), MIN_FIT_FONT_SIZE)
        if exploded_small_layout is not None:
            return exploded_small_layout
        if exploded_overflow is None:
            exploded_overflow = exploded_small_overflow

    relaxed_layout, relaxed_overflow = find_layout(
        tokens,
        MIN_FIT_FONT_SIZE,
        min_line_count_override=min(3, max(2, target_lines // 2)),
    )
    if relaxed_layout is not None and len(relaxed_layout.lines) > 1:
        return relaxed_layout
    # 최소 글자 크기에서도 들어가는 줄바꿈이 없으면 한 줄로 넘치게 두지 않고,
    # LLM이 넣은 줄바꿈을 그대로 믿고 글자 크기를 더 줄여 말풍선 안에 맞춘다.
    if explicit_min_lines > 1:
        explicit_layout = _manual_explicit_lines_layout(
            draw,
            raw_text,
            bbox,
            image_size,
            font_path,
            max_font_size=max_font_size,
            is_unboxed=is_unboxed,
            is_split_rect=is_split_rect,
            split_order=split_order,
            mask_centroid=mask_centroid,
            round_score=round_score,
        )
        if explicit_layout is not None:
            return explicit_layout
    if best_overflow is not None:
        return best_overflow
    if exploded_overflow is not None:
        return exploded_overflow

    font_size = MIN_FIT_FONT_SIZE if min_size > MIN_FIT_FONT_SIZE else min_size
    font = load_font(font_path, int(font_size))
    return Layout(
        font_size=font_size,
        lines=[text],
        inner_rect=inner,
        line_height=int(round(font_size * 1.14)),
        measured_width=text_size(draw, font, text, vertical_dot_run=False)[0],
        measured_height=text_size(draw, font, text, vertical_dot_run=False)[1],
        target_lines=target_lines,
    )


def choose_layout(
    draw: ImageDraw.ImageDraw,
    text: str,
    bbox: list[int],
    image_size: tuple[int, int],
    font_path: Path,
    min_font_size: int | None = None,
    max_font_size: int | None = None,
    is_unboxed: bool = False,
    src_line_count: int = 0,
    is_split_rect: bool = False,
    split_order: int = -1,
    mask_centroid: list[int] | None = None,
    round_score: float = -1.0,
    force_vertical_short_interjection: bool = False,
    force_vertical_title_layout: bool = False,
    force_vertical_layout: bool = False,
    force_horizontal_layout: bool = False,
    strict_max_font_size: bool = False,
    preserve_explicit_lines: bool = False,
    prefer_explicit_lines_when_reasonable: bool = False,
    allow_overestimated_font_size: bool = False,
) -> Layout:
    """레이아웃 결정 — 조건 충족 시 세로쓰기로 자동 전환.

    세로 전환 조건: 원본 1줄(src_line_count==1) + aspect >= 2.0 + 짧은 텍스트(weighted_len <= 6)
    조건 충족 시 폰트 크기 비교 없이 세로쓰기 사용, 페이지 밴드 max로 캡.
    """
    if min_font_size is None:
        min_font_size = scaled_px(20)
    layout = _choose_layout_raw(
        draw, text, bbox, image_size, font_path,
        min_font_size, max_font_size, is_unboxed, is_split_rect, split_order, mask_centroid,
        round_score=round_score,
        source_min_lines=src_line_count,
        preserve_explicit_lines=preserve_explicit_lines,
        prefer_explicit_lines_when_reasonable=prefer_explicit_lines_when_reasonable,
        allow_overestimated_font_size=allow_overestimated_font_size,
    )
    if preserve_explicit_lines and text.strip().count("\n") > 0:
        return layout

    # 세로쓰기 폴백 — bbox 기준 aspect/wlen 재계산
    inner = inner_rect_for(bbox, image_size, is_unboxed=is_unboxed, is_split_rect=is_split_rect, split_order=split_order, mask_centroid=mask_centroid, round_score=round_score)
    _, _, inner_w, inner_h = inner
    aspect = inner_h / max(inner_w, 1)
    wlen = weighted_len(re.sub(r"\s+", " ", text.strip()))
    if force_horizontal_layout:
        return layout

    if force_vertical_layout:
        v_max = vertical_cap_for(max_font_size, is_unboxed, strict_max_font_size)
        # 세로쓰기를 직접 골랐으면 상자에 다 안 들어가도 세로로 둔다(가로로 돌아가면 고른 방향이 무시된 것처럼 보인다).
        vertical = _try_vertical_layout(
            draw, text, bbox, image_size, font_path, is_unboxed, is_split_rect,
            v_max, split_order, mask_centroid,
            round_score=round_score,
            allow_overflow=True,
        )
        if vertical:
            return vertical

    if force_vertical_title_layout and aspect >= 1.35 and wlen <= 12:
        vertical = _try_vertical_layout(
            draw, text, bbox, image_size, font_path, is_unboxed, is_split_rect,
            vertical_cap_for(max_font_size, is_unboxed, strict_max_font_size) if max_font_size is not None else scaled_px(88),
            split_order, mask_centroid,
            round_score=round_score,
        )
        if vertical:
            horizontal_height_usage = layout.measured_height / max(1, layout.inner_rect[3])
            vertical_height_usage = vertical.measured_height / max(1, vertical.inner_rect[3])
            if vertical_height_usage >= 0.65 and vertical_height_usage >= horizontal_height_usage * 1.6:
                return vertical

    ellipsis_vertical_hint = (
        src_line_count == 1
        and has_ellipsis(text)
        and aspect >= 1.45
        and text_weight_without_ellipsis(text) <= 6
    )
    if src_line_count == 1 and aspect >= 2.2 and 6 < wlen <= 12 and len(layout.lines) == 1 and layout.target_lines >= 3:
        chunks = chunk_korean_text(text)
        if len(chunks) >= 3:
            chunk_max = vertical_cap_for(max_font_size, is_unboxed, strict_max_font_size)
            chunked_layout = _try_fixed_lines_layout(
                draw,
                chunks,
                bbox,
                image_size,
                font_path,
                min_font_size=min_font_size,
                max_font_size=chunk_max,
                is_unboxed=is_unboxed,
                is_split_rect=is_split_rect,
                split_order=split_order,
                mask_centroid=mask_centroid,
                round_score=round_score,
            )
            if (
                chunked_layout is not None
                and len(chunked_layout.lines) > 1
                and chunked_layout.font_size >= layout.font_size - 1
                and chunked_layout.measured_height <= chunked_layout.inner_rect[3]
            ):
                return chunked_layout

    if src_line_count == 1 and ((aspect >= 2.0 and wlen <= 6) or ellipsis_vertical_hint or force_vertical_short_interjection):
        # 페이지 밴드 cap에 +8 leeway 적용 후 _try_vertical_layout에 전달
        # → font_size와 line_height가 항상 동일한 크기 기준으로 결정됨
        v_max = vertical_cap_for(max_font_size, is_unboxed, strict_max_font_size)
        vertical = _try_vertical_layout(
            draw, text, bbox, image_size, font_path, is_unboxed, is_split_rect, v_max, split_order, mask_centroid,
            round_score=round_score,
        )
        if vertical:
            chunked = _try_overlong_vertical_ellipsis_chunk_layout(
                draw,
                text,
                bbox,
                image_size,
                font_path,
                vertical,
                min_font_size=min_font_size,
                max_font_size=v_max,
                is_unboxed=is_unboxed,
                is_split_rect=is_split_rect,
                split_order=split_order,
                mask_centroid=mask_centroid,
                round_score=round_score,
            )
            if chunked:
                return chunked
            return vertical

    # 줄을 따로 둔 말줄임표는 줄 수에서 뺀다. 넣으면 말줄임표를 내렸다는 이유로 세로쓰기 대상에서 빠진다.
    word_line_count = sum(1 for line in layout.lines if not re.fullmatch(ELLIPSIS_TAIL, line.strip())) or len(layout.lines)
    height_usage = layout.measured_height * word_line_count / max(1, len(layout.lines)) / max(1, layout.inner_rect[3])
    # 추가 세로쓰기 fallback: wlen이 6을 초과하지만 가로/explode로도 폰트가 작거나
    # 세로 safe rect 높이를 거의 쓰지 못하는 경우.
    if (
        src_line_count <= 1
        and aspect >= 2.0
        and wlen <= 10
        and (
            layout.font_size <= MIN_FIT_FONT_SIZE + 2
            or (word_line_count <= 2 and height_usage <= 0.42)
        )
    ):
        v_max = vertical_cap_for(max_font_size, is_unboxed, strict_max_font_size)
        vertical = _try_vertical_layout(
            draw, text, bbox, image_size, font_path, is_unboxed, is_split_rect, v_max, split_order, mask_centroid,
            round_score=round_score,
        )
        if vertical and vertical.font_size > layout.font_size:
            chunked = _try_overlong_vertical_ellipsis_chunk_layout(
                draw,
                text,
                bbox,
                image_size,
                font_path,
                vertical,
                min_font_size=min_font_size,
                max_font_size=v_max,
                is_unboxed=is_unboxed,
                is_split_rect=is_split_rect,
                split_order=split_order,
                mask_centroid=mask_centroid,
                round_score=round_score,
            )
            if chunked:
                return chunked
            return vertical

    return layout


def _char_jitter_scale(ch: str, index: int, jitter: float) -> float:
    """글자 크기 변주 배율을 결정적으로 계산한다(재렌더해도 같은 모양 유지)."""
    if jitter <= 0.0 or not ch or ch.isspace() or ch in ".,·…!?~-—―()[]「」『』":
        return 1.0
    import hashlib
    h = hashlib.md5(f"{index}:{ch}".encode("utf-8")).digest()[0]
    sign = -1.0 if (index % 2 == 0) else 1.0
    mag = 0.45 + 0.55 * (h / 255.0)
    return max(0.65, min(1.35, 1.0 + sign * mag * jitter))


def _draw_jittered_tracked_text(
    draw: ImageDraw.ImageDraw,
    position: tuple[float, float],
    text: str,
    font_path: Path,
    base_font_size: int,
    font_weight: int | None,
    fill: tuple[int, int, int],
    stroke_width: int = 0,
    stroke_fill: tuple[int, int, int] | None = None,
    vertical_dot_run: bool = True,
    char_size_jitter: float = 0.0,
    char_index_offset: int = 0,
    tracking_scale: float = 1.0,
) -> None:
    """char_size_jitter > 0일 때 글자마다 크기를 살짝씩 변주해 그린다."""
    base_font = load_font(font_path, max(8, int(round(base_font_size))), font_weight)
    if char_size_jitter <= 0.0:
        draw_tracked_text(
            draw,
            position,
            text,
            base_font,
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
            vertical_dot_run=vertical_dot_run,
        )
        return
    if vertical_dot_run and (
        is_dot_ellipsis_only_text(text)
        or is_synthetic_vertical_ellipsis(text)
        or is_synthetic_vertical_dot(text)
        or is_vertical_rotated_glyph(text)
    ):
        draw_tracked_text(
            draw,
            position,
            text,
            base_font,
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
            vertical_dot_run=vertical_dot_run,
        )
        return

    if has_dot_ellipsis_run(text):
        text = normalize_inline_dot_ellipsis(text)
    tracking = int(round(tracking_for_font(base_font) * tracking_scale))
    x0, y0 = position
    base_w, base_h = text_size(draw, base_font, text, vertical_dot_run=vertical_dot_run)

    glyph_specs = []
    total_w = 0.0
    for idx, ch in enumerate(text):
        sc = _char_jitter_scale(ch, char_index_offset + idx, char_size_jitter)
        g_size = max(8, int(round(base_font_size * sc)))
        g_font = load_font(font_path, g_size, font_weight)
        g_w, g_h = text_size(draw, g_font, ch, vertical_dot_run=False)
        glyph_specs.append((ch, g_font, g_w, g_h))
        total_w += g_w
    if len(glyph_specs) > 1:
        total_w += tracking * (len(glyph_specs) - 1)

    cx = x0 + (base_w - total_w) / 2.0
    for ch, g_font, g_w, g_h in glyph_specs:
        cy = y0 + (base_h - g_h) * 0.62
        draw_tracked_text(
            draw,
            (cx, cy),
            ch,
            g_font,
            fill,
            stroke_width=stroke_width,
            stroke_fill=stroke_fill,
            vertical_dot_run=False,
        )
        cx += g_w + tracking


_ITALIC_SHEAR_RATIO = math.tan(math.radians(11.0))


def _apply_italic_shear_rgba(rgba_pil: Image.Image, cx: float, cy: float) -> Image.Image:
    """텍스트 레이어를 (cx, cy) 중심으로 우측 11° 기울인다(한글 공용 Oblique/Italic)."""
    s = _ITALIC_SHEAR_RATIO
    return rgba_pil.transform(
        rgba_pil.size,
        Image.Transform.AFFINE,
        (1.0, s, -s * cy, 0.0, 1.0, 0.0),
        resample=Image.Resampling.BICUBIC,
    )


def _apply_soft_bold_alpha(rgba_pil: Image.Image, fill_rgb: tuple[int, int, int], radius_px: int) -> Image.Image:
    if radius_px <= 0:
        return rgba_pil
    arr = np.array(rgba_pil)
    ksize = radius_px * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    alpha = cv2.dilate(arr[:, :, 3], kernel, iterations=1)
    arr[:, :, 0] = fill_rgb[0]
    arr[:, :, 1] = fill_rgb[1]
    arr[:, :, 2] = fill_rgb[2]
    arr[:, :, 3] = alpha
    return Image.fromarray(arr)


def _apply_text_tremble_rgba(rgba_pil: Image.Image, amp_px: float, ss: int) -> Image.Image:
    if amp_px <= 0.0:
        return rgba_pil
    arr = np.array(rgba_pil)
    h, w = arr.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    freq = 0.30 / float(ss)
    dx = amp_px * (np.sin(yy * freq + xx * (0.04 / ss)) + 0.55 * np.sin(yy * freq * 2.3 + 1.7))
    dy = amp_px * 0.7 * (np.cos(xx * freq * 1.1 + yy * (0.05 / ss)) + 0.5 * np.sin(xx * freq * 2.1 + 0.8))
    map_x = np.clip(xx + dx, 0, w - 1)
    map_y = np.clip(yy + dy, 0, h - 1)
    remapped = cv2.remap(arr, map_x, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    return Image.fromarray(remapped)


def draw_text_block(
    image: np.ndarray,
    text: str,
    bbox: list[int],
    font_path: Path,
    layout: Layout | None = None,
    edge_anchor: dict | None = None,
    is_unboxed: bool = False,
    text_fill: tuple[int, int, int] = (0, 0, 0),
    text_stroke_width: int = 0,
    text_stroke_fill: tuple[int, int, int] | None = None,
    rotation_deg: float = 0.0,
    font_weight: int | None = None,
    text_align: str = "center",
    text_tremble: float = 0.0,
    char_size_jitter: float = 0.0,
    faux_bold: bool = False,
    font_italic: bool = False,
) -> tuple[np.ndarray, Layout]:
    pil = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    pil, layout = draw_text_block_pil(
        pil,
        text,
        bbox,
        font_path,
        layout=layout,
        edge_anchor=edge_anchor,
        is_unboxed=is_unboxed,
        text_fill=text_fill,
        text_stroke_width=text_stroke_width,
        text_stroke_fill=text_stroke_fill,
        rotation_deg=rotation_deg,
        font_weight=font_weight,
        text_align=text_align,
        text_tremble=text_tremble,
        char_size_jitter=char_size_jitter,
        faux_bold=faux_bold,
        font_italic=font_italic,
    )
    return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR), layout


def _draw_vertical_columns(
    draw: ImageDraw.ImageDraw,
    layout: Layout,
    columns: list[list[str]],
    font_path: Path,
    font: ImageFont.FreeTypeFont,
    text_fill: tuple[int, int, int],
    stroke_width: int,
    stroke_fill: tuple[int, int, int] | None,
    draw_record: dict | None,
    scale: int = 1,
    origin: tuple[float, float] = (0.0, 0.0),
    font_weight: int | None = None,
    char_size_jitter: float = 0.0,
    text_align: str = "center",
) -> None:
    """여러 열 세로쓰기를 그린다. 첫 열이 가장 오른쪽이고(만화 읽는 방향), 묶음은 inner 가운데에 둔다.

    길이가 다른 열은 정렬 값에 따라 세로로 맞춘다: center는 열마다 가운데, left는 위쪽, right는 아래쪽.
    """
    ix, iy, iw, ih = layout.inner_rect
    line_height, col_w, gap, col_offsets, col_heights, total_w = _vertical_columns_metrics(draw, columns, font_path, layout.font_size)
    block_right = ix + (iw + total_w) / 2.0
    block_h = max(col_heights, default=layout.font_size)
    block_top = iy + (ih - block_h) / 2.0
    align_ratio = {"left": 0.0, "right": 1.0}.get(text_align, 0.5)
    if draw_record is not None:
        draw_record.update({
            "line_height": int(line_height),
            "vertical_columns": {"count": len(columns), "column_width": int(col_w), "gap": int(gap), "step": int(line_height)},
            "block_y": round(float(block_top), 2),
        })
    ox, oy = origin
    unit_idx = 0
    for col_index, column in enumerate(columns):
        col_left = block_right - col_index * (col_w + gap) - col_w
        col_top = block_top + (block_h - col_heights[col_index]) * align_ratio
        for unit, offset in zip(column, col_offsets[col_index]):
            unit_w, _ = text_size(draw, font, unit, vertical_dot_run=True)
            x = col_left + (col_w - unit_w) / 2.0
            y = col_top + offset
            sc = _char_jitter_scale(unit.strip(), unit_idx, char_size_jitter) if char_size_jitter > 0.0 else 1.0
            draw_size = max(8, int(round(layout.font_size * scale * sc)))
            draw_font = load_font(font_path, draw_size, font_weight) if (scale != 1 or sc != 1.0) else font
            dx = (x - ox) * scale
            dy = (y - oy) * scale
            if sc != 1.0:
                sw_u, sh_u = text_size(draw, draw_font, unit, vertical_dot_run=True)
                dx = (col_left + col_w / 2.0 - ox) * scale - sw_u / 2.0
                dy += (layout.font_size * scale - sh_u) * 0.35
            draw_tracked_text(draw, (dx, dy), unit, draw_font, text_fill, stroke_width=stroke_width, stroke_fill=stroke_fill, vertical_dot_run=True)
            if draw_record is not None:
                draw_record["lines"].append({"text": unit, "x": round(float(x), 2), "y": round(float(y), 2), "w": int(unit_w), "column": col_index})
            unit_idx += 1


@dataclass(frozen=True)
class RichRun:
    """부분 스타일이 같은 글자 묶음. font_size는 박스 글자 크기와 같은 단위(px)다."""

    text: str
    font_path: Path
    font_size: int
    font_weight: int | None
    faux_bold: bool
    fill: tuple[int, int, int]
    align: str | None = None  # 이 줄만 따로 정한 정렬. None이면 박스 정렬


def overlay_rich_lines(
    override: dict | None,
    layout: Layout | None,
    default_font_path: Path,
    cluster: dict,
    base_fill: tuple[int, int, int],
) -> list[list[RichRun]] | None:
    """수동값의 text_spans를 줄별 RichRun으로 바꾼다. 부분 스타일이 없거나 세로쓰기면 None(박스 전체 스타일로 그린다)."""
    if not isinstance(override, dict) or not override.get("text_spans") or layout is None:
        return None
    if override.get("force_vertical") or layout_columns(layout) or decorative_line_kind(layout.lines):
        return None
    if len(layout.lines) > 1 and layout_uses_vertical_dot_runs(layout) and not override.get("force_horizontal"):
        return None
    lines = styled_runs_for_lines(str(override.get("text_override") or ""), override.get("text_spans"), layout.lines)
    if lines is None:
        return None
    result: list[list[RichRun]] = []
    for runs in lines:
        line: list[RichRun] = []
        for text, style in runs:
            merged = dict(override)
            if "font_style" in style:
                merged.update({"font_style": style["font_style"], "font_path": "", "custom_font_path": "", "font_weight": None})
            if "font_bold" in style:
                merged["font_bold"] = style["font_bold"]
            path, faux_bold = resolve_overlay_font(merged, default_font_path, cluster)
            line.append(RichRun(
                text=text,
                font_path=path,
                font_size=max(MIN_FIT_FONT_SIZE, int(round(layout.font_size * style.get("font_scale", 1.0)))),
                font_weight=overlay_override_font_weight(merged),
                faux_bold=faux_bold,
                fill=overlay_override_font_color(style, base_fill),
                align=style.get("text_align"),
            ))
        result.append(line)
    return result


def _bold_rendering(font_path: Path, font_size: int, font_weight: int | None, faux_bold: bool) -> tuple[int | None, float]:
    """(적용할 weight, 획을 번지게 할 px). 가변 폰트의 B는 픽셀 팽창 대신 weight axis를 올려 진짜 볼드로 그린다."""
    if faux_bold and _font_has_weight_axis(str(font_path)):
        font_weight = min(900, (normalized_font_weight_value(font_weight) or 400) + 300)
        faux_bold = False
    extra = clamp(font_size * 0.017, 0.40 * _PAGE_SCALE, 1.35 * _PAGE_SCALE) if faux_bold else 0.0
    return font_weight, extra


def _run_advance(draw: ImageDraw.ImageDraw, font: ImageFont.FreeTypeFont, text: str) -> float:
    """draw_tracked_text가 text를 그린 뒤 다음 글자가 놓일 자리까지의 거리."""
    indent, text = split_kept_indent(font, text)
    if indent:
        return indent + (_run_advance(draw, font, text) if text else 0.0)
    if has_dot_ellipsis_run(text):
        text = normalize_inline_dot_ellipsis(text)
    tracking = tracking_for_font(font)
    decorative = decorative_line_text_width(draw, font, text, vertical_dot_run=False)
    if decorative is not None:
        return float(decorative + tracking)
    return float(sum(draw.textbbox((0, 0), ch, font=glyph_font(font, ch))[2] + tracking for ch in text))


class _RichBlock:
    """부분 스타일이 있는 가로쓰기 글 묶음의 배치와 그리기. 줄 안의 글자는 기준선을 맞추고, 넘쳐도 줄이지 않는다."""

    def __init__(self, draw: ImageDraw.ImageDraw, lines: list[list[RichRun]], layout: Layout, base_font: ImageFont.FreeTypeFont,
                 font_path: Path, base_weight: int | None, text_align: str, char_size_jitter: float) -> None:
        self.draw = draw
        self.lines = lines
        self.layout = layout
        self.font_path = font_path
        self.base_weight = base_weight
        self.text_align = text_align
        self.char_size_jitter = char_size_jitter
        self.base_ascent = base_font.getmetrics()[0]
        self.bold = {run: _bold_rendering(run.font_path, run.font_size, run.font_weight, run.faux_bold) for line in lines for run in line}
        factors = [max((run.font_size for run in line), default=layout.font_size) / layout.font_size for line in lines]
        self.offsets = baseline_offsets(layout.line_height, factors)

    def max_soft_bold(self) -> float:
        return max((soft for _weight, soft in self.bold.values()), default=0.0)

    def paint_groups(self) -> list[tuple[float, tuple[int, int, int]]]:
        """따로 번지게 하고 칠해야 하는 (굵힘 px, 글자색) 묶음."""
        return list(dict.fromkeys((self.bold[run][1], run.fill) for line in self.lines for run in line))

    def font(self, run: RichRun, scale: int = 1) -> ImageFont.FreeTypeFont:
        return load_font(run.font_path, run.font_size * scale, self.bold[run][0])

    def placed(self, line: list[RichRun], scale: int = 1) -> tuple[list[tuple[RichRun, ImageFont.FreeTypeFont, float]], float, float]:
        """(글자 묶음, 글꼴, 줄 시작에서의 x) 목록, 줄 폭, 줄 시작 x. x와 폭은 scale배 좌표, 시작 x는 이미지 좌표다."""
        items = []
        x = 0.0
        tracking = 0
        for run in line:
            font = self.font(run, scale)
            items.append((run, font, x))
            x += _run_advance(self.draw, font, run.text)
            tracking = tracking_for_font(font)
        width = max(0.0, x - tracking)
        if items:
            first = items[0][0].text[:1]
            width -= self.draw.textbbox((0, 0), first, font=glyph_font(items[0][1], first))[0]
        ix, _iy, iw, _ih = self.layout.inner_rect
        logical = width / scale
        if len({(run.font_path, run.font_size, self.bold[run][0]) for run in line}) == 1:
            # 색만 다른 줄은 부분 스타일이 없을 때와 같은 폭으로 재서 글자가 움직이지 않게 한다.
            logical = text_size(self.draw, self.font(line[0]), "".join(run.text for run in line), vertical_dot_run=False)[0]
            width = logical * scale
        align = (line[0].align if line else None) or self.text_align
        # 한 줄만 정렬한 줄은 박스 전체 정렬과 달리 여백 없이 끝까지 붙인다. 좁은 박스에서는 여백만큼 덜 움직여 티가 나지 않는다.
        start = ix if align == "left" else ix + iw - logical if align == "right" else ix + (iw - logical) / 2.0
        return items, width, start

    def visual_y_bounds(self, stroke_width: int) -> tuple[float, float]:
        """첫 줄 위쪽(박스 글꼴 기준)을 0으로 본 잉크 상하단."""
        tops, bottoms = [], []
        for line, offset in zip(self.lines, self.offsets):
            if not line:  # 빈 줄도 글자가 있는 줄만큼 자리를 차지한다
                top, bottom = text_visual_y_bounds(self.draw, load_font(self.font_path, self.layout.font_size, self.base_weight), "가", stroke_width=stroke_width, vertical_dot_run=False)
                tops.append(offset + top)
                bottoms.append(offset + bottom)
            for run in line:
                if not run.text.strip():
                    continue
                font = self.font(run)
                shift = self.base_ascent + offset - font.getmetrics()[0]
                top, bottom = text_visual_y_bounds(self.draw, font, run.text, stroke_width=stroke_width, vertical_dot_run=False)
                tops.append(shift + top)
                bottoms.append(shift + bottom)
        return min(tops, default=0.0), max(bottoms, default=float(self.layout.font_size))

    def x_bounds(self) -> tuple[float, float]:
        spans = [(start, start + width) for _items, width, start in (self.placed(line) for line in self.lines)]
        return min((a for a, _b in spans), default=0.0), max((b for _a, b in spans), default=0.0)

    def render(self, target: ImageDraw.ImageDraw, y: float, scale: int = 1, origin: tuple[float, float] = (0.0, 0.0),
               stroke_width: int = 0, stroke_fill: tuple[int, int, int] | None = None,
               group: tuple[float, tuple[int, int, int]] | None = None, stroke_only: bool = False, record: dict | None = None) -> None:
        """group이 있으면 그 묶음만, stroke_only면 외곽선만(굵힘만큼 더 두껍게) 그린다."""
        ox, oy = origin
        base_ascent = load_font(self.font_path, self.layout.font_size * scale, self.base_weight).getmetrics()[0]
        char_cursor = 0
        for line, offset in zip(self.lines, self.offsets):
            items, width, start = self.placed(line, scale)
            baseline = (y + offset - oy) * scale + base_ascent
            for run, font, x in items:
                soft = self.bold[run][1]
                if group is None or group == (soft, run.fill):
                    _draw_jittered_tracked_text(
                        target,
                        ((start - ox) * scale + x, baseline - font.getmetrics()[0]),
                        run.text,
                        run.font_path,
                        run.font_size * scale,
                        self.bold[run][0],
                        stroke_fill if stroke_only else run.fill,
                        stroke_width=max(1, int(round((stroke_width + soft) * scale))) if stroke_only else stroke_width,
                        stroke_fill=stroke_fill,
                        vertical_dot_run=False,
                        char_size_jitter=self.char_size_jitter,
                        char_index_offset=char_cursor,
                        tracking_scale=float(scale),
                    )
                char_cursor += len(run.text)
            if record is not None:
                metrics = [self.font(run).getmetrics() for run in line] or [(self.base_ascent, 0)]
                ascent = max(m[0] for m in metrics)
                record["lines"].append({
                    "text": "".join(run.text for run in line),
                    "x": round(float(start), 2),
                    "y": round(float(y + offset), 2),
                    "w": int(round(width / scale)),
                    # 큰 글자까지 덮는 범위. 편집기가 렌더된 글자를 가릴 때 쓴다.
                    "top": round(float(y + offset + self.base_ascent - ascent), 2),
                    "h": int(ascent + max(m[1] for m in metrics)),
                })


def draw_text_block_pil(
    pil: Image.Image,
    text: str,
    bbox: list[int],
    font_path: Path,
    layout: Layout | None = None,
    edge_anchor: dict | None = None,
    is_unboxed: bool = False,
    text_fill: tuple[int, int, int] = (0, 0, 0),
    text_stroke_width: int = 0,
    text_stroke_fill: tuple[int, int, int] | None = None,
    rotation_deg: float = 0.0,
    font_weight: int | None = None,
    text_align: str = "center",
    draw_record: dict | None = None,
    text_tremble: float = 0.0,
    char_size_jitter: float = 0.0,
    faux_bold: bool = False,
    font_italic: bool = False,
    rich_lines: list[list[RichRun]] | None = None,
) -> tuple[Image.Image, Layout]:
    """draw_text_block의 PIL(RGB) 버전. 페이지를 블록마다 numpy↔PIL로 바꾸지 않도록 PIL 이미지를 그대로 넘긴다."""
    measure_draw = ImageDraw.Draw(pil)
    draw = measure_draw
    img_w, img_h = pil.size
    if layout is None:
        layout = choose_layout(measure_draw, text, bbox, (img_w, img_h), font_path, is_unboxed=is_unboxed)
    effective_weight, soft_bold_px = _bold_rendering(font_path, layout.font_size, font_weight, bool(faux_bold))
    font = load_font(font_path, layout.font_size, effective_weight)
    vertical_dot_run = layout_uses_vertical_dot_runs(layout) and rich_lines is None

    ix, iy, iw, ih = layout.inner_rect
    aspect = ih / max(iw, 1)
    visual_top, visual_bottom = layout_visual_y_bounds(
        measure_draw,
        font,
        layout,
        stroke_width=text_stroke_width,
        vertical_dot_run=vertical_dot_run,
    )
    text_align = text_align if text_align in {"left", "center", "right"} else "center"
    char_size_jitter = overlay_override_char_size_jitter({"char_size_jitter": char_size_jitter})
    rich = None
    if rich_lines is not None:
        rich = _RichBlock(measure_draw, rich_lines, layout, font, font_path, effective_weight, text_align, char_size_jitter)
        visual_top, visual_bottom = rich.visual_y_bounds(text_stroke_width)
        soft_bold_px = rich.max_soft_bold()
    edge_mid_y = edge_anchor.get("mid_y") if edge_anchor is not None else None
    edge_inside_inner = edge_mid_y is not None and iy <= float(edge_mid_y) <= iy + ih
    if is_unboxed:
        # 가장 긴변(높이)의 중점 기준 정렬: inner_rect padding 제외하고 bbox 전체 높이로 centering
        bx, by, bw, bh = [int(v) for v in bbox[:4]]
        y = centered_draw_y_for_visual_bounds(float(by), float(bh), visual_top, visual_bottom)
        y = clamp_draw_y_to_visual_bounds(y, float(by), float(bh), visual_top, visual_bottom)
    elif edge_anchor is not None and edge_inside_inner and aspect >= 1.6:
        visual_height = max(0.0, visual_bottom - visual_top)
        y = float(edge_anchor["mid_y"]) - visual_height / 2.0 - visual_top
        y = clamp_draw_y_to_visual_bounds(y, float(iy), float(ih), visual_top, visual_bottom)
    else:
        y = centered_draw_y_for_visual_bounds(float(iy), float(ih), visual_top, visual_bottom)
        y = clamp_draw_y_to_visual_bounds(y, float(iy), float(ih), visual_top, visual_bottom)

    rotation_deg = overlay_override_rotation_deg({"rotation_deg": rotation_deg})
    text_tremble = overlay_override_text_tremble({"text_tremble": text_tremble})
    # 두꺼운 외곽선은 외곽선 전체를 먼저 그리고 글자를 올린다. 글자마다 이어 그리면 다음 글자의 외곽선이 앞 글자 획을 덮는다.
    use_hi_res = soft_bold_px > 0.0 or text_tremble > 0.0 or text_stroke_width >= 2

    if draw_record is not None:
        try:
            ascent, descent = font.getmetrics()
        except Exception:
            ascent, descent = layout.font_size, 0
        draw_record.update({
            "font_size": int(layout.font_size),
            "visual_font_scale": round(float(visual_scale_for_font(font_path)), 4),
            "line_height": int(layout.line_height),
            "ascent": int(ascent),
            "descent": int(descent),
            "tracking": int(tracking_for_font(font)),
            "stroke_width": int(text_stroke_width),
            "font_weight": effective_weight,
            "font_italic": bool(font_italic),
            "text_align": text_align,
            "rotation_deg": float(rotation_deg or 0.0),
            "text_tremble": round(float(text_tremble), 3),
            "char_size_jitter": round(float(char_size_jitter), 3),
            "vertical_dot_run": bool(vertical_dot_run),
            "inner_rect": [int(v) for v in layout.inner_rect],
            # 글 묶음 기준 y와 잉크 상하단(그 y 기준). 편집기가 줄 수가 바뀌어도 렌더와 같은 가운데에 놓는 데 쓴다.
            "block_y": round(float(y), 2),
            "visual_top": round(float(visual_top), 2),
            "visual_bottom": round(float(visual_bottom), 2),
            "lines": [],
        })
        if rich is not None:
            draw_record["rich"] = True

    columns = layout_columns(layout)
    decorative_kind = None if columns else decorative_line_kind(layout.lines)

    def _render_block_to(
        target_draw: ImageDraw.ImageDraw,
        scale: int,
        origin: tuple[float, float],
        fill_c: tuple[int, int, int],
        stroke_w: int,
        stroke_c: tuple[int, int, int] | None,
        record: dict | None,
    ) -> None:
        ox, oy = origin
        if columns:
            _draw_vertical_columns(
                target_draw, layout, columns, font_path, font, fill_c, stroke_w, stroke_c, record,
                scale=scale, origin=origin, font_weight=effective_weight, char_size_jitter=char_size_jitter,
                text_align=text_align,
            )
            return
        if decorative_kind:
            if record is not None:
                record["decorative"] = decorative_kind
            if scale == 1 and origin == (0.0, 0.0):
                draw_decorative_line(target_draw, layout, decorative_kind, fill_c)
            else:
                scaled_layout = Layout(
                    font_size=int(round(layout.font_size * scale)),
                    line_height=int(round(layout.line_height * scale)),
                    lines=layout.lines,
                    inner_rect=(
                        int(round((ix - ox) * scale)),
                        int(round((iy - oy) * scale)),
                        int(round(iw * scale)),
                        int(round(ih * scale)),
                    ),
                )
                draw_decorative_line(target_draw, scaled_layout, decorative_kind, fill_c)
            return

        offsets = (
            vertical_line_offsets(layout.lines, layout.line_height, layout.font_size, measure_draw, font)
            if vertical_dot_run
            else [idx * layout.line_height for idx in range(len(layout.lines))]
        )
        previous_visual_bottom: float | None = None
        char_cursor = 0
        idx = 0
        while idx < len(layout.lines):
            line = layout.lines[idx]
            if is_vertical_decorative_line_text(line):
                end_idx = idx + 1
                while end_idx < len(layout.lines) and is_vertical_decorative_line_text(layout.lines[end_idx]):
                    end_idx += 1
                decorative_units = sum(
                    len(re.sub(r"\s+", "", str(item or "")))
                    for item in layout.lines[idx:end_idx]
                )
                if decorative_units >= 2:
                    first_y = y + (offsets[idx] if idx < len(offsets) else idx * layout.line_height)
                    last_offset = offsets[end_idx - 1] if end_idx - 1 < len(offsets) else (end_idx - 1) * layout.line_height
                    last_y = y + last_offset
                    draw_decorative_vertical_line_span(
                        target_draw,
                        (ix + iw / 2 - ox) * scale,
                        (first_y + layout.font_size * 0.08 - oy) * scale,
                        (last_y + layout.font_size * (0.92 if end_idx - idx >= 2 else max(1.1, decorative_units * 0.82)) - oy) * scale,
                        int(round(layout.font_size * scale)),
                        fill_c,
                    )
                    idx = end_idx
                    continue
            line_w, _ = text_size(measure_draw, font, line, vertical_dot_run=vertical_dot_run)
            x = ix + (iw - line_w) / 2
            line_y = y + (offsets[idx] if idx < len(offsets) else idx * layout.line_height)
            if vertical_dot_run and (is_dot_ellipsis_only_text(line) or is_synthetic_vertical_dot(line)) and previous_visual_bottom is not None:
                min_gap = max(3.0, layout.font_size * 0.22)
                line_top, _line_bottom = text_visual_y_bounds(
                    measure_draw,
                    font,
                    line,
                    stroke_width=text_stroke_width,
                    vertical_dot_run=vertical_dot_run,
                )
                line_y = max(line_y, previous_visual_bottom + min_gap - line_top)
            if text_align == "left":
                x = ix
            elif text_align == "right":
                x = ix + iw - line_w
            _draw_jittered_tracked_text(
                target_draw,
                ((x - ox) * scale, (line_y - oy) * scale),
                line,
                font_path,
                int(round(layout.font_size * scale)),
                effective_weight,
                fill_c,
                stroke_width=stroke_w,
                stroke_fill=stroke_c,
                vertical_dot_run=vertical_dot_run,
                char_size_jitter=char_size_jitter,
                char_index_offset=char_cursor,
                tracking_scale=float(scale),
            )
            char_cursor += len(line)
            if record is not None:
                record["lines"].append({"text": line, "x": round(float(x), 2), "y": round(float(line_y), 2), "w": int(line_w)})
            line_top, line_bottom = text_visual_y_bounds(
                measure_draw,
                font,
                line,
                stroke_width=text_stroke_width,
                vertical_dot_run=vertical_dot_run,
            )
            previous_visual_bottom = line_y + line_bottom
            idx += 1

    if use_hi_res:
        ss = 4
        bx, by, bw, bh = [int(v) for v in bbox[:4]]
        pad = max(48, int(layout.font_size * 2.5) + int(text_stroke_width) * 4)
        rx0 = max(0, min(bx, ix) - pad)
        ry0 = max(0, min(by, iy, int(math.floor(y))) - pad)
        rx1 = min(img_w, max(bx + bw, ix + iw) + pad)
        ry1 = min(img_h, max(by + bh, iy + ih) + pad)
        if rich is not None:
            # 큰 글자는 박스를 넘칠 수 있다(자동 축소 없음). 넘친 만큼 그릴 범위도 넓힌다.
            left, right = rich.x_bounds()
            rx0 = max(0, min(rx0, int(math.floor(left)) - pad))
            ry0 = max(0, min(ry0, int(math.floor(y + visual_top)) - pad))
            rx1 = min(img_w, max(rx1, int(math.ceil(right)) + pad))
            ry1 = min(img_h, max(ry1, int(math.ceil(y + visual_bottom)) + pad))
        rw, rh = max(1, rx1 - rx0), max(1, ry1 - ry0)

        if rich is not None:
            hi_layer = Image.new("RGBA", (rw * ss, rh * ss), (0, 0, 0, 0))
            rich_origin = (float(rx0), float(ry0))
            if text_stroke_width > 0 and text_stroke_fill is not None:
                rich.render(ImageDraw.Draw(hi_layer), y, ss, rich_origin, text_stroke_width, text_stroke_fill, stroke_only=True)
            for index, group in enumerate(rich.paint_groups()):
                glyph_hi = Image.new("RGBA", hi_layer.size, (0, 0, 0, 0))
                rich.render(ImageDraw.Draw(glyph_hi), y, ss, rich_origin, group=group, record=draw_record if index == 0 else None)
                if group[0] > 0.0:
                    glyph_hi = _apply_soft_bold_alpha(glyph_hi, group[1], max(1, int(round(group[0] * ss))))
                hi_layer = Image.alpha_composite(hi_layer, glyph_hi)
        else:
            glyph_hi = Image.new("RGBA", (rw * ss, rh * ss), (0, 0, 0, 0))
            _render_block_to(ImageDraw.Draw(glyph_hi), ss, (float(rx0), float(ry0)), text_fill, 0, None, draw_record)
            if soft_bold_px > 0.0:
                glyph_hi = _apply_soft_bold_alpha(glyph_hi, text_fill, max(1, int(round(soft_bold_px * ss))))

            if text_stroke_width > 0 and text_stroke_fill is not None:
                stroke_hi = Image.new("RGBA", (rw * ss, rh * ss), (0, 0, 0, 0))
                eff_stroke = max(1, int(round((text_stroke_width + soft_bold_px) * ss)))
                _render_block_to(ImageDraw.Draw(stroke_hi), ss, (float(rx0), float(ry0)), text_stroke_fill, eff_stroke, text_stroke_fill, None)
                hi_layer = Image.alpha_composite(stroke_hi, glyph_hi)
            else:
                hi_layer = glyph_hi

        if text_tremble > 0.0:
            hi_layer = _apply_text_tremble_rgba(hi_layer, text_tremble * _PAGE_SCALE * ss, ss)

        roi_rgba = hi_layer.resize((rw, rh), Image.Resampling.LANCZOS)
        if font_italic or rotation_deg:
            base_rgba = pil.convert("RGBA")
            render_layer = Image.new("RGBA", base_rgba.size, (0, 0, 0, 0))
            render_layer.paste(roi_rgba, (rx0, ry0), roi_rgba)
            cx = float(bbox[0]) + float(bbox[2]) / 2.0
            cy = float(bbox[1]) + float(bbox[3]) / 2.0
            if font_italic:
                render_layer = _apply_italic_shear_rgba(render_layer, cx, cy)
            if rotation_deg:
                render_layer = render_layer.rotate(-rotation_deg, resample=Image.Resampling.BICUBIC, center=(cx, cy))
            composed = Image.alpha_composite(base_rgba, render_layer)
            pil = composed if pil.mode == "RGBA" else composed.convert("RGB")
        else:
            patch = pil.crop((rx0, ry0, rx1, ry1)).convert("RGBA")
            merged = Image.alpha_composite(patch, roi_rgba)
            pil.paste(merged if pil.mode == "RGBA" else merged.convert("RGB"), (rx0, ry0))
        return pil, layout

    base_rgba = None
    render_layer = None
    if font_italic or rotation_deg:
        base_rgba = pil.convert("RGBA")
        render_layer = Image.new("RGBA", base_rgba.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(render_layer)

    if rich is not None:
        rich.render(draw, y, stroke_width=text_stroke_width, stroke_fill=text_stroke_fill, record=draw_record)
    else:
        _render_block_to(draw, 1, (0.0, 0.0), text_fill, text_stroke_width, text_stroke_fill, draw_record)

    if render_layer is not None and base_rgba is not None:
        cx = float(bbox[0]) + float(bbox[2]) / 2.0
        cy = float(bbox[1]) + float(bbox[3]) / 2.0
        if font_italic:
            render_layer = _apply_italic_shear_rgba(render_layer, cx, cy)
        if rotation_deg:
            render_layer = render_layer.rotate(-rotation_deg, resample=Image.Resampling.BICUBIC, center=(cx, cy))
        composed = Image.alpha_composite(base_rgba, render_layer)
        pil = composed if pil.mode == "RGBA" else composed.convert("RGB")

    return pil, layout


def cluster_line_count(cluster: dict) -> int:
    """matched_cluster_details 의 lines 합산 → 원본 OCR 줄 수."""
    details = cluster.get("matched_cluster_details") or []
    return sum(len(d.get("lines") or []) for d in details)


def _cluster_detail_rects(cluster: dict) -> list[list[int]]:
    rects: list[list[int]] = []
    for detail in cluster.get("matched_cluster_details") or []:
        rect = detail.get("tight_rect") or detail.get("bounding_rect")
        if rect and len(rect) == 4:
            rects.append([int(v) for v in rect])
        for line in detail.get("lines") or []:
            line_rect = line.get("bbox")
            if line_rect and len(line_rect) == 4:
                rects.append([int(v) for v in line_rect])
    return rects


def _is_japanese_kana_only(text: str) -> bool:
    stripped = re.sub(r"\s+", "", text or "")
    if not stripped:
        return False
    return all(("ぁ" <= ch <= "ゟ") or ("ァ" <= ch <= "ヿ") or ch in "ー〜～っッ" for ch in stripped)


def should_force_vertical_short_interjection(cluster: dict, translated_text: str) -> bool:
    """CV가 한 줄로 잡은 짧은 세로 효과음만 세로쓰기 폴백을 허용한다."""
    if cluster.get("location") == "unboxed":
        return False
    if cluster_line_count(cluster) != 1:
        return False
    if cluster.get("orientation") != "vertical":
        return False
    render_hint = cluster.get("render_hint_final") or cluster.get("render_hint")
    if render_hint in {"sfx", "efx"}:
        render_hint = "serif_emphasis"
    if render_hint != "serif_emphasis":
        return False

    source_text = "".join(str(d.get("text", "")) for d in cluster.get("matched_cluster_details") or [])
    if not _is_japanese_kana_only(source_text) or len(re.sub(r"\s+", "", source_text)) > 4:
        return False

    translated_compact = re.sub(r"\s+", "", translated_text or "")
    if weighted_len(translated_compact) > 4:
        return False

    rects = _cluster_detail_rects(cluster)
    if not rects:
        return False
    return any(rect[3] / max(rect[2], 1) >= 1.65 for rect in rects)


def cluster_bbox(cluster: dict) -> list[int]:
    return (
        cluster.get("overlay_rect")
        or cluster.get("union_bbox")
        or cluster.get("bounding_rect_expanded")
        or cluster.get("bounding_rect")
        or [0, 0, 1, 1]
    )


def cluster_detail_bbox(cluster: dict) -> list[int] | None:
    rects = _cluster_detail_rects(cluster)
    if not rects:
        return None
    x1 = min(rect[0] for rect in rects)
    y1 = min(rect[1] for rect in rects)
    x2 = max(rect[0] + rect[2] for rect in rects)
    y2 = max(rect[1] + rect[3] for rect in rects)
    return [x1, y1, max(1, x2 - x1), max(1, y2 - y1)]


def text_group_centered_sub_rect(
    cluster: dict,
    safe_rect: list[int],
    require_off_center: bool = True,
) -> list[int] | None:
    """shared bubble 내부의 sentence를 원본 TG center clue 기준 sub-rect에 배치한다."""
    detail_rect = cluster_detail_bbox(cluster)
    if not detail_rect or not safe_rect or len(safe_rect) != 4:
        return None

    sx, sy, sw, sh = [int(v) for v in safe_rect[:4]]
    dx, dy, dw, dh = [int(v) for v in detail_rect[:4]]
    safe_area = max(1, sw * sh)
    detail_area = max(1, dw * dh)
    detail_cx = dx + dw / 2
    detail_cy = dy + dh / 2
    safe_cx = sx + sw / 2
    safe_cy = sy + sh / 2
    center_far_enough = (
        abs(detail_cx - safe_cx) >= sw * 0.16
        or abs(detail_cy - safe_cy) >= sh * 0.16
    )
    if detail_area > safe_area * 0.45 or (require_off_center and not center_far_enough):
        return None

    pad_x = max(24, int(round(dw * 0.35)))
    pad_y = max(30, int(round(dh * 0.35)))

    x1 = max(sx, dx - pad_x)
    y1 = max(sy, dy - pad_y)
    x2 = min(sx + sw, dx + dw + pad_x)
    y2 = min(sy + sh, dy + dh + pad_y)
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2 - x1, y2 - y1]


def shared_segment_safe_rect(
    cluster: dict,
    safe_rect: list[int],
    group: list[int] | None,
    flood_info_by_anchor: dict[int, dict],
) -> list[int] | None:
    """같은 bubble 안 여러 TG segment의 기본 safe rect를 TG 중심 경계로 분할한다."""
    matched = [int(v) for v in cluster.get("matched_cluster", [])]
    if len(matched) != 1 or not group or len(group) < 2:
        return None
    if cluster.get("source_segment_index") is None:
        return None
    current_anchor = matched[0]
    if current_anchor not in {int(v) for v in group}:
        return None
    if not safe_rect or len(safe_rect) != 4:
        return None

    current_detail = cluster_detail_bbox(cluster)
    if not current_detail:
        return None

    centers: list[tuple[int, float, list[int]]] = []
    for raw_anchor_id in group:
        anchor_id = int(raw_anchor_id)
        rect = flood_info_by_anchor.get(anchor_id, {}).get("anchor_bbox")
        if not rect or len(rect) != 4:
            continue
        rx, ry, rw, rh = [int(v) for v in rect[:4]]
        if rw <= 0 or rh <= 0:
            continue
        centers.append((anchor_id, rx + rw / 2, [rx, ry, rw, rh]))

    if len(centers) < 2:
        return None
    if current_anchor not in {item[0] for item in centers}:
        return None

    sx, sy, sw, sh = [int(v) for v in safe_rect[:4]]
    if sw <= 0 or sh <= 0:
        return None

    def _axis_center(item: tuple[int, float, list[int]], axis: str) -> float:
        _anchor_id, _cx, rect = item
        x, y, w, h = rect
        return x + w / 2 if axis == "x" else y + h / 2

    xs = [_axis_center(item, "x") for item in centers]
    ys = [_axis_center(item, "y") for item in centers]
    axis = "x" if (max(xs) - min(xs)) >= (max(ys) - min(ys)) else "y"
    ordered = sorted(centers, key=lambda item: _axis_center(item, axis))
    index = next((idx for idx, item in enumerate(ordered) if item[0] == current_anchor), -1)
    if index < 0:
        return None

    def _centered_span(
        center: float,
        raw_start: int,
        raw_end: int,
        min_size: int,
        max_size: int,
        bound_start: int,
        bound_end: int,
    ) -> tuple[int, int] | None:
        raw_size = raw_end - raw_start
        if raw_size < min_size:
            return None
        size = max(min_size, min(raw_size, max_size, bound_end - bound_start))
        start = int(round(center - size / 2))
        start = int(clamp(start, bound_start, bound_end - size))
        return start, start + size

    current_center = _axis_center(ordered[index], axis)
    prev_center = _axis_center(ordered[index - 1], axis) if index > 0 else None
    next_center = _axis_center(ordered[index + 1], axis) if index + 1 < len(ordered) else None

    current_rect = ordered[index][2]
    rx, ry, rw, rh = [int(v) for v in current_rect[:4]]

    if axis == "x":
        left = sx if prev_center is None else int(round((prev_center + current_center) / 2))
        right = sx + sw if next_center is None else int(round((current_center + next_center) / 2))
        left = int(clamp(left, sx, sx + sw))
        right = int(clamp(right, sx, sx + sw))
        min_w = max(32, int(round(sw * 0.18)))
        max_w = max(min_w, int(round(max(rw * 4.2, sw * 0.34))))
        span = _centered_span(current_center, left, right, min_w, max_w, sx, sx + sw)
        if not span:
            return None
        left, right = span
        pad_y = max(30, int(round(rh * 0.16)))
        top = int(clamp(ry - pad_y, sy, sy + sh))
        bottom = int(clamp(ry + rh + pad_y, sy, sy + sh))
        min_h = max(40, int(round(sh * 0.28)))
        max_h = max(min_h, int(round(max(rh * 1.65, sh * 0.72))))
        span = _centered_span(ry + rh / 2, top, bottom, min_h, max_h, sy, sy + sh)
        if not span:
            return None
        top, bottom = span
        return [left, top, right - left, bottom - top]

    top = sy if prev_center is None else int(round((prev_center + current_center) / 2))
    bottom = sy + sh if next_center is None else int(round((current_center + next_center) / 2))
    top = int(clamp(top, sy, sy + sh))
    bottom = int(clamp(bottom, sy, sy + sh))
    min_h = max(32, int(round(sh * 0.18)))
    max_h = max(min_h, int(round(max(rh * 4.2, sh * 0.34))))
    span = _centered_span(current_center, top, bottom, min_h, max_h, sy, sy + sh)
    if not span:
        return None
    top, bottom = span
    pad_x = max(24, int(round(rw * 0.22)))
    left = int(clamp(rx - pad_x, sx, sx + sw))
    right = int(clamp(rx + rw + pad_x, sx, sx + sw))
    min_w = max(40, int(round(sw * 0.28)))
    max_w = max(min_w, int(round(max(rw * 1.65, sw * 0.72))))
    span = _centered_span(rx + rw / 2, left, right, min_w, max_w, sx, sx + sw)
    if not span:
        return None
    left, right = span
    return [left, top, right - left, bottom - top]


def single_tg_centered_safe_rect(
    cluster: dict,
    safe_rect: list[int],
    bubble_rect: list[int] | None = None,
    allow_long_text: bool = False,
) -> list[int] | None:
    """단일 TG가 safe rect 중심에서 크게 치우친 경우 bubble 안에서 TG 방향으로 배치 rect를 잡는다."""
    text = (cluster.get("text_translated") or "").strip()
    normalized_text = re.sub(r"\s+", " ", text)
    if not allow_long_text and (
        weighted_len(normalized_text) >= 22
        or len(tokenize(normalized_text)) >= 10
        or text.count("\n") + 1 >= 4
    ):
        return None

    detail_rect = cluster_detail_bbox(cluster)
    if not detail_rect or not safe_rect or len(safe_rect) != 4:
        return None

    sx, sy, sw, sh = [int(v) for v in safe_rect[:4]]
    if bubble_rect and len(bubble_rect) == 4:
        bx, by, bw, bh = [int(v) for v in bubble_rect[:4]]
    else:
        bx, by, bw, bh = sx, sy, sw, sh
    dx, dy, dw, dh = [int(v) for v in detail_rect[:4]]
    if sw <= 0 or sh <= 0 or bw <= 0 or bh <= 0 or dw <= 0 or dh <= 0:
        return None
    safe_area = max(1, sw * sh)
    detail_area = max(1, dw * dh)
    if detail_area > safe_area * 0.65:
        return None

    safe_cx = sx + sw / 2
    safe_cy = sy + sh / 2
    detail_cx = dx + dw / 2
    detail_cy = dy + dh / 2
    far_ratio = 0.15 if allow_long_text else 0.22
    x_far = abs(detail_cx - safe_cx) >= sw * far_ratio
    y_far = abs(detail_cy - safe_cy) >= sh * far_ratio
    if not (x_far or y_far):
        return None

    target_w = sw
    target_h = sh
    detail_aspect = dw / max(dh, 1)
    if x_far:
        aspect_cap_w = sh * clamp(detail_aspect * 1.35, 0.70, 1.25)
        min_width_ratio = 0.55 if allow_long_text else 0.45
        detail_width_gain = 2.4 if allow_long_text else 1.8
        target_w = int(round(min(sw, max(dw * detail_width_gain, aspect_cap_w, sw * min_width_ratio))))
    if y_far:
        aspect_cap_h = sw / max(clamp(detail_aspect * 1.35, 0.70, 1.25), 0.01)
        target_h = int(round(min(sh, max(dh * 1.6, aspect_cap_h, sh * 0.55))))

    nx = int(round(detail_cx - target_w / 2))
    ny = int(round(detail_cy - target_h / 2))
    nx = int(clamp(nx, bx, bx + bw - target_w))
    ny = int(clamp(ny, by, by + bh - target_h))
    if target_w < sw * 0.40 or target_h < sh * 0.50:
        return None
    return [nx, ny, max(1, target_w), max(1, target_h)]


def should_anchor_single_tg_in_irregular_large_bubble(
    flood_info: dict,
) -> bool:
    """큰 불규칙 단일 TG bubble은 safe rect 중앙보다 TG 위치를 신뢰한다."""
    if not flood_info.get("is_valid") or flood_info.get("region_type_guess") != "bubble":
        return False
    bubble_rect = flood_info.get("bubble_rect")
    anchor_ids = flood_info.get("anchor_ids") or []
    if not bubble_rect or len(bubble_rect) != 4 or len(anchor_ids) != 1:
        return False
    _x, _y, bw, bh = [int(v) for v in bubble_rect]
    area = bw * bh
    is_large = area >= 120_000 or max(bw, bh) >= 520
    if not is_large:
        return False
    round_score = _parse_round_score(flood_info.get("quality_flags", []))
    return 0.0 <= round_score < 0.58


def should_project_tg_inside_large_bubble(
    flood_info: dict,
    group: list[int] | None,
    matched: list[int],
) -> bool:
    """큰 bubble 안의 일부 TG/segment는 전체 safe rect 대신 원본 TG 위치감을 보존한다."""
    if not group or set(group).issubset(set(matched)):
        return False
    if not flood_info.get("is_valid") or flood_info.get("region_type_guess") != "bubble":
        return False
    bubble_rect = flood_info.get("bubble_rect")
    safe_rect = flood_info.get("safe_text_rect")
    if not bubble_rect or len(bubble_rect) != 4 or not safe_rect or len(safe_rect) != 4:
        return False
    if flood_info.get("segments_apart"):
        return True
    _x, _y, bw, bh = [int(v) for v in bubble_rect]
    _sx, _sy, sw, sh = [int(v) for v in safe_rect]
    bubble_area = bw * bh
    safe_area = sw * sh
    return bubble_area >= 90_000 or safe_area >= 60_000 or max(bw, bh) >= 420


def safe_rect_is_too_short_for_short_vertical_source(
    cluster: dict,
    safe_rect: list[int],
    region_rect: list[int],
) -> bool:
    """짧은 세로 원문에서 eroded safe rect가 높이를 과도하게 잃으면 region rect로 되돌린다."""
    if cluster_line_count(cluster) != 1:
        return False
    translated = re.sub(r"\s+", " ", str(cluster.get("text_translated") or "").strip())
    if not translated or weighted_len(translated) > 5.5 or len(tokenize(translated)) > 2:
        return False
    detail_rect = cluster_detail_bbox(cluster)
    if not detail_rect or not safe_rect or len(safe_rect) != 4 or not region_rect or len(region_rect) != 4:
        return False
    _dx, _dy, dw, dh = [int(v) for v in detail_rect[:4]]
    _sx, _sy, sw, sh = [int(v) for v in safe_rect[:4]]
    _rx, _ry, rw, rh = [int(v) for v in region_rect[:4]]
    if min(dw, dh, sw, sh, rw, rh) <= 0:
        return False
    return dw <= 36 and dh / max(dw, 1) >= 2.0 and sh < rh * 0.70


def should_use_bubble_rect_for_short_vertical_source(
    cluster: dict,
    flood_info: dict,
) -> bool:
    """짧은 원문 세로 1줄은 TG 주변 축소 rect 대신 bubble 전체로 세로쓰기 후보에 올린다."""
    if not flood_info.get("is_valid") or flood_info.get("region_type_guess") != "bubble":
        return False
    if len(cluster.get("matched_cluster") or []) != 1:
        return False
    if cluster_line_count(cluster) != 1:
        return False

    translated = re.sub(r"\s+", " ", str(cluster.get("text_translated") or "").strip())
    if not translated or weighted_len(translated) > 5.5 or len(tokenize(translated)) > 2:
        return False

    detail_rect = cluster_detail_bbox(cluster)
    bubble_rect = flood_info.get("bubble_rect")
    if not detail_rect or not bubble_rect or len(bubble_rect) != 4:
        return False

    _dx, _dy, dw, dh = [int(v) for v in detail_rect[:4]]
    _bx, _by, bw, bh = [int(v) for v in bubble_rect[:4]]
    if dw <= 0 or dh <= 0 or bw <= 0 or bh <= 0:
        return False

    return dw <= 36 and dh / max(dw, 1) >= 2.0 and bh / max(bw, 1) >= 1.45


def should_keep_safe_rect_centered_for_small_bubble(flood_info: dict) -> bool:
    """작은 bubble은 원문 TG 중심 보정 대신 safe rect 중앙을 우선한다."""
    bubble_rect = flood_info.get("bubble_rect")
    safe_rect = flood_info.get("safe_text_rect")
    if not bubble_rect or len(bubble_rect) != 4 or not safe_rect or len(safe_rect) != 4:
        return False

    _bx, _by, bw, bh = [int(v) for v in bubble_rect[:4]]
    _sx, _sy, sw, sh = [int(v) for v in safe_rect[:4]]
    if bw <= 0 or bh <= 0 or sw <= 0 or sh <= 0:
        return False

    bubble_area = bw * bh
    safe_area = sw * sh
    return bubble_area <= 45_000 and safe_area <= 30_000


def rect_key(rect: list[int] | None) -> tuple[int, int, int, int] | None:
    if not rect or len(rect) != 4:
        return None
    return tuple(int(v) for v in rect)


def build_shared_flood_groups_from_regions_json(regions_json_path: Path) -> dict[int, list[int]]:
    """regions.json의 anchor_ids 필드에서 shared_groups(동일 bubble 클러스터 그룹) 구축.

    flood_vis.json 없이도 같은 버블에 속한 ATG를 그룹핑할 수 있다.
    """
    if not regions_json_path.exists():
        return {}
    try:
        data = json.loads(regions_json_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    regions = data.get("regions", []) if isinstance(data, dict) else data
    groups: dict[int, list[int]] = {}
    for region in regions:
        anchor_ids = sorted(int(a) for a in (region.get("anchor_ids") or []) if a is not None)
        if len(anchor_ids) <= 1:
            continue  # 단일 anchor: shared group 불필요
        for anchor_id in anchor_ids:
            groups[anchor_id] = anchor_ids
    return groups


def build_shared_flood_groups(flood_vis_path: Path) -> dict[int, list[int]]:
    if not flood_vis_path.exists():
        return {}
    data = json.loads(flood_vis_path.read_text(encoding="utf-8"))
    by_rect: dict[tuple[int, int, int, int], list[int]] = {}
    for result in data.get("results", []):
        key = rect_key(result.get("bubble_rect"))
        cluster_id = result.get("cluster_id")
        if key is None or cluster_id is None:
            continue
        by_rect.setdefault(key, []).append(int(cluster_id))

    groups: dict[int, list[int]] = {}
    for ids in by_rect.values():
        if len(ids) <= 1:
            continue
        sorted_ids = sorted(ids)
        for cluster_id in sorted_ids:
            groups[cluster_id] = sorted_ids
    return groups


def build_flood_info_by_anchor(flood_vis_path: Path) -> dict[int, dict]:
    if not flood_vis_path.exists():
        return {}
    data = json.loads(flood_vis_path.read_text(encoding="utf-8"))
    result: dict[int, dict] = {}
    for item in data.get("results", []):
        cluster_id = item.get("cluster_id")
        rect = item.get("bubble_rect")
        if cluster_id is not None and rect and len(rect) == 4:
            result[int(cluster_id)] = {
                "bubble_rect": [int(v) for v in rect],
                "region_type_guess": item.get("region_type_guess", ""),
                "touches_image_border": bool(item.get("touches_image_border", False)),
                "is_valid": item.get("is_valid", False),
                "seed": item.get("seed"),
                "anchor_bbox": item.get("anchor_bbox"),
            }
    return result


def build_split_region_info_by_anchor(flood_regions_path: Path) -> dict[int, dict]:
    """_flood_regions.json(구형 파이프라인 산출물)에서 anchor → region 정보를 구축.

    split_order 가 없는 구형 포맷에서는 -1 로 설정하여 bias 적용을 생략한다.
    """
    if not flood_regions_path.exists():
        return {}
    data = json.loads(flood_regions_path.read_text(encoding="utf-8"))
    result: dict[int, dict] = {}
    for region in data.get("regions", []):
        rect = region.get("original_rect") or region.get("bubble_rect")
        anchor_ids = region.get("anchor_ids") or []
        if not rect or len(rect) != 4:
            continue
        # split_order: 구형 flood_regions 에는 없으므로 -1 (bias 미적용)
        split_order = region.get("split_order")
        split_order = int(split_order) if split_order is not None else -1
        info = {
            "rect": [int(v) for v in rect],
            "anchor_ids": [int(v) for v in anchor_ids],
            "region_id": region.get("region_id"),
            "is_valid": bool(region.get("is_valid", False)),
            "method": region.get("method", ""),
            "quality_flags": region.get("quality_flags", []),
            "split_order": split_order,
            "safe_text_rect": [int(v) for v in region.get("safe_text_rect", [])[:4]] if len(region.get("safe_text_rect", [])) >= 4 else None,
            "region_type_guess": region.get("type") or region.get("region_type_guess", ""),
        }
        for anchor_id in info["anchor_ids"]:
            result[int(anchor_id)] = info
    return result


def overlay_rect_from_split_regions(
    matched_anchor_ids: list[int],
    split_region_by_anchor: dict[int, dict],
    cluster: dict | None = None,
) -> tuple[list[int] | None, str | None]:
    if not matched_anchor_ids or not split_region_by_anchor:
        return None, None

    matched_set = {int(v) for v in matched_anchor_ids}
    region_by_id: dict[int, dict] = {}
    for anchor_id in matched_set:
        info = split_region_by_anchor.get(anchor_id)
        if not info:
            continue
        region_id = info.get("region_id")
        if region_id is not None:
            region_by_id[int(region_id)] = info

    if not region_by_id:
        return None, None

    for info in region_by_id.values():
        if set(info.get("anchor_ids", [])) == matched_set:
            safe_rect = info.get("safe_text_rect")
            if safe_rect and len(safe_rect) == 4:
                if (
                    cluster is not None
                    and len(matched_set) == 1
                    and safe_rect_is_too_short_for_short_vertical_source(cluster, safe_rect, info["rect"])
                ):
                    return info["rect"], f"split_region_short_vertical_fallback_R{info.get('region_id')}"
                return safe_rect, f"split_safe_text_rect_R{info.get('region_id')}"
            return info["rect"], f"split_region_fallback_R{info.get('region_id')}"

    if len(region_by_id) == 1:
        return None, None

    rects = [info["rect"] for info in region_by_id.values()]
    xs = [r[0] for r in rects]
    ys = [r[1] for r in rects]
    x2s = [r[0] + r[2] for r in rects]
    y2s = [r[1] + r[3] for r in rects]
    union = [min(xs), min(ys), max(x2s) - min(xs), max(y2s) - min(ys)]
    return union, "split_flood_region_union"


def edge_split_tg_anchored_rect(cluster: dict, flood_info: dict) -> list[int] | None:
    """방사형 누수로 split child가 길게 잡힌 edge rescue는 TG 주변으로 overlay rect를 당긴다."""
    if not flood_info.get("is_valid") or flood_info.get("region_type_guess") != "bubble":
        return None
    if not flood_info.get("split_parent_rect"):
        return None
    flags = {str(flag) for flag in flood_info.get("quality_flags", [])}
    if "edge_barrier_rescue" not in flags:
        return None
    anchor_ids = flood_info.get("anchor_ids") or []
    if len(anchor_ids) != 1 or len(cluster.get("matched_cluster") or []) != 1:
        return None

    bubble_rect = flood_info.get("bubble_rect")
    detail_rect = cluster_detail_bbox(cluster)
    if not bubble_rect or len(bubble_rect) != 4 or not detail_rect:
        return None

    bx, by, bw, bh = [int(v) for v in bubble_rect]
    dx, dy, dw, dh = [int(v) for v in detail_rect]
    if min(bw, bh, dw, dh) <= 0:
        return None

    bubble_cy = by + bh / 2
    detail_cy = dy + dh / 2
    height_ratio = bh / max(dh, 1)
    y_offset = detail_cy - bubble_cy
    if height_ratio < 2.35 or y_offset < max(42.0, dh * 0.42):
        return None

    target_w = int(round(min(bw, max(dw * 2.8, bw * 0.82, 96))))
    target_h = int(round(min(bh, max(dh * 1.85, bh * 0.58, 190))))
    detail_cx = dx + dw / 2
    nx = int(round(detail_cx - target_w / 2))
    ny = int(round(detail_cy - target_h / 2))
    nx = int(clamp(nx, bx, bx + bw - target_w))
    ny = int(clamp(ny, by, by + bh - target_h))
    return [nx, ny, max(1, target_w), max(1, target_h)]


def build_flood_info_from_regions_json(regions_json_path: Path) -> dict[int, dict]:
    """구형 *_regions.json을 flood_info_by_anchor 형식으로 변환.

    flood_vis.json이 없는 구형 파이프라인 출력(regions.json)에서
    bubble_rect 정보를 추출해 overlay_bbox_for_cluster에 활용.
    is_split_rect 판단은 불가하지만 fill_ratio 기반 tg_anchored 로직은 작동.
    """
    if not regions_json_path.exists():
        return {}
    try:
        data = json.loads(regions_json_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    regions = data.get("regions", [])
    result: dict[int, dict] = {}
    _type_map = {"bubble": "bubble", "narration_like": "narration_like", "unboxed": "noise_like"}
    for region in regions:
        region_type = region.get("type", "")
        bubble_rect = region.get("bubble_rect")
        anchor_ids = region.get("anchor_ids") or []
        if not bubble_rect or len(bubble_rect) != 4:
            continue
        region_type_guess = _type_map.get(region_type, "noise_like")
        is_valid = region_type in {"bubble", "narration_like"}
        quality_flags = region.get("quality_flags", [])
        touches_border = any("border=Y" in str(f) for f in quality_flags)
        # split_order: _regions.json 에는 split된 region에 기록됨
        split_order = region.get("split_order")
        split_order = int(split_order) if split_order is not None else -1
        # mask_centroid: dialogue_extractor 가 polygon mask 로 계산한 픽셀 무게중심
        mask_centroid = region.get("mask_centroid")  # [cx, cy] or None
        for anchor_id in anchor_ids:
            result[int(anchor_id)] = {
                "region_id": region.get("region_id"),
                "anchor_ids": [int(v) for v in anchor_ids],
                "bubble_rect": [int(v) for v in bubble_rect],
                "safe_text_rect": [int(v) for v in region.get("safe_text_rect", [])[:4]] if len(region.get("safe_text_rect", [])) >= 4 else None,
                "safe_text_rect_quality": region.get("safe_text_rect_quality"),
                "ocr_text_rects": [
                    [int(v) for v in rect[:4]]
                    for rect in region.get("ocr_text_rects", [])
                    if isinstance(rect, list) and len(rect) >= 4
                ],
                "region_type_guess": region_type_guess,
                "touches_image_border": touches_border,
                "is_valid": is_valid,
                "seed": None,
                "anchor_bbox": None,
                "split_order": split_order,
                "split_parent_rect": [int(v) for v in region.get("split_parent_rect", [])[:4]] if len(region.get("split_parent_rect", [])) >= 4 else None,
                "mask_centroid": mask_centroid,
                "quality_flags": quality_flags,  # round_score 파싱용
            }
    return result


# (Q1에 의해 _tg_anchored_overlay_rect 및 _OVERSIZED_BUBBLE_FILL_THRESHOLD 제거됨)
# bubble 타입이면 무조건 bubble_rect 사용 → inner_rect_for가 적절한 패딩을 적용


def shared_group_is_spatially_separated(
    group: list[int],
    flood_info_by_anchor: dict[int, dict],
    detail_rects: list[list[int]] | None = None,
) -> bool:
    """같은 bubble 안 TG들이 별도 sub-rect로 렌더할 만큼 떨어졌는지 판단한다."""
    if len(group) < 2:
        return False

    info = flood_info_by_anchor.get(int(group[0]), {})
    if info.get("segments_apart"):
        return True
    safe_rect = info.get("safe_text_rect")
    bubble_rect = info.get("bubble_rect")
    text_rects = info.get("ocr_text_rects") or detail_rects or []
    if not safe_rect or len(safe_rect) != 4 or not bubble_rect or len(bubble_rect) != 4:
        return False
    if len(text_rects) < 2:
        return False

    sx, sy, sw, sh = [int(v) for v in safe_rect]
    bx, by, bw, bh = [int(v) for v in bubble_rect]
    bubble_aspect = bh / max(bw, 1)
    round_score = _parse_round_score(info.get("quality_flags", []))
    # mask_centroid 키가 None으로 들어 있어도 safe rect 중심으로 대체한다.
    centroid = info.get("mask_centroid") or [sx + sw / 2, sy + sh / 2]
    cx, cy = centroid[0], centroid[1]

    centers = [(r[0] + r[2] / 2, r[1] + r[3] / 2) for r in text_rects]
    min_x = min(x for x, _ in centers)
    max_x = max(x for x, _ in centers)
    min_y = min(y for _, y in centers)
    max_y = max(y for _, y in centers)

    left_and_right = (
        min_x <= cx - sw * 0.20
        and max_x >= cx + sw * 0.20
        and max_x - min_x >= max(sw * 0.45, bw * 0.28)
    )
    above_and_below = (
        min_y <= cy - sh * 0.20
        and max_y >= cy + sh * 0.20
        and max_y - min_y >= max(sh * 0.45, bh * 0.28)
    )
    is_large_bubble = (bw * bh >= 120_000) or max(bw, bh) >= 380
    if not is_large_bubble:
        return False
    x_axis_far = is_large_bubble and max_x - min_x >= max(sw * 0.30, bw * 0.28)
    y_axis_far = is_large_bubble and max_y - min_y >= max(sh * 0.30, bh * 0.28)
    if round_score >= 0.80 and (bw * bh) < 120_000 and bubble_aspect >= 1.25:
        x_axis_far = False
        left_and_right = False
    if bubble_aspect >= 1.45 and round_score >= 0.65:
        left_and_right = False
        x_axis_far = False
    return bool(left_and_right or above_and_below or x_axis_far or y_axis_far)


def _shared_group_detail_rects_from_clusters(
    group: list[int],
    anchor_to_cluster: dict[int, dict],
) -> list[list[int]]:
    rects: list[list[int]] = []
    for anchor_id in group:
        cluster = anchor_to_cluster.get(int(anchor_id))
        if not cluster:
            continue
        rect = cluster_detail_bbox(cluster)
        if rect:
            rects.append(rect)
    return rects


def attach_text_group_lines(
    clusters: list[dict],
    shared_groups: dict[int, list[int]],
    flood_info_by_anchor: dict[int, dict],
    text_groups: list | None,
    overlay_guidance: dict | None = None,
) -> None:
    """겹친 글자 묶음의 자리를 자기 줄만으로 다시 잡고, 원문이 따로 놓인 말풍선을 표시한다(segments_apart).

    영역 전체에 수동값을 둔 말풍선은 나누지 않는다. 나누면 합친 상자에 맞춘 글과 자리가 두 상자에 똑같이 쓰인다.
    """
    edited = {key for key in overlay_region_overrides(overlay_guidance or {}) if "#" not in str(key)}
    lines = exclusive_line_rects([group for group in text_groups or [] if isinstance(group, dict)])
    translated: dict[int, int] = {}
    kept_whole: set[int] = set()
    overlapped: set[int] = set()
    by_anchor: dict[int, dict] = {}
    groups: set[tuple[int, ...]] = set()
    for cluster in clusters:
        matched = [int(v) for v in cluster.get("matched_cluster") or []]
        if len(matched) != 1 or cluster.get("source_segment_index") is None:
            continue
        translated[matched[0]] = translated.get(matched[0], 0) + 1
        if cluster.get("overlay_ref") in edited:
            kept_whole.add(matched[0])
        by_anchor[matched[0]] = cluster
        own, details = lines.get(matched[0]), cluster.get("matched_cluster_details") or []
        if own and len(details) == 1 and len(own) < len(details[0].get("lines") or []):
            overlapped.add(matched[0])
            box = union_rect(own)
            kept = [line for line in details[0]["lines"] if tuple(int(v) for v in (line.get("bbox") or [])[:4]) in own]
            cluster["matched_cluster_details"] = [{**details[0], "tight_rect": box, "bounding_rect": box, "lines": kept}]
    for anchor_id, group in shared_groups.items():
        members = [int(v) for v in group if int(v) in translated]
        if len(members) < 2 or kept_whole.intersection(members) or any(translated[v] != 1 or not lines.get(v) for v in members):
            continue
        groups.add(tuple(sorted(members)))
        safe_rect = flood_info_by_anchor.get(int(anchor_id), {}).get("safe_text_rect") or [0, 0, 0, 0]
        if groups_are_apart([lines[v] for v in members], safe_rect[2]):
            flood_info_by_anchor.setdefault(int(anchor_id), {})["segments_apart"] = True
    # 묶음이 겹쳤던 말풍선은 번역 조각(읽는 순서)과 묶음의 짝이 바뀌어 있을 수 있다. 자리를 읽는 순서대로 다시 짝짓는다.
    for members in groups:
        if not overlapped.intersection(members):
            continue
        pieces = sorted((by_anchor[v] for v in members), key=lambda cluster: int(cluster["source_segment_index"]))
        places = {v: {key: by_anchor[v].get(key) for key in ("matched_cluster", "matched_cluster_details")} for v in members}
        for cluster, anchor_id in zip(pieces, reading_order({v: lines[v] for v in members})):
            cluster.update(places[anchor_id])


def merge_unseparated_shared_segments(
    clusters: list[dict],
    shared_groups: dict[int, list[int]],
    flood_info_by_anchor: dict[int, dict],
    overlay_overrides: dict[str, dict] | None = None,
) -> list[dict]:
    """같은 bubble의 segment들이 가깝게 붙어 있으면 overlay에서 다시 한 문장으로 합친다."""
    overlay_overrides = overlay_overrides or {}
    anchor_to_cluster = {
        int(cluster.get("matched_cluster", [])[0]): cluster
        for cluster in clusters
        if len(cluster.get("matched_cluster") or []) == 1
    }

    def _has_segment_override(cluster: dict) -> bool:
        if cluster.get("overlay_ref_mode"):
            # 조각 수동값은 `tg:8,9#1`처럼 조각 번호가 붙은 키다. 조각 번호 없는 키(`tg:8,9`)는 영역 전체 수동값이라
            # 조각을 나눌 이유가 아니다. 영역을 다시 분석해 따로 번역된 두 조각이 한 영역으로 합쳐졌을 때 이 키로
            # 나누면 두 박스가 같은 text_override를 하나씩 그린다(3권 00107 R4 「응 응」).
            key = overlay_ref_key_for_cluster(cluster)
            return bool(key) and "#" in key and key in overlay_overrides
        key = overlay_key_for_cluster(cluster, flood_info_by_anchor)
        if key and (key in overlay_overrides or key.replace(":", "-") in overlay_overrides):
            return True
        try:
            sentence_id = cluster.get("sentence_id")
            return sentence_id is not None and f"s:{int(sentence_id)}" in overlay_overrides
        except (TypeError, ValueError):
            return False

    by_region: dict[object, list[dict]] = {}
    passthrough: list[dict] = []
    # 영역 참조 방식에서 조각 번호 없이 같은 영역 참조를 가진 조각들. 편집기는 영역 참조 하나에 박스 하나만 다루므로
    # (같은 키의 두 번째 박스는 보이지 않고, 수동 글은 두 박스에 똑같이 그려진다) 나눠 둘 수 없다. 늘 합친다.
    ref_counts = Counter(
        str(cluster["overlay_ref"]) for cluster in clusters
        if cluster.get("overlay_ref_mode") and cluster.get("overlay_ref") and cluster.get("source_segment_index") is None
    )
    # 글자 묶음 하나가 번역 조각 여러 개로 나뉜 경우. 조각마다 위치가 없어 같은 자리에 겹쳐 그려지므로 합친다.
    anchor_piece_counts = Counter(
        int(cluster["matched_cluster"][0]) for cluster in clusters
        if len(cluster.get("matched_cluster") or []) == 1 and cluster.get("source_segment_index") is not None
    )
    for cluster in clusters:
        matched = [int(v) for v in cluster.get("matched_cluster", [])]
        detail_rect = cluster_detail_bbox(cluster)
        if detail_rect and len(matched) == 1:
            anchor_id = int(matched[0])
            flood_info_by_anchor.setdefault(anchor_id, {})["anchor_bbox"] = detail_rect
        ref = str(cluster.get("overlay_ref") or "")
        if cluster.get("overlay_ref_mode") and cluster.get("source_segment_index") is None and ref_counts.get(ref, 0) > 1:
            if overlay_segment_mode_for_cluster(cluster, None, overlay_overrides) == "split":
                passthrough.append(cluster)
            else:
                by_region.setdefault(ref, []).append(cluster)
            continue
        if len(matched) != 1:
            passthrough.append(cluster)
            continue
        anchor_id = matched[0]
        group = shared_groups.get(anchor_id)
        if (
            cluster.get("source_segment_index") is not None
            and anchor_piece_counts.get(anchor_id, 0) > 1
            and not (group and len(group) > 1)
            and not any(_has_segment_override(piece) for piece in clusters if piece.get("matched_cluster") == cluster.get("matched_cluster"))
            and overlay_segment_mode_for_cluster(cluster, None, overlay_overrides) != "split"
        ):
            by_region.setdefault(("anchor", anchor_id), []).append(cluster)
            continue
        info = flood_info_by_anchor.get(anchor_id, {})
        region_id = info.get("region_id") or cluster.get("source_region_id")
        # 영역 참조 방식은 현재 영역 참조로 묶는다. 텍스트 기반 영역은 flood_info에 region_id가 없어 옛 번역 번호로
        # 묶이면, 다시 분석해 한 영역이 된 조각들이 서로 다른 영역으로 보여 박스 두 개(같은 키)가 된다.
        group_key: object = cluster.get("overlay_ref") if cluster.get("overlay_ref_mode") and cluster.get("overlay_ref") else region_id
        if not group or len(group) < 2 or group_key is None:
            passthrough.append(cluster)
            continue
        segment_mode = overlay_segment_mode_for_cluster(cluster, int(region_id) if region_id is not None else None, overlay_overrides)
        if segment_mode == "split":
            passthrough.append(cluster)
            continue
        group_clusters = [anchor_to_cluster.get(int(group_anchor)) for group_anchor in group]
        if segment_mode != "merge" and any(group_cluster and _has_segment_override(group_cluster) for group_cluster in group_clusters):
            passthrough.append(cluster)
            continue
        detail_rects = _shared_group_detail_rects_from_clusters(group, anchor_to_cluster)
        if segment_mode != "merge" and shared_group_is_spatially_separated(group, flood_info_by_anchor, detail_rects):
            passthrough.append(cluster)
            continue
        by_region.setdefault(group_key, []).append(cluster)

    merged: list[dict] = list(passthrough)
    for region_clusters in by_region.values():
        if len(region_clusters) == 1:
            merged.append(region_clusters[0])
            continue

        def _reading_key(cluster: dict) -> tuple[float, float]:
            segment_index = cluster.get("source_segment_index")
            if segment_index is not None:
                try:
                    return (float(segment_index), 0.0)
                except (TypeError, ValueError):
                    pass
            rect = cluster_detail_bbox(cluster) or cluster_bbox(cluster)
            x, y, w, h = [int(v) for v in rect]
            return (-(x + w / 2), y + h / 2)

        ordered = sorted(region_clusters, key=_reading_key)
        base = dict(ordered[0])
        merged_ids: list[int] = []
        merged_details: list[dict] = []
        translated_parts: list[str] = []
        source_parts: list[str] = []
        for cluster in ordered:
            merged_ids.extend(int(v) for v in cluster.get("matched_cluster", []))
            merged_details.extend(cluster.get("matched_cluster_details") or [])
            translated = (cluster.get("text_translated") or "").strip()
            source = (cluster.get("text") or cluster.get("ocr_text") or "").strip()
            if translated:
                translated_parts.append(translated)
            if source:
                source_parts.append(source)
        base["matched_cluster"] = merged_ids
        base["matched_cluster_details"] = merged_details
        # 위치는 첫 조각 것만 남기지 않고 모든 조각을 감싼다. 텍스트 기반 조각은 이 사각형에 그대로 그려진다.
        for key in ("unboxed_rect", "bounding_rect", "union_bbox", "source_region_rect"):
            if base.get(key):
                union = _union_rect([cluster.get(key) for cluster in ordered])
                if union is not None:
                    base[key] = union
        base["text_translated"] = "\n".join(translated_parts)
        base["text"] = "\n".join(source_parts)
        base["source_segment_index"] = None
        merged.append(base)
    return merged


def safe_rect_for_split_piece(cluster: dict, region_info_by_id: dict[int, dict]) -> list[int] | None:
    """자동으로 나뉜 말풍선 조각(`tg:3/s2`)의 글 자리.

    조각에는 앵커가 없어 앵커로 찾는 safe_text_rect를 못 쓴다. 그대로 두면 꼬리까지 포함한 외접 사각형의
    가운데에 글이 놓여 몸통 밖으로 치우친다.
    """
    try:
        region = region_info_by_id.get(int(cluster.get("source_region_id")), {})
    except (TypeError, ValueError):
        return None
    ref = cluster.get("source_region_ref")
    rect = region.get("safe_text_rect")
    if region.get("type") != "bubble" or (ref and region.get("region_ref") != ref):
        return None
    if not isinstance(rect, list) or len(rect) < 4 or min(rect[2], rect[3]) <= 0:
        return None
    return [int(v) for v in rect[:4]]


def overlay_bbox_for_cluster(
    cluster: dict,
    represented_anchor_ids: set[int],
    shared_groups: dict[int, list[int]],
    flood_info_by_anchor: dict[int, dict],
    split_region_by_anchor: dict[int, dict] | None = None,
) -> tuple[list[int], str]:
    bbox = cluster_bbox(cluster)
    matched = [int(v) for v in cluster.get("matched_cluster", [])]

    # bubble 계열은 먼저 split/bubble region을 확정하고, 그 region의 safe_text_rect를 기본 overlay rect로 쓴다.
    split_rect, split_source = overlay_rect_from_split_regions(
        matched,
        split_region_by_anchor or {},
        cluster,
    )
    if split_rect:
        return split_rect, split_source or "split_flood_region"

    for anchor_id in matched:
        flood_info = flood_info_by_anchor.get(anchor_id, {})
        group = shared_groups.get(anchor_id)
        safe_text_rect = flood_info.get("safe_text_rect")
        if (
            safe_text_rect
            and len(safe_text_rect) == 4
            and flood_info.get("is_valid")
            and flood_info.get("region_type_guess") == "bubble"
        ):
            edge_child_rect = edge_split_tg_anchored_rect(cluster, flood_info)
            if edge_child_rect:
                return edge_child_rect, f"edge_split_tg_anchored_rect_from_A{anchor_id}"
            if should_project_tg_inside_large_bubble(flood_info, group, matched):
                segment_rect = shared_segment_safe_rect(
                    cluster,
                    safe_text_rect,
                    group,
                    flood_info_by_anchor,
                )
                if segment_rect:
                    return segment_rect, f"shared_segment_safe_rect_from_A{anchor_id}"
                sub_rect = text_group_centered_sub_rect(
                    cluster,
                    safe_text_rect,
                    require_off_center=False,
                )
                if sub_rect:
                    return sub_rect, f"text_group_centered_sub_rect_from_A{anchor_id}"
            if len(matched) == 1 and should_anchor_single_tg_in_irregular_large_bubble(flood_info):
                centered = single_tg_centered_safe_rect(
                    cluster,
                    safe_text_rect,
                    flood_info.get("bubble_rect"),
                    allow_long_text=True,
                )
                if centered:
                    return centered, f"large_bubble_single_tg_safe_rect_from_A{anchor_id}"
            if (
                len(matched) == 1
                and safe_rect_is_too_short_for_short_vertical_source(
                    cluster,
                    safe_text_rect,
                    flood_info.get("bubble_rect"),
                )
            ):
                return flood_info.get("bubble_rect"), f"short_vertical_source_region_fallback_from_A{anchor_id}"
            return safe_text_rect, f"safe_text_rect_from_A{anchor_id}"

    # safe_text_rect가 없을 때만 bubble/fallback rect를 사용한다.
    for anchor_id in matched:
        flood_info = flood_info_by_anchor.get(anchor_id, {})
        bubble_rect = flood_info.get("bubble_rect")
        if not bubble_rect:
            continue
        if flood_info.get("is_valid") and flood_info.get("region_type_guess") == "bubble":
            edge_child_rect = edge_split_tg_anchored_rect(cluster, flood_info)
            if edge_child_rect:
                return edge_child_rect, f"edge_split_tg_anchored_rect_from_A{anchor_id}"
            return bubble_rect, f"bubble_rect_fallback_from_A{anchor_id}"
        if (
            flood_info.get("region_type_guess") == "narration_like"
            and flood_info.get("touches_image_border")
        ):
            return bubble_rect, f"narration_touch_boundary_fallback_from_A{anchor_id}"

    for anchor_id in matched:
        flood_info = flood_info_by_anchor.get(anchor_id, {})
        group = shared_groups.get(anchor_id)
        if group and not set(group).issubset(set(matched)):
            sub_rect = text_group_centered_sub_rect(
                cluster,
                flood_info.get("safe_text_rect"),
                require_off_center=False,
            )
            if sub_rect:
                return sub_rect, f"text_group_centered_sub_rect_from_A{anchor_id}"
            continue
    return bbox, "cluster_bbox"


def layout_fill_ratio(layout: Layout) -> float:
    _, _, inner_w, inner_h = layout.inner_rect
    inner_area = max(1, inner_w * inner_h)
    return (layout.measured_width * layout.measured_height) / inner_area


def layout_with_font_size(
    draw: ImageDraw.ImageDraw,
    layout: Layout,
    font_path: Path,
    font_size: int,
) -> Layout:
    """수동 지정 font size를 줄바꿈 유지 상태로 적용한다."""
    next_size = max(MIN_FIT_FONT_SIZE, int(font_size))
    if next_size == layout.font_size:
        return layout
    font = load_font(font_path, int(next_size))
    line_widths = [text_size(draw, font, line, vertical_dot_run=False)[0] for line in layout.lines]
    line_heights = [text_size(draw, font, line, vertical_dot_run=False)[1] for line in layout.lines]
    line_height = max(int(round(next_size * 1.14)), max(line_heights, default=next_size))
    measured_height = line_height * max(0, len(layout.lines) - 1) + max(line_heights, default=next_size)
    return Layout(
        font_size=next_size,
        lines=layout.lines,
        inner_rect=layout.inner_rect,
        line_height=line_height,
        measured_width=max(line_widths, default=0),
        measured_height=measured_height,
        target_lines=layout.target_lines,
    )


def grow_into_safe_rect(
    draw: ImageDraw.ImageDraw,
    layout: Layout,
    font_path: Path,
    font_size: int,
    safe_rect: list[int],
) -> Layout | None:
    """줄바꿈을 유지한 채 font_size로 키운다. 안쪽 여백은 써도 말풍선 안전 영역은 벗어나지 않을 때만, 아니면 None.

    가로쓰기만 다룬다. 글자마다 한 줄인 세로쓰기는 줄 간격 계산이 달라 None을 돌려준다.
    """
    if layout.columns or (len(layout.lines) > 1 and all(len(line) <= 1 for line in layout.lines)):
        return None
    grown = layout_with_font_size(draw, layout, font_path, font_size)
    ix, iy, iw, ih = layout.inner_rect
    sx, sy, sw, sh = [int(v) for v in safe_rect[:4]]
    center_x, center_y = ix + iw / 2, iy + ih / 2
    half_w = min(center_x - sx, sx + sw - center_x)
    half_h = min(center_y - sy, sy + sh - center_y)
    # 안전 영역 끝까지 채우면 타원 말풍선에서는 글자가 테두리에 닿으므로 8%는 남긴다.
    if grown.measured_width > half_w * 2 * 0.92 or grown.measured_height > half_h * 2 * 0.92:
        return None
    grown.inner_rect = (int(center_x - half_w), int(center_y - half_h), int(half_w * 2), int(half_h * 2))
    return grown


def area_based_font_cap(inner_w: int, inner_h: int, is_unboxed: bool) -> int:
    area_root = math.sqrt(max(1, inner_w * inner_h))
    if is_unboxed:
        return int(round(clamp(area_root * 0.22 + scaled_px(8), UNBOXED_MAX_FONT_SIZE, scaled_px(56))))
    return int(round(clamp(area_root * 0.24 + scaled_px(8), scaled_px(30), scaled_px(58))))


def should_rescue_area_fit(raw: Layout, page_max_size: int, is_unboxed: bool) -> bool:
    _, _, inner_w, inner_h = raw.inner_rect
    inner_area = inner_w * inner_h
    if raw.font_size <= page_max_size + 3:
        return False
    fill_ratio = layout_fill_ratio(raw)
    if fill_ratio > (0.68 if is_unboxed else 0.62):
        return False
    if is_unboxed:
        return inner_area >= 52000 and fill_ratio >= 0.55
    return inner_area >= 18000 and fill_ratio >= 0.45


def _get_split_order_for_cluster(
    cluster: dict,
    split_region_by_anchor: dict[int, dict],
    flood_info_by_anchor: dict[int, dict],
) -> int:
    """cluster 의 matched_cluster anchor_ids 를 기반으로 split_order 를 결정.

    우선순위:
    1. split_region_by_anchor (현재 파이프라인 _regions.json 유래)
    2. flood_info_by_anchor (구형 _regions.json fallback 유래)
    3. -1 (split_order 정보 없음 — bias 미적용)
    """
    for anchor_id in cluster.get("matched_cluster", []):
        aid = int(anchor_id)
        info = split_region_by_anchor.get(aid)
        if info and info.get("split_order", -1) >= 0:
            return int(info["split_order"])
        info = flood_info_by_anchor.get(aid)
        if info and info.get("split_order", -1) >= 0:
            return int(info["split_order"])
    return -1


# split_cap_reference_layout 결과 캐시(키: 원문·영역·폰트 등 입력). 서버가 떠 있는 동안 재사용한다.
_SPLIT_CAP_LAYOUT_CACHE: dict[tuple, "Layout"] = {}


# 나뉜 말풍선 형제의 글자가 이보다 가까우면(글자 크기 대비) 붙어 읽히는 것으로 보고 옮긴다.
SPLIT_SIBLING_NEAR_RATIO = 0.35
# 옮길 때 벌리는 간격. 넓은 것부터 자리가 나는 값을 쓴다.
SPLIT_SIBLING_GAP_RATIOS = (0.8, 0.6, 0.4, 0.2)
# 자리가 없을 때 글자를 줄이는 한도(원래 크기 대비)
SPLIT_SIBLING_MIN_FONT_RATIO = 0.7


# 왼쪽·오른쪽 정렬한 가로쓰기 글을 박스 경계에서 띄우는 거리(글자 크기 대비)
TEXT_ALIGN_INDENT = {"left": 0.35, "right": 0.6}


def inset_for_text_align(layout: Layout, text_align: str) -> Layout:
    """정렬한 쪽에 여백을 둔다. 남는 폭 안에서만 띄우므로 글자 크기와 줄은 바뀌지 않는다."""
    ratio = TEXT_ALIGN_INDENT.get(text_align)
    if not ratio or layout_columns(layout) or layout_uses_vertical_dot_runs(layout):
        return layout
    ix, iy, iw, ih = layout.inner_rect
    indent = min(int(round(layout.font_size * ratio)), int(iw - layout.measured_width))
    if indent <= 0:
        return layout
    return replace(layout, inner_rect=(ix + indent if text_align == "left" else ix, iy, iw - indent, ih))


def layout_line_boxes(
    draw: ImageDraw.ImageDraw,
    layout: Layout,
    font_path: Path,
    text_align: str = "center",
) -> list[list[int]]:
    """가로쓰기 글을 그렸을 때 줄마다 차지하는 사각형. draw_text_block_pil과 같은 자리 계산을 쓴다."""
    font = load_font(font_path, layout.font_size)
    ix, iy, iw, ih = layout.inner_rect
    top, bottom = layout_visual_y_bounds(draw, font, layout, vertical_dot_run=False)
    y = centered_draw_y_for_visual_bounds(float(iy), float(ih), top, bottom)
    y = clamp_draw_y_to_visual_bounds(y, float(iy), float(ih), top, bottom)
    boxes: list[list[int]] = []
    for idx, line in enumerate(layout.lines):
        if not line:
            continue
        width, _ = text_size(draw, font, line, vertical_dot_run=False)
        line_top, line_bottom = text_visual_y_bounds(draw, font, line, vertical_dot_run=False)
        x = ix if text_align == "left" else ix + iw - width if text_align == "right" else ix + (iw - width) / 2
        line_y = y + idx * layout.line_height
        boxes.append([
            int(math.floor(x)), int(math.floor(line_y + line_top)),
            int(math.ceil(width)), int(math.ceil(line_bottom - line_top)),
        ])
    return boxes


def _line_boxes_collide(first: list[list[int]], second: list[list[int]], gap: float) -> bool:
    return any(
        a[0] < b[0] + b[2] + gap and b[0] < a[0] + a[2] + gap
        and a[1] < b[1] + b[3] + gap and b[1] < a[1] + a[3] + gap
        for a in first for b in second
    )


def _shift_into_region(
    boxes: list[list[int]],
    region: dict,
    obstacles: list[list[int]],
    gap: float,
) -> tuple[int, int] | None:
    """줄 사각형이 모두 영역 윤곽 안에 들고 obstacles와 겹치지 않는 가장 가까운 이동량. 없으면 None."""
    outline = np.array(region.get("polygon") or region.get("contour") or [], dtype=np.int32).reshape(-1, 2)
    if len(outline) < 3 or not boxes:
        return None
    rx, ry = outline.min(axis=0)
    rw, rh = outline.max(axis=0) - (rx, ry) + 1
    free = np.zeros((int(rh), int(rw)), dtype=np.uint8)
    cv2.fillPoly(free, [outline - (rx, ry)], 1)
    for ox, oy, ow, oh in obstacles:
        x1, y1 = max(0, int(ox - gap - rx)), max(0, int(oy - gap - ry))
        x2, y2 = int(math.ceil(ox + ow + gap - rx)), int(math.ceil(oy + oh + gap - ry))
        if x2 > 0 and y2 > 0:
            free[y1:y2, x1:x2] = 0
    blocked = cv2.integral((1 - free).astype(np.uint8))
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
    xs = np.arange(int(rx - left), int(rx + rw - right) + 1)
    ys = np.arange(int(ry - top), int(ry + rh - bottom) + 1)
    if not len(xs) or not len(ys):
        return None
    cost = np.zeros((len(ys), len(xs)), dtype=np.int64)
    for bx, by, bw, bh in boxes:
        x0, y0 = xs + int(bx - rx), (ys + int(by - ry))[:, None]
        cost += blocked[y0 + bh, x0 + bw] - blocked[y0, x0 + bw] - blocked[y0 + bh, x0] + blocked[y0, x0]
    fits = cost == 0
    if not fits.any():
        return None
    distance = np.where(fits, xs[None, :] ** 2 + ys[:, None] ** 2, np.iinfo(np.int64).max)
    row, col = np.unravel_index(int(distance.argmin()), distance.shape)
    return int(xs[col]), int(ys[row])


def separate_split_siblings(
    draw: ImageDraw.ImageDraw,
    prepared: list[tuple],
    image: np.ndarray,
    region_info_by_ref: dict[str, dict] | None,
    flood_info_by_anchor: dict[int, dict],
    overlay_overrides: dict,
) -> None:
    """한 말풍선을 나눈 형제끼리 글자가 겹치면 각자 자기 칸 안에서 옮긴다(prepared를 직접 고친다).

    칸을 가르는 선이 비스듬하면 두 칸의 사각형이 서로 겹쳐, 사각형 가운데에 놓은 글이 붙는다.
    그대로 두고도 안 겹치는 글은 건드리지 않는다. 자리나 크기를 직접 정한 글은 옮기지 않고 피할 대상으로만 쓴다.
    """
    groups: dict[tuple, list[int]] = {}
    for idx, item in enumerate(prepared):
        region = (region_info_by_ref or {}).get(str(item[0].get("overlay_ref") or ""))
        parent = (region or {}).get("split_parent_rect")
        if not parent or len(parent) < 4 or item[4] is None or item[0].get("location") == "unboxed":
            continue
        if layout_columns(item[4]) or layout_uses_vertical_dot_runs(item[4]):
            continue
        groups.setdefault(tuple(int(v) for v in parent[:4]), []).append(idx)

    for indices in groups.values():
        if len(indices) < 2:
            continue
        overrides = {i: overlay_override_for_cluster(prepared[i][0], flood_info_by_anchor, overlay_overrides) for i in indices}
        active = [i for i in indices if not overlay_override_restores_original(overrides[i])]

        def boxes_of(i: int, layout: Layout | None = None) -> list[list[int]]:
            set_stroke_tracking(overlay_override_stroke_width(overrides[i], default_stroke_width(prepared[i][0], image)))
            return layout_line_boxes(draw, layout or prepared[i][4], prepared[i][6], overlay_override_text_align(overrides[i]))

        boxes = {i: boxes_of(i) for i in active}
        # 글이 적은 쪽부터 옮긴다. 긴 글보다 움직일 자리가 많다.
        for i in sorted(active, key=lambda n: sum(b[2] * b[3] for b in boxes[n])):
            others = [b for j in active if j != i for b in boxes[j]]
            if overrides[i].get("safe_text_rect") or overlay_override_rotation_deg(overrides[i]):
                continue
            if not _line_boxes_collide(boxes[i], others, prepared[i][4].font_size * SPLIT_SIBLING_NEAR_RATIO):
                continue
            item = prepared[i]
            region = region_info_by_ref[str(item[0]["overlay_ref"])]
            layout = item[4]
            sizes = [layout.font_size]
            if not (overrides[i].get("font_size") or item[13]):
                sizes += range(layout.font_size - 2, int(layout.font_size * SPLIT_SIBLING_MIN_FONT_RATIO) - 1, -2)
            for size in sizes:
                candidate = layout
                if size != layout.font_size:
                    candidate = choose_layout(
                        draw, item[1], item[2], (image.shape[1], image.shape[0]), item[6],
                        max_font_size=size, src_line_count=item[5], is_split_rect=item[7], split_order=item[8],
                        mask_centroid=item[9], round_score=item[10],
                        force_horizontal_layout=True,
                        preserve_explicit_lines=isinstance(overrides[i].get("text_override"), str),
                        strict_max_font_size=True,
                    )
                if candidate is None:
                    continue
                candidate_boxes = boxes_of(i, candidate)
                shift = next(
                    (
                        found for ratio in SPLIT_SIBLING_GAP_RATIOS
                        if (found := _shift_into_region(candidate_boxes, region, others, candidate.font_size * ratio)) is not None
                    ),
                    None,
                )
                if shift is None:
                    continue
                ix, iy, iw, ih = candidate.inner_rect
                moved = replace(candidate, inner_rect=(ix + shift[0], iy + shift[1], iw, ih))
                prepared[i] = (*item[:4], moved, *item[5:])
                boxes[i] = boxes_of(i)
                break


def prepare_page_layouts(
    image: np.ndarray,
    clusters: list[dict],
    shared_groups: dict[int, list[int]] | None = None,
    flood_info_by_anchor: dict[int, dict] | None = None,
    split_region_by_anchor: dict[int, dict] | None = None,
    region_info_by_id: dict[int, dict] | None = None,
    font_path: Path = FONT_PATH,
    overlay_guidance: dict | None = None,
    region_info_by_ref: dict[str, dict] | None = None,
    body_font_pt: int | None = None,
    only: Callable[[list[dict]], list[dict]] | None = None,
) -> list[tuple[dict, str, list[int], str, Layout, int, Path]]:
    """body_font_pt: 프로젝트 대표 글자 크기(세로 1920px 기준). 자동 크기가 이 값에 가까우면 이 크기로 맞춘다.
    only: 배치할 조각을 고르는 함수(편집 중 한 박스만 그릴 때). 영역 판단은 쪽 전체 조각으로 한 뒤에 거른다."""
    pil = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil)
    img_w, img_h = pil.size
    # 해상도 배율은 apply_text_overlay가 페이지마다 정한다(여기서 바꾸면 다른 호출에 남는다).
    shared_groups = shared_groups or {}
    flood_info_by_anchor = flood_info_by_anchor or {}
    split_region_by_anchor = split_region_by_anchor or {}
    region_info_by_id = region_info_by_id or {}
    overlay_overrides = overlay_region_overrides(overlay_guidance or {})
    clusters = merge_unseparated_shared_segments(clusters, shared_groups, flood_info_by_anchor, overlay_overrides)
    represented_region_ids = {
        int(region_id)
        for cluster in clusters
        if not cluster.get("overlay_ref_mode")
        for region_id in [region_id_for_cluster(cluster, flood_info_by_anchor)]
        if region_id is not None
    }
    represented_refs = {str(c["overlay_ref"]) for c in clusters if c.get("overlay_ref_mode") and c.get("overlay_ref")}
    synthetic_clusters: list[dict] = []
    for key, override in overlay_overrides.items() if region_info_by_ref is not None else []:
        # 영역 참조 방식: 번역 조각이 없는 현재 영역에 사용자가 직접 입력한 글자를 그린다.
        if "#" in key or key in represented_refs:
            continue
        free_box = is_free_box_key(key)
        # 자유 텍스트 박스: 영역 없이 사용자가 그린 박스(safe_text_rect)에 글자를 그린다.
        region_info = {} if free_box else region_info_by_ref.get(key)
        text_override = override.get("text_override")
        if (not free_box and not region_info) or not isinstance(text_override, str) or not text_override.strip():
            continue
        rect = (
            override.get("safe_text_rect")
            or region_info.get("safe_text_rect")
            or region_info.get("bubble_rect")
            or region_info.get("unboxed_rect")
            or region_info.get("source_rect")
        )
        if not isinstance(rect, list) or len(rect) < 4:
            continue
        rect = [int(v) for v in rect[:4]]
        region_type = str(region_info.get("type") or region_info.get("region_type_guess") or "")
        synthetic_clusters.append({
            "matched_cluster": [int(v) for v in region_info.get("anchor_ids", []) if str(v).lstrip("-").isdigit()],
            "source_region_id": region_info.get("region_id"),
            "overlay_ref_mode": True,
            "overlay_ref": key,
            "current_region_id": region_info.get("region_id"),
            "location": "unboxed" if region_type == "unboxed" else "bubble",
            "source_method": "manual_overlay_free_box" if free_box else "manual_overlay_text_override",
            "overlay_free_box": free_box,
            "text_translated": text_override.strip(),
            "overlay_rect": rect,
            "bounding_rect": rect,
            "matched_cluster_details": [{"bounding_rect": rect, "lines": [{"bbox": rect}]}],
        })
        represented_refs.add(key)
    for key, override in overlay_overrides.items() if region_info_by_ref is None else []:
        if ":" in key or key.startswith("s:"):
            continue
        try:
            region_id = int(str(key).split("-", 1)[0])
        except (TypeError, ValueError):
            continue
        if region_id in represented_region_ids:
            continue
        text_override = override.get("text_override")
        if not isinstance(text_override, str) or not text_override.strip():
            continue
        region_info = region_info_by_id.get(region_id, {})
        rect = (
            override.get("safe_text_rect")
            or region_info.get("safe_text_rect")
            or region_info.get("bubble_rect")
            or region_info.get("unboxed_rect")
            or region_info.get("source_rect")
        )
        if not isinstance(rect, list) or len(rect) < 4:
            continue
        rect = [int(v) for v in rect[:4]]
        region_type = str(region_info.get("type") or region_info.get("region_type_guess") or "")
        synthetic_clusters.append({
            "matched_cluster": [int(v) for v in region_info.get("anchor_ids", []) if str(v).lstrip("-").isdigit()],
            "source_region_id": region_id,
            "location": "unboxed" if region_type == "unboxed" else "bubble",
            "source_method": "manual_overlay_text_override",
            "text_translated": text_override.strip(),
            "overlay_rect": rect,
            "bounding_rect": rect,
            "matched_cluster_details": [{"bounding_rect": rect, "lines": [{"bbox": rect}]}],
        })
        represented_region_ids.add(region_id)
    if synthetic_clusters:
        # 자유 텍스트 박스는 맨 뒤에 둔다. 기본 글자 크기를 앞서 배치한 대사 크기로 정하기 때문이다.
        synthetic_clusters.sort(key=lambda c: bool(c.get("overlay_free_box")))
        clusters = [*clusters, *synthetic_clusters]
    represented_anchor_ids = {
        int(anchor_id)
        for cluster in clusters
        for anchor_id in cluster.get("matched_cluster", [])
    }
    if only is not None:
        clusters = only(clusters)
    # (cluster, text, bbox, bbox_source, layout, src_lc, font_path, is_split_rect, split_order, mask_centroid)
    prepared: list[tuple[dict, str, list[int], str, Layout, int, Path, bool, int, list | None]] = []
    deferred_cap_args: dict[int, dict] = {}
    free_box_cap_cache: list[int | None] = []
    body_px = scaled_px(body_font_pt) if body_font_pt else None

    def free_box_font_cap() -> int | None:
        """자유 텍스트 박스의 기본 글자 크기 상한: 이 쪽 대사를 프리셋대로 그린 크기의 중앙값.

        대사가 하나도 없으면 원본 글자 크기 상한(프리셋 배수)의 중앙값을 쓰고, 그것도 없으면 상한 없이 박스를 채운다.
        """
        if free_box_cap_cache:
            return free_box_cap_cache[0]
        sizes = [
            int(item[4].font_size) for item in prepared
            if item[4] is not None and not item[0].get("overlay_free_box") and item[0].get("location") != "unboxed"
        ] or [int(item[4].font_size) for item in prepared if item[4] is not None and not item[0].get("overlay_free_box")]
        if not sizes:
            sizes = [int(info.get("source_font_cap") or 0) for info in flood_info_by_anchor.values()]
            sizes = [size for size in sizes if size > 0]
        cap = int(round(float(np.median(sizes)))) if sizes else None
        free_box_cap_cache.append(cap)
        return cap

    for cluster in clusters:
        override = overlay_override_for_cluster(cluster, flood_info_by_anchor, overlay_overrides)
        set_stroke_tracking(overlay_override_stroke_width(override, default_stroke_width(cluster, image)))
        default_text = str(cluster.get("text_translated") or "").strip()
        has_text_override = isinstance(override.get("text_override"), str)
        if has_text_override:
            text = str(override.get("text_override") or "").strip()
        else:
            text = default_text
        if not text:
            continue
        is_unboxed = cluster.get("location") == "unboxed"
        if is_unboxed:
            # LaMa 대상: 원본 TG bbox(unboxed_rect) 사용. flood_vis 없이도 올바른 위치에 그림
            unboxed_rect = cluster.get("unboxed_rect")
            bbox = [int(v) for v in unboxed_rect] if unboxed_rect and len(unboxed_rect) == 4 else cluster_bbox(cluster)
            bbox_source = "unboxed_rect"
        else:
            bbox, bbox_source = overlay_bbox_for_cluster(
                cluster,
                represented_anchor_ids,
                shared_groups,
                flood_info_by_anchor,
                split_region_by_anchor,
            )
            if bbox_source == "cluster_bbox" and not cluster.get("matched_cluster"):
                piece_rect = safe_rect_for_split_piece(cluster, region_info_by_id)
                if piece_rect:
                    bbox, bbox_source = piece_rect, f"safe_text_rect_from_R{cluster.get('source_region_id')}"
        auto_bbox = list(bbox)
        auto_bbox_source = bbox_source
        override_rect = override.get("safe_text_rect")
        if isinstance(override_rect, list) and len(override_rect) >= 4:
            bbox = [int(v) for v in override_rect[:4]]
            bbox_source = "manual_overlay_safe_text_rect"
        # split rect는 split_order bias를 적용하고, safe rect는 이미 mask/centroid clue라 중앙정렬한다.
        is_safe_rect = "safe_text_rect" in bbox_source
        is_split_rect = "split_flood_region" in bbox_source or is_safe_rect
        # split_order: split flood region에만 bias 적용. safe_text_rect에는 적용하지 않는다.
        split_order = (
            _get_split_order_for_cluster(cluster, split_region_by_anchor, flood_info_by_anchor)
            if is_split_rect and not is_safe_rect
            else -1
        )
        src_lc = cluster_line_count(cluster)
        base_cluster_font_path = font_path_for_cluster(cluster, font_path)
        cluster_font_path = font_path_from_overlay_override(override, font_path, cluster)
        # mask_centroid / round_score: cluster의 첫 anchor id 기준으로 flood_info_by_anchor에서 추출
        # TG 중심 sub-rect는 이미 원본 TG center clue를 반영하므로 region centroid 보정을 다시 적용하지 않는다.
        cluster_anchor_ids = [int(aid) for aid in cluster.get("matched_cluster", [])]
        use_mask_centroid = "text_group_centered_sub_rect" not in bbox_source
        mask_centroid = None
        round_score = -1.0
        for _aid in cluster_anchor_ids:
            fi = flood_info_by_anchor.get(_aid, {})
            if use_mask_centroid and mask_centroid is None:
                mc = fi.get("mask_centroid")
                if mc is not None:
                    mask_centroid = mc
            if round_score < 0.0:
                qf = fi.get("quality_flags", [])
                rs = _parse_round_score(qf)
                if rs >= 0.0:
                    round_score = rs
            if mask_centroid is not None and round_score >= 0.0:
                break
        # integrated.json quality_flags fallback (regions.json 없을 때)
        if round_score < 0.0:
            for _aid in cluster_anchor_ids:
                rs = _parse_round_score(cluster.get("quality_flags", []))
                if rs >= 0.0:
                    round_score = rs
                    break
        source_target = int(cluster.get("source_target_px") or 0)
        unify_px = source_target or body_px
        fvs = should_force_vertical_short_interjection(cluster, text)
        fvt = should_try_vertical_title_layout(cluster, text)
        force_vertical = bool(override.get("force_vertical"))
        force_horizontal = bool(override.get("force_horizontal"))
        has_manual_layout_override = overlay_override_has_manual_layout(override)
        try:
            font_size_delta = int(override.get("font_size_delta", 0) or 0)
        except (TypeError, ValueError):
            font_size_delta = 0
        try:
            font_size_override = int(override.get("font_size", 0) or 0)
        except (TypeError, ValueError):
            font_size_override = 0
        if font_size_override:
            # 고정 크기가 있으면 예전 상대 조절(delta)은 이미 그 크기에 들어 있다(첫 편집 고정이 렌더 크기를 저장).
            # 다시 더하면 두 번 줄거나 커진다(2권 00008 tg:2,5: 39 → 25).
            font_size_delta = 0
        if has_manual_layout_override:
            cap_text = default_text or text
            cap_is_safe_rect = "safe_text_rect" in auto_bbox_source
            cap_is_split_rect = "split_flood_region" in auto_bbox_source or cap_is_safe_rect
            cap_split_order = (
                _get_split_order_for_cluster(cluster, split_region_by_anchor, flood_info_by_anchor)
                if cap_is_split_rect and not cap_is_safe_rect
                else -1
            )
            # 같은 말풍선에서 갈라진 형제와 크기 상한을 맞출 때만 쓰는 기준이라, 형제 그룹에 걸릴 때까지 계산을 미룬다.
            # 직접 고친 텍스트·크기에는 필요 없고, 긴 글은 자동 맞춤 탐색이 수 초 걸린다.
            deferred_cap_args[len(prepared)] = dict(
                cap_text=cap_text, auto_bbox=auto_bbox, font_path=base_cluster_font_path, is_unboxed=is_unboxed,
                src_lc=src_lc, is_split_rect=cap_is_split_rect, split_order=cap_split_order,
                mask_centroid=mask_centroid, round_score=round_score, fvs=fvs, fvt=fvt,
            )
        explicit_override_lines = [line.strip() for line in text.splitlines() if line.strip()]
        # 직접 고친 글 + 고정 크기면 줄을 다시 나누거나 크기를 다시 고르지 않는다. 한 줄도 그대로 한 줄로 둔다
        # (단 세로쓰기를 고른 한 줄은 세로 배치를 위해 자동 경로로 보낸다).
        # 세로쓰기에서 줄바꿈은 열 나눔이다(첫 줄이 오른쪽 열). 예전 형식(글자마다 한 줄)은 한 열로 아래 경로를 탄다.
        vertical_columns = vertical_text_columns(text) if force_vertical and has_text_override else None
        if vertical_columns:
            columns_inner = inner_rect_for(
                bbox, (img_w, img_h), is_unboxed=is_unboxed, is_split_rect=is_split_rect,
                split_order=split_order, mask_centroid=mask_centroid, round_score=round_score,
            )
            if font_size_override:
                raw = vertical_columns_layout(draw, vertical_columns, columns_inner, cluster_font_path, font_size=font_size_override)
            else:
                caps = [
                    int(flood_info_by_anchor.get(int(aid), {}).get("source_font_cap") or 0)
                    for aid in source_size_anchor_ids(cluster)
                ]
                caps = [source_target] if source_target else [cap for cap in caps if cap > 0]
                if not caps and cluster.get("overlay_free_box") and free_box_font_cap():
                    caps = [free_box_font_cap()]
                raw = vertical_columns_layout(
                    draw, vertical_columns, columns_inner, cluster_font_path, max_font_size=max(caps) if caps else None,
                )
                if snaps_to_body_font(raw.font_size, unify_px) and not font_size_delta:
                    raw = vertical_columns_layout(draw, vertical_columns, columns_inner, cluster_font_path, max_font_size=unify_px)
                if font_size_delta:
                    raw = vertical_columns_layout(
                        draw, vertical_columns, columns_inner, cluster_font_path, font_size=raw.font_size + font_size_delta,
                    )
            prepared.append((cluster, text, bbox, bbox_source, raw, src_lc, cluster_font_path, is_split_rect, split_order, mask_centroid, round_score, fvs, fvt, font_size_delta, raw.font_size, True))
            continue
        use_manual_lines = bool(font_size_override and has_text_override and explicit_override_lines) and (
            len(explicit_override_lines) > 1 or not force_vertical
        )
        if use_manual_lines:
            manual_inner = inner_rect_for(
                bbox,
                (img_w, img_h),
                is_unboxed=is_unboxed,
                is_split_rect=is_split_rect,
                split_order=split_order,
                mask_centroid=mask_centroid,
                round_score=round_score,
            )
            raw = layout_from_manual_lines_with_font_size(
                draw,
                # 공백 줄(세로쓰기 띄어쓰기 칸)을 살리도록 원래 줄을 넘긴다. 빈 줄은 함수 안에서 거른다.
                join_vertical_marks(text.splitlines()) if force_vertical else text.splitlines(),
                manual_inner,
                cluster_font_path,
                font_size_override,
                target_lines=len(explicit_override_lines),
                horizontal=force_horizontal,
            )
        else:
            raw = choose_layout(
                draw, text, bbox, (img_w, img_h), cluster_font_path,
                is_unboxed=is_unboxed, src_line_count=src_lc, is_split_rect=is_split_rect,
                split_order=split_order, mask_centroid=mask_centroid, round_score=round_score,
                force_vertical_short_interjection=fvs,
                force_vertical_title_layout=fvt,
                force_vertical_layout=force_vertical,
                force_horizontal_layout=force_horizontal,
                preserve_explicit_lines=has_text_override,
            )
        pre_manual_layout = raw
        if font_size_override and not use_manual_lines:
            raw = layout_with_font_size(draw, raw, cluster_font_path, font_size_override)
        if font_size_delta:
            raw = layout_with_font_size_delta(draw, raw, cluster_font_path, font_size_delta)
        has_manual_font_size_override = bool(font_size_override or font_size_delta)
        if not has_manual_font_size_override and should_soften_unboxed_tg_bbox_layout(cluster, bbox_source):
            softened_cap = softened_unboxed_tg_bbox_font_cap(raw.font_size)
            if softened_cap < raw.font_size:
                softened = choose_layout(
                    draw, text, bbox, (img_w, img_h), cluster_font_path,
                    max_font_size=softened_cap,
                    is_unboxed=is_unboxed, src_line_count=src_lc, is_split_rect=is_split_rect,
                    split_order=split_order, mask_centroid=mask_centroid, round_score=round_score,
                    force_vertical_short_interjection=fvs,
                    force_vertical_title_layout=fvt,
                    force_vertical_layout=force_vertical,
                    force_horizontal_layout=force_horizontal,
                    preserve_explicit_lines=has_text_override,
                )
                if softened is not None:
                    raw = softened
        # 원본 글자 크기 상한: 말풍선을 꽉 채우지 않고 원본 글자 크기의 배수까지만 쓴다. 정한 크기로 줄을 다시
        # 나누고(한 줄 글자 수를 역산), 그래도 넘치면 choose_layout이 더 줄인다. 직접 고친 크기는 건드리지 않는다.
        if not has_manual_font_size_override and raw is not None:
            caps = [
                int(flood_info_by_anchor.get(int(aid), {}).get("source_font_cap") or 0)
                for aid in source_size_anchor_ids(cluster)
            ]
            caps = [source_target] if source_target else [cap for cap in caps if cap > 0]
            if not caps and cluster.get("overlay_free_box") and free_box_font_cap():
                caps = [free_box_font_cap()]
            source_cap = max(caps) if caps else None
            if source_cap is not None and raw.font_size > source_cap:
                capped = choose_layout(
                    draw, text, bbox, (img_w, img_h), cluster_font_path,
                    max_font_size=source_cap,
                    is_unboxed=is_unboxed, src_line_count=src_lc, is_split_rect=is_split_rect,
                    split_order=split_order, mask_centroid=mask_centroid, round_score=round_score,
                    force_vertical_short_interjection=fvs,
                    force_vertical_title_layout=fvt,
                    force_vertical_layout=force_vertical,
                    force_horizontal_layout=force_horizontal,
                    preserve_explicit_lines=has_text_override,
                    strict_max_font_size=True,
                )
                if capped is not None:
                    raw = capped
            # 대표 글자 크기: 가까운 크기는 하나로 맞춘다. 키울 때도 말풍선 안전 영역에 들어가는 만큼만 커진다.
            if snaps_to_body_font(raw.font_size, unify_px):
                unified = choose_layout(
                    draw, text, bbox, (img_w, img_h), cluster_font_path,
                    max_font_size=unify_px,
                    is_unboxed=is_unboxed, src_line_count=src_lc, is_split_rect=is_split_rect,
                    split_order=split_order, mask_centroid=mask_centroid, round_score=round_score,
                    force_vertical_short_interjection=fvs,
                    force_vertical_title_layout=fvt,
                    force_vertical_layout=force_vertical,
                    force_horizontal_layout=force_horizontal,
                    preserve_explicit_lines=has_text_override,
                    strict_max_font_size=True,
                )
                if unified is not None and (raw.font_size > unify_px or unified.font_size > raw.font_size):
                    raw = unified
                if raw.font_size < unify_px and "safe_text_rect" in bbox_source:
                    raw = grow_into_safe_rect(draw, raw, cluster_font_path, unify_px, bbox) or raw
            if source_target and has_text_override and explicit_override_lines:
                # 크기만 자동으로 정하고 사용자가 정한 줄과 세로쓰기 띄어쓰기 칸은 그대로 쓴다.
                manual_rows = join_vertical_marks(text.splitlines()) if force_vertical else text.splitlines()
                kept = layout_from_manual_lines_with_font_size(
                    draw, manual_rows, raw.inner_rect, cluster_font_path, raw.font_size, target_lines=len(explicit_override_lines),
                    horizontal=force_horizontal,
                )
                stacked = len(explicit_override_lines) == 1 and len(raw.lines) > 1 and (force_vertical or all(len(row) <= 1 for row in raw.lines))
                if kept.lines != raw.lines and not stacked and not raw.columns:  # 한 줄짜리를 세로로 세운 배치는 그대로 둔다
                    raw = kept
        if raw is not None:
            raw = layout_with_blank_lines(raw, override, force_horizontal)
        if (font_size_delta or font_size_override) and pre_manual_layout is not None:
            split_cap_font_size = pre_manual_layout.font_size
        else:
            split_cap_font_size = raw.font_size if raw is not None else 0
        prepared.append((cluster, text, bbox, bbox_source, raw, src_lc, cluster_font_path, is_split_rect, split_order, mask_centroid, round_score, fvs, fvt, font_size_delta, split_cap_font_size, has_manual_layout_override))

    # ── Split 버블 폰트 균일화 (2nd pass) ──────────────────────────────────────
    # 같은 flood region에서 분리된 버블(R1/R2 등)은 큰 font_size만 완만하게 누른다.
    # 소스 1: split_region_by_anchor (_flood_regions.json) — region_id 기준
    # 소스 2: flood_info_by_anchor (_regions.json)     — split_parent_rect 기준
    # 초기 font size 추정이 끝난 뒤, 그룹 내 최솟값의 120%를 상한으로 재배치한다.
    split_group_indices: dict[str, list[int]] = {}
    for idx, item in enumerate(prepared):
        c_i = item[0]
        layout_i = item[4]
        is_split_i = item[7]
        if layout_i is None:
            continue
        if c_i.get("location") == "unboxed":
            continue
        group_key: str | None = None
        for aid in c_i.get("matched_cluster", []):
            aid_i = int(aid)
            # 소스 1: split_region_by_anchor (flood_regions.json)
            info = split_region_by_anchor.get(aid_i) if split_region_by_anchor else None
            if info and info.get("region_id") is not None:
                group_key = f"flood:{info['region_id']}"
                break
            # 소스 2: flood_info_by_anchor (regions.json) — split_parent_rect 기준
            fi = flood_info_by_anchor.get(aid_i, {})
            spr = fi.get("split_parent_rect")
            if spr and len(spr) == 4:
                group_key = f"parent:{spr[0]},{spr[1]},{spr[2]},{spr[3]}"
                break
        if group_key:
            split_group_indices.setdefault(group_key, []).append(idx)

    for _key, indices in split_group_indices.items():
        if len(indices) < 2:
            continue
        adjustable_indices = [idx for idx in indices if not bool(prepared[idx][15])]
        if not adjustable_indices:
            continue
        for idx in indices:
            args = deferred_cap_args.get(idx)
            if not args:
                continue
            cap_key = (
                args["cap_text"], tuple(args["auto_bbox"]), img_w, img_h, str(args["font_path"]), args["is_unboxed"], args["src_lc"],
                args["is_split_rect"], args["split_order"], tuple(args["mask_centroid"]) if args["mask_centroid"] else None,
                args["round_score"], args["fvs"], args["fvt"],
            )
            reference = _SPLIT_CAP_LAYOUT_CACHE.get(cap_key)
            if reference is None:
                set_stroke_tracking(overlay_override_stroke_width(
                    overlay_override_for_cluster(prepared[idx][0], flood_info_by_anchor, overlay_overrides),
                    default_stroke_width(prepared[idx][0], image)))
                reference = choose_layout(
                    draw, args["cap_text"], args["auto_bbox"], (img_w, img_h), args["font_path"],
                    is_unboxed=args["is_unboxed"], src_line_count=args["src_lc"], is_split_rect=args["is_split_rect"],
                    split_order=args["split_order"], mask_centroid=args["mask_centroid"], round_score=args["round_score"],
                    force_vertical_short_interjection=args["fvs"],
                    force_vertical_title_layout=args["fvt"],
                )
                if len(_SPLIT_CAP_LAYOUT_CACHE) >= 128:
                    _SPLIT_CAP_LAYOUT_CACHE.pop(next(iter(_SPLIT_CAP_LAYOUT_CACHE)))
                _SPLIT_CAP_LAYOUT_CACHE[cap_key] = reference
            prepared[idx] = (*prepared[idx][:14], reference.font_size, prepared[idx][15])
            deferred_cap_args.pop(idx)
        min_fs = min(int(prepared[idx][14] or prepared[idx][4].font_size) for idx in indices)
        cap_fs = split_parent_font_cap(min_fs)
        for idx in adjustable_indices:
            (c_i, text_i, bbox_i, bsrc_i, layout_i,
             src_lc_i, fp_i, is_split_i, so_i, mc_i, rs_i, fvs_i, fvt_i,
             font_size_delta_i, split_cap_font_size_i, manual_layout_override_i) = prepared[idx]
            if font_size_delta_i:
                continue
            if manual_layout_override_i:
                continue
            if layout_i.font_size <= cap_fs:
                continue
            set_stroke_tracking(overlay_override_stroke_width(
                overlay_override_for_cluster(c_i, flood_info_by_anchor, overlay_overrides), default_stroke_width(c_i, image)))
            new_layout = choose_layout(
                draw, text_i, bbox_i, (img_w, img_h), fp_i,
                max_font_size=cap_fs,
                is_unboxed=False,
                src_line_count=src_lc_i,
                is_split_rect=is_split_i,
                split_order=so_i,
                mask_centroid=mc_i,
                round_score=rs_i,
                force_vertical_short_interjection=fvs_i,
                force_vertical_title_layout=fvt_i,
                force_horizontal_layout=bool(overlay_override_for_cluster(c_i, flood_info_by_anchor, overlay_overrides).get("force_horizontal")),
                strict_max_font_size=True,
            )
            if new_layout is not None:
                prepared[idx] = (c_i, text_i, bbox_i, bsrc_i, new_layout,
                                 src_lc_i, fp_i, is_split_i, so_i, mc_i, rs_i, fvs_i, fvt_i,
                                 font_size_delta_i, split_cap_font_size_i, manual_layout_override_i)

    for idx, item in enumerate(prepared):
        if item[4] is not None:
            override = overlay_override_for_cluster(item[0], flood_info_by_anchor, overlay_overrides)
            layout = replace(item[4], horizontal=bool(override.get("force_horizontal")))
            prepared[idx] = (*item[:4], inset_for_text_align(layout, overlay_override_text_align(override)), *item[5:])
    separate_split_siblings(draw, prepared, image, region_info_by_ref, flood_info_by_anchor, overlay_overrides)
    set_stroke_tracking(0)
    return prepared


def restore_original_pixels(
    image: np.ndarray,
    original: np.ndarray,
    rect: list[int],
) -> np.ndarray:
    """원본 이미지에서 rect 영역 픽셀을 image에 복원."""
    img_h, img_w = image.shape[:2]
    x, y, w, h = [int(v) for v in rect]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(img_w, x + w), min(img_h, y + h)
    if x2 > x1 and y2 > y1:
        image[y1:y2, x1:x2] = original[y1:y2, x1:x2]
    return image


# 삭제한 박스를 원본으로 되돌릴 때 원문 글자 bbox에 더하는 여백(px). 마스킹이 글자 둘레를 조금 더 지운 만큼이다.
DELETED_BOX_RESTORE_PAD = 10


def overlay_override_restores_original(override: dict | None) -> bool:
    """글자 입히기에서 '박스 삭제'한 조각: 번역문을 그리지 않고 그 자리를 원본으로 되돌린다."""
    return isinstance(override, dict) and override.get("restore_original") is True


def _union_rect(rects: list[list[int]]) -> list[int] | None:
    rects = [[int(v) for v in r[:4]] for r in rects if isinstance(r, (list, tuple)) and len(r) >= 4]
    if not rects:
        return None
    x1 = min(r[0] for r in rects)
    y1 = min(r[1] for r in rects)
    x2 = max(r[0] + r[2] for r in rects)
    y2 = max(r[1] + r[3] for r in rects)
    return [x1, y1, x2 - x1, y2 - y1]


def _clip_rect(rect: list[int], bounds: list[int]) -> list[int] | None:
    x1, y1 = max(rect[0], bounds[0]), max(rect[1], bounds[1])
    x2 = min(rect[0] + rect[2], bounds[0] + bounds[2])
    y2 = min(rect[1] + rect[3], bounds[1] + bounds[3])
    return [x1, y1, x2 - x1, y2 - y1] if x2 > x1 and y2 > y1 else None


def deleted_box_restore_rect(cluster: dict, region: dict | None, shares_region: bool) -> list[int] | None:
    """삭제한 박스를 원본으로 되돌릴 사각형.

    기준은 이 조각의 원문 글자 bbox(+여백)다. 같은 영역의 다른 조각 원문까지 되살리지 않게 영역 전체는 쓰지 않는다.
    영역에 이 조각 하나뿐인 텍스트 기반 영역은 LaMa로 지운 범위(erase/unboxed rect) 전체를 되돌린다.
    경계 기반 영역은 말풍선 사각형 밖으로 넘지 않게 자른다.
    """
    text_rect = _union_rect([
        detail.get("bounding_rect")
        for detail in cluster.get("matched_cluster_details") or []
        if isinstance(detail, dict)
    ])
    if text_rect is not None:
        pad = DELETED_BOX_RESTORE_PAD
        text_rect = [text_rect[0] - pad, text_rect[1] - pad, text_rect[2] + pad * 2, text_rect[3] + pad * 2]
    if region is None:
        return text_rect
    erase_rect = region.get("erase_rect") or region.get("unboxed_rect")
    if region_processing_basis(region) == TEXT_BASED:
        if not shares_region and erase_rect:
            return _union_rect([r for r in (text_rect, erase_rect) if r])
        return text_rect
    bubble_rect = region.get("bubble_rect")
    if text_rect is None:
        return None if shares_region else bubble_rect
    return _clip_rect(text_rect, bubble_rect) if bubble_rect else text_rect


def deleted_box_base(original: np.ndarray | None, restore_state_path: Path | None) -> np.ndarray | None:
    """'박스 삭제'한 자리에 보일 그림: 원본에 AI 그림을 얹은 것. 영역을 지웠을 때와 같다."""
    if original is None:
        return None
    base = original.copy()
    apply_restore_patches(base, restore_state_path, own_layers_only=True)
    return base


def restore_deleted_overlay_boxes(
    image: np.ndarray,
    original: np.ndarray | None,
    clusters: list[dict],
    flood_info_by_anchor: dict[int, dict],
    overlay_guidance: dict | None,
    region_info_by_ref: dict[str, dict] | None,
) -> int:
    """'박스 삭제'한 조각 자리를 원본 픽셀로 되돌린다. 글자를 그리기 전에 실행해 다른 박스의 글자를 덮지 않는다."""
    if original is None:
        return 0
    overrides = overlay_region_overrides(overlay_guidance or {})
    ref_counts: dict[str, int] = {}
    for cluster in clusters:
        ref = cluster.get("overlay_ref")
        if ref:
            ref_counts[ref] = ref_counts.get(ref, 0) + 1
    restored = 0
    for cluster in clusters:
        if not overlay_override_restores_original(overlay_override_for_cluster(cluster, flood_info_by_anchor, overrides)):
            continue
        ref = cluster.get("overlay_ref")
        region = (region_info_by_ref or {}).get(ref) if ref else None
        rect = deleted_box_restore_rect(cluster, region, ref_counts.get(ref, 0) > 1)
        if rect:
            restore_original_pixels(image, original, rect)
            restored += 1
    return restored


def _translated_in_split_sibling(region: dict, regions: list[dict], clusters: list[dict]) -> bool:
    """나눈 말풍선의 원문이 함께 나뉜 형제의 번역에 이미 들어 있는지. 원문 줄의 가운데가 이 칸에만 들면 그렇다고 본다."""
    parent, rect = region.get("split_parent_rect"), region.get("bubble_rect")
    if not parent or not rect:
        return False

    def inside(x: float, y: float, box: list[int]) -> bool:
        return box[0] <= x < box[0] + box[2] and box[1] <= y < box[1] + box[3]

    siblings = {
        str(r.get("region_ref")): r["bubble_rect"] for r in regions
        if r is not region and r.get("split_parent_rect") == parent and r.get("bubble_rect")
    }
    for cluster in clusters:
        sibling_rect = siblings.get(str(cluster.get("overlay_ref") or ""))
        if sibling_rect is None or not str(cluster.get("text_translated") or "").strip():
            continue
        for detail in cluster.get("matched_cluster_details") or []:
            for line in detail.get("lines") or []:
                box = line.get("bbox")
                if not box or len(box) != 4:
                    continue
                center = (box[0] + box[2] / 2, box[1] + box[3] / 2)
                if inside(*center, rect) and not inside(*center, sibling_rect):
                    return True
    return False


def restore_untranslated_regions(
    image: np.ndarray,
    original: np.ndarray | None,
    regions_json: Path | None,
    clusters: list[dict],
    suppressed_region_ids: set[int] | None = None,
    suppressed_refs: set[str] | None = None,
    manual_guidance: dict | None = None,
    manual_text_keys: set[str] | None = None,
) -> int:
    """OCR/integrated에서 빠진 masked region은 빈칸 방지용으로 원본을 복원한다.

    사용자가 글자를 직접 입력한 영역(manual_text_keys)은 그 글자를 그리므로 복원하지 않는다.
    번역한 뒤 말풍선을 나눠 원문이 형제 쪽 번역에 들어 있는 칸도 복원하지 않는다. 번역문을 옮겨 적을 빈 말풍선으로 둔다.

    clusters가 영역 참조 방식(overlay_ref_mode)이면 번호가 아니라 영역 참조로 번역 여부·억제를 판단한다.
    """
    if original is None or regions_json is None or not regions_json.exists():
        return 0

    try:
        data = json.loads(regions_json.read_text(encoding="utf-8"))
    except Exception:
        return 0

    covered_region_ids: set[int] = set()
    covered_anchor_ids: set[int] = set()
    covered_refs: set[str] = set()
    ref_mode = any(cluster.get("overlay_ref_mode") for cluster in clusters)
    if ref_mode:
        covered_refs = {str(c["overlay_ref"]) for c in clusters if c.get("overlay_ref")}
        data = {**data, "regions": annotate_regions([r for r in data.get("regions", []) if isinstance(r, dict)], manual_guidance)}
    for cluster in clusters:
        try:
            if cluster.get("source_region_id") is not None and not cluster.get("overlay_ref_mode"):
                covered_region_ids.add(int(cluster.get("source_region_id")))
        except (TypeError, ValueError):
            pass
        for anchor_id in cluster.get("matched_cluster") or []:
            try:
                covered_anchor_ids.add(int(anchor_id))
            except (TypeError, ValueError):
                continue

    suppressed_region_ids = suppressed_region_ids or set()
    restored = 0
    for region in data.get("regions", []):
        try:
            region_id = int(region.get("region_id"))
        except (TypeError, ValueError):
            region_id = -1
        if ref_mode:
            if region.get("region_ref") in (suppressed_refs or set()):
                continue
            if region.get("region_ref") in (manual_text_keys or set()):
                continue
        elif region_id in suppressed_region_ids:
            continue
        elif str(region_id) in (manual_text_keys or set()):
            continue
        anchor_ids = set()
        for anchor_id in region.get("anchor_ids") or []:
            try:
                anchor_ids.add(int(anchor_id))
            except (TypeError, ValueError):
                continue

        if ref_mode and region.get("region_ref") in covered_refs:
            continue
        if region_id in covered_region_ids or (anchor_ids and bool(anchor_ids & covered_anchor_ids)):
            continue

        if ref_mode and _translated_in_split_sibling(region, data["regions"], clusters):
            continue

        rect = region.get("bubble_rect") or region.get("unboxed_rect") or region.get("erase_rect")
        if rect and len(rect) == 4:
            restore_original_pixels(image, original, rect)
            restored += 1

    return restored


def _is_short_unboxed_label_cluster(cluster: dict) -> bool:
    """이미 integrated에 들어온 작고 짧은 unboxed 라벨은 번역 렌더 대신 원본을 보존한다."""
    if cluster.get("location") != "unboxed":
        return False
    details = cluster.get("matched_cluster_details") or []
    if len(details) != 1:
        return False
    source_text = re.sub(r"\s+", "", str(details[0].get("text", "")))
    if not source_text or len(source_text) > 5:
        return False
    jp = sum(1 for ch in source_text if "぀" <= ch <= "ヿ" or "一" <= ch <= "鿿")
    if jp == 0:
        return False
    lines = details[0].get("lines") or []
    if len(lines) != 1:
        return False
    rect = details[0].get("bounding_rect") or lines[0].get("bbox")
    if not rect or len(rect) != 4:
        return False
    if _is_likely_unboxed_dialogue_text(cluster, source_text, rect):
        return False
    _x, _y, w, h = [int(v) for v in rect[:4]]
    return w * h <= 4500 and max(w, h) <= 120


def _jp_text_len(text: str) -> int:
    return sum(1 for ch in text if "぀" <= ch <= "ヿ" or "一" <= ch <= "鿿")


def _has_dialogue_punctuation(text: str) -> bool:
    return bool(re.search(r"[~〜?？!！…]|\.{2,}|･･･|・・", text or ""))


def _short_unboxed_vertical_dialogue_score(
    *,
    jp_len: int,
    width: int,
    height: int,
    has_punct: bool,
    is_dark: bool,
) -> int:
    """짧은 1줄 U region 이 일반 세로 대사인지 shape 비율로 점수화한다."""
    if jp_len <= 0 or width <= 0 or height <= 0:
        return 0

    aspect = height / max(width, 1)
    aspect_per_char = aspect / max(jp_len, 1)
    char_per_aspect = jp_len / max(aspect, 0.01)
    char_area = (width * height) / max(jp_len, 1)
    max_dim = max(width, height)

    if aspect < 0.9 or width >= 120 or max_dim >= 700 or char_area >= 30000:
        return 0

    score = 0
    if width <= 80:
        score += 1
    if aspect >= 2.0:
        score += 2
    if aspect >= 3.0:
        score += 1
    if 0.75 <= aspect_per_char <= 1.7:
        score += 3
    elif has_punct and 0.6 <= aspect_per_char <= 2.7:
        score += 2
    if 0.35 <= char_per_aspect <= 1.35:
        score += 2
    if char_area <= 7000:
        score += 2
    if has_punct:
        score += 1
    if is_dark:
        score += 1
    return score


def _is_likely_unboxed_dialogue_text(cluster: dict, source_text: str, rect: list[int]) -> bool:
    """짧은 unboxed 후보 중 실제 대사/본문으로 보이는 케이스를 판정한다."""
    if not rect or len(rect) != 4:
        return False
    _x, _y, w, h = [int(v) for v in rect[:4]]
    if w <= 0 or h <= 0:
        return False

    jp_len = _jp_text_len(source_text)
    if jp_len <= 0:
        return False

    aspect = h / max(w, 1)
    aspect_per_char = aspect / max(jp_len, 1)
    char_per_aspect = jp_len / max(aspect, 0.01)
    char_area = (w * h) / max(jp_len, 1)
    max_dim = max(w, h)
    flag_text = " ".join(str(f) for f in (cluster.get("quality_flags") or []))
    is_dark = "dark_background" in flag_text or "dark_flood_candidate" in flag_text
    has_punct = _has_dialogue_punctuation(source_text)
    shape_score = _short_unboxed_vertical_dialogue_score(
        jp_len=jp_len,
        width=w,
        height=h,
        has_punct=has_punct,
        is_dark=is_dark,
    )

    # 가로형 U region과 과대 bbox는 장식/효과음/비일반 페이지일 가능성이 높다.
    if aspect < 0.9 or w >= 120 or max_dim >= 700 or char_area >= 30000:
        return False

    # 검은 배경 세로 대사는 일반 LaMa/렌더 대상에 더 가깝다.
    if is_dark and w <= 90 and h <= 260 and aspect >= 2.2:
        return True

    # 1~2글자 세로 대사는 폭이 매우 좁고, 말줄임표/감탄/물음 등의 대사 부호가 있거나
    # 글자 셀이 세로 대사처럼 충분히 길게 쌓일 때만 살린다.
    if jp_len <= 2:
        if w <= 52 and aspect >= 2.0 and char_area <= 5200:
            return has_punct or aspect_per_char >= 1.0 or char_per_aspect <= 1.0
        return False

    if has_punct and w <= 60 and h <= 220 and aspect >= 2.4 and char_area <= 6000:
        return True

    if shape_score >= 8:
        return True

    # 3글자 이상은 글자당 세로 셀이 1 근처이고 폭이 좁으면 본문 세로 텍스트로 본다.
    return (
        w <= 80
        and max_dim <= 450
        and char_area <= 7000
        and 0.75 <= aspect_per_char <= 1.35
        and 0.7 <= char_per_aspect <= 1.35
    )


def _should_preserve_original_unboxed_cluster(cluster: dict) -> bool:
    """원본 보존으로 처리할 unboxed 클러스터인지 판단한다."""
    return False


def _compact_letters_and_digits(text: str) -> str:
    return "".join(ch.lower() for ch in text or "" if ch.isalnum())


def _has_japanese_or_korean(text: str) -> bool:
    return bool(re.search(r"[가-힣ぁ-ゟァ-ヿ一-鿿]", text or ""))


def _is_symbol_english_text(text: str) -> bool:
    """라틴 문자와 장식 기호만으로 이뤄진 보존 대상 텍스트인지 판단한다."""
    compact = _compact_letters_and_digits(text)
    if not compact or not re.search(r"[a-z]", compact):
        return False
    if _has_japanese_or_korean(text):
        return False
    return all(("a" <= ch <= "z") or ch.isdigit() for ch in compact)


def _should_preserve_original_symbol_english_cluster(cluster: dict) -> bool:
    """bubble이라도 순수 영문/기호 title은 번역 렌더 대신 원본을 보존한다."""
    if cluster.get("location") != "bubble":
        return False
    if len(cluster.get("matched_cluster") or []) != 1:
        return False

    source_text = str(cluster.get("text") or "")
    translated_text = str(cluster.get("text_translated") or "")
    if not (_is_symbol_english_text(source_text) and _is_symbol_english_text(translated_text)):
        return False

    source_compact = _compact_letters_and_digits(source_text)
    translated_compact = _compact_letters_and_digits(translated_text)
    return bool(source_compact and source_compact == translated_compact)


def _should_preserve_failed_dark_bubble_cluster(cluster: dict) -> bool:
    """dark flood 검증 실패 후 edge rescue된 컬러 라벨은 원본을 보존한다."""
    if cluster.get("location") != "bubble":
        return False
    flags = {str(flag) for flag in (cluster.get("quality_flags") or [])}
    return (
        "dark_background" in flags
        and "dark_flood_failed_validation" in flags
        and (
            cluster.get("source_method") == "edge_barrier_rescue"
            or "edge_barrier_rescue" in flags
        )
    )


def _should_preserve_original_symbol_only_cluster(cluster: dict) -> bool:
    """말줄임표(…………) 등 순수 기호만 있는 영역은 번역 렌더 대신 원본을 보존한다."""
    source_text = str(cluster.get("text") or "").strip()
    translated_text = str(cluster.get("text_translated") or "").strip()
    if not source_text and not translated_text:
        return False
    return (not source_text or is_symbol_only_text(source_text)) and (not translated_text or is_symbol_only_text(translated_text))


def _should_preserve_original_cluster(cluster: dict) -> bool:
    """번역 렌더를 건너뛰고 원본 픽셀을 복원할 클러스터인지 판단한다."""
    if cluster.get("preserve_original") is True:
        return True
    return (
        _should_preserve_original_unboxed_cluster(cluster)
        or _should_preserve_original_symbol_english_cluster(cluster)
        or _should_preserve_original_symbol_only_cluster(cluster)
        or _should_preserve_failed_dark_bubble_cluster(cluster)
    )


def restore_rect_for_preserved_cluster(cluster: dict, fallback_bbox: list[int]) -> list[int]:
    """원본 보존 클러스터의 복원 영역을 결정한다."""
    rect = (
        cluster.get("erase_rect")
        or cluster.get("unboxed_rect")
        or cluster.get("source_region_rect")
        or cluster.get("bounding_rect")
        or fallback_bbox
    )
    return [int(v) for v in rect[:4]]


def _load_raw_text_groups(regions_json: Path | None) -> list | None:
    """`<이름>_regions.json` 옆의 원본 TG(`<이름>_text_groups.json`). 없으면 None(TG 재부여 보호 없음)."""
    if regions_json is None or not regions_json.name.endswith("_regions.json"):
        return None
    path = regions_json.with_name(regions_json.name[: -len("_regions.json")] + "_text_groups.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except Exception:
        return None
    return data if isinstance(data, list) else None


def _manual_guidance_path_for(regions_json: Path | None, explicit: Path | None) -> Path | None:
    """가이드 id 파생에 쓸 편집기 guidance. 지정이 없으면 `<이름>_regions.json` 옆의 `<이름>_manual_guidance.json`."""
    if explicit is not None:
        return explicit
    if regions_json is not None and regions_json.name.endswith("_regions.json"):
        return regions_json.with_name(regions_json.name[: -len("_regions.json")] + "_manual_guidance.json")
    return None


def _load_json_optional(path: Path | None) -> object:
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _ai_draw_path_for(regions_json: Path | None) -> Path | None:
    """`<이름>_regions.json` 옆의 `<이름>_ai_draw.json` (한국어 제목 직접 그리기 메타)."""
    if regions_json is not None and regions_json.name.endswith("_regions.json"):
        return regions_json.with_name(regions_json.name[: -len("_regions.json")] + "_ai_draw.json")
    return None


def _overlay_is_newer_than_integrated(overlay_path: Path | None, integrated_path: Path | None) -> bool:
    """수동값이 현재 integrated 번호 기준으로 저장됐는지(그 integrated보다 나중에 저장됐는지)."""
    try:
        return Path(overlay_path).stat().st_mtime >= Path(integrated_path).stat().st_mtime
    except (OSError, TypeError):
        return True


def source_size_anchor_ids(cluster: dict) -> list[int]:
    """원문 글자 크기를 읽을 TG 목록. TG 없이 나뉜 조각(`tg:2/s1`)은 나뉘기 전 말풍선의 TG를 따른다.

    크기를 모르면 상한이 걸리지 않아, 같은 말풍선에서 나뉜 두 칸 중 한쪽 글자만 커진다."""
    matched = [int(aid) for aid in cluster.get("matched_cluster") or []]
    if matched:
        return matched
    return [int(aid) for aid in parse_ref(str(cluster.get("overlay_ref") or "").partition("#")[0]).get("tg_ids", ())]


def attach_source_font_sizes(
    flood_info: dict[int, dict],
    regions_json: Path | None,
    source_font_scale: float | None,
    clusters: list[dict] | None = None,
    body_font_pt: int | None = None,
) -> None:
    """원본 글자 크기(글줄 폭)를 anchor별로 붙여 둔다. 최종 이미지와 PSD가 같은 크기로 그리도록 함께 쓴다.

    화면의 "원문 ×배율" 표시에 쓰고, 크기 프리셋이 있으면 자동 배치가 이 크기의 배수를 넘지 않게 한다.
    조각에 source_size(원본 글자 간격으로 잰 크기와 책 본문 크기)가 있으면 줄 폭 추정 대신 그것으로 목표 크기를 정한다.
    """
    for anchor_id, glyph_px in source_glyph_px_by_anchor(regions_json).items():
        if anchor_id in flood_info:
            flood_info[anchor_id]["source_glyph_px"] = glyph_px
            if source_font_scale:
                flood_info[anchor_id]["source_font_cap"] = source_font_cap(glyph_px, source_font_scale, minimum=MIN_FIT_FONT_SIZE)
    for cluster in clusters or []:
        size = cluster.get("source_size")
        if not isinstance(size, dict) or not size.get("body_px"):
            continue
        anchors = [flood_info[aid] for aid in source_size_anchor_ids(cluster) if aid in flood_info]
        # 너무 짧아 간격을 못 잰 글은 줄 폭 추정값을 쓴다. 그것도 없으면(효과음 등) 상한을 걸지 않는다.
        glyph_px = float(size.get("px") or max((info.get("source_glyph_px") or 0 for info in anchors), default=0))
        if glyph_px <= 0:
            continue
        if size.get("px"):
            for info in anchors:
                info["source_glyph_px"] = glyph_px
        base_px = scaled_px(body_font_pt) if body_font_pt else size["body_px"] * source_font_scale if source_font_scale else 0
        if base_px:
            cluster["source_target_px"] = source_target_px(glyph_px, size["body_px"], base_px, MIN_FIT_FONT_SIZE)


def apply_text_overlay(*args, **kwargs):
    """페이지 하나에 번역문을 그린다. 해상도 배율·외곽선 자간·폰트 세트 같은 모듈 전역값을 쓰므로 한 번에 한 장만 그린다."""
    with _RENDER_LOCK:
        try:
            return _apply_text_overlay_unlocked(*args, **kwargs)
        finally:
            set_page_scale(None)
            set_stroke_tracking(0)
            set_active_font_set(DEFAULT_FONT_SET)


def _apply_text_overlay_unlocked(
    masked_jpg: Path,
    integrated_json: Path,
    output_path: Path,
    flood_vis_json: Path | None = None,
    flood_regions_json: Path | None = None,
    regions_json: Path | None = None,
    font_path: Path = FONT_PATH,
    original_image_path: Path | None = None,
    tracking_offset: int | None = None,
    overlay_guidance_path: Path | None = None,
    overlay_layout_output: Path | None = None,
    debug_vis_image: Path | None = None,
    debug_merge_output: Path | None = None,
    restore_state_path: Path | None = None,
    manual_guidance_path: Path | None = None,
    source_font_scale: float | None = SOURCE_FONT_SCALE,
    body_font_pt: int | None = None,
    font_set: str | None = None,
) -> int:
    """source_font_scale: 원본 글자 크기에 곱할 상한 배수. None이면 상한 없이 말풍선을 채운다.
    body_font_pt: 프로젝트 대표 글자 크기. None이면 맞추지 않는다.
    font_set: 프로젝트 폰트 세트 id. None이면 기본 폰트 세트."""
    global _GLOBAL_TRACKING_OFFSET
    _GLOBAL_TRACKING_OFFSET = tracking_offset if tracking_offset is not None else 0
    set_active_font_set(font_set)

    image = cv2.imread(str(masked_jpg))
    if image is not None:
        set_page_scale(image.shape[0])
    if image is None:
        raise FileNotFoundError(f"이미지 로드 실패: {masked_jpg}")

    original_image: np.ndarray | None = None
    if original_image_path is not None and original_image_path.exists():
        original_image = cv2.imread(str(original_image_path))

    clusters = load_clusters(integrated_json)
    overlay_guidance = load_overlay_guidance(overlay_guidance_path)
    # 영역 참조: regions.json이 있으면 번역 조각·수동값을 현재 영역의 region_ref에 붙인다(번호 fallback 없음).
    manual_guidance = load_overlay_guidance(_manual_guidance_path_for(regions_json, manual_guidance_path))
    ref_context = build_ref_context(
        clusters,
        regions_json,
        overlay_guidance,
        _overlay_is_newer_than_integrated(overlay_guidance_path, integrated_json),
        _overlay_is_newer_than_integrated(overlay_guidance_path, regions_json),
        manual_guidance,
        _load_raw_text_groups(regions_json),
    )
    if ref_context is not None:
        clusters = ref_context["clusters"]
        overlay_guidance = ref_context["overlay_guidance"]
    flood_info = build_flood_info_by_anchor(flood_vis_json) if flood_vis_json else {}
    shared_groups = build_shared_flood_groups(flood_vis_json) if flood_vis_json else {}
    split_region_by_anchor = (
        build_split_region_info_by_anchor(flood_regions_json)
        if flood_regions_json
        else {}
    )
    # 구형 regions.json fallback: flood_vis.json 없을 때 bubble_rect 정보 보완
    if not flood_info and regions_json:
        flood_info = build_flood_info_from_regions_json(regions_json)
    elif regions_json and regions_json.exists():
        # regions_json이 있다면 mask_centroid 등의 풍부한 정보를 추가 연동
        regions_info = build_flood_info_from_regions_json(regions_json)
        for anchor_id, info in regions_info.items():
            if anchor_id in flood_info:
                if "mask_centroid" in info and info["mask_centroid"] is not None:
                    flood_info[anchor_id]["mask_centroid"] = info["mask_centroid"]
            else:
                flood_info[anchor_id] = info
    attach_source_font_sizes(flood_info, regions_json, source_font_scale, clusters, body_font_pt)
    # shared_groups가 없으면 regions.json의 anchor_ids로 동일 버블 그룹핑 보완
    if not shared_groups and regions_json:
        shared_groups = build_shared_flood_groups_from_regions_json(regions_json)
    attach_text_group_lines(clusters, shared_groups, flood_info, _load_raw_text_groups(regions_json), overlay_guidance)
    region_info_by_id = build_region_info_by_id_from_regions_json(regions_json)

    # 배경 복원·AI 글자 지우기 확정 패치(PNG)를 마스크 내부에만 합성한다. masked.jpg를 다시 저장하지 않는다.
    # 영역 기반 AI 지우기 패치는 현재 살아 있는 영역(+수동 가이드·AI 직접 그리기) 안쪽에만 합성해
    # 삭제한 영역이 원본 이미지로 돌아오게 한다. 미번역 원본 복원은 패치 합성 뒤에 실행해 빈칸을 막는다.
    allowed_ai_rects: list[list[int]] | None = None
    bubbles: list[list] = []
    if regions_json is not None and regions_json.exists():
        bubbles = bubble_shapes(_load_json_optional(regions_json))
        allowed_ai_rects = collect_ai_erase_allowed_rects(
            _load_json_optional(regions_json),
            manual_guidance=manual_guidance,
            ai_draw_payload=_load_json_optional(_ai_draw_path_for(regions_json)),
        )
    apply_restore_patches(image, restore_state_path, allowed_rects=allowed_ai_rects, bubbles=bubbles)
    # 번역이 없는 영역은 원본이 아니라 바닥 그림(원본 + AI 글씨 + 고정 보정)으로 되돌린다. 원본을 쓰면 이미 지운 일본어가 돌아온다.
    baseline = None if original_image is None else original_image.copy()
    if baseline is not None:
        apply_restore_patches(baseline, restore_state_path, bubbles=bubbles, baseline_only=True)
    restored_untranslated = restore_untranslated_regions(
        image,
        baseline,
        regions_json,
        clusters,
        overlay_suppressed_region_ids(overlay_guidance),
        suppressed_refs=ref_context["suppressed_refs"] if ref_context is not None else None,
        manual_guidance=manual_guidance,
        manual_text_keys=overlay_manual_text_keys(overlay_guidance),
    )
    applied_eraser_count = apply_overlay_eraser_rects(image, overlay_eraser_rects(overlay_guidance))
    restored_deleted = restore_deleted_overlay_boxes(
        image,
        deleted_box_base(original_image, restore_state_path),
        clusters,
        flood_info,
        overlay_guidance,
        ref_context["region_info_by_ref"] if ref_context is not None else None,
    )

    # 어두운 배경 판단은 글자를 그리기 전 배경(복원·지우개 반영본)으로 한다.
    background = image.copy()
    prepared = prepare_page_layouts(
        image,
        clusters,
        shared_groups=shared_groups,
        flood_info_by_anchor=flood_info,
        split_region_by_anchor=split_region_by_anchor,
        region_info_by_id=region_info_by_id,
        font_path=font_path,
        overlay_guidance=overlay_guidance,
        region_info_by_ref=ref_context["region_info_by_ref"] if ref_context is not None else None,
        body_font_pt=body_font_pt,
    )
    rendered_count = 0
    draw_records: dict[int, dict] = {}
    preserved_original_count = 0
    overlay_overrides = overlay_region_overrides(overlay_guidance or {})
    # 텍스트 블록은 PIL(RGB) 페이지 하나에 이어서 그린다. numpy(BGR)가 필요한 원본 복원 때만 되돌린다.
    page_pil: Image.Image | None = None
    for cluster, text, bbox, bbox_source, layout, _src_lc, cluster_font_path, _is_split_rect, _split_order, *_ in prepared:
        override = overlay_override_for_cluster(cluster, flood_info, overlay_overrides)
        if overlay_override_restores_original(override):
            continue
        if (
            _should_preserve_original_cluster(cluster)
            and not overlay_override_disables_automatic_fallback(override)
        ):
            restore_rect = restore_rect_for_preserved_cluster(cluster, bbox)
            if original_image is not None and len(restore_rect) == 4:
                if page_pil is not None:
                    image = cv2.cvtColor(np.array(page_pil), cv2.COLOR_RGB2BGR)
                    page_pil = None
                image = restore_original_pixels(image, baseline, restore_rect)
                preserved_original_count += 1
            continue
        is_unboxed = cluster.get("location") == "unboxed"
        text_fill = (0, 0, 0)
        text_stroke_fill = (255, 255, 255)
        text_stroke_width = apply_draw_stroke(override, cluster, background, layout, bbox, cluster_font_path, is_unboxed)
        text_fill = overlay_override_font_color(override, text_fill)
        text_stroke_fill = overlay_override_stroke_color(override, text_stroke_fill)
        rotation_deg = overlay_override_rotation_deg(override)
        font_weight = overlay_override_font_weight(override)
        text_align = overlay_override_text_align(override)
        text_tremble = overlay_override_text_tremble(override)
        char_size_jitter = overlay_override_char_size_jitter(override)
        _, faux_bold = resolve_overlay_font(override, font_path, cluster)
        font_italic = overlay_override_font_italic(override)
        if page_pil is None:
            page_pil = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
        page_pil, layout = draw_text_block_pil(
            page_pil, text, bbox, cluster_font_path, layout=layout,
            is_unboxed=is_unboxed, text_fill=text_fill,
            text_stroke_width=text_stroke_width, text_stroke_fill=text_stroke_fill,
            rotation_deg=rotation_deg,
            font_weight=font_weight,
            text_align=text_align,
            draw_record=draw_records.setdefault(id(cluster), {}),
            text_tremble=text_tremble,
            char_size_jitter=char_size_jitter,
            faux_bold=faux_bold,
            font_italic=font_italic,
            rich_lines=overlay_rich_lines(override, layout, font_path, cluster, text_fill),
        )
        rendered_count += 1
    set_stroke_tracking(0)
    if page_pil is not None:
        image = cv2.cvtColor(np.array(page_pil), cv2.COLOR_RGB2BGR)

    # 레이아웃 요약은 실제로 그린 줄 위치까지 담기 위해 그린 뒤에 쓴다.
    if overlay_layout_output is not None:
        overlay_layout_output.parent.mkdir(parents=True, exist_ok=True)
        overlay_layout_output.write_text(
            json.dumps(overlay_layout_summary(prepared, flood_info, draw_records), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    cv2.imwrite(str(output_path), image)
    if restored_untranslated:
        logger.info(f"  ↩️ 미번역/누락 region {restored_untranslated}개 — 원본 복원")
    if restored_deleted:
        logger.info(f"  ↩️ 삭제한 박스 {restored_deleted}개 — 원본 복원")
    if preserved_original_count:
        logger.info(f"  ↩️ 원본 보존 클러스터 {preserved_original_count}개 — 원본 복원")
    if applied_eraser_count:
        logger.info(f"  🧽 수동 지우개 rect {applied_eraser_count}개 적용")

    # debug merge: vis 이미지에 centroid(파란 dot) 를 그린 뒤 final과 나란히 저장
    if debug_vis_image is not None and debug_merge_output is not None and debug_vis_image.exists():
        vis_bgr = cv2.imread(str(debug_vis_image))
        if vis_bgr is not None:
            _draw_layout_debug(vis_bgr, prepared, flood_info)
            _save_merge_image(vis_bgr, image, debug_merge_output)

    return rendered_count


def _draw_layout_debug(
    vis: np.ndarray,
    prepared: list,
    flood_info_by_anchor: dict,
) -> None:
    """vis 이미지 위에 각 클러스터의 centroid(파란 dot)를 그린다.

    centroid는 flood_info_by_anchor의 mask_centroid 우선, 없으면 bbox 기하 중심으로 fallback.
    """
    for item in prepared:
        cluster, _text, bbox, _bbox_source, layout, _src_lc, _fp, _is_split, _split_order, *_ = item
        # centroid 그리기 (파란색) — flood_info mask_centroid 우선, 없으면 bbox 기하 중심 fallback
        cx, cy = None, None
        anchor_ids = [int(a) for a in cluster.get("matched_cluster", [])]
        for aid in anchor_ids:
            mc = flood_info_by_anchor.get(aid, {}).get("mask_centroid")
            if mc is not None:
                cx, cy = int(mc[0]), int(mc[1])
                break
        if cx is None:
            bx, by, bw, bh = [int(v) for v in bbox]
            cx, cy = bx + bw // 2, by + bh // 2
        cv2.circle(vis, (cx, cy), 12, (255, 80, 0), -1)   # 파란 채운 원 (BGR: 파랑)
        cv2.circle(vis, (cx, cy), 12, (255, 255, 255), 2)  # 흰 테두리


def _save_merge_image(left: np.ndarray, right: np.ndarray, out_path: Path) -> None:
    """left/right 이미지를 높이 기준으로 맞추고 가로로 이어 붙여 저장한다."""
    h = max(left.shape[0], right.shape[0])

    def _pad(img: np.ndarray) -> np.ndarray:
        pad = h - img.shape[0]
        return img if pad <= 0 else np.vstack([
            img, np.full((pad, img.shape[1], 3), 255, dtype=np.uint8)
        ])

    gap = np.full((h, 12, 3), 220, dtype=np.uint8)
    merged = np.hstack([_pad(left), gap, _pad(right)])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), merged)


def main() -> None:
    try:
        from pipeline.logging_setup import configure_logging
    except ImportError:  # 저장소 루트가 sys.path에 없이 파일 경로로 직접 실행한 경우
        from logging_setup import configure_logging
    configure_logging()
    parser = argparse.ArgumentParser(description="텍스트 오버레이 렌더링")
    parser.add_argument("masked_jpg", help="마스킹된 이미지 경로")
    parser.add_argument("integrated_json", help="integrated JSON 경로")
    parser.add_argument("clusters_json", help="cv_clusters JSON 경로 (미사용, 호환성 유지)")
    parser.add_argument("output_path", help="출력 이미지 경로")
    parser.add_argument("font_path", nargs="?", default=str(FONT_PATH), help="폰트 파일 경로")
    parser.add_argument("--flood_vis_json", default=None, help="flood_vis JSON 경로 (선택)")
    parser.add_argument("--flood_regions_json", default=None, help="split된 flood region JSON 경로 (선택)")
    parser.add_argument("--original_image", default=None, help="원본 이미지 경로 — 손글씨 영역 복원용 (선택)")
    parser.add_argument("--regions_json", default=None, help="regions JSON 경로 (무게중심 연동용)")
    parser.add_argument("--tracking-offset", type=int, default=None, help="자간 추가 오프셋 (px)")
    parser.add_argument("--overlay-guidance", default=None, help="수동 overlay guidance JSON 경로")
    parser.add_argument("--overlay-layout-output", default=None, help="실제 렌더 layout JSON 출력 경로")
    parser.add_argument("--restore-state", default=None, help="배경 복원 패치 state.json 경로 (선택)")
    parser.add_argument("--source-font-scale", type=float, default=SOURCE_FONT_SCALE,
                        help="원본 글자 크기에 곱할 상한 배수. 0이면 상한 없이 말풍선을 채운다")
    parser.add_argument("--font-set", default=None, help="프로젝트 폰트 세트 id (editorial_light / editorial_regular / legacy_freesentation / editorial_kopub)")
    args = parser.parse_args()

    flood_vis = Path(args.flood_vis_json) if args.flood_vis_json else None
    flood_regions = Path(args.flood_regions_json) if args.flood_regions_json else None
    original_image = Path(args.original_image) if args.original_image else None
    regions = Path(args.regions_json) if args.regions_json else None
    count = apply_text_overlay(
        Path(args.masked_jpg),
        Path(args.integrated_json),
        Path(args.output_path),
        flood_vis_json=flood_vis,
        flood_regions_json=flood_regions,
        regions_json=regions,
        font_path=Path(args.font_path),
        original_image_path=original_image,
        tracking_offset=args.tracking_offset,
        overlay_guidance_path=Path(args.overlay_guidance) if args.overlay_guidance else None,
        overlay_layout_output=Path(args.overlay_layout_output) if args.overlay_layout_output else None,
        restore_state_path=Path(args.restore_state) if args.restore_state else None,
        source_font_scale=args.source_font_scale or None,
        font_set=args.font_set,
    )
    print(f"렌더링 완료: {count}개")


if __name__ == "__main__":
    main()
