import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# 만화 대사 추출기 — 경계 기반 영역 검출 + 텍스트 기반 지우기 + OCR Sheet 생성
#!/usr/bin/env python3

import copy
import hashlib
import logging
import cv2
import json
from collections import OrderedDict
from pipeline.project_paths import storage_json
from pipeline.reading_order import reading_sequence
from pipeline.paths import configure_model_cache
import os
import sys
import tempfile
import threading
import time
import numpy as np
from pathlib import Path
from typing import Any, Dict, List, Tuple
from PIL import Image

logger = logging.getLogger(__name__)

# simple_lama_inpainting은 torch를 끌어온다. LaMa가 실제로 필요한 페이지에서만 import한다(_get_lama).
SimpleLama: Any | None = None

try:
    from pipeline.region_types import TEXT_BASED, BOUNDARY_BASED, region_processing_basis
    from pipeline.region_refs import annotate_regions, instance_ref_of, instance_ref_is_weak, resolve_instance_record
    from pipeline.bubble_detector import build_ocr_region_sheet, _load_json, _is_dark_bg_text, _is_horizontal_text_group, _fill_mask_holes
    from pipeline.geometry import as_rect as _as_rect, union_rect as _union_rect
    from pipeline.unboxed_grouping import (
        cluster_adjacent_text_groups as _cluster_adjacent_tgs,
        is_noise_text as _is_noise,
        text_group_id as _tg_id,
        text_group_text as _tg_text,
    )
    from pipeline.text_style_metrics import (
        aggregate_style_decisions as _aggregate_style_decisions,
        classify_text_group_style as _classify_text_group_style,
        compute_page_style_baseline as _compute_page_style_baseline,
        compute_text_group_style as _compute_text_group_style,
    )
    from pipeline.run_masked_vis import (
        _extract_with_lane_retry, _polygon_to_mask, _expand_mask, _erode_mask,
    )
    from pipeline.unboxed_text_detector import _classify_inpaint_background
    from pipeline.bubble_text_filters import (
        is_ellipsis_dots_only_bubble as _is_ellipsis_dots_only_bubble,
        is_symbol_only_text as _is_symbol_only_text,
        uncovered_glyph_ink_px as _uncovered_glyph_ink_px,
        is_textless_detector_group as _is_textless_detector_group,
    )
    from pipeline.masking_layer import (
        build_cleaning_layer_rgba as _build_cleaning_layer_rgba,
        cleaning_layer_path_for_masked as _cleaning_layer_path_for_masked,
        save_rgba_png_atomic as _save_rgba_png_atomic,
    )
    from pipeline.flood_split import collect_inflection_candidates, split_mask_by_erosion_components, split_mask_by_inflection_line
except ImportError:
    from region_types import TEXT_BASED, BOUNDARY_BASED, region_processing_basis
    from region_refs import annotate_regions, instance_ref_of, instance_ref_is_weak, resolve_instance_record
    from bubble_detector import build_ocr_region_sheet, _load_json, _is_dark_bg_text, _is_horizontal_text_group, _fill_mask_holes
    from bubble_text_filters import (
        is_ellipsis_dots_only_bubble as _is_ellipsis_dots_only_bubble,
        is_symbol_only_text as _is_symbol_only_text,
        uncovered_glyph_ink_px as _uncovered_glyph_ink_px,
        is_textless_detector_group as _is_textless_detector_group,
    )
    from masking_layer import (
        build_cleaning_layer_rgba as _build_cleaning_layer_rgba,
        cleaning_layer_path_for_masked as _cleaning_layer_path_for_masked,
        save_rgba_png_atomic as _save_rgba_png_atomic,
    )
    from geometry import as_rect as _as_rect, union_rect as _union_rect
    from unboxed_grouping import (
        cluster_adjacent_text_groups as _cluster_adjacent_tgs,
        is_noise_text as _is_noise,
        text_group_id as _tg_id,
        text_group_text as _tg_text,
    )
    from text_style_metrics import (
        aggregate_style_decisions as _aggregate_style_decisions,
        classify_text_group_style as _classify_text_group_style,
        compute_page_style_baseline as _compute_page_style_baseline,
        compute_text_group_style as _compute_text_group_style,
    )
    from run_masked_vis import (
        _extract_with_lane_retry, _polygon_to_mask, _expand_mask, _erode_mask,
    )
    from unboxed_text_detector import _classify_inpaint_background
    from flood_split import collect_inflection_candidates, split_mask_by_erosion_components, split_mask_by_inflection_line

_lama: Any | None = None
_lama_lock = threading.Lock()


def _compute_mask_centroid(mask: "np.ndarray | None") -> "list[int] | None":
    """flood/polygon mask 픽셀의 무게중심(centroid)을 계산한다.

    mask가 없거나 픽셀이 없으면 None을 반환 — overlay에서 bbox 중심을 그대로 사용.
    있으면 [cx, cy] (이미지 좌표계 기준) 를 반환.
    """
    if mask is None:
        return None
    binary = np.where(mask > 0, 255, 0).astype(np.uint8)
    M = cv2.moments(binary)
    if M["m00"] < 1.0:
        return None
    cx = int(round(M["m10"] / M["m00"]))
    cy = int(round(M["m01"] / M["m00"]))
    return [cx, cy]


def _mask_bounding_rect(mask: "np.ndarray | None") -> "list[int] | None":
    """mask 픽셀의 이미지 좌표 외접 bbox를 반환한다."""
    if mask is None:
        return None
    binary = np.where(mask > 0, 255, 0).astype(np.uint8)
    points = cv2.findNonZero(binary)
    if points is None:
        return None
    x, y, w, h = cv2.boundingRect(points)
    return [int(x), int(y), int(w), int(h)]


def _rect_intersection_area(a: List[int], b: List[int]) -> int:
    ax, ay, aw, ah = _as_rect(a)
    bx, by, bw, bh = _as_rect(b)
    x1 = max(ax, bx)
    y1 = max(ay, by)
    x2 = min(ax + aw, bx + bw)
    y2 = min(ay + ah, by + bh)
    return max(0, x2 - x1) * max(0, y2 - y1)


def _rect_center_in_rect(inner: List[int], outer: List[int]) -> bool:
    ix, iy, iw, ih = _as_rect(inner)
    ox, oy, ow, oh = _as_rect(outer)
    cx = ix + iw / 2.0
    cy = iy + ih / 2.0
    return ox <= cx <= ox + ow and oy <= cy <= oy + oh


def _rect_polygon(rect: List[int]) -> List[List[int]]:
    x, y, w, h = _as_rect(rect)
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def _mask_polygon(mask: Any, epsilon: float = 1.5) -> List[List[int]] | None:
    """mask의 가장 큰 바깥 윤곽을 단순화한 폴리곤으로 돌려준다(편집기 실선 표시용)."""
    if not isinstance(mask, np.ndarray) or mask.ndim != 2:
        return None
    contours, _ = cv2.findContours((mask > 0).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    approx = cv2.approxPolyDP(max(contours, key=cv2.contourArea), epsilon, True)
    points = [[int(pt[0][0]), int(pt[0][1])] for pt in approx]
    return points if len(points) >= 3 else None


def _manual_region_anchor_ids(rect: List[int], groups: List[Dict[str, Any]]) -> List[int]:
    anchor_ids: List[int] = []
    for idx, group in enumerate(groups, start=1):
        group_rect = _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect") or [0, 0, 0, 0])
        if group_rect[2] <= 0 or group_rect[3] <= 0:
            continue
        group_area = max(1, group_rect[2] * group_rect[3])
        overlap_ratio = _rect_intersection_area(rect, group_rect) / group_area
        if _rect_center_in_rect(group_rect, rect) or overlap_ratio >= 0.35:
            anchor_ids.append(_tg_id(group, idx))
    return sorted(set(anchor_ids))


def _manual_seed_anchor_ids_from_result(
    rescue_rect: List[int],
    mask: "np.ndarray | None",
    groups: List[Dict[str, Any]],
) -> List[int]:
    anchor_ids: List[int] = []
    rx, ry, rw, rh = _as_rect(rescue_rect)
    if rw <= 0 or rh <= 0:
        return []

    for idx, group in enumerate(groups, start=1):
        group_rect = _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect") or [0, 0, 0, 0])
        gx, gy, gw, gh = group_rect
        if gw <= 0 or gh <= 0:
            continue
        group_area = max(1, gw * gh)
        rect_overlap_ratio = _rect_intersection_area(rescue_rect, group_rect) / group_area
        mask_overlap_ratio = 0.0
        if isinstance(mask, np.ndarray):
            x1 = max(0, gx)
            y1 = max(0, gy)
            x2 = min(mask.shape[1], gx + gw)
            y2 = min(mask.shape[0], gy + gh)
            if x2 > x1 and y2 > y1:
                mask_overlap_ratio = float(np.count_nonzero(mask[y1:y2, x1:x2] > 0)) / group_area
        if (
            _rect_center_in_rect(group_rect, rescue_rect)
            or rect_overlap_ratio >= 0.35
            or mask_overlap_ratio >= 0.12
        ):
            anchor_ids.append(_tg_id(group, idx))
    return sorted(set(anchor_ids))


def _guide_id_field(guide_id: Any) -> Dict[str, Any]:
    """수동 가이드의 안정 id를 영역까지 전달한다(region_ref가 TG 없는 수동 영역을 가리키는 데 쓴다)."""
    return {"guide_id": str(guide_id)} if guide_id not in (None, "") else {}


def _manual_bubble_regions(manual_regions: List[Dict[str, Any]], groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    regions: List[Dict[str, Any]] = []
    for index, item in enumerate(manual_regions, start=1):
        if item.get("type") not in {None, "bubble"}:
            continue
        raw_rect = item.get("bubble_rect") or item.get("rect")
        if not isinstance(raw_rect, list) or len(raw_rect) < 4:
            continue
        rect = _as_rect(raw_rect)
        if rect[2] <= 0 or rect[3] <= 0:
            continue
        regions.append({
            "region_id": 10_000 + index,
            "anchor_ids": _manual_region_anchor_ids(rect, groups),
            "bubble_rect": rect,
            "polygon": _rect_polygon(rect),
            "is_valid": True,
            "method": "manual_bubble_guide",
            "region_type_guess": "bubble",
            "quality_flags": ["manual_bubble"],
            "review_tags": ["manual_bubble"],
            **_guide_id_field(item.get("id")),
        })
    return regions


def _manual_shape_rects(item: Dict[str, Any], img_w: int, img_h: int) -> List[List[int]]:
    """수동 텍스트 박스의 사각형 목록(이미지 안으로 자름). unboxed_rects가 없으면 unboxed_rect 하나."""
    raw = item.get("unboxed_rects")
    candidates = raw if isinstance(raw, list) and raw else [item.get("unboxed_rect") or item.get("rect")]
    rects: List[List[int]] = []
    for value in candidates:
        if not isinstance(value, list) or len(value) < 4:
            continue
        rx, ry, rw, rh = _as_rect(value)
        x1, y1 = max(0, rx), max(0, ry)
        x2, y2 = min(img_w, rx + rw), min(img_h, ry + rh)
        if x2 > x1 and y2 > y1:
            rects.append([x1, y1, x2 - x1, y2 - y1])
    return rects


def _shape_mask(shape_rects: List[List[int]], bounds: List[int]) -> np.ndarray:
    """bounds(x, y, w, h) 좌표계에서 사각형 합집합 안쪽이 255인 마스크."""
    bx, by, bw, bh = _as_rect(bounds)
    mask = np.zeros((max(0, bh), max(0, bw)), dtype=np.uint8)
    for rx, ry, rw, rh in shape_rects:
        x1, y1 = max(0, rx - bx), max(0, ry - by)
        x2, y2 = min(bw, rx + rw - bx), min(bh, ry + rh - by)
        if x2 > x1 and y2 > y1:
            mask[y1:y2, x1:x2] = 255
    return mask


def _manual_unboxed_crops(
    image: np.ndarray,
    manual_regions: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    img_w: int,
    img_h: int,
) -> List[Dict[str, Any]]:
    crops: List[Dict[str, Any]] = []
    group_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}
    for index, item in enumerate(manual_regions, start=1):
        if region_processing_basis(item) != TEXT_BASED:
            continue
        # 여러 사각형을 이어 그린 텍스트 박스(T자 등)는 unboxed_rects에 사각형 목록이 있고, 모양은 그 합집합이다.
        shape_rects = _manual_shape_rects(item, img_w, img_h)
        if not shape_rects:
            continue
        rect = _union_rect(shape_rects)
        x1, y1 = rect[0], rect[1]
        x2, y2 = rect[0] + rect[2], rect[1] + rect[3]

        anchor_ids = sorted({aid for part in shape_rects for aid in _manual_region_anchor_ids(part, groups)})
        cluster = [(tid, group_by_id[tid]) for tid in anchor_ids if tid in group_by_id]
        consolidated = _consolidated_unboxed_group(cluster) if cluster else {
            "text_group_ids": [],
            "text": "",
            "tight_rect": rect,
            "bounding_rect": rect,
            "lines": [],
        }
        crop_img = image[y1:y2, x1:x2].copy()
        if len(shape_rects) > 1:
            # OCR에는 모양 안쪽만 보낸다(사각형 합집합 밖은 흰색).
            inside = _shape_mask(shape_rects, rect)
            crop_img[inside == 0] = 255
        crops.append({
            "region_id": 0,
            "anchor_ids": anchor_ids,
            "source_rect": rect,
            "erase_rect": rect,
            **({"shape_rects": shape_rects} if len(shape_rects) > 1 else {}),
            "crop": crop_img,
            "type": "unboxed",
            "sort_rect": rect,
            "split_order": 0,
            "source_order": 20_000 + index,
            "consolidated_text_group": consolidated,
            "inpaint_skipped": False,
            "source_method": item.get("source_method") or "manual_ubox_guide",
            "source_region_type": "manual_ubox",
            # 사용자가 엔진을 지정하면 배경 분류 결과보다 우선한다(현재는 "lama"만 의미가 있다).
            "inpaint_engine_override": item.get("inpaint_engine"),
            "quality_flags": ["manual_ubox"],
            "review_tags": ["manual_ubox"],
            **_guide_id_field(item.get("id")),
        })
    return crops


def _manual_ubox_text_mask(
    image: np.ndarray,
    rect: List[int],
    anchor_groups: List[Dict[str, Any]],
    dark_threshold: int = 225,
    bright_threshold: int = 175,
    group_pad: int = 8,
    dilate_px: int = 3,
    polarity: str = "dark",
) -> Tuple[List[int], np.ndarray | None]:
    """수동 Ubox 내부에서 인페인트에 넘길 텍스트 획 mask를 만든다."""
    x, y, w, h = _as_rect(rect)
    img_h, img_w = image.shape[:2]
    x1 = max(0, x)
    y1 = max(0, y)
    x2 = min(img_w, x + w)
    y2 = min(img_h, y + h)
    clipped = [x1, y1, max(0, x2 - x1), max(0, y2 - y1)]
    if clipped[2] <= 0 or clipped[3] <= 0:
        return clipped, None

    roi = image[y1:y2, x1:x2]
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    lane_mask = np.zeros((clipped[3], clipped[2]), dtype=np.uint8)

    for group in anchor_groups:
        gx, gy, gw, gh = _group_rect(group)
        if gw <= 0 or gh <= 0:
            continue
        lx1 = max(0, gx - x1 - group_pad)
        ly1 = max(0, gy - y1 - group_pad)
        lx2 = min(clipped[2], gx + gw - x1 + group_pad)
        ly2 = min(clipped[3], gy + gh - y1 + group_pad)
        if lx2 > lx1 and ly2 > ly1:
            lane_mask[ly1:ly2, lx1:lx2] = 255

    # 수동 Ubox는 사용자가 erase 대상 텍스트 영역을 직접 잡은 것이므로
    # TG lane이 좁더라도 Ubox 내부의 얇은 후리가나/루비까지 후보로 본다.
    lane_mask[:, :] = 255

    if polarity == "bright":
        text_mask = np.where((gray >= bright_threshold) & (lane_mask > 0), 255, 0).astype(np.uint8)
    else:
        text_mask = np.where((gray <= dark_threshold) & (lane_mask > 0), 255, 0).astype(np.uint8)
    num_labels, labels, stats, _centroids = cv2.connectedComponentsWithStats(text_mask, connectivity=8)
    filtered = np.zeros_like(text_mask)
    for label in range(1, num_labels):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area >= 2:
            filtered[labels == label] = 255
    text_mask = filtered
    if dilate_px > 0:
        kernel = np.ones((dilate_px * 2 + 1, dilate_px * 2 + 1), dtype=np.uint8)
        text_mask = cv2.dilate(text_mask, kernel, iterations=1)

    if int(np.count_nonzero(text_mask)) < 12:
        return clipped, None
    return clipped, text_mask


def _classify_manual_ubox_background(roi: np.ndarray, text_mask: np.ndarray) -> Dict[str, Any]:
    """수동 Ubox ROI의 배경을 분석해 마스크 극성과 엔진을 고른다."""
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    pixels = gray.reshape(-1)
    mean = float(np.mean(pixels)) if pixels.size else 0.0
    std = float(np.std(pixels)) if pixels.size else 0.0
    dark_ratio = float(np.count_nonzero(pixels < 80)) / max(1, pixels.size)
    light_ratio = float(np.count_nonzero(pixels > 220)) / max(1, pixels.size)

    if mean < 120 or dark_ratio > 0.35:
        return {
            "background_class": "dark_bg",
            "recommended_inpaint_engine": "lama",
            "manual_mask_polarity": "bright",
            "manual_bg_mean": round(mean, 2),
            "manual_bg_std": round(std, 2),
            "manual_bg_dark_ratio": round(dark_ratio, 4),
            "manual_bg_light_ratio": round(light_ratio, 4),
        }

    meta = _classify_inpaint_background(roi, text_mask)
    meta.update({
        "manual_mask_polarity": "dark",
        "manual_bg_mean": round(mean, 2),
        "manual_bg_std": round(std, 2),
        "manual_bg_dark_ratio": round(dark_ratio, 4),
        "manual_bg_light_ratio": round(light_ratio, 4),
    })
    return meta


def _padded_context_rect(base_rect: List[int], image_shape: Tuple[int, ...], padding: int = 24) -> List[int] | None:
    """수동 Ubox rect 바깥으로 padding을 더해 LaMa context rect를 만든다."""
    bx, by, bw, bh = _as_rect(base_rect)
    img_h, img_w = image_shape[:2]
    x1 = max(0, bx - padding)
    y1 = max(0, by - padding)
    x2 = min(img_w, bx + bw + padding)
    y2 = min(img_h, by + bh + padding)
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2 - x1, y2 - y1]


def _crop_binding_key(item: Dict[str, Any]) -> str:
    """출력 영역(region_data)과 같은 영역 키. 텍스트 기반 영역은 unboxed_rect(=source_rect)가 erase_rect보다 우선한다."""
    from pipeline.region_types import region_binding_key

    return region_binding_key({
        "type": item.get("type"),
        "processing_basis": item.get("processing_basis"),
        "source_method": item.get("source_method"),
        "unboxed_rect": item.get("source_rect"),
    })


FORCEABLE_INPAINT_ENGINES = ("lama", "telea", "stripe", "tone")
DEFAULT_UNBOXED_INPAINT_ENGINE = "lama"


_STRIPE_HALO_PX = 7


def _stripe_fill(roi: np.ndarray, mask: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """가로·세로 줄무늬(집중선, 줄 톤) 배경을 줄 방향으로 이어서 채운다.

    LaMa·Telea는 규칙적인 평행선을 뭉개 글자 자리에 희미한 얼룩을 남긴다. 줄은 줄 방향으로는
    값이 거의 변하지 않으므로, 마스크 칸을 같은 줄의 양옆 배경값을 선형으로 이어서 채우면
    원래 줄이 그대로 이어진다. 줄 방향은 마스크 밖 화소의 가로·세로 변화량을 비교해 정한다.

    글자 둘레의 흰 테두리가 줄을 끊고 있으므로, 마스크를 테두리 폭만큼 넓혀서 채운다.
    (채운 화소를 나타내는 넓힌 마스크도 함께 돌려주니, 호출한 쪽은 이 마스크로 붙여 넣는다.)
    """
    mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_STRIPE_HALO_PX * 2 + 1,) * 2))
    out = roi.copy()
    outside = mask == 0
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY).astype(np.float32)
    pair_h = outside[:, 1:] & outside[:, :-1]
    pair_v = outside[1:, :] & outside[:-1, :]
    diff_h = np.abs(gray[:, 1:] - gray[:, :-1])[pair_h].mean() if pair_h.any() else 0.0
    diff_v = np.abs(gray[1:, :] - gray[:-1, :])[pair_v].mean() if pair_v.any() else 0.0
    horizontal = diff_h <= diff_v  # 가로 방향 변화가 적으면 가로줄

    work = out if horizontal else np.ascontiguousarray(out.transpose(1, 0, 2))
    work_mask = mask if horizontal else np.ascontiguousarray(mask.T)
    width = work.shape[1]
    xs = np.arange(width)
    for y in np.flatnonzero((work_mask > 0).any(axis=1)):
        known = work_mask[y] == 0
        if not known.any():
            continue
        for c in range(3):
            work[y, ~known, c] = np.interp(xs[~known], xs[known], work[y, known, c].astype(np.float32)).astype(np.uint8)
    return (out if horizontal else np.ascontiguousarray(work.transpose(1, 0, 2))), mask


_TONE_HALO_PX = 7


def _tone_fill_roi(roi: np.ndarray, mask: np.ndarray) -> Tuple[np.ndarray, np.ndarray] | None:
    """규칙적인 망점(스크린톤) 배경을 망점 간격에 맞춰 이어 채운다. 망점이 아니면 None(호출한 쪽이 LaMa로 지운다).

    LaMa·줄무늬는 그러데이션 망점 위 글자 자리에 얼룩이나 가로줄을 남긴다(사망플래그 4권 00052 R1).
    글자 둘레 흰 테두리까지 덮도록 마스크를 넓혀 채우고, 넓힌 마스크를 함께 돌려준다.
    """
    from pipeline.background_restore import tone_fill

    widened = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (_TONE_HALO_PX * 2 + 1,) * 2))
    out = roi.copy()
    if tone_fill(out, widened) == 0:
        return None
    return out, widened


def _forced_engine_by_key(overrides: List[Dict[str, Any]] | None) -> Dict[str, str]:
    """사용자가 지우기 엔진을 고정한 영역 키 → 엔진(lama/telea/stripe). 가이드의 inpaint_engine_overrides에서 읽는다."""
    return {
        str(item["target_key"]): str(item["engine"])
        for item in overrides or []
        if isinstance(item, dict) and item.get("engine") in FORCEABLE_INPAINT_ENGINES and item.get("target_key")
    }


def _forced_engine_for_crop(
    crop: Dict[str, Any],
    overrides: List[Dict[str, Any]] | None,
    by_key: Dict[str, str],
) -> str | None:
    """영역에 고정된 지우기 엔진. 기록에 처리 인스턴스 참조가 있으면 그것으로, 없거나 약하면 구형 영역 키로 찾는다."""
    for item in overrides or []:
        if isinstance(item, dict) and item.get("engine") in FORCEABLE_INPAINT_ENGINES and _instance_matches(item, crop):
            return str(item["engine"])
    # 처리 인스턴스 참조가 정확히 비교되는 기록은 구형 키로 다시 맞추지 않는다.
    comparable = {
        str(item["target_key"]) for item in overrides or []
        if isinstance(item, dict) and item.get("target_key") and _instance_matches(item, crop) is False
    }
    key = _crop_binding_key(crop)
    return None if key in comparable else by_key.get(key)


# 지우기 보정(guidance.custom_masks): 자동 분석이 애매하게 놓친 자리를 사람이 칠해 지정한다.
# 1) 칠한 곳은 결과 이미지에서 흰색으로 칠한다(LaMa 없음). 페이지 원본 좌표라 영역이 바뀌어도 계속된다.
# 2) 칠한 곳을 영역의 OCR 시트 crop에도 합쳐 놓친 글자가 OCR에 들어가게 한다.
#    R을 지정해 칠한 기록은 그 처리 인스턴스(region_refs POLICY "custom_mask")에, 지정 없는 기록은 가장 많이 겹치는 영역에 붙는다.
#    붙을 영역이 없으면 OCR 반영만 쉬고 흰칠은 그대로 한다.
CUSTOM_MASK_MODES = ("add",)  # "subtract"는 스키마 자리만 두고 아직 처리하지 않는다
CUSTOM_MASK_MAX_WIDTH = 200


def _int_points(raw: Any) -> List[Tuple[int, int]]:
    points = []
    for pt in raw or []:
        try:
            points.append((int(round(float(pt[0]))), int(round(float(pt[1])))))
        except (TypeError, ValueError, IndexError):
            return []
    return points


def _custom_mask_shapes(custom_masks: List[Dict[str, Any]] | None, image_shape: Tuple[int, ...]) -> List[Dict[str, Any]]:
    """기록의 모양(붓 획·사각형·다각형)을 하나씩 원본 크기 마스크로 그린다. 이미지 밖은 잘린다."""
    img_h, img_w = image_shape[:2]
    shapes: List[Dict[str, Any]] = []
    for record in custom_masks or []:
        if not isinstance(record, dict) or str(record.get("mode") or "add") not in CUSTOM_MASK_MODES:
            continue
        for stroke in record.get("strokes") or []:
            if not isinstance(stroke, dict):
                continue
            points = _int_points(stroke.get("points"))
            try:
                width = max(1, min(CUSTOM_MASK_MAX_WIDTH, int(round(float(stroke.get("width") or 1)))))
            except (TypeError, ValueError):
                continue
            if not points:
                continue
            mask = np.zeros((img_h, img_w), dtype=np.uint8)
            if len(points) == 1:
                cv2.circle(mask, points[0], max(1, width // 2), 255, -1)
            else:
                for a, b in zip(points, points[1:]):
                    cv2.line(mask, a, b, 255, thickness=width)
            shapes.append({"record": record, "kind": "strokes", "mask": mask})
        for raw in record.get("rects") or []:
            if not isinstance(raw, list) or len(raw) < 4:
                continue
            try:
                x, y, w, h = _as_rect([int(round(float(v))) for v in raw[:4]])
            except (TypeError, ValueError):
                continue
            if w <= 0 or h <= 0:
                continue
            mask = np.zeros((img_h, img_w), dtype=np.uint8)
            cv2.rectangle(mask, (x, y), (x + w - 1, y + h - 1), 255, -1)
            shapes.append({"record": record, "kind": "rects", "mask": mask})
        for raw in record.get("polygons") or []:
            points = _int_points(raw)
            if len(points) < 3:
                continue
            mask = np.zeros((img_h, img_w), dtype=np.uint8)
            cv2.fillPoly(mask, [np.array(points, dtype=np.int32)], 255)
            shapes.append({"record": record, "kind": "polygons", "mask": mask})
    return [shape for shape in shapes if shape["mask"].any()]


def _custom_mask_ids(shapes: List[Dict[str, Any]]) -> List[str]:
    return list(dict.fromkeys(str(shape["record"].get("id")) for shape in shapes if shape["record"].get("id")))


def _whiten_custom_masks(masked_image: np.ndarray, shapes: List[Dict[str, Any]]) -> Dict[str, Any] | None:
    """칠한 곳을 결과 이미지에서 흰색으로 칠한다. 모든 지우기가 끝난 뒤 부른다."""
    if not shapes:
        return None
    union = np.zeros(masked_image.shape[:2], dtype=np.uint8)
    for shape in shapes:
        union |= shape["mask"]
    masked_image[union > 0] = (255, 255, 255)
    report = {"mask_ids": _custom_mask_ids(shapes), "pixels": int(np.count_nonzero(union))}
    for kind in ("strokes", "rects", "polygons"):
        report[kind] = sum(1 for shape in shapes if shape["kind"] == kind)
    return report


def _crop_ocr_area_overlap(item: Dict[str, Any], mask: np.ndarray) -> int:
    """모양이 영역의 OCR 대상(경계 기반은 영역 마스크, 그 밖은 사각형)과 겹치는 픽셀 수."""
    region_mask = item.get("mask")
    if isinstance(region_mask, np.ndarray) and region_mask.shape == mask.shape:
        return int(np.count_nonzero((region_mask > 0) & (mask > 0)))
    rect = item.get("source_rect")
    if not isinstance(rect, list) or len(rect) < 4:
        return 0
    x, y, w, h = _as_rect(rect)
    return int(np.count_nonzero(mask[max(0, y):y + h, max(0, x):x + w]))


def _custom_mask_target_index(
    shape: Dict[str, Any],
    crops: List[Dict[str, Any]],
    output_regions: List[Dict[str, Any]],
) -> Tuple[int | None, str]:
    """모양이 붙을 영역 순번과 사유(exact/overlap/dormant/no_overlap 등)."""
    from pipeline.region_types import region_binding_key

    record = shape["record"]
    if record.get("instance_ref") or record.get("region_ref") or record.get("target_key"):
        region, kind = resolve_instance_record(record, output_regions, "custom_mask")
        if region is None and record.get("target_key") and instance_ref_is_weak(record.get("instance_ref")):
            # 인스턴스 참조로 비교할 수 없는 기록은 구형 영역 키로 찾는다.
            region = next((r for r in output_regions if region_binding_key(r) == record["target_key"]), None)
            kind = "target_key" if region is not None else kind
        if region is None:
            return None, f"dormant_{kind}"
        index = next((i for i, r in enumerate(output_regions) if r.get("region_id") == region.get("region_id")), None)
        return index, kind
    best = max(((_crop_ocr_area_overlap(item, shape["mask"]), i) for i, item in enumerate(crops)), default=(0, None))
    return (best[1], "overlap") if best[0] > 0 else (None, "no_overlap")


def _attach_custom_masks_to_ocr(
    image: np.ndarray,
    crops: List[Dict[str, Any]],
    output_regions: List[Dict[str, Any]],
    shapes: List[Dict[str, Any]],
) -> Dict[str, Any] | None:
    """칠한 모양을 붙을 영역의 OCR crop에 합친다. crop이 넓어지면 원점을 ocr_crop_rect로 남긴다."""
    if not shapes:
        return None
    by_index: Dict[int, List[Dict[str, Any]]] = {}
    skipped: Dict[str, int] = {}
    for shape in shapes:
        index, reason = _custom_mask_target_index(shape, crops, output_regions)
        if index is None:
            skipped[reason] = skipped.get(reason, 0) + 1
        else:
            by_index.setdefault(index, []).append(shape)
    for index, items in by_index.items():
        item, region = crops[index], output_regions[index]
        union = np.zeros(image.shape[:2], dtype=np.uint8)
        for shape in items:
            union |= shape["mask"]
        # 기존 crop의 원점: 마스크 없는 경계 기반 crop은 ocr_rect, 그 밖은 영역 사각형에서 잘랐다.
        origin = item.get("ocr_rect") if item.get("mask") is None and item.get("ocr_rect") else item["source_rect"]
        ox, oy = int(origin[0]), int(origin[1])
        oh, ow = item["crop"].shape[:2]
        ys, xs = np.nonzero(union)
        x1, y1 = min(ox, int(xs.min())), min(oy, int(ys.min()))
        x2, y2 = max(ox + ow, int(xs.max()) + 1), max(oy + oh, int(ys.max()) + 1)
        canvas = np.full((y2 - y1, x2 - x1, 3), 255, dtype=np.uint8)
        canvas[oy - y1:oy - y1 + oh, ox - x1:ox - x1 + ow] = item["crop"]
        painted = union[y1:y2, x1:x2] > 0
        canvas[painted] = image[y1:y2, x1:x2][painted]
        item["crop"] = canvas
        region["ocr_crop_rect"] = [x1, y1, x2 - x1, y2 - y1]
        region["custom_mask_ocr"] = {"mask_ids": _custom_mask_ids(items), "shapes": len(items), "pixels": int(np.count_nonzero(painted))}
    return {
        "ocr_regions": sorted(int(output_regions[i]["region_id"]) for i in by_index),
        "ocr_shapes": sum(len(items) for items in by_index.values()),
        "not_in_ocr": skipped,
    }


def _forced_lama_keys(overrides: List[Dict[str, Any]] | None) -> set[str]:
    """LaMa로 고정한 영역 키(이전 호출부 호환)."""
    return {key for key, engine in _forced_engine_by_key(overrides).items() if engine == "lama"}


def _apply_manual_ubox_lama(
    image: np.ndarray,
    masked_image: np.ndarray,
    item: Dict[str, Any],
    group_by_id: Dict[int, Dict[str, Any]],
    protected_mask: np.ndarray | None = None,
    context_padding: int = 24,
) -> bool:
    """수동 Ubox의 텍스트 획만 LaMa로 지운다."""
    rect = _as_rect(item.get("erase_rect") or item.get("source_rect") or [0, 0, 0, 0])
    anchor_groups = [
        group_by_id[int(tid)]
        for tid in item.get("anchor_ids", [])
        if str(tid).lstrip("-").isdigit() and int(tid) in group_by_id
    ]
    clipped, text_mask = _manual_ubox_text_mask(image, rect, anchor_groups)
    if text_mask is None:
        return False
    x, y, w, h = clipped
    clipped_roi = image[y:y + h, x:x + w]
    background_meta = _classify_manual_ubox_background(clipped_roi, text_mask)
    if background_meta.get("manual_mask_polarity") == "bright":
        # 흰 글자의 테두리·번진 가장자리가 마스크 밖에 남으면 LaMa가 글자 모양 얼룩을 되살린다. 6px까지 덮는다.
        clipped, text_mask = _manual_ubox_text_mask(image, rect, anchor_groups, polarity="bright", dilate_px=6)
        if text_mask is None:
            return False
        x, y, w, h = clipped

    if item.get("shape_rects"):
        # 여러 사각형으로 그린 모양: 합집합 밖(사각형들의 빈 모서리)의 글자는 지우지 않는다.
        text_mask = np.where((text_mask > 0) & (_shape_mask(item["shape_rects"], [x, y, w, h]) > 0), 255, 0).astype(np.uint8)
        if text_mask.max() == 0:
            return False
    safe_text_mask = text_mask
    if protected_mask is not None:
        roi_protected = protected_mask[y:y + h, x:x + w]
        safe_text_mask = np.where((text_mask > 0) & (roi_protected == 0), 255, 0).astype(np.uint8)
        if safe_text_mask.max() == 0:
            return False

    context_rect = _padded_context_rect(clipped, image.shape, padding=context_padding)
    if context_rect is None:
        return False
    cx, cy, cw, ch = context_rect
    context_mask = np.zeros((ch, cw), dtype=np.uint8)
    lx = x - cx
    ly = y - cy
    if lx < 0 or ly < 0 or lx + w > cw or ly + h > ch:
        return False
    context_mask[ly:ly + h, lx:lx + w] = safe_text_mask
    if context_mask.max() == 0:
        return False

    roi = image[cy:cy + ch, cx:cx + cw].copy()
    engine = str(item.get("inpaint_engine_override") or DEFAULT_UNBOXED_INPAINT_ENGINE)
    if engine == "telea":
        inpaint_roi = cv2.inpaint(roi, context_mask, 5, cv2.INPAINT_TELEA)
    elif engine == "stripe":
        inpaint_roi, context_mask = _stripe_fill(roi, context_mask)
    elif engine == "tone" and (toned := _tone_fill_roi(roi, context_mask)) is not None:
        inpaint_roi, context_mask = toned
    else:
        if engine == "tone":
            engine = "lama"  # 둘레가 규칙적인 망점이 아니면 LaMa로 지운다
        lama = _get_lama()
        roi_pil = Image.fromarray(cv2.cvtColor(roi, cv2.COLOR_BGR2RGB))
        lama_out = lama(roi_pil, Image.fromarray(context_mask))
        inpaint_roi = cv2.cvtColor(np.array(lama_out), cv2.COLOR_RGB2BGR)
    lh, lw = inpaint_roi.shape[:2]
    apply_h, apply_w = min(ch, lh), min(cw, lw)
    target = masked_image[cy:cy + apply_h, cx:cx + apply_w]
    apply_mask = context_mask[:apply_h, :apply_w] > 0
    target[apply_mask] = inpaint_roi[:apply_h, :apply_w][apply_mask]
    item["inpaint_skipped"] = False
    item["inpaint_context_rect"] = context_rect
    item["manual_inpaint_background_class"] = background_meta.get("background_class")
    item["manual_inpaint_engine"] = engine
    item["inpaint_engine_used"] = engine
    item["inpaint_engine_source"] = "forced" if item.get("inpaint_engine_override") else "auto"
    item["manual_mask_polarity"] = background_meta.get("manual_mask_polarity")
    item["quality_flags"] = list(dict.fromkeys(
        [str(flag) for flag in item.get("quality_flags", [])] + [f"manual_ubox_{engine}"]
    ))
    return True


def _manual_wall_groups(virtual_walls: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    by_box: Dict[str, List[Dict[str, Any]]] = {}
    loose: List[List[Dict[str, Any]]] = []
    for item in virtual_walls or []:
        box_id = str(item.get("box_id") or "")
        if box_id:
            by_box.setdefault(box_id, []).append(item)
        else:
            loose.append([item])
    return list(by_box.values()) + loose


def _wall_group_rect(walls: List[Dict[str, Any]]) -> List[int]:
    points: List[Tuple[int, int]] = []
    for item in walls:
        raw = item.get("line") or item.get("polyline")
        if not isinstance(raw, list) or len(raw) < 2:
            continue
        try:
            for point in (raw[0], raw[-1]):
                points.append((int(point[0]), int(point[1])))
        except (TypeError, ValueError, IndexError):
            continue
    if not points:
        return [0, 0, 0, 0]
    x1 = min(point[0] for point in points)
    y1 = min(point[1] for point in points)
    x2 = max(point[0] for point in points)
    y2 = max(point[1] for point in points)
    return [x1, y1, max(0, x2 - x1), max(0, y2 - y1)]


def _include_text_pixels_in_edge_mask(
    mask: np.ndarray,
    mask_rect: List[int],
    image: np.ndarray,
    target_groups: List[Dict[str, Any]],
    wall_rect: List[int],
    pad: int = 2,
    ruby_pad: int = 9,
    dark_threshold: int = 190,
) -> Tuple[np.ndarray, List[int]]:
    """채우기가 닿지 못한 글자 픽셀을 마스크에 더한다.

    방사형처럼 가시가 파고드는 자리는 흰 바탕이 글자를 온전히 둘러싸지 못해 일부 글자가 남는다.
    글자 줄(열) 영역 안의 어두운 픽셀 중 글자·후리가나로 보이는 것만 더한다.
    - 줄 영역(후리가나 여유 포함) 안에 통째로 들어가는 어두운 덩어리: 글자·후리가나로 보고 더한다.
    - 영역 밖으로 이어지는 덩어리(방사선 가시와 닿은 것): 가시를 지우지 않도록 글자 줄 바로 안쪽 픽셀만 더한다.
    """
    img_h, img_w = image.shape[:2]
    wx, wy, ww, wh = _as_rect(wall_rect)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    dark = (gray < dark_threshold).astype(np.uint8)
    wide = np.zeros((img_h, img_w), dtype=np.uint8)    # 후리가나 여유를 포함한 줄 영역
    tight = np.zeros((img_h, img_w), dtype=np.uint8)   # 글자 줄 바로 안쪽
    for group in target_groups:
        line_rects = [line.get("bbox") for line in group.get("lines") or [] if isinstance(line, dict) and line.get("bbox")]
        if not line_rects:
            line_rects = [group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect")]
        vertical = str(group.get("orientation") or "").lower().startswith("v")
        pad_x, pad_y = (ruby_pad, pad) if vertical else (pad, ruby_pad)
        for raw in line_rects:
            if not raw:
                continue
            gx, gy, gw, gh = _as_rect(raw)
            wide[max(0, gy - pad_y):min(img_h, gy + gh + pad_y), max(0, gx - pad_x):min(img_w, gx + gw + pad_x)] = 1
            tight[max(0, gy - 1):min(img_h, gy + gh + 1), max(0, gx - 1):min(img_w, gx + gw + 1)] = 1
    if not wide.any():
        return mask, mask_rect

    count, labels, stats, _ = cv2.connectedComponentsWithStats(dark, connectivity=8)
    text = np.zeros((img_h, img_w), dtype=np.uint8)
    inside_wide = (dark > 0) & (wide > 0)
    touched = np.unique(labels[inside_wide])
    for label in touched:
        if label == 0:
            continue
        comp = labels == label
        outside = comp & (wide == 0)
        if not outside.any():
            text[comp] = 255                       # 글자·후리가나: 줄 영역 안에 통째로 들어간다
        else:
            text[comp & (tight > 0)] = 255         # 가시와 이어진 덩어리: 글자 줄 안쪽만
    if not text.any():
        return mask, mask_rect
    # 글자 가장자리의 흐린 픽셀까지 지우도록 살짝 넓히되, 박스 밖으로는 나가지 않는다
    text = cv2.dilate(text, np.ones((3, 3), dtype=np.uint8), iterations=1)
    clip = np.zeros_like(text)
    clip[max(0, wy):min(img_h, wy + wh), max(0, wx):min(img_w, wx + ww)] = 255
    result = np.where(((mask > 0) | (text > 0)) & (clip > 0), 255, 0).astype(np.uint8)
    ys, xs = np.where(result > 0)
    if xs.size == 0:
        return mask, mask_rect
    return result, [int(xs.min()), int(ys.min()), int(xs.max()) + 1 - int(xs.min()), int(ys.max()) + 1 - int(ys.min())]


def _clip_manual_edge_rescue_to_wall_rect(
    mask: np.ndarray,
    wall_rect: List[int],
    image_shape: Tuple[int, int],
) -> Tuple[np.ndarray, List[int]]:
    """Manual edge box는 사용자가 지정한 폐쇄 경계 밖으로 확장하지 않는다."""
    img_h, img_w = image_shape[:2]
    wx, wy, ww, wh = _as_rect(wall_rect)
    x1 = max(0, wx)
    y1 = max(0, wy)
    x2 = min(img_w, wx + ww)
    y2 = min(img_h, wy + wh)
    clipped = np.zeros((img_h, img_w), dtype=np.uint8)
    if x2 <= x1 or y2 <= y1:
        return clipped, [0, 0, 0, 0]

    clipped[y1:y2, x1:x2] = mask[y1:y2, x1:x2]
    ys, xs = np.where(clipped > 0)
    if xs.size == 0 or ys.size == 0:
        return clipped, [0, 0, 0, 0]
    mx1 = int(xs.min())
    my1 = int(ys.min())
    mx2 = int(xs.max()) + 1
    my2 = int(ys.max()) + 1
    return clipped, [mx1, my1, mx2 - mx1, my2 - my1]


def _manual_edge_box_mask(
    wall_rect: List[int],
    image_shape: Tuple[int, int],
) -> Tuple[np.ndarray, List[int]]:
    """Edge rescue가 실패해도 사용자가 지정한 box 자체를 region으로 사용한다."""
    img_h, img_w = image_shape[:2]
    wx, wy, ww, wh = _as_rect(wall_rect)
    x1 = max(0, wx)
    y1 = max(0, wy)
    x2 = min(img_w, wx + ww)
    y2 = min(img_h, wy + wh)
    mask = np.zeros((img_h, img_w), dtype=np.uint8)
    if x2 <= x1 or y2 <= y1:
        return mask, [0, 0, 0, 0]
    mask[y1:y2, x1:x2] = 255
    return mask, [x1, y1, x2 - x1, y2 - y1]


def _wall_groups_touching_rect(
    virtual_walls: List[Dict[str, Any]],
    rect: List[int],
    pad: int = 32,
) -> List[Dict[str, Any]]:
    local: List[Dict[str, Any]] = []
    for walls in _manual_wall_groups(virtual_walls or []):
        if not any((_line_points(wall) and _line_touches_rect(*_line_points(wall), rect, pad=pad)) for wall in walls):
            continue
        local.extend(walls)
    return local


def _fill_text_notches_in_edge_mask(mask: np.ndarray, image: np.ndarray, wall_rect: List[int], max_notch_ratio: float = 0.08) -> Tuple[np.ndarray, List[int]]:
    """TG 없는 수동 Edge 영역에서 테두리에 붙은 글자가 막아 비워 둔 자리를 메운다.

    TG가 있으면 TG 범위의 경계선을 지우고 글자 획을 더하지만(_include_text_pixels_in_edge_mask), TG가 없으면
    테두리에 닿은 글자가 테두리와 한 덩어리 장벽이 되어 채우기가 그 글자를 감싸지 못한다. 그 자리는 채운 영역의
    볼록 껍질 안쪽에 파인 작은 자리로 남는다. 어두운 픽셀(글자)이 있는 파인 자리만 메우고, 큰 자리(말풍선 꼬리·
    다른 그림)는 그대로 둔다. 볼록 껍질은 테두리 안쪽 선을 따라가므로 말풍선 테두리는 메우지 않는다.
    """
    x, y, w, h = _as_rect(wall_rect)
    img_h, img_w = mask.shape[:2]
    x1, y1, x2, y2 = max(0, x), max(0, y), min(img_w, x + w), min(img_h, y + h)
    if x2 <= x1 or y2 <= y1:
        return mask, _mask_bounding_rect(mask) or [0, 0, 0, 0]
    roi = np.where(mask[y1:y2, x1:x2] > 0, 255, 0).astype(np.uint8)
    area = int(np.count_nonzero(roi))
    if area == 0:
        return mask, [0, 0, 0, 0]
    contours, _ = cv2.findContours(roi, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    hull = np.zeros_like(roi)
    cv2.fillPoly(hull, [cv2.convexHull(np.vstack(contours))], 255)
    notches = np.where((hull > 0) & (roi == 0), 255, 0).astype(np.uint8)
    dark = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY) < 128
    count, labels, stats, _ = cv2.connectedComponentsWithStats(notches, connectivity=8)
    filled = roi.copy()
    for label in range(1, count):
        part = labels == label
        if stats[label, cv2.CC_STAT_AREA] > area * max_notch_ratio or not np.any(dark & part):
            continue
        filled[part] = 255
    out = mask.copy()
    out[y1:y2, x1:x2] = filled
    return out, _mask_bounding_rect(out) or [0, 0, 0, 0]


def _group_overlap_rect(group: Dict[str, Any]) -> List[int]:
    return _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect") or [0, 0, 0, 0])


def _assign_shared_edge_box_anchors(
    anchor_lists: List[List[int]],
    rects: List[List[int]],
    group_by_id: Dict[int, Dict[str, Any]],
    masks: List[np.ndarray | None] | None = None,
) -> List[List[int]]:
    """여러 수동 Edge 영역이 같은 TG를 동시에 잡았으면 더 넓게 포함하는 한 영역에만 귀속시킨다."""
    owners: Dict[int, List[int]] = {}
    for idx, anchor_ids in enumerate(anchor_lists):
        for tid in anchor_ids:
            owners.setdefault(tid, []).append(idx)

    shared = {tid: idxs for tid, idxs in owners.items() if len(idxs) > 1}
    if not shared:
        return [list(ids) for ids in anchor_lists]

    winner_by_tid: Dict[int, int] = {}
    for tid, idxs in shared.items():
        group = group_by_id.get(tid)
        if not group:
            winner_by_tid[tid] = idxs[0]
            continue
        group_rect = _group_overlap_rect(group)
        gx, gy, gw, gh = group_rect
        best_idx = idxs[0]
        best_score = (-1, -1)
        for idx in idxs:
            rect_overlap = _rect_intersection_area(rects[idx], group_rect)
            mask_overlap = -1
            if masks is not None:
                mask = masks[idx]
                if isinstance(mask, np.ndarray) and gw > 0 and gh > 0:
                    x1 = max(0, gx)
                    y1 = max(0, gy)
                    x2 = min(mask.shape[1], gx + gw)
                    y2 = min(mask.shape[0], gy + gh)
                    mask_overlap = int(np.count_nonzero(mask[y1:y2, x1:x2] > 0)) if x2 > x1 and y2 > y1 else 0
                else:
                    mask_overlap = 0
            score = (mask_overlap, rect_overlap)
            if score > best_score:
                best_score = score
                best_idx = idx
        winner_by_tid[tid] = best_idx

    return [
        [tid for tid in anchor_ids if winner_by_tid.get(tid, idx) == idx]
        for idx, anchor_ids in enumerate(anchor_lists)
    ]


def _manual_edge_barrier_regions(
    image: np.ndarray,
    groups: List[Dict[str, Any]],
    virtual_walls: List[Dict[str, Any]],
    diagnostics: List[Dict[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    try:
        from pipeline.edge_barrier_flood_rescue import run_edge_barrier_rescue_auto
    except ImportError:
        from edge_barrier_flood_rescue import run_edge_barrier_rescue_auto

    regions: List[Dict[str, Any]] = []
    region_diagnostics: List[Dict[str, Any] | None] = []
    group_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}

    valid_entries: List[Tuple[int, List[Dict[str, Any]], List[int]]] = []
    for index, walls in enumerate(_manual_wall_groups(virtual_walls), start=1):
        rect = _wall_group_rect(walls)
        if rect[2] <= 0 or rect[3] <= 0:
            if diagnostics is not None:
                diagnostics.append({
                    "box_index": index,
                    "box_id": str(walls[0].get("box_id") or f"edge_box_{index}") if walls else f"edge_box_{index}",
                    "ok": False,
                    "reason": "empty_edge_box",
                    "rect": rect,
                    "anchor_ids": [],
                    "used_box_fallback": False,
                })
            continue
        valid_entries.append((index, walls, rect))

    initial_anchor_lists = _assign_shared_edge_box_anchors(
        [_manual_region_anchor_ids(rect, groups) for _, _, rect in valid_entries],
        [rect for _, _, rect in valid_entries],
        group_by_id,
    )

    for (index, walls, rect), anchor_ids in zip(valid_entries, initial_anchor_lists):
        target_groups = [group_by_id[tid] for tid in anchor_ids if tid in group_by_id]
        rescue: Dict[str, Any] = {}
        rescue_mask: np.ndarray
        rescue_rect: List[int]
        used_box_fallback = True
        # TG가 없어도 박스 안에서 경계까지 채운다. 박스 사각형 그대로 쓰는 것은 채우기가 실패했을 때뿐이다
        rescue = run_edge_barrier_rescue_auto(
            image,
            target_groups,
            rect,
            virtual_walls=walls,
        )
        raw_rescue_mask = rescue.get("mask")
        if rescue.get("success") and isinstance(raw_rescue_mask, np.ndarray):
            rescue_mask, rescue_rect = _clip_manual_edge_rescue_to_wall_rect(
                raw_rescue_mask,
                rect,
                image.shape[:2],
            )
            if target_groups:
                rescue_mask, rescue_rect = _include_text_pixels_in_edge_mask(rescue_mask, rescue_rect, image, target_groups, rect)
            else:
                rescue_mask, rescue_rect = _fill_text_notches_in_edge_mask(rescue_mask, image, rect)
            used_box_fallback = rescue_rect[2] <= 0 or rescue_rect[3] <= 0
        else:
            rescue_mask, rescue_rect = _manual_edge_box_mask(rect, image.shape[:2])
        if used_box_fallback:
            rescue_mask, rescue_rect = _manual_edge_box_mask(rect, image.shape[:2])
        if rescue_rect[2] <= 0 or rescue_rect[3] <= 0:
            if diagnostics is not None:
                diagnostics.append({
                    "box_index": index,
                    "box_id": str(walls[0].get("box_id") or f"edge_box_{index}") if walls else f"edge_box_{index}",
                    "ok": False,
                    "reason": str(rescue.get("reason") or "empty_edge_region"),
                    "rect": rect,
                    "anchor_ids": anchor_ids,
                    "used_box_fallback": used_box_fallback,
                })
            continue
        anchor_ids = _manual_seed_anchor_ids_from_result(rescue_rect, rescue_mask, groups) or anchor_ids
        score = rescue.get("score", {})
        quality_flags = [
            "manual_edge_barrier",
            f"edge_best={rescue.get('best_label')}",
            f"edge_score={round(float(score.get('rank_score', 0.0)), 3)}",
            f"edge_ratio={round(float(score.get('rect_anchor_ratio', 0.0)), 2)}",
            f"edge_page={round(float(score.get('mask_page_ratio', 0.0)), 4)}",
        ]
        if used_box_fallback:
            quality_flags.append(f"manual_edge_box_fallback={rescue.get('reason', 'no_target_group')}")
        diag_entry: Dict[str, Any] | None = None
        if diagnostics is not None:
            diag_entry = {
                "box_index": index,
                "box_id": str(walls[0].get("box_id") or f"edge_box_{index}") if walls else f"edge_box_{index}",
                "ok": True,
                "reason": str(rescue.get("reason") or ("no_target_group" if used_box_fallback else "edge_barrier_ok")),
                "rect": rect,
                "region_rect": rescue_rect,
                "anchor_ids": anchor_ids,
                "used_box_fallback": used_box_fallback,
                "region_id": 11_000 + index,
                "wall_count": len(walls),
            }
            diagnostics.append(diag_entry)
        region_diagnostics.append(diag_entry)
        regions.append({
            "region_id": 11_000 + index,
            "anchor_ids": anchor_ids,
            "seed_points": [rescue["seed"]] if rescue.get("seed") else [],
            "bubble_rect": rescue_rect,
            "mask": rescue_mask,
            "is_valid": True,
            "method": "manual_edge_barrier_rescue",
            "region_type_guess": "bubble",
            "bubble_page_ratio": float(score.get("mask_page_ratio", 0.0)),
            "bubble_tg_ratio": float(score.get("rect_anchor_ratio", 0.0)),
            "quality_flags": quality_flags,
            "review_tags": ["manual_edge_barrier"],
            **_guide_id_field(walls[0].get("box_id") if walls else None),
        })

    if len(regions) > 1:
        resolved_anchors = _assign_shared_edge_box_anchors(
            [region["anchor_ids"] for region in regions],
            [region["bubble_rect"] for region in regions],
            group_by_id,
            masks=[region.get("mask") for region in regions],
        )
        for region, diag_entry, resolved in zip(regions, region_diagnostics, resolved_anchors):
            region["anchor_ids"] = resolved
            if diag_entry is not None:
                diag_entry["anchor_ids"] = list(resolved)

    return regions


def _seed_point(item: Dict[str, Any]) -> List[int] | None:
    raw = item.get("point") or item.get("seed")
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    try:
        return [int(raw[0]), int(raw[1])]
    except (TypeError, ValueError):
        return None


def _point_source_rect(point: List[int], img_w: int, img_h: int, pad: int = 180) -> List[int]:
    x, y = point
    x1 = max(0, x - pad)
    y1 = max(0, y - pad)
    x2 = min(img_w, x + pad)
    y2 = min(img_h, y + pad)
    return [x1, y1, max(0, x2 - x1), max(0, y2 - y1)]


def _manual_seed_candidates(point: List[int], gray: np.ndarray) -> List[Tuple[int, int]]:
    x, y = int(point[0]), int(point[1])
    h, w = gray.shape[:2]
    candidates: List[Tuple[int, int]] = []
    for radius in (0, 4, 8, 12, 18):
        for dy in range(-radius, radius + 1, max(1, radius or 1)):
            for dx in range(-radius, radius + 1, max(1, radius or 1)):
                px, py = x + dx, y + dy
                if 0 <= px < w and 0 <= py < h and int(gray[py, px]) >= 160:
                    candidates.append((px, py))
        if candidates:
            break
    return list(dict.fromkeys(candidates or [(max(0, min(w - 1, x)), max(0, min(h - 1, y)))]))


def _seed_rescue_is_too_large(rect: List[int], page_ratio: float, image_shape: Tuple[int, ...], strict: bool = True) -> bool:
    """seed guidance는 seed 주변 bubble용이므로 패널/페이지급 확장은 버린다.

    strict=False(명시적 사용자 seed)이면 완화된 기준을 적용한다.
    페이지 전체에 가까운 비율은 strict 여부와 관계없이 거부한다.
    """
    x, y, w, h = _as_rect(rect)
    img_h, img_w = image_shape[:2]
    if w <= 0 or h <= 0 or img_w <= 0 or img_h <= 0:
        return True
    width_ratio = w / max(1, img_w)
    height_ratio = h / max(1, img_h)
    if strict:
        # 한 축이 거의 페이지 전체로 번지면 작은 bubble seed 의도에서 벗어난다.
        if width_ratio >= 0.86 or height_ratio >= 0.86:
            return True
        # 양축이 동시에 큰 경우는 패널 배경으로 샌 케이스가 대부분이다.
        if width_ratio >= 0.68 and height_ratio >= 0.68:
            return True
        if page_ratio > 0.38:
            return True
    else:
        # 명시적 사용자 seed: 페이지 전체 수준만 거부 (flood가 배경으로 샌 케이스)
        if width_ratio >= 0.95 or height_ratio >= 0.95:
            return True
        if width_ratio >= 0.85 and height_ratio >= 0.85:
            return True
        if page_ratio > 0.65:
            return True
    return False


def _manual_seed_bright_component(
    image: np.ndarray,
    point: List[int],
    virtual_walls: List[Dict[str, Any]] | None = None,
    bright_threshold: int = 190,
) -> Dict[str, Any] | None:
    """seed 주변의 흰 connected component를 검은 선 장벽 기준으로 먼저 찾는다."""
    img_h, img_w = image.shape[:2]
    guarded = _draw_seed_virtual_walls(image, virtual_walls or [])
    gray = cv2.cvtColor(guarded, cv2.COLOR_BGR2GRAY)
    bright = np.where(gray >= bright_threshold, 255, 0).astype(np.uint8)
    num_labels, labels, stats, _centroids = cv2.connectedComponentsWithStats(bright, connectivity=8)
    image_area = max(1, img_h * img_w)
    best: Dict[str, Any] | None = None

    for seed in _manual_seed_candidates(point, gray):
        sx, sy = int(seed[0]), int(seed[1])
        if not (0 <= sx < img_w and 0 <= sy < img_h):
            continue
        label = int(labels[sy, sx])
        if label <= 0:
            continue
        x = int(stats[label, cv2.CC_STAT_LEFT])
        y = int(stats[label, cv2.CC_STAT_TOP])
        w = int(stats[label, cv2.CC_STAT_WIDTH])
        h = int(stats[label, cv2.CC_STAT_HEIGHT])
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < 80 or w <= 0 or h <= 0:
            continue
        component = np.where(labels == label, 255, 0).astype(np.uint8)
        mask = _fill_mask_holes(component)
        rect = _mask_bounding_rect(mask) or [x, y, w, h]
        rx, ry, rw, rh = _as_rect(rect)
        page_ratio = float(np.count_nonzero(mask) / image_area)
        touches_page = (
            np.any(mask[:2, :] > 0)
            or np.any(mask[-2:, :] > 0)
            or np.any(mask[:, :2] > 0)
            or np.any(mask[:, -2:] > 0)
        )
        if touches_page or _seed_rescue_is_too_large([rx, ry, rw, rh], page_ratio, image.shape):
            continue
        distance = float(np.hypot(sx - int(point[0]), sy - int(point[1])))
        score = float(np.count_nonzero(mask)) - page_ratio * image_area * 0.8 - distance * 25.0
        if best is None or score > float(best["rank_score"]):
            best = {
                "success": True,
                "reason": "manual_seed_bright_component_ok",
                "seed": [sx, sy],
                "rescue_rect": [int(rx), int(ry), int(rw), int(rh)],
                "mask": mask,
                "score": {
                    "mask_area": float(np.count_nonzero(mask)),
                    "mask_page_ratio": page_ratio,
                    "rect_anchor_ratio": 0.0,
                    "rank_score": score,
                    "bright_threshold": float(bright_threshold),
                },
                "best_label": f"bright_component{bright_threshold}",
                "rank_score": score,
            }
    return best


def _draw_seed_virtual_walls(image: np.ndarray, virtual_walls: List[Dict[str, Any]]) -> np.ndarray:
    guarded = image.copy()
    for item in virtual_walls or []:
        raw = item.get("line") or item.get("polyline")
        if not isinstance(raw, list) or len(raw) < 2:
            continue
        try:
            p1 = (int(raw[0][0]), int(raw[0][1]))
            p2 = (int(raw[-1][0]), int(raw[-1][1]))
        except (TypeError, ValueError, IndexError):
            continue
        cv2.line(guarded, p1, p2, (0, 0, 0), 11, cv2.LINE_AA)
    return guarded


def _manual_seed_direct_flood(
    image: np.ndarray,
    point: List[int],
    virtual_walls: List[Dict[str, Any]] | None = None,
) -> Dict[str, Any]:
    img_h, img_w = image.shape[:2]
    component_result = _manual_seed_bright_component(image, point, virtual_walls)
    if component_result is not None:
        return component_result

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    guarded = _draw_seed_virtual_walls(image, virtual_walls or [])
    image_area = max(1, img_h * img_w)
    best: Dict[str, Any] | None = None

    for seed in _manual_seed_candidates(point, gray):
        for diff in (8, 14, 22, 32):
            work = guarded.copy()
            mask_pad = np.zeros((img_h + 2, img_w + 2), dtype=np.uint8)
            flags = 4 | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
            area, _, _, rect = cv2.floodFill(
                work,
                mask_pad,
                seedPoint=seed,
                newVal=(0, 0, 0),
                loDiff=(diff, diff, diff),
                upDiff=(diff, diff, diff),
                flags=flags,
            )
            if area < 80:
                continue
            mask = _fill_mask_holes(mask_pad[1:-1, 1:-1])
            rect = _mask_bounding_rect(mask) or [0, 0, 0, 0]
            rx, ry, rw, rh = _as_rect(rect)
            if rw <= 0 or rh <= 0:
                continue
            touches_page = (
                np.any(mask[:2, :] > 0)
                or np.any(mask[-2:, :] > 0)
                or np.any(mask[:, :2] > 0)
                or np.any(mask[:, -2:] > 0)
            )
            page_ratio = float(np.count_nonzero(mask) / image_area)
            if touches_page or _seed_rescue_is_too_large([rx, ry, rw, rh], page_ratio, image.shape):
                continue
            score = (
                float(np.count_nonzero(mask))
                - float(np.count_nonzero(mask)) * page_ratio * 1.35
                - max(0.0, (rw / max(1, img_w)) - 0.65) * image_area * 0.18
                - max(0.0, (rh / max(1, img_h)) - 0.65) * image_area * 0.18
                - abs(seed[0] - int(point[0])) * 10
                - abs(seed[1] - int(point[1])) * 10
                - diff * 2
            )
            if best is None or score > float(best["rank_score"]):
                best = {
                    "success": True,
                    "reason": "manual_seed_direct_flood_ok",
                    "seed": [int(seed[0]), int(seed[1])],
                    "rescue_rect": [int(rx), int(ry), int(rw), int(rh)],
                    "mask": mask,
                    "score": {
                        "mask_area": float(np.count_nonzero(mask)),
                        "mask_page_ratio": page_ratio,
                        "rect_anchor_ratio": 0.0,
                        "rank_score": score,
                        "flood_diff": float(diff),
                    },
                    "best_label": f"direct_diff{diff}",
                    "rank_score": score,
                }

    return best or {
        "success": False,
        "reason": "manual_seed_direct_flood_failed",
        "seed": [int(point[0]), int(point[1])],
        "rescue_rect": [0, 0, 0, 0],
        "mask": np.zeros((img_h, img_w), dtype=np.uint8),
        "score": {},
        "best_label": None,
    }


def _manual_seed_bubble_regions(
    image: np.ndarray,
    groups: List[Dict[str, Any]],
    seed_points: List[Dict[str, Any]],
    virtual_walls: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    try:
        from pipeline.edge_barrier_flood_rescue import run_edge_barrier_rescue_auto
    except ImportError:
        from edge_barrier_flood_rescue import run_edge_barrier_rescue_auto

    img_h, img_w = image.shape[:2]
    regions: List[Dict[str, Any]] = []
    group_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}
    for index, item in enumerate(seed_points or [], start=1):
        point = _seed_point(item)
        if point is None:
            continue
        source_rect = _point_source_rect(point, img_w, img_h)
        anchor_ids = _manual_region_anchor_ids(source_rect, groups)
        target_groups = [group_by_id[tid] for tid in anchor_ids if tid in group_by_id]
        if not target_groups:
            target_groups = [{
                "text_group_id": -(20_000 + index),
                "tight_rect": [max(0, point[0] - 4), max(0, point[1] - 4), 8, 8],
                "bounding_rect": [max(0, point[0] - 4), max(0, point[1] - 4), 8, 8],
                "lines": [],
                "text": "",
            }]
        local_wall_rect = _point_source_rect(point, img_w, img_h, pad=96)
        local_walls = _wall_groups_touching_rect(virtual_walls or [], local_wall_rect)
        rescue = _manual_seed_direct_flood(image, point, local_walls)
        if not rescue.get("success"):
            rescue = run_edge_barrier_rescue_auto(
                image,
                target_groups,
                source_rect,
                virtual_walls=local_walls or None,
                seed_points=[(point[0], point[1])],
            )
        if not rescue.get("success"):
            continue
        rescue_rect = [int(v) for v in rescue.get("rescue_rect", [0, 0, 0, 0])[:4]]
        if rescue_rect[2] <= 0 or rescue_rect[3] <= 0:
            continue
        score = rescue.get("score", {})
        page_ratio = float(score.get("mask_page_ratio", 1.0))
        # 명시적 사용자 seed이므로 완화된 크기 기준 적용
        if _seed_rescue_is_too_large(rescue_rect, page_ratio, image.shape, strict=False):
            continue
        rescue_mask = rescue.get("mask")
        refined_anchor_ids = _manual_seed_anchor_ids_from_result(rescue_rect, rescue_mask, groups)
        regions.append({
            "region_id": 12_000 + index,
            "anchor_ids": refined_anchor_ids,
            "seed_points": [point],
            "bubble_rect": rescue_rect,
            "mask": rescue_mask,
            "is_valid": True,
            "method": "manual_bubble_seed_rescue",
            "region_type_guess": "bubble",
            "bubble_page_ratio": float(score.get("mask_page_ratio", 0.0)),
            "bubble_tg_ratio": float(score.get("rect_anchor_ratio", 0.0)),
            "quality_flags": [
                "manual_bubble_seed",
                str(rescue.get("reason") or "manual_seed_rescue"),
                "manual_relaxed_gate",
                f"seed_source_anchors={len(anchor_ids)}",
                f"seed_refined_anchors={len(refined_anchor_ids)}",
                f"edge_best={rescue.get('best_label')}",
                f"edge_score={round(float(score.get('rank_score', 0.0)), 3)}",
                f"edge_page={round(float(score.get('mask_page_ratio', 0.0)), 4)}",
            ],
            "review_tags": ["manual_bubble_seed"],
            **_guide_id_field(item.get("id")),
        })
    return regions


def _line_points(item: Dict[str, Any]) -> Tuple[Tuple[int, int], Tuple[int, int]] | None:
    raw = item.get("line") or item.get("polyline")
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    try:
        p1 = (int(raw[0][0]), int(raw[0][1]))
        p2 = (int(raw[-1][0]), int(raw[-1][1]))
    except (TypeError, ValueError, IndexError):
        return None
    if p1 == p2:
        return None
    return p1, p2


def _line_touches_rect(p1: Tuple[int, int], p2: Tuple[int, int], rect: List[int], pad: int = 16) -> bool:
    x, y, w, h = _as_rect(rect)
    lx1, lx2 = sorted([p1[0], p2[0]])
    ly1, ly2 = sorted([p1[1], p2[1]])
    return not (
        lx2 < x - pad
        or lx1 > x + w + pad
        or ly2 < y - pad
        or ly1 > y + h + pad
    )


def _line_angle_delta(a1: Tuple[int, int], a2: Tuple[int, int], b1: Tuple[int, int], b2: Tuple[int, int]) -> float:
    angle_a = float(np.degrees(np.arctan2(a2[1] - a1[1], a2[0] - a1[0])))
    angle_b = float(np.degrees(np.arctan2(b2[1] - b1[1], b2[0] - b1[0])))
    delta = abs((angle_a - angle_b + 90.0) % 180.0 - 90.0)
    return delta


def _segment_midpoint(p1: Tuple[int, int], p2: Tuple[int, int]) -> Tuple[float, float]:
    return ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)


def _point_to_segment_distance(pt: Tuple[float, float], p1: Tuple[int, int], p2: Tuple[int, int]) -> float:
    px, py = pt
    x1, y1 = p1
    x2, y2 = p2
    dx = float(x2 - x1)
    dy = float(y2 - y1)
    denom = dx * dx + dy * dy
    if denom <= 1e-6:
        return float(np.hypot(px - x1, py - y1))
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / denom))
    return float(np.hypot(px - (x1 + dx * t), py - (y1 + dy * t)))


def _filled_outline(mask: np.ndarray) -> np.ndarray:
    """글자 구멍을 메운 영역 모양(가장 큰 윤곽 하나)."""
    binary = np.where(mask > 0, 255, 0).astype(np.uint8)
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    filled = np.zeros_like(binary)
    if contours:
        cv2.drawContours(filled, [max(contours, key=cv2.contourArea)], -1, 255, -1)
    return filled


def _min_manual_split_area(total_area: int) -> int:
    return max(80, min(900, int(total_area * 0.06)))


def _cut_by_segment(binary: np.ndarray, p1: Tuple[int, int], p2: Tuple[int, int]) -> List[np.ndarray] | None:
    """두 점을 잇는 선분(늘이지 않음)으로 끊어 두 조각의 마스크로 나눈다. 충분히 큰 두 조각이 안 나오면 None."""
    x, y, w, h = cv2.boundingRect(binary)
    if not w or not h:
        return None
    local = binary[y:y + h, x:x + w]
    cut = cv2.copyMakeBorder(_filled_outline(local), 2, 2, 2, 2, cv2.BORDER_CONSTANT)
    cv2.line(cut, (p1[0] - x + 2, p1[1] - y + 2), (p2[0] - x + 2, p2[1] - y + 2), 0, 3)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(cut, connectivity=4)
    order = sorted(range(1, count), key=lambda label: int(stats[label, cv2.CC_STAT_AREA]), reverse=True)
    if len(order) < 2:
        return None
    # 선이 지나간 자리와 부스러기는 가까운 조각에 붙여 원래 마스크를 빠짐없이 나눈다
    near = [cv2.distanceTransform((labels != label).astype(np.uint8), cv2.DIST_L2, 5)[2:-2, 2:-2] for label in order[:2]]
    first = near[0] <= near[1]
    pieces = []
    for keep in (first, ~first):
        piece = np.zeros_like(binary)
        piece[y:y + h, x:x + w][(local > 0) & keep] = 255
        pieces.append(piece)
    min_area = _min_manual_split_area(int(np.count_nonzero(local)))
    if any(int(np.count_nonzero(piece)) < min_area for piece in pieces):
        return None
    return pieces


def _clip_line_to_mask_rect(binary: np.ndarray, p1: Tuple[int, int], p2: Tuple[int, int], pad: int = 16) -> Tuple[Tuple[int, int], Tuple[int, int]]:
    x, y, w, h = cv2.boundingRect(binary)
    inside, c1, c2 = cv2.clipLine((x - pad, y - pad, w + pad * 2, h + pad * 2), p1, p2)
    return (c1, c2) if inside and c1 != c2 else (p1, p2)


def _snap_manual_line_to_defects(
    binary: np.ndarray,
    anchor_centers: List[Tuple[int, int]],
    anchor_rects: List[List[int]],
    p1: Tuple[int, int],
    p2: Tuple[int, int],
) -> Tuple[Tuple[int, int], Tuple[int, int], str | None]:
    """사용자가 그은 초안을 가까운 잘록한 목(오목점 쌍)으로 옮긴다. 맞는 후보가 없으면 그은 선 그대로다."""
    candidate_info = collect_inflection_candidates(
        binary,
        anchor_centers,
        min_defect_depth=5.0,
        anchor_rects=anchor_rects,
        allow_single_weak_turn=True,
        max_pair_points=12,
    )
    candidates = candidate_info.get("candidates") or []
    if not candidates:
        return p1, p2, None

    # 영역 밖으로 길게 삐져나간 부분은 어느 목을 가리키는지와 상관없으므로 잘라 내고 비교한다
    d1, d2 = _clip_line_to_mask_rect(binary, p1, p2)
    manual_mid = _segment_midpoint(d1, d2)
    manual_len = max(1.0, float(np.hypot(d2[0] - d1[0], d2[1] - d1[1])))
    _, _, bw, bh = cv2.boundingRect(binary)
    ranked: List[Tuple[float, Tuple[int, int], Tuple[int, int]]] = []

    for candidate in candidates:
        raw_p1 = candidate.get("p1")
        raw_p2 = candidate.get("p2")
        if not isinstance(raw_p1, list) or not isinstance(raw_p2, list):
            continue
        cp1 = (int(raw_p1[0]), int(raw_p1[1]))
        cp2 = (int(raw_p2[0]), int(raw_p2[1]))
        line_length = float(candidate.get("split_line_length") or np.hypot(cp2[0] - cp1[0], cp2[1] - cp1[1]))
        candidate_mid = _segment_midpoint(cp1, cp2)
        mid_distance = float(np.hypot(candidate_mid[0] - manual_mid[0], candidate_mid[1] - manual_mid[1]))
        # 초안이 후보보다 짧으면 방향이 조금만 흔들려도 각도가 크게 달라진다. 짧을수록 각도를 덜 믿는다.
        trust = min(1.0, manual_len / max(1.0, line_length * 0.6))
        angle_delta = _line_angle_delta(d1, d2, cp1, cp2)
        if angle_delta > 38.0 + 52.0 * (1.0 - trust):
            continue
        draft_reach = _point_to_segment_distance(cp1, d1, d2) + _point_to_segment_distance(cp2, d1, d2)
        candidate_reach = _point_to_segment_distance(d1, cp1, cp2) + _point_to_segment_distance(d2, cp1, cp2)
        similar = mid_distance <= max(36.0, manual_len * 1.6) and draft_reach <= max(60.0, manual_len * 1.8)
        # 목을 다 건너지 않은 짧은 초안: 초안이 후보 선 가까이 놓여 있으면 그 목을 가리킨 것으로 본다
        partial = trust < 1.0 and candidate_reach <= max(48.0, min(bw, bh) * 0.3)
        if not similar and not partial:
            continue
        score = (
            angle_delta * 2.4 * trust
            + mid_distance
            + (draft_reach * trust + candidate_reach * (1.0 - trust)) * 0.35
            - min(60.0, line_length) * 0.08
        )
        if candidate.get("component_separates"):
            score -= 18.0
        if candidate.get("bboxes_clear"):
            score -= 8.0
        ranked.append((score, cp1, cp2))

    # 말꼬리 끝처럼 조각이 거의 남지 않는 후보는 건너뛴다
    for _, cp1, cp2 in sorted(ranked):
        if _cut_by_segment(binary, cp1, cp2) is not None:
            return cp1, cp2, "manual_split_defect_snap"
    return p1, p2, None


def _split_mask_by_manual_line(
    mask: np.ndarray,
    anchor_ids: List[int],
    anchor_centers: List[Tuple[int, int]],
    anchor_rects: List[List[int]],
    p1: Tuple[int, int],
    p2: Tuple[int, int],
) -> List[Dict[str, Any]] | None:
    binary = np.where(mask > 0, 255, 0).astype(np.uint8)
    if not np.any(binary > 0):
        return None
    p1, p2, snap_source = _snap_manual_line_to_defects(binary, anchor_centers, anchor_rects, p1, p2)
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if dx == 0 and dy == 0:
        return None

    # 목에 붙은 선은 그 구간만 끊는다. 붙을 목이 없어 그은 그대로 쓸 때만 선을 영역 끝까지 늘여 가른다.
    side_masks = _cut_by_segment(binary, p1, p2) if snap_source else None
    if side_masks is None:
        h, w = binary.shape[:2]
        ys, xs = np.mgrid[0:h, 0:w]
        side_map = (-dy) * (xs - p1[0]) + dx * (ys - p1[1])
        side_masks = [
            ((binary > 0) & (side_map >= 0)).astype(np.uint8) * 255,
            ((binary > 0) & (side_map < 0)).astype(np.uint8) * 255,
        ]
        min_area = _min_manual_split_area(int(np.count_nonzero(binary)))
        if any(int(np.count_nonzero(sm)) < min_area for sm in side_masks):
            return None

    def side_for(point: Tuple[int, int]) -> int:
        px, py = int(point[0]), int(point[1])
        window = [int(np.count_nonzero(sm[max(0, py - 2):py + 3, max(0, px - 2):px + 3])) for sm in side_masks]
        if sum(window):
            return 0 if window[0] >= window[1] else 1
        # 글자 구멍 위거나 영역 밖이면 가까운 조각에 붙인다
        gaps = []
        for sm in side_masks:
            ys_n, xs_n = np.nonzero(sm)
            gaps.append(float(np.min((xs_n - px) ** 2 + (ys_n - py) ** 2)))
        return 0 if gaps[0] <= gaps[1] else 1

    split: List[Dict[str, Any]] = []
    for side_idx, sub_mask in enumerate(side_masks):
        ys_s, xs_s = np.where(sub_mask > 0)
        if not len(xs_s):
            return None
        bbox = [
            int(xs_s.min()),
            int(ys_s.min()),
            int(xs_s.max() - xs_s.min() + 1),
            int(ys_s.max() - ys_s.min() + 1),
        ]
        split.append({
            "anchor_ids": [
                int(aid)
                for aid, center in zip(anchor_ids, anchor_centers)
                if side_for(center) == side_idx
            ],
            "sub_mask": sub_mask,
            "bubble_rect": bbox,
            "split_line": [list(p1), list(p2)],
            "split_source": snap_source,
        })
    return split


def _split_rect_by_manual_line(
    shape: Tuple[int, int],
    parent_rect: List[int],
    anchor_ids: List[int],
    anchor_centers: List[Tuple[int, int]],
    anchor_rects: List[List[int]] | None,
    p1: Tuple[int, int],
    p2: Tuple[int, int],
) -> List[Dict[str, Any]] | None:
    h, w = shape[:2]
    x, y, rw, rh = _as_rect(parent_rect)
    if rw <= 1 or rh <= 1:
        return None
    x1 = max(0, min(w, x))
    y1 = max(0, min(h, y))
    x2 = max(0, min(w, x + rw))
    y2 = max(0, min(h, y + rh))
    if x2 - x1 <= 1 or y2 - y1 <= 1:
        return None
    dx, dy = p2[0] - p1[0], p2[1] - p1[1]
    if dx == 0 and dy == 0:
        return None

    ys, xs = np.mgrid[0:h, 0:w]
    parent = np.zeros((h, w), dtype=bool)
    parent[y1:y2, x1:x2] = True
    side_map = (-dy) * (xs - p1[0]) + dx * (ys - p1[1])
    side_masks = [
        np.where(parent & (side_map >= 0), 255, 0).astype(np.uint8),
        np.where(parent & (side_map < 0), 255, 0).astype(np.uint8),
    ]
    if any(int(np.count_nonzero(side)) <= 0 for side in side_masks):
        return None

    def side_for(point: Tuple[int, int]) -> int:
        return 0 if ((-dy) * (point[0] - p1[0]) + dx * (point[1] - p1[1])) >= 0 else 1

    split: List[Dict[str, Any]] = []
    for side_idx, sub_mask in enumerate(side_masks):
        bbox = _mask_bounding_rect(sub_mask)
        if bbox is None:
            return None
        side_anchor_ids = [
            int(aid)
            for aid, center in zip(anchor_ids, anchor_centers)
            if side_for(center) == side_idx
        ]
        if side_anchor_ids:
            side_anchor_rects = [
                rect
                for aid, rect in zip(anchor_ids, anchor_rects or [])
                if int(aid) in side_anchor_ids
            ]
            if side_anchor_rects:
                bbox = _manual_split_anchor_bbox(side_anchor_rects, parent_rect, bbox)
        split.append({
            "anchor_ids": side_anchor_ids,
            "sub_mask": sub_mask,
            "bubble_rect": bbox,
            "split_line": [list(p1), list(p2)],
            "split_source": "manual_split_rect_fallback",
        })
    return split


def _manual_split_anchor_bbox(
    anchor_rects: List[List[int]],
    parent_rect: List[int],
    side_rect: List[int],
) -> List[int]:
    ax, ay, aw, ah = _union_rect([_as_rect(rect) for rect in anchor_rects])
    px, py, pw, ph = _as_rect(parent_rect)
    sx, sy, sw, sh = _as_rect(side_rect)
    pad_x = int(max(28, min(pw * 0.22, max(aw * 0.75, 1))))
    pad_y = int(max(36, min(ph * 0.22, max(ah * 0.42, 1))))
    x1 = max(px, sx, ax - pad_x)
    y1 = max(py, sy, ay - pad_y)
    x2 = min(px + pw, sx + sw, ax + aw + pad_x)
    y2 = min(py + ph, sy + sh, ay + ah + pad_y)
    if x2 <= x1 or y2 <= y1:
        return side_rect
    return [int(x1), int(y1), int(x2 - x1), int(y2 - y1)]


def _augment_manual_split_anchors(
    anchor_ids: List[int],
    groups_by_id: Dict[int, Dict[str, Any]],
    parent_rect: List[int],
) -> List[int]:
    """수동 split parent rect 안에 들어온 누락 TG를 split anchor 후보로 보강한다."""
    px, py, pw, ph = _as_rect(parent_rect)
    if pw <= 0 or ph <= 0:
        return anchor_ids
    existing = {int(aid) for aid in anchor_ids}
    augmented = list(anchor_ids)
    for gid, group in groups_by_id.items():
        if int(gid) in existing:
            continue
        gx, gy, gw, gh = _group_rect(group)
        if gw <= 0 or gh <= 0:
            continue
        cx = gx + gw / 2.0
        cy = gy + gh / 2.0
        if px <= cx <= px + pw and py <= cy <= py + ph:
            augmented.append(int(gid))
            existing.add(int(gid))
    return augmented


def _split_mask_by_projection_neck(
    mask: np.ndarray,
    anchor_ids: List[int],
    anchor_centers: List[Tuple[int, int]],
) -> List[Dict[str, Any]] | None:
    binary = np.where(mask > 0, 255, 0).astype(np.uint8)
    if not np.any(binary > 0):
        return None
    rect = _mask_bounding_rect(binary)
    if rect is None:
        return None
    x, y, w, h = _as_rect(rect)
    if w < 36 or h < 36:
        return None

    axis = 0 if w >= h * 0.72 else 1
    roi = binary[y:y + h, x:x + w] > 0
    projection = roi.sum(axis=0 if axis == 0 else 1).astype(np.float32)
    if len(projection) < 12:
        return None
    kernel = np.ones(7, dtype=np.float32) / 7.0
    smooth = np.convolve(projection, kernel, mode="same")
    start = max(3, int(len(smooth) * 0.22))
    end = min(len(smooth) - 3, int(len(smooth) * 0.78))
    if end <= start:
        return None
    cut_local = int(start + np.argmin(smooth[start:end]))
    max_projection = float(np.max(smooth))
    if max_projection <= 0 or float(smooth[cut_local]) > max_projection * 0.62:
        return None

    if axis == 0:
        cut = x + cut_local
        side_masks = [
            np.where((binary > 0) & (np.indices(binary.shape)[1] < cut), 255, 0).astype(np.uint8),
            np.where((binary > 0) & (np.indices(binary.shape)[1] >= cut), 255, 0).astype(np.uint8),
        ]
        split_line = [[cut, y], [cut, y + h]]
        side_for = lambda point: 0 if point[0] < cut else 1
    else:
        cut = y + cut_local
        side_masks = [
            np.where((binary > 0) & (np.indices(binary.shape)[0] < cut), 255, 0).astype(np.uint8),
            np.where((binary > 0) & (np.indices(binary.shape)[0] >= cut), 255, 0).astype(np.uint8),
        ]
        split_line = [[x, cut], [x + w, cut]]
        side_for = lambda point: 0 if point[1] < cut else 1

    total_area = int(np.count_nonzero(binary))
    min_area = max(700, int(total_area * 0.16))
    if any(int(np.count_nonzero(side)) < min_area for side in side_masks):
        return None

    result: List[Dict[str, Any]] = []
    for side_idx, sub_mask in enumerate(side_masks):
        sub_rect = _mask_bounding_rect(sub_mask)
        if sub_rect is None:
            return None
        result.append({
            "anchor_ids": [
                int(aid)
                for aid, center in zip(anchor_ids, anchor_centers)
                if side_for(center) == side_idx
            ],
            "sub_mask": sub_mask,
            "bubble_rect": sub_rect,
            "split_line": split_line,
        })
    if not any(item["anchor_ids"] for item in result):
        return None
    return result


# 초안 끝이 영역 테두리에서 이만큼 안쪽에 있어도 영역을 끝까지 가로지른 것으로 본다.
MANUAL_SPLIT_EDGE_TOLERANCE = 16


def _region_shape_mask(region: Dict[str, Any], image_shape: Tuple[int, int] | None) -> np.ndarray | None:
    if isinstance(region.get("mask"), np.ndarray):
        return region["mask"]
    # 자동 검출 영역은 mask 없이 polygon만 가진다. 사각형으로 가르면 말풍선 밖까지 칠해지므로 polygon으로 mask를 만든다.
    if image_shape is not None and region.get("polygon"):
        return _polygon_to_mask(region.get("polygon"), tuple(image_shape))
    return None


def _manual_split_targets(
    regions: List[Dict[str, Any]],
    split_guides: List[Dict[str, Any]],
    image_shape: Tuple[int, int] | None,
) -> List[List[Dict[str, Any]]]:
    """영역마다 적용할 분할 초안. 선이 가로지른 영역에만 쓰고, 끝만 걸친 옆 영역은 가르지 않는다.

    가로지른 영역이 하나도 없으면(말풍선 안에 짧게 그은 초안) 선이 가장 많이 들어간 영역을 고른다.
    같은 영역에 여러 번 그었으면 나중에 그은 초안을 앞에 둔다.
    """
    targets: List[List[Dict[str, Any]]] = [[] for _ in regions]
    shapes: Dict[int, np.ndarray] = {}
    pad = MANUAL_SPLIT_EDGE_TOLERANCE
    for guide in reversed(split_guides or []):
        points = _line_points(guide)
        if not points:
            continue
        p1, p2 = points
        steps = max(2, int(np.hypot(p2[0] - p1[0], p2[1] - p1[1])) + 1)
        xs = np.linspace(p1[0], p2[0], steps)
        ys = np.linspace(p1[1], p2[1], steps)
        hits: List[Tuple[int, float, bool]] = []
        for index, region in enumerate(regions):
            if not region.get("is_valid"):
                continue
            mask = _region_shape_mask(region, image_shape)
            rect = region.get("bubble_rect") or region.get("source_rect") or region.get("ocr_rect")
            if not rect and mask is not None:
                rect = _mask_bounding_rect(mask)
            if not rect or not _line_touches_rect(p1, p2, [int(v) for v in _as_rect(rect)]):
                continue
            rx, ry, rw, rh = [int(v) for v in _as_rect(rect)]
            if index not in shapes:
                # 영역 사각형만 pad 두 배 여백으로 오려 비교한다
                shape = np.zeros((max(1, rh) + pad * 4, max(1, rw) + pad * 4), dtype=np.uint8)
                if mask is None:
                    shape[pad * 2:pad * 2 + rh, pad * 2:pad * 2 + rw] = 255
                else:
                    x1, y1 = max(0, rx - pad * 2), max(0, ry - pad * 2)
                    part = mask[y1:ry + rh + pad * 2, x1:rx + rw + pad * 2]
                    top, left = y1 - (ry - pad * 2), x1 - (rx - pad * 2)
                    shape[top:top + part.shape[0], left:left + part.shape[1]] = np.where(part > 0, 255, 0)
                    shape = _filled_outline(shape)
                shapes[index] = shape
            shape = shapes[index]
            lx = np.round(xs - (rx - pad * 2)).astype(int)
            ly = np.round(ys - (ry - pad * 2)).astype(int)
            valid = (lx >= 0) & (ly >= 0) & (lx < shape.shape[1]) & (ly < shape.shape[0])
            inside = np.zeros(steps, dtype=bool)
            inside[valid] = shape[ly[valid], lx[valid]] > 0

            def near_outside(at: int) -> bool:
                if not inside[at]:
                    return True
                window = shape[max(0, ly[at] - pad):ly[at] + pad + 1, max(0, lx[at] - pad):lx[at] + pad + 1]
                return bool(np.any(window == 0))

            length = float(np.count_nonzero(inside))
            if not length:
                # 테두리 바로 바깥에 그은 초안. 다른 영역에 들어가지 않았을 때만 쓴다.
                close = cv2.dilate(shape, np.ones((pad * 2 + 1, pad * 2 + 1), np.uint8))
                if not np.any(close[ly[valid], lx[valid]] > 0):
                    continue
            hits.append((index, length, bool(length) and near_outside(0) and near_outside(steps - 1)))
        crossed = [hit for hit in hits if hit[2]]
        pool = crossed or hits
        longest = max((length for _, length, _ in pool), default=0.0)
        # 가로지른 선이 옆 영역 귀퉁이를 스친 것은 빼고, 끝만 걸친 경우에는 가장 많이 들어간 곳만 남긴다
        floor = longest * (0.35 if crossed else 0.8)
        for index, length, _ in pool:
            if length >= floor:
                targets[index].append(guide)
    return targets


def _is_split_sliver(sub: Dict[str, Any], child_rect: List[int], parent_rect: List[int]) -> bool:
    """분할 조각이 실수로 생긴 자투리인지. 짧은 변 6px 미만이거나 부모 넓이의 1.5% 미만이면 자투리로 본다."""
    _, _, cw, ch = _as_rect(child_rect)
    _, _, pw, ph = _as_rect(parent_rect)
    sub_mask = sub.get("sub_mask")
    area = int(np.count_nonzero(sub_mask)) if isinstance(sub_mask, np.ndarray) else cw * ch
    return min(cw, ch) < 6 or area < 0.015 * max(1, pw * ph)


def _split_region_variants(
    region: Dict[str, Any],
    groups_by_id: Dict[int, Dict[str, Any]],
    split_guides: List[Dict[str, Any]],
    image_shape: Tuple[int, int] | None = None,
    split_merges: List[Dict[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    if not region.get("is_valid"):
        return [region]
    mask = _region_shape_mask(region, image_shape)
    anchor_ids: List[int] = []
    for raw_aid in region.get("anchor_ids", []):
        try:
            aid = int(raw_aid)
        except (TypeError, ValueError):
            continue
        if aid in groups_by_id:
            anchor_ids.append(aid)
    anchor_rects = [_group_rect(groups_by_id[aid]) for aid in anchor_ids]
    anchor_centers = [
        (rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
        for rect in anchor_rects
    ]
    rect = region.get("bubble_rect") or region.get("source_rect") or region.get("ocr_rect")
    if not rect and mask is not None:
        mask_rect = _mask_bounding_rect(mask)
        rect = mask_rect or [0, 0, 0, 0]
    if not rect:
        return [region]
    parent_rect = [int(v) for v in _as_rect(rect)]

    split_result = None
    split_source = None
    applied_split_guide_id = None
    # 사용자가 그은 분할선은 초안이다. 가까운 목이 있으면 그 자리로 옮겨 가르고(없으면 그은 그대로), TG와 상관없이 모든 조각을 남긴다. TG는 놓인 쪽 조각에 붙는다.
    # (예전에는 TG가 있으면 TG가 있는 조각만 남겨, TG가 하나면 선 너머 조각이 사라졌다. 필요 없는 조각은 사용자가 지운다.)
    follow_line_only = False
    region_guide_ids = [str(guide["id"]) for guide in split_guides or [] if guide.get("id")]
    for guide in split_guides or []:
        points = _line_points(guide)
        if not points:
            continue
        p1, p2 = points
        if not _line_touches_rect(p1, p2, parent_rect):
            continue
        guide_anchor_ids = _augment_manual_split_anchors(anchor_ids, groups_by_id, parent_rect)
        follow_line_only = True
        guide_anchor_rects = [_group_rect(groups_by_id[aid]) for aid in guide_anchor_ids if aid in groups_by_id]
        guide_anchor_centers = [
            (rect[0] + rect[2] // 2, rect[1] + rect[3] // 2)
            for rect in guide_anchor_rects
        ]
        if mask is not None:
            split_result = _split_mask_by_manual_line(mask, guide_anchor_ids, guide_anchor_centers, guide_anchor_rects, p1, p2)
            if split_result is not None:
                if follow_line_only or sum(1 for item in split_result if item.get("anchor_ids")) >= 2:
                    split_source = next((str(item.get("split_source")) for item in split_result if item.get("split_source")), None) or "manual_split_guide"
                    applied_split_guide_id = str(guide.get("id")) if guide.get("id") else None
                    break
                split_result = None
            split_shape = mask.shape[:2]
        elif image_shape is not None:
            split_shape = image_shape
        else:
            max_x = max([parent_rect[0] + parent_rect[2], p1[0], p2[0], *[r[0] + r[2] for r in guide_anchor_rects]], default=parent_rect[0] + parent_rect[2])
            max_y = max([parent_rect[1] + parent_rect[3], p1[1], p2[1], *[r[1] + r[3] for r in guide_anchor_rects]], default=parent_rect[1] + parent_rect[3])
            split_shape = (max_y + 4, max_x + 4)
        split_result = _split_rect_by_manual_line(split_shape, parent_rect, guide_anchor_ids, guide_anchor_centers, guide_anchor_rects, p1, p2)
        if split_result is not None:
            if mask is not None:
                # 사각형 조각을 원래 영역 모양으로 한정해 말풍선 밖이 지워지지 않게 한다
                for item in split_result:
                    clipped = np.where((item["sub_mask"] > 0) & (mask > 0), 255, 0).astype(np.uint8)
                    clipped_rect = _mask_bounding_rect(clipped)
                    if clipped_rect is not None:
                        item["sub_mask"] = clipped
                        item["bubble_rect"] = clipped_rect
            split_source = "manual_split_rect_fallback"
            applied_split_guide_id = str(guide.get("id")) if guide.get("id") else None
            break

    # B 시작점 영역의 자동 분할도 사용자가 합치기로 지웠으면 하지 않는다(그은 분할선은 그대로 따른다).
    if split_result is None and mask is not None and region.get("method") == "manual_bubble_seed_rescue" and not _split_merge_matches(parent_rect, split_merges):
        if len(anchor_ids) >= 2:
            split_result = split_mask_by_inflection_line(mask, anchor_ids, anchor_centers, anchor_rects=anchor_rects)
            split_source = "manual_seed_auto_inflection_split" if split_result is not None else None
            if split_result is None:
                split_result = split_mask_by_erosion_components(mask, anchor_ids, anchor_centers, max_erosion=36)
                split_source = "manual_seed_auto_erosion_split" if split_result is not None else None
        if split_result is None and anchor_ids:
            split_result = _split_mask_by_projection_neck(mask, anchor_ids, anchor_centers)
            split_source = "manual_seed_projection_neck_split" if split_result is not None else None

    if not split_result:
        return [region]

    variants: List[Dict[str, Any]] = []
    for index, sub in enumerate(sorted(split_result, key=lambda item: (_as_rect(item.get("bubble_rect", [0, 0, 0, 0]))[1], -_as_rect(item.get("bubble_rect", [0, 0, 0, 0]))[0]))):
        child_rect = [int(v) for v in _as_rect(sub.get("bubble_rect", parent_rect))]
        child_anchor_ids = [int(aid) for aid in sub.get("anchor_ids", [])]
        if not child_anchor_ids and not follow_line_only:
            continue
        if not child_anchor_ids and _is_split_sliver(sub, child_rect, parent_rect):
            # 선을 영역 가장자리에 걸쳐 그어 생긴 얇은 자투리는 남기지 않는다
            continue
        child_anchor_rects = [_group_rect(groups_by_id[aid]) for aid in child_anchor_ids if aid in groups_by_id]
        child = {
            **region,
            "anchor_ids": child_anchor_ids,
            "bubble_rect": child_rect,
            "mask": sub["sub_mask"],
            "polygon": _mask_polygon(sub["sub_mask"]) or region.get("polygon"),
            "split_parent_mask": mask if mask is not None else None,
            "split_line": sub.get("split_line"),
            **({"split_guide_id": applied_split_guide_id} if applied_split_guide_id else {}),
            # 같은 말풍선에 겹쳐 그은 초안까지 모두 남겨, 분할을 지울 때 함께 지우게 한다
            **({"split_guide_ids": region_guide_ids} if applied_split_guide_id and len(region_guide_ids) > 1 else {}),
            "split_parent_rect": parent_rect,
            "split_parent_anchor_ids": sorted(anchor_ids),
            "split_order": index,
            "ocr_rect": child_rect,
            "ocr_text_rects": child_anchor_rects,
            "quality_flags": list(region.get("quality_flags", [])) + [split_source or "manual_seed_split"],
        }
        variants.append(child)
    return variants or [region]


# 사용자가 "이 분할 합치기"로 지운 자동 분할. 기록의 parent_rect(나뉘기 전 말풍선)와 이만큼 겹치면 같은 말풍선으로 본다.
SPLIT_MERGE_MIN_IOU = 0.8


def _rect_iou(a: List[int] | None, b: List[int] | None) -> float:
    if not a or not b:
        return 0.0
    ax, ay, aw, ah = _as_rect(a)
    bx, by, bw, bh = _as_rect(b)
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _split_merge_matches(rect: List[int] | None, split_merges: List[Dict[str, Any]] | None) -> bool:
    return any(_rect_iou(rect, item.get("parent_rect")) >= SPLIT_MERGE_MIN_IOU for item in split_merges or [] if isinstance(item, dict))


def _merge_split_siblings(
    regions: List[Dict[str, Any]],
    split_merges: List[Dict[str, Any]] | None,
    image_shape: Tuple[int, int],
) -> List[Dict[str, Any]]:
    """자동 분할을 사용자가 지운 말풍선은 분할 조각(같은 split_parent_rect)을 다시 하나로 합친다.

    자동 검출은 수동 가이드와 무관하게 캐시되므로, 분할을 막지 않고 검출 뒤에 조각 마스크를 합친다.
    """
    if not split_merges:
        return regions
    groups: Dict[Tuple[int, ...], List[Dict[str, Any]]] = {}
    for region in regions:
        parent = region.get("split_parent_rect")
        if region.get("is_valid") and parent and _split_merge_matches(parent, split_merges):
            groups.setdefault(tuple(_as_rect(parent)), []).append(region)
    if not groups:
        return regions
    merged_ids = {id(region) for members in groups.values() for region in members if len(members) > 1}
    output: List[Dict[str, Any]] = []
    done: set[Tuple[int, ...]] = set()
    for region in regions:
        if id(region) not in merged_ids:
            output.append(region)
            continue
        key = tuple(_as_rect(region["split_parent_rect"]))
        if key in done:
            continue
        done.add(key)
        members = sorted(groups[key], key=lambda item: int(item.get("split_order", 0)))
        mask = np.zeros(image_shape, dtype=np.uint8)
        for member in members:
            part = member.get("mask") if isinstance(member.get("mask"), np.ndarray) else _polygon_to_mask(member.get("polygon"), tuple(image_shape))
            if part is not None:
                mask[part > 0] = 255
        # 조각 사이 분할선 자리(몇 px 틈)를 메운다.
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        rect = _mask_bounding_rect(mask) or list(key)
        merged = {k: v for k, v in members[0].items() if k not in {
            "split_parent_rect", "split_order", "split_line", "split_parent_mask", "split_parent_anchor_ids",
            "ocr_rect", "ocr_text_rects", "polygon", "sheet_rect", "is_orphan_split",
        }}
        merged.update({
            "anchor_ids": sorted({int(aid) for member in members for aid in member.get("anchor_ids", [])}),
            "bubble_rect": rect,
            "mask": mask,
            "polygon": _mask_polygon(mask),
            "quality_flags": list(dict.fromkeys([*members[0].get("quality_flags", []), "manual_split_merged"])),
        })
        output.append(merged)
    return output


def _split_manual_seed_regions(
    regions: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    split_guides: List[Dict[str, Any]],
    image_shape: Tuple[int, int] | None = None,
    split_merges: List[Dict[str, Any]] | None = None,
) -> List[Dict[str, Any]]:
    groups_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}
    output: List[Dict[str, Any]] = []
    for region, guides in zip(regions, _manual_split_targets(regions, split_guides, image_shape)):
        should_try = region.get("method") == "manual_bubble_seed_rescue" or guides
        output.extend(_split_region_variants(region, groups_by_id, guides, image_shape=image_shape, split_merges=split_merges) if should_try else [region])
    return output


def _invalidate_regions_replaced_by_manual_edge(regions: List[Dict[str, Any]]) -> None:
    manual_methods = {"manual_edge_barrier_rescue", "manual_bubble_seed_rescue"}
    manual_regions = [
        region for region in regions
        if region.get("is_valid") and region.get("method") in manual_methods
    ]
    for manual in manual_regions:
        manual_ids = {int(aid) for aid in manual.get("anchor_ids", [])}
        seed_points = manual.get("seed_points") or []
        manual_seed = seed_points[0] if seed_points else [None, None]
        manual_rect = manual.get("bubble_rect") or manual.get("unboxed_rect") or manual.get("erase_rect")
        manual_mask = manual.get("mask") if isinstance(manual.get("mask"), np.ndarray) else None
        for region in regions:
            if region is manual or not region.get("is_valid"):
                continue
            method = str(region.get("method") or "")
            if method in manual_methods or method.startswith("manual_"):
                continue
            region_ids = {int(aid) for aid in region.get("anchor_ids", [])}
            replace_by_anchor = bool(manual_ids and (manual_ids & region_ids))
            replace_by_seed = False
            if (
                not replace_by_anchor
                and isinstance(manual_seed, list)
                and len(manual_seed) >= 2
                and manual_seed[0] is not None
                and manual_seed[1] is not None
            ):
                rect = region.get("bubble_rect") or region.get("unboxed_rect") or region.get("erase_rect")
                if rect:
                    x, y, w, h = _as_rect(rect)
                    replace_by_seed = x <= int(manual_seed[0]) <= x + w and y <= int(manual_seed[1]) <= y + h
            replace_by_overlap = False
            if not (replace_by_anchor or replace_by_seed) and manual_rect:
                candidate_rects = [
                    region.get("bubble_rect"),
                    region.get("split_parent_rect"),
                    region.get("unboxed_rect"),
                    region.get("erase_rect"),
                ]
                for rect in candidate_rects:
                    if not rect:
                        continue
                    rx, ry, rw, rh = _as_rect(rect)
                    if rw <= 0 or rh <= 0:
                        continue
                    overlap = _rect_intersection_area(_as_rect(manual_rect), [rx, ry, rw, rh])
                    region_ratio = overlap / max(1, rw * rh)
                    if _rect_center_in_rect([rx, ry, rw, rh], _as_rect(manual_rect)) or region_ratio >= 0.65:
                        replace_by_overlap = True
                        break
            if not (replace_by_anchor or replace_by_seed or replace_by_overlap) and manual_mask is not None:
                region_mask = region.get("mask") if isinstance(region.get("mask"), np.ndarray) else None
                if region_mask is not None and region_mask.shape == manual_mask.shape:
                    region_area = int(np.count_nonzero(region_mask > 0))
                    if region_area > 0:
                        overlap = int(np.count_nonzero((region_mask > 0) & (manual_mask > 0)))
                        replace_by_overlap = (overlap / region_area) >= 0.35
            if replace_by_anchor or replace_by_seed or replace_by_overlap:
                region["is_valid"] = False
                region["region_type_guess"] = "bbox_fallback"
                region.setdefault("quality_flags", []).append("replaced_by_manual_rescue")


def _manual_override_rects(
    manual_regions: List[Dict[str, Any]],
    virtual_walls: List[Dict[str, Any]],
) -> List[Tuple[List[int], str]]:
    rects: List[Tuple[List[int], str]] = []
    for item in manual_regions or []:
        raw_rect = item.get("unboxed_rect") or item.get("bubble_rect") or item.get("rect")
        if not isinstance(raw_rect, list) or len(raw_rect) < 4:
            continue
        rect = _as_rect(raw_rect)
        if rect[2] > 0 and rect[3] > 0:
            rects.append((rect, f"manual_{item.get('type') or 'region'}_override"))
    return rects


def _rect_replaces_region(override_rect: List[int], region: Dict[str, Any]) -> bool:
    candidate_rects = [
        region.get("bubble_rect"),
        region.get("split_parent_rect"),
        region.get("unboxed_rect"),
        region.get("erase_rect"),
    ]
    ox, oy, ow, oh = _as_rect(override_rect)
    if ow <= 0 or oh <= 0:
        return False
    for raw_rect in candidate_rects:
        if not raw_rect:
            continue
        rx, ry, rw, rh = _as_rect(raw_rect)
        if rw <= 0 or rh <= 0:
            continue
        overlap = _rect_intersection_area([ox, oy, ow, oh], [rx, ry, rw, rh])
        region_ratio = overlap / max(1, rw * rh)
        if _rect_center_in_rect([rx, ry, rw, rh], [ox, oy, ow, oh]):
            return True
        if region_ratio >= 0.50:
            return True
    return False


def _invalidate_regions_replaced_by_manual_overrides(
    regions: List[Dict[str, Any]],
    manual_regions: List[Dict[str, Any]],
    virtual_walls: List[Dict[str, Any]],
) -> None:
    override_rects = _manual_override_rects(manual_regions, virtual_walls)
    if not override_rects:
        return
    for region in regions:
        if not region.get("is_valid"):
            continue
        method = str(region.get("method") or "")
        if method.startswith("manual_"):
            continue
        for rect, reason in override_rects:
            if _rect_replaces_region(rect, region):
                region["is_valid"] = False
                region["region_type_guess"] = "bbox_fallback"
                region.setdefault("quality_flags", []).append(reason)
                break


def _suppression_rect(item: Dict[str, Any]) -> List[int] | None:
    raw_rect = item.get("rect") or item.get("bubble_rect") or item.get("unboxed_rect") or item.get("source_rect")
    if not isinstance(raw_rect, list) or len(raw_rect) < 4:
        return None
    rect = _as_rect(raw_rect)
    return rect if rect[2] > 0 and rect[3] > 0 else None


def _instance_matches(item: Dict[str, Any], region: Dict[str, Any]) -> bool | None:
    """기록에 region_instance_ref가 있으면 처리 인스턴스(자동/가이드 id + TG 집합)로 정확히 비교한다. 비교할 수 없으면 None."""
    recorded = item.get("instance_ref")
    if not recorded or instance_ref_is_weak(recorded):
        return None
    current = instance_ref_of(region)
    if instance_ref_is_weak(current):
        return None  # 이 영역의 가이드 id를 모르면 정확히 비교할 수 없다. 구형 키로 판단한다.
    return recorded == current


def _suppression_matches_region(item: Dict[str, Any], region: Dict[str, Any]) -> bool:
    by_instance = _instance_matches(item, region)
    if by_instance is not None:
        # 같은 TG의 자동 영역을 제외했어도 그 자리에 새로 그린 수동 영역은 제외하지 않는다(그 반대도 마찬가지).
        return by_instance
    if item.get("target_key"):
        from pipeline.region_types import region_binding_key
        return item["target_key"] == region_binding_key(region)
    method = str(region.get("method") or "")
    if method.startswith("manual_"):
        return False

    rect = _suppression_rect(item)
    source_region_id = item.get("source_region_id", item.get("source_order"))
    if source_region_id is not None:
        try:
            if int(source_region_id) == int(region.get("region_id")):
                return True if rect is None else _rect_replaces_region(rect, region)
        except (TypeError, ValueError):
            pass

    if rect is None:
        return False
    return _rect_replaces_region(rect, region)


def _invalidate_suppressed_regions(
    regions: List[Dict[str, Any]],
    suppressed_regions: List[Dict[str, Any]],
) -> None:
    if not suppressed_regions:
        return
    for region in regions:
        if not region.get("is_valid"):
            continue
        for item in suppressed_regions:
            if not isinstance(item, dict):
                continue
            if _suppression_matches_region(item, region):
                region["is_valid"] = False
                region["region_type_guess"] = "bbox_fallback"
                region.setdefault("quality_flags", []).append("manual_region_suppressed")
                break


def _suppressed_text_group_ids(groups, regions, suppressed_regions) -> set[int]:
    """수동 제외한 자동 Region의 TG가 텍스트 기반 fallback으로 되살아나지 않게 한다."""
    excluded: set[int] = set()
    for region in regions:
        if "manual_region_suppressed" in region.get("quality_flags", []):
            excluded.update(int(aid) for aid in region.get("anchor_ids", []))
    # 최종 unboxed Region은 bubble 후보에 없을 수도 있어 저장된 anchor+좌표도 확인한다.
    for item in suppressed_regions:
        if not isinstance(item, dict):
            continue
        rect = _suppression_rect(item)
        if rect is None:
            continue
        anchors = {str(aid) for aid in item.get("anchor_ids", [])}
        for idx, group in enumerate(groups, start=1):
            tid = _tg_id(group, idx)
            if anchors and str(tid) not in anchors:
                continue
            group_rect = group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect")
            if group_rect and _rect_replaces_region(rect, {"bubble_rect": group_rect}):
                excluded.add(tid)
    return excluded


def _largest_rect_in_binary_mask(binary: np.ndarray) -> list[int] | None:
    """binary mask 내부의 최대 axis-aligned rect를 로컬 좌표로 찾는다."""
    if binary.size == 0:
        return None

    heights = [0] * binary.shape[1]
    best: tuple[int, int, int, int, int] | None = None  # area, x, y, w, h

    for y in range(binary.shape[0]):
        row = binary[y]
        for x, value in enumerate(row):
            heights[x] = heights[x] + 1 if value else 0

        stack: list[int] = []
        for x in range(binary.shape[1] + 1):
            cur_h = heights[x] if x < binary.shape[1] else 0
            while stack and cur_h < heights[stack[-1]]:
                top = stack.pop()
                h = heights[top]
                left = stack[-1] + 1 if stack else 0
                w = x - left
                area = w * h
                if area > 0 and (best is None or area > best[0]):
                    best = (area, left, y - h + 1, w, h)
            stack.append(x)

    if best is None:
        return None
    _area, x, y, w, h = best
    return [int(x), int(y), int(w), int(h)]


def _expanded_rect_inside_mask(
    binary: np.ndarray,
    seed_rect: list[int],
    min_fill_ratio: float = 0.94,
) -> list[int]:
    """seed rect를 mask 안에서 가능한 만큼 확장한다.

    완전 내접만 쓰면 삐죽한 말풍선에서 과소해질 수 있어, 높은 fill ratio를
    만족하는 범위 안에서 좌우상하로 조금씩 넓힌다.
    """
    x, y, w, h = _as_rect(seed_rect)
    if w <= 0 or h <= 0:
        return seed_rect
    img_h, img_w = binary.shape[:2]
    x2 = min(img_w, x + w)
    y2 = min(img_h, y + h)
    x = max(0, x)
    y = max(0, y)

    def ok(nx1: int, ny1: int, nx2: int, ny2: int) -> bool:
        if nx2 <= nx1 or ny2 <= ny1:
            return False
        roi = binary[ny1:ny2, nx1:nx2]
        return float(np.count_nonzero(roi)) / max(1, roi.size) >= min_fill_ratio

    changed = True
    while changed:
        changed = False
        candidates = [
            (x - 1, y, x2, y2),
            (x, y - 1, x2, y2),
            (x, y, x2 + 1, y2),
            (x, y, x2, y2 + 1),
        ]
        for nx1, ny1, nx2, ny2 in candidates:
            nx1 = max(0, nx1)
            ny1 = max(0, ny1)
            nx2 = min(img_w, nx2)
            ny2 = min(img_h, ny2)
            if (nx1, ny1, nx2, ny2) == (x, y, x2, y2):
                continue
            if ok(nx1, ny1, nx2, ny2):
                x, y, x2, y2 = nx1, ny1, nx2, ny2
                changed = True
                break

    return [int(x), int(y), int(x2 - x), int(y2 - y)]


def _recenter_rect_on_mask_centroid(
    binary: np.ndarray,
    rect: list[int],
    centroid: list[int] | None,
    min_fill_ratio: float = 0.88,
) -> tuple[list[int], float]:
    """rect 크기를 유지하면서 mask centroid에 더 가까운 위치를 찾는다."""
    if centroid is None:
        return rect, 1.0
    x, y, w, h = _as_rect(rect)
    if w <= 0 or h <= 0:
        return rect, 1.0
    img_h, img_w = binary.shape[:2]
    if w > img_w or h > img_h:
        return rect, 0.0

    desired_x = int(round(float(centroid[0]) - w / 2))
    desired_y = int(round(float(centroid[1]) - h / 2))
    desired_x = int(max(0, min(desired_x, img_w - w)))
    desired_y = int(max(0, min(desired_y, img_h - h)))

    # desired 위치의 fill을 먼저 확인.
    # desired가 min_fill_ratio를 통과하면 score = dist²=0 + (1-fill)×100 ≤ 12.
    # 경쟁 후보가 이 score를 넘으려면 dist < √12 ≈ 3.46px 이어야 하므로
    # r=5 반경만 탐색해도 최적해가 보장된다 (전체 후보 수 ~121개로 고정).
    # desired가 fill threshold를 못 넘으면 원래 반경으로 전체 탐색.
    desired_roi = binary[desired_y:desired_y + h, desired_x:desired_x + w]
    desired_fill = float(np.count_nonzero(desired_roi)) / max(1, desired_roi.size)
    if desired_fill >= min_fill_ratio:
        radius = 5  # 수학적으로 충분 (위 증명 참고)
    else:
        radius = max(8, min(72, int(round(max(w, h) * 0.35))))

    candidates: set[tuple[int, int]] = {(x, y), (desired_x, desired_y)}
    for cy in range(max(0, desired_y - radius), min(img_h - h, desired_y + radius) + 1):
        for cx in range(max(0, desired_x - radius), min(img_w - w, desired_x + radius) + 1):
            candidates.add((cx, cy))

    best_rect = [x, y, w, h]
    best_fill = 0.0
    best_score: float | None = None
    target_cx = float(centroid[0])
    target_cy = float(centroid[1])
    for cx, cy in candidates:
        roi = binary[cy:cy + h, cx:cx + w]
        fill_ratio = float(np.count_nonzero(roi)) / max(1, roi.size)
        if fill_ratio < min_fill_ratio:
            continue
        rect_cx = cx + w / 2
        rect_cy = cy + h / 2
        score = (rect_cx - target_cx) ** 2 + (rect_cy - target_cy) ** 2 + (1.0 - fill_ratio) * 100.0
        if best_score is None or score < best_score:
            best_score = score
            best_rect = [int(cx), int(cy), int(w), int(h)]
            best_fill = fill_ratio

    return best_rect, best_fill


def _compute_safe_text_rect(
    mask: "np.ndarray | None",
    bubble_rect: list[int],
    ocr_text_rects: list[list[int]] | None = None,
) -> tuple[list[int] | None, dict[str, Any]]:
    """split 이후 bubble mask에서 overlay용 안전 rect clue를 계산한다."""
    if mask is None:
        return None, {"method": "no_mask"}

    bx, by, bw, bh = _as_rect(bubble_rect)
    if bw <= 0 or bh <= 0:
        return None, {"method": "empty_bubble_rect"}

    crop = np.where(mask[by:by + bh, bx:bx + bw] > 0, 255, 0).astype(np.uint8)
    if crop.size == 0 or int(np.count_nonzero(crop)) <= 0:
        return None, {"method": "empty_mask_crop"}
    centroid = _compute_mask_centroid(mask)
    local_centroid = [centroid[0] - bx, centroid[1] - by] if centroid else None

    short_side = min(bw, bh)
    erode_candidates = [
        max(1, int(round(short_side * 0.055))),
        max(1, int(round(short_side * 0.035))),
        0,
    ]
    best_rect: list[int] | None = None
    best_meta: dict[str, Any] = {}

    for erode_px in erode_candidates:
        if erode_px > 0:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_px * 2 + 1, erode_px * 2 + 1))
            safe = cv2.erode(crop, kernel, iterations=1)
        else:
            safe = crop
        binary = safe > 0
        rect = _largest_rect_in_binary_mask(binary)
        if rect is None:
            continue
        rect = _expanded_rect_inside_mask(crop > 0, rect)
        _rx, _ry, rw, rh = rect
        area_ratio = (rw * rh) / max(1, bw * bh)
        if area_ratio < 0.025:
            continue
        rect, centroid_fill = _recenter_rect_on_mask_centroid(crop > 0, rect, local_centroid)
        best_rect = [bx + rect[0], by + rect[1], rect[2], rect[3]]
        best_meta = {
            "method": "mask_eroded_largest_rect",
            "erode_px": int(erode_px),
            "area_ratio_to_bubble": round(float(area_ratio), 4),
            "centroid_fill_ratio": round(float(centroid_fill), 4),
        }
        break

    if best_rect is None:
        return None, {"method": "no_stable_rect"}

    if ocr_text_rects:
        ocr_union = _union_rect([_as_rect(rect) for rect in ocr_text_rects])
        ox, oy, ow, oh = _as_rect(ocr_union)
        pad = max(4, int(round(min(bw, bh) * 0.04)))
        ox1 = max(bx, ox - pad)
        oy1 = max(by, oy - pad)
        ox2 = min(bx + bw, ox + ow + pad)
        oy2 = min(by + bh, oy + oh + pad)

        sx, sy, sw, sh = _as_rect(best_rect)
        sx2, sy2 = sx + sw, sy + sh
        contains = sx <= ox and sy <= oy and sx2 >= ox + ow and sy2 >= oy + oh

        if not contains:
            cx1 = max(bx, min(sx, ox1))
            cy1 = max(by, min(sy, oy1))
            cx2 = min(bx + bw, max(sx2, ox2))
            cy2 = min(by + bh, max(sy2, oy2))
            local = crop[cy1 - by:cy2 - by, cx1 - bx:cx2 - bx] > 0
            fill_ratio = float(np.count_nonzero(local)) / max(1, local.size)
            if fill_ratio >= 0.80:
                recentered, centroid_fill = _recenter_rect_on_mask_centroid(
                    crop > 0,
                    [int(cx1 - bx), int(cy1 - by), int(cx2 - cx1), int(cy2 - cy1)],
                    local_centroid,
                    min_fill_ratio=0.80,
                )
                best_rect = [bx + recentered[0], by + recentered[1], recentered[2], recentered[3]]
                best_meta["method"] = "mask_eroded_largest_rect_ocr_union"
                best_meta["ocr_union_fill_ratio"] = round(float(fill_ratio), 4)
                best_meta["centroid_fill_ratio"] = round(float(centroid_fill), 4)
                contains = True

        best_meta["contains_ocr_text"] = bool(contains)

    return best_rect, best_meta


def _is_cover_image_path(image_path: str) -> bool:
    """파일명이 cover인 이미지만 자동으로 표지로 본다.

    수집본은 회차마다 첫 장을 00001로 저장하므로 00001을 표지로 보면 첫 장 대사가 통째로 빠진다.
    그 밖의 표지는 페이지 정책 analysis_route="cover"로 지정한다(force_cover).
    """
    return Path(image_path).stem.lower() == "cover"


def _write_cover_skip_outputs(
    image: np.ndarray,
    image_path: str,
    clusters_json: str,
    output_masked_path: str,
    output_json_path: str,
    indexed_output_sheet_path: str,
    output_vis_path: str | None,
) -> Dict[str, Any]:
    """커버 페이지용 빈 OCR 산출물을 저장한다."""
    cv2.imwrite(output_masked_path, image)
    blank_sheet = np.full((1, 1, 3), 255, dtype=np.uint8)
    cv2.imwrite(indexed_output_sheet_path, blank_sheet)

    if output_vis_path:
        vis = image.copy()
        cv2.rectangle(vis, (24, 24), (380, 82), (0, 0, 0), -1)
        cv2.putText(vis, "COVER_SKIP IMG_GEN", (36, 62), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2, cv2.LINE_AA)
        cv2.imwrite(output_vis_path, vis)

    output_data = {
        "image": image_path,
        "clusters": clusters_json,
        "page_type": "cover",
        "analysis_status": "complete",
        "region_suppression_version": 1,
        "ocr_region_count": 0,
        "skip_reason": "cover_image_gen_redraw",
        "sheet_size": [1, 1],
        "regions": [],
    }
    with open(output_json_path, "w", encoding="utf-8") as f:
        json.dump(storage_json(Path(f.name), output_data), f, ensure_ascii=False, indent=2)
    return output_data


def _invalidate_containing_bubbles(regions: List[Dict[str, Any]]) -> None:
    """valid 버블 중 다른 valid 버블을 bubble_rect 기준으로 완전히 포함하는 버블을 무효화.

    포함하는 쪽(큰 쪽)을 is_valid=False로 마킹 → unboxed 경로로 재처리.
    manual 메서드 region은 어떤 경우에도 탈락 대상에서 제외한다.
    """
    valid = [r for r in regions if r.get("is_valid") and r.get("bubble_rect")]
    to_invalidate: set[int] = set()

    for i, ra in enumerate(valid):
        ax, ay, aw, ah = ra["bubble_rect"]
        for rb in valid[i + 1:]:
            bx, by, bw, bh = rb["bubble_rect"]
            a_contains_b = ax <= bx and ay <= by and ax + aw >= bx + bw and ay + ah >= by + bh
            b_contains_a = bx <= ax and by <= ay and bx + bw >= ax + aw and by + bh >= ay + ah
            a_is_manual = str(ra.get("method", "")).startswith("manual_")
            b_is_manual = str(rb.get("method", "")).startswith("manual_")
            if a_contains_b:
                if a_is_manual and not b_is_manual:
                    # manual(큰)이 auto(작은)를 포함 → auto 탈락
                    to_invalidate.add(id(rb))
                elif b_is_manual and not a_is_manual:
                    # auto(큰)이 manual(작은)를 포함 → auto 탈락
                    to_invalidate.add(id(ra))
                elif not a_is_manual and not b_is_manual:
                    # 둘 다 auto: anchor 있는 쪽 우선, 같으면 큰 쪽(ra) 탈락
                    a_has_anchor = bool(ra.get("anchor_ids"))
                    b_has_anchor = bool(rb.get("anchor_ids"))
                    if a_has_anchor != b_has_anchor:
                        to_invalidate.add(id(rb if a_has_anchor else ra))
                    else:
                        to_invalidate.add(id(ra))
                # 둘 다 manual이면 아무것도 안 함 (사용자 판단 우선)
            elif b_contains_a:
                if b_is_manual and not a_is_manual:
                    # manual(큰)이 auto(작은)를 포함 → auto 탈락
                    to_invalidate.add(id(ra))
                elif a_is_manual and not b_is_manual:
                    # auto(큰)이 manual(작은)를 포함 → auto 탈락
                    to_invalidate.add(id(rb))
                elif not a_is_manual and not b_is_manual:
                    # 둘 다 auto: anchor 있는 쪽 우선, 같으면 큰 쪽(rb) 탈락
                    a_has_anchor = bool(ra.get("anchor_ids"))
                    b_has_anchor = bool(rb.get("anchor_ids"))
                    if a_has_anchor != b_has_anchor:
                        to_invalidate.add(id(ra if b_has_anchor else rb))
                    else:
                        to_invalidate.add(id(rb))

    for r in regions:
        if id(r) in to_invalidate:
            r["is_valid"] = False
            r["region_type_guess"] = "bbox_fallback"  # unboxed 경로로 재처리


def _load_simple_lama_class() -> Any | None:
    configure_model_cache()
    global SimpleLama
    if SimpleLama is None:
        try:
            from simple_lama_inpainting import SimpleLama as simple_lama_class
        except ModuleNotFoundError:
            return None
        SimpleLama = simple_lama_class
    return SimpleLama


# LaMa를 올린 프로세스는 2〜3.4GB를 쓴다. 분석은 페이지마다 Step 3 프로세스를 따로 띄우므로
# 병렬 분석(기본 4장)에서 LaMa 페이지가 겹치면 16〜18GB Mac이 멈출 수 있다.
# 그래서 LaMa를 올린 프로세스 수를 머신 전체에서 LAMA_MAX_PROCESSES개(기본 2)로 묶는다.
# 모델은 프로세스가 끝날 때까지 메모리에 남으므로 슬롯도 프로세스가 끝날 때 OS가 푼다.
# 상주 서버(app)는 LaMa 작업 프로세스(pipeline/lama_worker.py)가 살아 있는 동안 슬롯 하나를 쓴다. 그래서 1로 줄이면 분석이 멈출 수 있다.
_LAMA_SLOT_DIR = Path(tempfile.gettempdir()) / "comic_translator_lama_slots"
_lama_slot_handle: Any = None


def _lama_max_processes() -> int:
    try:
        return max(1, int(os.environ.get("LAMA_MAX_PROCESSES", "2")))
    except ValueError:
        return 2


def _acquire_lama_process_slot() -> None:
    """빈 슬롯 파일 하나에 배타 잠금을 걸 때까지 기다린다. fcntl이 없는 OS(Windows)에서는 제한하지 않는다."""
    global _lama_slot_handle
    if _lama_slot_handle is not None:
        return
    try:
        import fcntl
    except ImportError:
        return
    _LAMA_SLOT_DIR.mkdir(parents=True, exist_ok=True)
    waited_since: float | None = None
    while True:
        for index in range(_lama_max_processes()):
            handle = open(_LAMA_SLOT_DIR / f"slot{index}.lock", "a")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                continue
            _lama_slot_handle = handle
            if waited_since is not None:
                logger.info(f"[lama] 슬롯 {index} 확보 ({time.monotonic() - waited_since:.1f}s 대기)")
            return
        if waited_since is None:
            waited_since = time.monotonic()
            logger.info(f"[lama] 다른 프로세스가 LaMa를 쓰는 중이라 대기 (최대 {_lama_max_processes()}개)")
        time.sleep(0.5)


def _lama_device() -> Any:
    """LaMa 실행 장치. LAMA_DEVICE(cpu|mps|cuda)가 있으면 따르고, 없으면 cuda → mps → cpu 순으로 고른다.

    SimpleLama 기본값은 cuda가 없으면 cpu라서 Apple Silicon GPU를 쓰지 않는다.
    M3 Pro 실측(ROI 약 128×320)에서 MPS는 CPU보다 약 3.3배 빠르고 결과 픽셀 차이는 최대 1/255였다.
    """
    import torch

    name = os.environ.get("LAMA_DEVICE", "").strip().lower()
    if not name:
        mps = getattr(torch.backends, "mps", None)
        name = "cuda" if torch.cuda.is_available() else ("mps" if mps is not None and mps.is_available() else "cpu")
    return torch.device(name)


class _LamaReleasingCache:
    """LaMa 호출 뒤 torch가 쥔 GPU 작업 메모리를 비운다. 모델은 내리지 않는다.

    입력 크기가 바뀔 때마다 MPS 작업 메모리가 쌓여 상주 프로세스의 점유가 계속 늘었다.
    120회 측정에서 6.2GB → 4.1GB로 줄었고 결과 픽셀은 같다. 기록: docs/BATCH_MEMORY_GROWTH_NOTES.md
    """

    def __init__(self, model: Any) -> None:
        self.model = model
        self.device = getattr(model, "device", None)

    def __call__(self, image: Any, mask: Any) -> Any:
        try:
            return self.model(image, mask)
        finally:
            import torch

            kind = getattr(self.device, "type", "cpu")
            if kind == "mps":
                torch.mps.empty_cache()
            elif kind == "cuda":
                torch.cuda.empty_cache()


# 상주 서버는 모델을 프로세스 안에 올리지 않고 작업 프로세스(pipeline/lama_worker.py)에 맡긴다.
# app.py가 set_lama_provider로 대리 객체를 등록한다. Step 3 서브프로세스·CLI는 등록하지 않으므로 직접 올린다.
_lama_provider: Any | None = None


def set_lama_provider(provider: Any | None) -> None:
    """provider()가 lama(image, mask) 호출 객체를 돌려준다. None이면 이 프로세스에 직접 올린다."""
    global _lama_provider
    _lama_provider = provider


def _get_lama() -> Any:
    """LaMa 호출 객체. 상주 서버는 작업 프로세스 대리 객체, 그 밖에는 이 프로세스의 모델.

    상주 서버에서는 Step 3 재적용과 배경 복원 탭(background_restore)이 같은 작업 프로세스를 같이 쓴다.
    """
    if _lama_provider is not None:
        return _lama_provider()
    return _load_lama_in_process()


def _load_lama_in_process() -> Any:
    """LaMa 모델을 처음 필요할 때 한 번만 이 프로세스에 올린다. 여러 스레드가 동시에 불러도 한 번만 로드한다."""
    global _lama
    if _lama is not None:
        return _lama
    with _lama_lock:
        if _lama is None:
            # torch import부터 메모리를 쓰므로 슬롯을 먼저 잡고 불러온다.
            _acquire_lama_process_slot()
            lama_class = _load_simple_lama_class()
            if lama_class is None:
                raise RuntimeError("simple_lama_inpainting is not installed. Install requirements.txt in .venv.")
            device = _lama_device()
            try:
                _lama = _LamaReleasingCache(lama_class(device))
            except Exception as exc:  # noqa: BLE001 - GPU 초기화 실패는 CPU로 대신한다
                if device.type == "cpu":
                    raise
                logger.warning(f"[lama] {device.type} 초기화 실패, cpu로 실행: {exc}")
                import torch

                _lama = _LamaReleasingCache(lama_class(torch.device("cpu")))
    return _lama


def _rect_mask_in_roi(mask_shape: Tuple[int, int], roi_rect: List[int], rect: List[int], pad: int = 0) -> np.ndarray:
    """원본 좌표 rect를 ROI 내부 사각 마스크로 변환한다."""
    mask_h, mask_w = int(mask_shape[0]), int(mask_shape[1])
    rx, ry, _rw, _rh = _as_rect(roi_rect)
    x, y, w, h = _as_rect(rect)
    x1 = max(0, x - pad - rx)
    y1 = max(0, y - pad - ry)
    x2 = min(mask_w, x + w + pad - rx)
    y2 = min(mask_h, y + h + pad - ry)
    mask = np.zeros((mask_h, mask_w), dtype=np.uint8)
    if x2 > x1 and y2 > y1:
        mask[y1:y2, x1:x2] = 255
    return mask


def _ubox_style_mask_in_roi(candidate: Dict[str, Any], pad: int = 8) -> np.ndarray | None:
    """자동 unboxed 후보에 수동 Ubox와 같은 글자 마스크를 만든다(ROI 좌표). 너무 작으면 None.

    TG 사각형(+pad)을 Ubox로 보고, 박스 밝기로 글자 색을 하나 정해 그 색 픽셀만 고른 뒤 넓힌다.
    흰 글자+검은 외곽선처럼 테두리가 있는 글자는 넉넉한 확장으로 외곽선까지 덮여야 LaMa가 흔적을 되살리지 않는다.
    (위치마다 글자 색을 따로 정하면 외곽선이 마스크 밖에 남아 흰 얼룩이 생겼다.)
    """
    roi = candidate["roi"]
    rx, ry, _rw, _rh = _as_rect(candidate.get("roi_rect", [0, 0, 0, 0]))
    tx, ty, tw, th = _as_rect(candidate.get("tg_rect", [0, 0, 0, 0]))
    if tw <= 0 or th <= 0:
        return None
    box = [tx - rx - pad, ty - ry - pad, tw + pad * 2, th + pad * 2]
    clipped, text_mask = _manual_ubox_text_mask(roi, box, [])
    if text_mask is None:
        return None
    x, y, w, h = clipped
    if _classify_manual_ubox_background(roi[y:y + h, x:x + w], text_mask).get("manual_mask_polarity") == "bright":
        clipped, text_mask = _manual_ubox_text_mask(roi, box, [], polarity="bright", dilate_px=6)
        if text_mask is None:
            return None
        x, y, w, h = clipped
    mask = np.zeros(roi.shape[:2], dtype=np.uint8)
    mask[y:y + h, x:x + w] = text_mask
    return mask if int(np.count_nonzero(mask)) >= 20 else None


def _select_unboxed_inpaint_mask(candidate: Dict[str, Any]) -> Tuple[np.ndarray, Dict[str, Any]]:
    """배경 복잡도에 따라 LaMa에 넘길 unboxed 마스크를 선택한다."""
    text_mask = candidate["text_mask"]
    background_class = str(candidate.get("background_class") or "")
    engine = str(candidate.get("recommended_inpaint_engine") or "lama")
    if int(candidate.get("furigana_added_pixels") or 0) > 0:
        rect_mask = _rect_mask_in_roi(
            text_mask.shape,
            _as_rect(candidate.get("roi_rect", [0, 0, 0, 0])),
            _as_rect(candidate.get("tg_rect", [0, 0, 0, 0])),
            pad=2,
        )
        if int(np.count_nonzero(rect_mask)) >= 20:
            return cv2.bitwise_or(rect_mask, text_mask), {
                "mask_strategy": "tg_rect_plus_furigana_lama",
                "recommended_inpaint_engine_override": "lama",
                "extra_dilate": 0,
                "extra_dilate_reason": "furigana_rect_mask",
            }

    if engine == "lama" and background_class in {"mixed_line_art", "dark_bg"}:
        # 사각형 전체를 지우면 그림 위 글자(머리카락 등)에서 LaMa가 사각형 안 그림을 통째로 새로 그려 뭉개진다.
        # 수동 Ubox와 같은 글자 마스크를 먼저 쓰고, 글자가 안 잡힐 때만 사각형으로 지운다.
        stroke_mask = _ubox_style_mask_in_roi(candidate)
        if stroke_mask is not None:
            return stroke_mask, {
                "mask_strategy": "ubox_style_stroke_lama",
                "extra_dilate": 0,
                "extra_dilate_reason": "complex_background_stroke_mask",
            }
        rect_mask = _rect_mask_in_roi(
            text_mask.shape,
            _as_rect(candidate.get("roi_rect", [0, 0, 0, 0])),
            _as_rect(candidate.get("tg_rect", [0, 0, 0, 0])),
            pad=2,
        )
        if int(np.count_nonzero(rect_mask)) >= max(20, int(np.count_nonzero(text_mask)) // 2):
            return rect_mask, {
                "mask_strategy": "tg_rect_lama",
                "extra_dilate": 0,
                "extra_dilate_reason": "complex_background_rect_mask",
            }

    lane_bg_mask = (candidate["lane_mask"] > 0) & (text_mask == 0)
    bg_pixels_gray = cv2.cvtColor(candidate["roi"], cv2.COLOR_BGR2GRAY)[lane_bg_mask]
    bg_std = float(np.std(bg_pixels_gray)) if len(bg_pixels_gray) >= 20 else 0.0
    extra_dilate = min(int(bg_std / 6), 10) if bg_std > 30 else 0
    if extra_dilate > 0:
        k = np.ones((extra_dilate * 2 + 1, extra_dilate * 2 + 1), np.uint8)
        return cv2.dilate(text_mask, k, iterations=1), {
            "mask_strategy": "text_mask_dilated",
            "extra_dilate": extra_dilate,
            "bg_std_for_dilate": round(bg_std, 2),
        }
    return text_mask, {
        "mask_strategy": "text_mask",
        "extra_dilate": 0,
        "bg_std_for_dilate": round(bg_std, 2),
    }


def _erase_bright_text_on_dark(
    image: np.ndarray,
    masked_image: np.ndarray,
    region_rect: List[int],
    anchor_groups: List[Dict[str, Any]],
    lane_pad: int = 14,
    bright_threshold: int = 175,
    dilate_px: int = 2,
) -> bool:
    """검은 배경 말풍선 안의 밝은 글자 획만 LaMa로 지운다."""
    x, y, w, h = _as_rect(region_rect)
    if w <= 0 or h <= 0:
        return False

    roi = image[y:y + h, x:x + w].copy()
    if roi.size == 0:
        return False
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    lane_mask = np.zeros((h, w), dtype=np.uint8)
    for group in anchor_groups:
        gx, gy, gw, gh = _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect"))
        lx1 = max(0, gx - x - lane_pad)
        ly1 = max(0, gy - y - lane_pad)
        lx2 = min(w, gx + gw - x + lane_pad)
        ly2 = min(h, gy + gh - y + lane_pad)
        if lx2 > lx1 and ly2 > ly1:
            lane_mask[ly1:ly2, lx1:lx2] = 255

    bright = np.where((gray >= bright_threshold) & (lane_mask > 0), 255, 0).astype(np.uint8)
    bright = cv2.morphologyEx(bright, cv2.MORPH_OPEN, np.ones((2, 2), dtype=np.uint8))
    if dilate_px > 0:
        kernel = np.ones((dilate_px * 2 + 1, dilate_px * 2 + 1), dtype=np.uint8)
        bright = cv2.dilate(bright, kernel, iterations=1)

    if int(np.count_nonzero(bright)) < 20:
        return False

    lama = _get_lama()
    roi_pil = Image.fromarray(cv2.cvtColor(roi, cv2.COLOR_BGR2RGB))
    lama_out = lama(roi_pil, Image.fromarray(bright))
    lama_roi = cv2.cvtColor(np.array(lama_out), cv2.COLOR_RGB2BGR)
    lh, lw = lama_roi.shape[:2]
    apply_h, apply_w = min(h, lh), min(w, lw)
    target = masked_image[y:y + apply_h, x:x + apply_w]
    apply_mask = bright[:apply_h, :apply_w] > 0
    target[apply_mask] = lama_roi[:apply_h, :apply_w][apply_mask]
    return True


def _erase_dark_bg_cluster(
    image: np.ndarray,
    masked_image: np.ndarray,
    protected_mask: np.ndarray,
    groups: List[Dict[str, Any]],
    context_pad: int = 24,
) -> bool:
    """검은 바탕 텍스트 기반 영역의 흰 글자를 지운다. 말풍선 보호 범위는 원래 픽셀로 되돌린다."""
    rect = _union_rect([_group_rect(group) for group in groups])
    img_h, img_w = image.shape[:2]
    x1, y1 = max(0, rect[0] - context_pad), max(0, rect[1] - context_pad)
    x2, y2 = min(img_w, rect[0] + rect[2] + context_pad), min(img_h, rect[1] + rect[3] + context_pad)
    if x2 <= x1 or y2 <= y1:
        return False
    before = masked_image[y1:y2, x1:x2].copy()
    # 흰 글자 둘레의 회색 번짐까지 덮어야 획 윤곽이 남지 않는다(수동 Ubox dark_bg와 같은 dilate 6).
    if not _erase_bright_text_on_dark(
        image, masked_image, [x1, y1, x2 - x1, y2 - y1], groups, bright_threshold=150, dilate_px=6
    ):
        return False
    protected = protected_mask[y1:y2, x1:x2] > 0
    masked_image[y1:y2, x1:x2][protected] = before[protected]
    return True


def _group_rect(group: Dict[str, Any]) -> List[int]:
    """TextGroup의 대표 rect를 반환한다."""
    return _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect") or [0, 0, 0, 0])


def _consolidated_unboxed_group(cluster: List[Tuple[int, Dict[str, Any]]]) -> Dict[str, Any]:
    """unboxed 후보로 묶인 TG들을 OCR/번역 단위 메타로 표현한다."""
    ordered = sorted(cluster, key=lambda item: (-_group_rect(item[1])[0], _group_rect(item[1])[1]))
    rect = _union_rect([_group_rect(group) for _, group in ordered])
    lines: List[Dict[str, Any]] = []

    for _tid, group in ordered:
        for line in group.get("lines", []):
            line_copy = dict(line)
            line_copy["source_text_group_id"] = _tg_id(group, _tid)
            lines.append(line_copy)

    return {
        "text_group_ids": [int(tid) for tid, _ in ordered],
        "text": "".join(_tg_text(group) for _, group in ordered),
        "tight_rect": rect,
        "bounding_rect": rect,
        "lines": lines,
    }


def _padded_union_crop_rect(
    rects: List[List[int]],
    img_w: int,
    img_h: int,
    pad: int = 12,
) -> List[int]:
    """OCR/overlay용 unboxed bbox를 원본 TG union 기준으로 넉넉하게 잡는다."""
    valid = [_as_rect(rect) for rect in rects if rect and len(rect) >= 4]
    valid = [rect for rect in valid if rect[2] > 0 and rect[3] > 0]
    if not valid:
        return [0, 0, 0, 0]
    ux, uy, uw, uh = _union_rect(valid)
    x1 = max(0, ux - pad)
    y1 = max(0, uy - pad)
    x2 = min(img_w, ux + uw + pad)
    y2 = min(img_h, uy + uh + pad)
    return [x1, y1, max(0, x2 - x1), max(0, y2 - y1)]


def _cluster_source_meta(
    cluster: List[Tuple[int, Dict[str, Any]]],
    source_meta_by_anchor: Dict[int, Dict[str, Any]],
) -> Tuple[set[str], set[str], List[str], List[str]]:
    """unboxed TG cluster의 원본 rescue 메타를 모은다."""
    source_methods: set[str] = set()
    source_types: set[str] = set()
    quality_flags: List[str] = []
    review_tags: List[str] = []
    for tid, _group in cluster:
        meta = source_meta_by_anchor.get(int(tid), {})
        if meta.get("method"):
            source_methods.add(str(meta.get("method")))
        if meta.get("region_type_guess"):
            source_types.add(str(meta.get("region_type_guess")))
        quality_flags.extend(str(v) for v in meta.get("quality_flags", []))
        review_tags.extend(str(v) for v in meta.get("review_tags", []))
    return source_methods, source_types, quality_flags, review_tags


def _make_consolidated_unboxed_crop(
    image: np.ndarray,
    cluster: List[Tuple[int, Dict[str, Any]]],
    img_w: int,
    img_h: int,
    source_meta_by_anchor: Dict[int, Dict[str, Any]],
    *,
    crop_rect: List[int] | None = None,
    erase_rect: List[int] | None = None,
    inpaint_skipped: bool = False,
    source_method: str | None = None,
    source_region_type: str | None = None,
    extra_quality_flags: List[str] | None = None,
    extra_review_tags: List[str] | None = None,
) -> Dict[str, Any]:
    """인접 unboxed TG cluster를 하나의 OCR/overlay region item으로 만든다."""
    sorted_cluster = sorted(cluster, key=lambda item: (-_group_rect(item[1])[0], _group_rect(item[1])[1]))
    tids = [int(t) for t, _ in sorted_cluster]
    consolidated_group = _consolidated_unboxed_group(sorted_cluster)
    cluster_rects = [_group_rect(group) for _, group in sorted_cluster]
    ux, uy, uw, uh = _as_rect(crop_rect or _padded_union_crop_rect(cluster_rects, img_w, img_h, pad=8))
    erase = erase_rect or _union_rect([
        _as_rect(group.get("tight_rect") or group.get("bounding_rect") or _group_rect(group))
        for _, group in sorted_cluster
    ])

    # 후리가나(ruby text) 공간 확보: 맨 오른쪽 열(첫 번째 line) width의 50%만큼 우측 확장.
    # vertical TG에서만 적용 (horizontal은 ruby가 위쪽에 붙으므로 해당 없음).
    # erase_rect가 외부에서 명시 제공된 경우엔 스킵.
    if not erase_rect and erase[2] > 0:
        first_group = sorted_cluster[0][1]
        if first_group.get("orientation") == "vertical":
            lines = first_group.get("lines", [])
            first_line_w = (
                _as_rect(lines[0].get("bbox", [0, 0, 0, 0]))[2]
                if lines
                else _as_rect(_group_rect(first_group))[2]
            )
            ruby_margin = int(first_line_w * 0.5)
            ex, ey, ew, eh = erase
            erase = [ex, ey, min(img_w - ex, ew + ruby_margin), eh]

    source_methods, source_types, quality_flags, review_tags = _cluster_source_meta(sorted_cluster, source_meta_by_anchor)
    if extra_quality_flags:
        quality_flags.extend(extra_quality_flags)
    if extra_review_tags:
        review_tags.extend(extra_review_tags)
    if len(sorted_cluster) > 1:
        quality_flags.append("unboxed_consolidated_tg_cluster")
    quality_flags = list(dict.fromkeys(quality_flags))
    review_tags = list(dict.fromkeys(review_tags))

    if source_method is None:
        source_method = "unboxed_consolidated" if len(sorted_cluster) > 1 else (next(iter(source_methods)) if len(source_methods) == 1 else "bbox_fallback")
    if source_region_type is None:
        source_region_type = "unboxed_consolidated" if len(sorted_cluster) > 1 else (next(iter(source_types)) if len(source_types) == 1 else "bbox_fallback")

    source_order = None
    if len(sorted_cluster) == 1 and tids:
        source_order = source_meta_by_anchor.get(tids[0], {}).get("region_id")

    result = {
        "region_id": 0,
        "anchor_ids": tids,
        "source_rect": [ux, uy, uw, uh],
        "erase_rect": list(erase),
        "crop": image[uy:uy + uh, ux:ux + uw].copy(),
        "type": "unboxed",
        "sort_rect": [ux, uy, uw, uh],
        "split_order": 0,
        "source_order": source_order,
        "consolidated_text_group": consolidated_group,
        "inpaint_skipped": inpaint_skipped,
        "source_method": source_method,
        "source_region_type": source_region_type,
        "quality_flags": quality_flags,
        "review_tags": review_tags,
    }
    if len(sorted_cluster) == 1 and tids:
        source_probe = source_meta_by_anchor.get(tids[0], {}).get("black_contour_probe")
        if source_probe:
            result["black_contour_probe"] = source_probe
    return result


def _manual_ubox_replaces_rect(manual_rect: List[int], other_rect: List[int], threshold: float = 0.90) -> bool:
    _mx, _my, mw, mh = _as_rect(manual_rect)
    _ox, _oy, ow, oh = _as_rect(other_rect)
    min_area = max(1, min(mw * mh, ow * oh))
    return (_rect_intersection_area(manual_rect, other_rect) / min_area) >= threshold


def _is_manual_ubox_crop(item: Dict[str, Any]) -> bool:
    method = str(item.get("source_method") or "")
    flags = " ".join(str(flag) for flag in item.get("quality_flags", []))
    tags = " ".join(str(tag) for tag in item.get("review_tags", []))
    return "manual_ubox" in method or "manual_ubox" in flags or "manual_ubox" in tags


def _rect_overlap_area(a: List[int] | None, b: List[int] | None) -> int:
    if not a or not b:
        return 0
    ax, ay, aw, ah = _as_rect(a)
    bx, by, bw, bh = _as_rect(b)
    return max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(0, min(ay + ah, by + bh) - max(ay, by))


def _merge_overlapping_auto_text_regions(
    image: np.ndarray,
    crops: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """자동 텍스트 기반 영역끼리 글자 사각형(erase_rect)이 실제로 겹치면 한 영역으로 합친다(사용자 결정 2026-12-15).

    모양은 바깥 사각형이 아니라 각 영역 사각형(source_rect)의 합집합이다(수동 U 박스 이어 붙이기와 같은 shape_rects).
    TG 묶음 규칙은 건드리지 않는다. 화면 사각형(여백 8px)만 겹치는 바로 옆 대사는 합치지 않는다.
    """
    auto = [
        idx for idx, item in enumerate(crops)
        if region_processing_basis(item) == TEXT_BASED and not _is_manual_ubox_crop(item)
        and item.get("erase_rect") and item.get("source_rect")
    ]
    if len(auto) < 2:
        return crops
    parent = {idx: idx for idx in auto}

    def find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    for pos, a in enumerate(auto):
        for b in auto[pos + 1:]:
            if _rect_overlap_area(crops[a]["erase_rect"], crops[b]["erase_rect"]) > 0:
                parent[find(a)] = find(b)
    members_by_root: Dict[int, List[int]] = {}
    for idx in auto:
        members_by_root.setdefault(find(idx), []).append(idx)
    groups_to_merge = [sorted(members) for members in members_by_root.values() if len(members) > 1]
    if not groups_to_merge:
        return crops
    group_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}
    replace: Dict[int, Dict[str, Any] | None] = {}
    for members in groups_to_merge:
        items = [crops[idx] for idx in members]
        shape_rects = []
        for item in items:
            shape_rects.extend(item.get("shape_rects") or [_as_rect(item["source_rect"])])
        bounds = _union_rect(shape_rects)
        bx, by, bw, bh = bounds
        crop_img = image[by:by + bh, bx:bx + bw].copy()
        crop_img[_shape_mask(shape_rects, bounds) == 0] = 255
        anchor_ids = sorted({int(aid) for item in items for aid in item.get("anchor_ids", [])})
        cluster = [(aid, group_by_id[aid]) for aid in anchor_ids if aid in group_by_id]
        merged = {
            **items[0],
            "anchor_ids": anchor_ids,
            "source_rect": bounds,
            "sort_rect": bounds,
            "erase_rect": _union_rect([_as_rect(item["erase_rect"]) for item in items]),
            "shape_rects": shape_rects,
            "crop": crop_img,
            "source_order": None,
            "consolidated_text_group": _consolidated_unboxed_group(cluster) if cluster else items[0].get("consolidated_text_group"),
            "inpaint_skipped": all(bool(item.get("inpaint_skipped")) for item in items),
            "source_method": "unboxed_consolidated",
            "source_region_type": "unboxed_consolidated",
            "quality_flags": list(dict.fromkeys(
                [flag for item in items for flag in item.get("quality_flags", [])]
                + ["unboxed_consolidated_tg_cluster", "unboxed_overlap_merged"]
            )),
            "review_tags": list(dict.fromkeys(tag for item in items for tag in item.get("review_tags", []))),
        }
        replace[members[0]] = merged
        for idx in members[1:]:
            replace[idx] = None
    return [replace.get(idx, item) for idx, item in enumerate(crops) if replace.get(idx, item) is not None]


def _apply_manual_unboxed_overrides(
    image: np.ndarray,
    crops: List[Dict[str, Any]],
    img_w: int,
    img_h: int,
) -> List[Dict[str, Any]]:
    text_based_indexes = [idx for idx, item in enumerate(crops) if region_processing_basis(item) == TEXT_BASED and item.get("source_rect")]
    if len(text_based_indexes) < 2:
        return crops

    consumed: set[int] = set()
    manual_indexes = [idx for idx in text_based_indexes if _is_manual_ubox_crop(crops[idx])]
    if not manual_indexes:
        return crops

    for manual_idx in manual_indexes:
        manual = crops[manual_idx]
        manual_order = int(manual.get("source_order") or manual_idx)
        for other_idx in text_based_indexes:
            if other_idx == manual_idx or other_idx in consumed:
                continue
            other = crops[other_idx]
            if _is_manual_ubox_crop(other) and int(other.get("source_order") or other_idx) > manual_order:
                continue
            if _manual_ubox_replaces_rect(manual["source_rect"], other["source_rect"]):
                consumed.add(other_idx)
                manual["quality_flags"] = list(dict.fromkeys(
                    [str(flag) for flag in manual.get("quality_flags", [])]
                    + ["manual_ubox_replaced_overlapped_u"]
                ))
                manual["review_tags"] = list(dict.fromkeys(
                    [str(tag) for tag in manual.get("review_tags", [])]
                    + ["manual_ubox_override"]
                ))

    return [item for idx, item in enumerate(crops) if idx not in consumed]


def _crop_anchor_ids(item: Dict[str, Any]) -> set[int]:
    ids: set[int] = set()
    for raw in item.get("anchor_ids", []):
        try:
            ids.add(int(raw))
        except (TypeError, ValueError):
            continue
    return ids


def _crop_rect(item: Dict[str, Any]) -> List[int]:
    return _as_rect(item.get("source_rect") or item.get("erase_rect") or [0, 0, 0, 0])


def _crop_text_len(item: Dict[str, Any]) -> int:
    consolidated = item.get("consolidated_text_group")
    if isinstance(consolidated, dict):
        text = str(consolidated.get("text") or "")
    else:
        text = str(item.get("text") or item.get("ocr_text") or "")
    return len(text.strip())


def _min_overlap_ratio(a: List[int], b: List[int]) -> float:
    ax, ay, aw, ah = _as_rect(a)
    bx, by, bw, bh = _as_rect(b)
    min_area = max(1, min(aw * ah, bw * bh))
    return _rect_intersection_area([ax, ay, aw, ah], [bx, by, bw, bh]) / min_area


def _is_manual_unboxed_crop(item: Dict[str, Any]) -> bool:
    method = str(item.get("source_method") or item.get("method") or "")
    return method.startswith("manual_")


def _bubble_priority(item: Dict[str, Any]) -> Tuple[int, int]:
    text = " ".join([
        str(item.get("source_method") or ""),
        str(item.get("source_region_type") or ""),
        " ".join(str(flag) for flag in item.get("quality_flags", [])),
    ])
    if "manual_bubble_seed" in text:
        base = 50
    elif "manual_edge_barrier" in text or "edge_barrier" in text:
        base = 45
    elif "dark_flood" in text:
        base = 35
    else:
        base = 20
    # 같은 우선순위라면 작은 crop이 중복 OCR을 덜 만든다.
    x, y, w, h = _crop_rect(item)
    return base, -(w * h)


def _same_split_parent(left: Dict[str, Any], right: Dict[str, Any]) -> bool:
    left_parent = left.get("sort_rect") or left.get("split_parent_rect")
    right_parent = right.get("sort_rect") or right.get("split_parent_rect")
    return bool(left_parent and right_parent and _as_rect(left_parent) == _as_rect(right_parent))


def _dedupe_dialogue_crops(crops: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """OCR sheet로 나가기 전 U/R 중복 후보를 제거한다."""
    consumed: set[int] = set()
    boundary_indexes = [idx for idx, item in enumerate(crops) if region_processing_basis(item) == BOUNDARY_BASED]
    text_based_indexes = [idx for idx, item in enumerate(crops) if region_processing_basis(item) == TEXT_BASED]

    for uidx in text_based_indexes:
        u_item = crops[uidx]
        u_rect = _crop_rect(u_item)
        u_ids = _crop_anchor_ids(u_item)
        for bidx in boundary_indexes:
            b_item = crops[bidx]
            b_rect = _crop_rect(b_item)
            b_ids = _crop_anchor_ids(b_item)
            shares_anchor = bool(u_ids and b_ids and (u_ids & b_ids))
            contained = _min_overlap_ratio(u_rect, b_rect) >= 0.75
            if shares_anchor or contained:
                consumed.add(uidx)
                break

    for pos, left_idx in enumerate(text_based_indexes):
        if left_idx in consumed:
            continue
        left = crops[left_idx]
        if _is_manual_unboxed_crop(left):
            continue
        left_rect = _crop_rect(left)
        lx, ly, lw, lh = left_rect
        left_area = max(1, lw * lh)
        for right_idx in text_based_indexes[pos + 1:]:
            if right_idx in consumed:
                continue
            right = crops[right_idx]
            if _is_manual_unboxed_crop(right):
                continue
            right_rect = _crop_rect(right)
            rx, ry, rw, rh = right_rect
            right_area = max(1, rw * rh)
            overlap = _rect_intersection_area(left_rect, right_rect)
            if overlap <= 0:
                continue
            left_in_right = overlap / left_area >= 0.92 and right_area >= left_area * 1.8
            right_in_left = overlap / right_area >= 0.92 and left_area >= right_area * 1.8
            if not left_in_right and not right_in_left:
                continue
            child_idx, parent_idx = (left_idx, right_idx) if left_in_right else (right_idx, left_idx)
            child = crops[child_idx]
            child_text_len = _crop_text_len(child)
            if child_text_len <= 2:
                consumed.add(child_idx)
                crops[parent_idx].setdefault("quality_flags", []).append("deduped_contained_unboxed_fragment")
                if child_idx == left_idx:
                    break

    for pos, left_idx in enumerate(boundary_indexes):
        if left_idx in consumed:
            continue
        left = crops[left_idx]
        left_rect = _crop_rect(left)
        left_ids = _crop_anchor_ids(left)
        for right_idx in boundary_indexes[pos + 1:]:
            if right_idx in consumed:
                continue
            right = crops[right_idx]
            right_rect = _crop_rect(right)
            right_ids = _crop_anchor_ids(right)
            shares_anchor = bool(left_ids and right_ids and (left_ids & right_ids))
            if _same_split_parent(left, right) and not shares_anchor:
                continue
            near_duplicate = _min_overlap_ratio(left_rect, right_rect) >= 0.72
            if not shares_anchor and not near_duplicate:
                continue
            keep, drop = (
                (left_idx, right_idx)
                if _bubble_priority(left) >= _bubble_priority(right)
                else (right_idx, left_idx)
            )
            consumed.add(drop)
            if keep == right_idx:
                break

    return [item for idx, item in enumerate(crops) if idx not in consumed]


def _draw_final_vis_label(vis: np.ndarray, rect: List[int], text: str, color: Tuple[int, int, int]) -> None:
    """최종 OCR region 라벨을 검은 배경 위에 그린다."""
    x, y, w, _h = _as_rect(rect)
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.62
    thick = 2
    (tw, th), bl = cv2.getTextSize(text, font, scale, thick)
    ty = max(th + 6, y - 8)
    cv2.rectangle(vis, (x - 3, ty - th - 6), (x + tw + 6, ty + bl + 4), (0, 0, 0), -1)
    cv2.putText(vis, text, (x, ty), font, scale, color, thick, cv2.LINE_AA)


def _is_rescue_source_method(value: Any) -> bool:
    text = str(value or "")
    return "edge_barrier" in text


def _mask_for_bubble_erasure(region: Dict[str, Any], region_mask: np.ndarray | None) -> np.ndarray | None:
    """OCR crop용 split mask와 white masking용 bubble mask를 분리한다."""
    parent_mask = region.get("split_parent_mask")
    mask = parent_mask if isinstance(parent_mask, np.ndarray) else region_mask
    if not isinstance(mask, np.ndarray):
        return None

    result = _fill_mask_holes(mask)
    needs_gap_close = bool(region.get("split_parent_rect")) or _is_rescue_source_method(region.get("method"))
    if needs_gap_close:
        short_side = min(result.shape[:2]) if result.size else 0
        close_px = max(3, min(9, int(round(short_side * 0.004)))) if short_side else 3
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close_px * 2 + 1, close_px * 2 + 1))
        result = cv2.morphologyEx(result, cv2.MORPH_CLOSE, kernel, iterations=1)
        result = _fill_mask_holes(result)
    return np.where(result > 0, 255, 0).astype(np.uint8)


def _draw_final_vis_legend(vis: np.ndarray) -> None:
    """최종 dialogue 시각화 색상 의미를 상단에 표시한다."""
    entries = [
        ("bubble", (255, 215, 150)),
        ("edge", (130, 255, 80)),
        ("unboxed", (0, 255, 255)),
        ("TG-sub", (0, 210, 210)),
        ("safe", (210, 170, 70)),
        ("bubble-rect", (40, 170, 200)),
        ("parent", (150, 150, 150)),
    ]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.52
    thick = 1
    x = 10
    y = 24
    swatch = 16
    gap = 18
    cv2.rectangle(vis, (0, 0), (vis.shape[1], 34), (0, 0, 0), -1)
    for label, color in entries:
        (tw, _th), _bl = cv2.getTextSize(label, font, scale, thick)
        if x + swatch + 5 + tw + gap > vis.shape[1]:
            break
        cv2.rectangle(vis, (x, y - swatch + 3), (x + swatch, y + 3), color, -1)
        cv2.putText(vis, label, (x + swatch + 5, y), font, scale, color, thick, cv2.LINE_AA)
        x += swatch + 5 + tw + gap


def _scaled_erode_px(base_px: int, image_shape: Tuple[int, int, int] | Tuple[int, int]) -> int:
    """기준 해상도 대비 erode px를 비례 조정한다."""
    if base_px <= 0:
        return 0
    img_h, img_w = image_shape[:2]
    short_side = max(1, min(int(img_w), int(img_h)))
    return max(1, int(round(base_px * short_side / 1600.0)))


def _draw_final_tg_boxes(vis: np.ndarray, groups: List[Dict[str, Any]]) -> None:
    """최종 시각화 위에 TG bbox와 index 라벨을 다시 그린다."""
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = 0.52
    thick = 1
    color = (0, 220, 255)
    bg = (0, 0, 0)
    img_h, img_w = vis.shape[:2]

    for idx, group in enumerate(groups, start=1):
        x, y, w, h = _group_rect(group)
        if w <= 0 or h <= 0:
            continue
        cv2.rectangle(vis, (x, y), (x + w, y + h), color, 2, cv2.LINE_AA)
        label = f"TG{_tg_id(group, idx)}"
        (tw, th), bl = cv2.getTextSize(label, font, scale, thick)
        tx = max(0, min(img_w - tw - 4, x))
        ty = min(img_h - 4, max(th + 4, y + h + th + 8))
        cv2.rectangle(vis, (tx - 2, ty - th - 4), (tx + tw + 4, ty + bl + 2), bg, -1)
        cv2.putText(vis, label, (tx, ty), font, scale, color, thick, cv2.LINE_AA)


def _overlay_final_unboxed_regions(
    image: np.ndarray,
    output_vis_path: str | None,
    output_regions: List[Dict[str, Any]],
    text_groups: List[Dict[str, Any]] | None = None,
) -> None:
    """후보 시각화 위에 최종 U/R region 라벨을 최종 region_id 기준으로 덧그린다.

    build_ocr_region_sheet()가 bubble-only 중간 ID로 vis를 먼저 생성하므로,
    이후 U region 삽입 후 재인덱싱된 최종 ID를 bubble(R) 라벨에도 덮어써야
    vis의 R번호와 indexed sheet의 R번호가 일치한다.
    """
    if not output_vis_path:
        return

    vis_path = Path(output_vis_path)
    vis = image.copy()

    def paint_region_fill(target: np.ndarray, region: Dict[str, Any], color: Tuple[int, int, int]) -> None:
        mask_ref = region.get("mask_ref")
        if mask_ref:
            mask = cv2.imread(str(mask_ref), cv2.IMREAD_GRAYSCALE)
            if mask is not None and mask.shape[:2] == target.shape[:2] and np.any(mask > 0):
                target[mask > 0] = color
                return

        polygon = region.get("polygon") or region.get("contour")
        if polygon:
            poly = np.array(polygon, dtype=np.int32)
            if poly.ndim == 2 and poly.shape[0] >= 3:
                cv2.fillPoly(target, [poly], color)
                return

        rect = region.get("bubble_rect") or region.get("source_rect")
        if rect:
            x, y, w, h = _as_rect(rect)
            if w > 0 and h > 0:
                cv2.rectangle(target, (x, y), (x + w, y + h), color, -1)

    overlay = vis.copy()
    unboxed_fill_color = (0, 165, 255)
    bubble_fill_color = (255, 178, 94)
    rescue_fill_color = (170, 230, 80)
    dark_fill_color = (0, 220, 255)
    line_color = (0, 255, 255)
    label_color = (0, 255, 255)
    sub_tg_color = (0, 210, 210)

    for region in output_regions:
        if region_processing_basis(region) != TEXT_BASED:
            continue
        rect = region.get("unboxed_rect") or region.get("erase_rect")
        if not rect:
            continue
        x, y, w, h = _as_rect(rect)
        if w <= 0 or h <= 0:
            continue
        cv2.rectangle(overlay, (x, y), (x + w, y + h), unboxed_fill_color, -1)

    for region in output_regions:
        if region_processing_basis(region) == TEXT_BASED:
            continue
        if _is_rescue_source_method(region.get("source_method")):
            color = rescue_fill_color
        elif region.get("source_method") == "dark_flood":
            color = dark_fill_color
        else:
            color = bubble_fill_color
        paint_region_fill(overlay, region, color)

    vis = cv2.addWeighted(overlay, 0.38, vis, 0.62, 0)

    for region in output_regions:
        if region_processing_basis(region) != TEXT_BASED:
            continue
        rect = region.get("unboxed_rect") or region.get("erase_rect")
        if not rect:
            continue
        x, y, w, h = _as_rect(rect)
        if w <= 0 or h <= 0:
            continue
        cv2.rectangle(vis, (x, y), (x + w, y + h), line_color, 5, cv2.LINE_AA)
        consolidated = region.get("consolidated_text_group") or {}
        for line in consolidated.get("lines") or []:
            line_rect = line.get("bbox")
            if not line_rect or len(line_rect) < 4:
                continue
            lx, ly, lw, lh = _as_rect(line_rect)
            if lw > 0 and lh > 0:
                cv2.rectangle(vis, (lx, ly), (lx + lw, ly + lh), sub_tg_color, 2, cv2.LINE_AA)
        _draw_final_vis_label(vis, rect, f"U{region['region_id']}", label_color)

    # bubble R 라벨을 최종 region_id로 덮어쓰기
    # (build_ocr_region_sheet의 중간 ID → 최종 ID로 교체)
    bubble_label_color = (255, 215, 150)
    edge_label_color = (130, 255, 80)
    safe_color = (210, 170, 70)  # 옅은 청록 계열 (BGR)
    bubble_rect_color = (40, 170, 200)
    split_parent_color = (150, 150, 150)
    split_lines: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    for region in output_regions:
        if region_processing_basis(region) == TEXT_BASED:
            continue
        split_parent_rect = region.get("split_parent_rect")
        if split_parent_rect:
            px, py, pw, ph = _as_rect(split_parent_rect)
            if pw > 0 and ph > 0:
                cv2.rectangle(vis, (px, py), (px + pw, py + ph), split_parent_color, 1, cv2.LINE_AA)
        split_line = region.get("split_line")
        if split_line and len(split_line) >= 2:
            p1 = (int(split_line[0][0]), int(split_line[0][1]))
            p2 = (int(split_line[1][0]), int(split_line[1][1]))
            split_lines.add((min(p1, p2), max(p1, p2)))
        rect = region.get("bubble_rect") or region.get("source_rect")
        if not rect:
            continue
        x, y, w, h = _as_rect(rect)
        if w <= 0 or h <= 0:
            continue
        is_rescue = _is_rescue_source_method(region.get("source_method"))
        rect_color = edge_label_color if is_rescue else bubble_rect_color
        rect_thickness = 3 if is_rescue else 1
        cv2.rectangle(vis, (x, y), (x + w, y + h), rect_color, rect_thickness, cv2.LINE_AA)
        safe_rect = region.get("safe_text_rect")
        if safe_rect:
            sx, sy, sw, sh = _as_rect(safe_rect)
            if sw > 0 and sh > 0:
                cv2.rectangle(vis, (sx, sy), (sx + sw, sy + sh), safe_color, 2, cv2.LINE_AA)
        centroid = region.get("mask_centroid")
        if centroid and len(centroid) >= 2:
            cv2.circle(vis, (int(centroid[0]), int(centroid[1])), 8, (255, 0, 0), -1, cv2.LINE_AA)
        label_color = edge_label_color if is_rescue else bubble_label_color
        _draw_final_vis_label(vis, rect, f"R{region['region_id']}", label_color)

    _draw_final_vis_legend(vis)
    for p1, p2 in sorted(split_lines):
        cv2.line(vis, p1, p2, (0, 0, 220), 4, cv2.LINE_AA)
    if text_groups:
        _draw_final_tg_boxes(vis, text_groups)
    cv2.imwrite(str(vis_path), vis)


# ── 영역 자동 검출 캐시 ──
# build_ocr_region_sheet()는 이미지와 유효 텍스트 그룹(clusters_json)만으로 결정되고 수동 가이드(Edge·텍스트 박스·seed·
# 분리선·제외)와 무관하다(수동 벽 없이 호출). 그래서 입력이 같으면 결과도 같다. 편집기에서 가이드만 바꿔 다시
# 분석할 때 가장 비싼 이 단계를 건너뛰어도 전체 재분석과 같은 결과가 나온다.
_DETECTION_CACHE: "OrderedDict[tuple, Dict[str, Any]]" = OrderedDict()
_DETECTION_CACHE_LIMIT = 6
_DETECTION_CACHE_LOCK = threading.Lock()


def clear_detection_cache() -> None:
    with _DETECTION_CACHE_LOCK:
        _DETECTION_CACHE.clear()


def _detection_cache_key(image_path: str, clusters_json: str) -> tuple | None:
    try:
        stat = os.stat(image_path)
        digest = hashlib.sha1(Path(clusters_json).read_bytes()).hexdigest()
    except OSError:
        return None
    return (os.path.abspath(image_path), stat.st_mtime_ns, stat.st_size, digest)


def _detect_regions_cached(image_path: str, clusters_json: str, image: np.ndarray, gray: np.ndarray, output_vis_path: str | None) -> Dict[str, Any]:
    key = _detection_cache_key(image_path, clusters_json)
    if key is not None:
        with _DETECTION_CACHE_LOCK:
            hit = _DETECTION_CACHE.get(key)
            if hit is not None:
                _DETECTION_CACHE.move_to_end(key)
        if hit is not None and (not output_vis_path or hit["vis"] is not None):
            if output_vis_path:
                Path(output_vis_path).parent.mkdir(parents=True, exist_ok=True)
                Path(output_vis_path).write_bytes(hit["vis"])
            return copy.deepcopy(hit["sheet"])
    sheet = build_ocr_region_sheet(
        image_path=image_path,
        clusters_json=clusters_json,
        output_masked_path=None,
        output_sheet_path=None,
        output_json_path=None,
        enable_edge_barrier_rescue=True,
        output_vis_path=output_vis_path,
        image=image,
        gray=gray,
        manual_virtual_walls=[],
    )
    if key is not None:
        vis_bytes = None
        if output_vis_path and Path(output_vis_path).exists():
            vis_bytes = Path(output_vis_path).read_bytes()
        if not output_vis_path or vis_bytes is not None:
            with _DETECTION_CACHE_LOCK:
                _DETECTION_CACHE[key] = {"sheet": copy.deepcopy(sheet), "vis": vis_bytes}
                while len(_DETECTION_CACHE) > _DETECTION_CACHE_LIMIT:
                    _DETECTION_CACHE.popitem(last=False)
    return sheet


def _detect_and_apply_guides(
    image_path: str,
    clusters_json: str,
    image: np.ndarray,
    gray: np.ndarray,
    output_vis_path: str | None,
    groups: List[Dict[str, Any]],
    manual_regions: List[Dict[str, Any]] | None,
    manual_seed_points: List[Dict[str, Any]] | None,
    manual_virtual_walls: List[Dict[str, Any]] | None,
    manual_split_guides: List[Dict[str, Any]] | None,
    suppressed_regions: List[Dict[str, Any]] | None,
    manual_guidance_report: Dict[str, Any],
    split_merges: List[Dict[str, Any]] | None = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], set[int], Dict[int, Dict[str, Any]]]:
    """Bubble 검출: 자동 영역 검출(캐시) 결과에 수동 영역·seed·Edge 가이드·분리선·제외를 반영해 (sheet, regions, 제외 TG id, 앵커별 원본 region)을 돌려준다."""
    # ── 1. Bubble Detection ──
    # image/gray를 미리 읽었으므로 build_ocr_region_sheet에 넘겨 재독 방지
    sheet = _detect_regions_cached(image_path, clusters_json, image, gray, output_vis_path)
    regions = _merge_split_siblings(sheet["regions"], split_merges, image.shape[:2])
    sheet["regions"] = regions  # 아래 extend가 예전처럼 sheet 목록에도 들어가게 같은 목록을 쓴다
    regions.extend(_manual_bubble_regions(manual_regions or [], groups))
    regions.extend(_manual_seed_bubble_regions(image, groups, manual_seed_points or [], manual_virtual_walls or []))
    regions.extend(_manual_edge_barrier_regions(
        image,
        groups,
        manual_virtual_walls or [],
        diagnostics=manual_guidance_report["edge_boxes"],
    ))
    _invalidate_regions_replaced_by_manual_edge(regions)
    _invalidate_regions_replaced_by_manual_overrides(regions, manual_regions or [], manual_virtual_walls or [])
    _invalidate_suppressed_regions(regions, suppressed_regions or [])
    suppressed_tg_ids = _suppressed_text_group_ids(groups, regions, suppressed_regions or [])
    regions = _split_manual_seed_regions(regions, groups, manual_split_guides or [], image_shape=image.shape[:2], split_merges=split_merges)
    # 분리된 R 직접 제외도 부모 전체가 아닌 해당 자식에만 반영한다.
    _invalidate_suppressed_regions(regions, [item for item in suppressed_regions or [] if item.get("target_key")])
    suppressed_tg_ids.update(_suppressed_text_group_ids(groups, regions, suppressed_regions or []))
    source_meta_by_anchor: Dict[int, Dict[str, Any]] = {}
    for source_region in sheet.get("regions", []):
        for aid in source_region.get("anchor_ids", []):
            try:
                source_meta_by_anchor[int(aid)] = source_region
            except (TypeError, ValueError):
                continue

    # 다른 valid bubble을 완전히 포함하는 bubble 무효화
    # (flood-fill이 패널 전체를 채우는 경우 발생 — 포함하는 쪽을 탈락시켜 unboxed로 재처리)
    _invalidate_containing_bubbles(regions)

    return sheet, regions, suppressed_tg_ids, source_meta_by_anchor


def _init_masking_state(
    image: np.ndarray,
    reuse_existing_unboxed_inpaint: bool,
    base_masked_path: str | None,
    inpaint_engine_overrides: List[Dict[str, Any]] | None,
) -> Tuple[np.ndarray, Dict[str, str], bool, np.ndarray, np.ndarray, Dict[Tuple[int, int, int, int], np.ndarray]]:
    """마스킹 준비: 작업 이미지(필요하면 이전 지우기 결과 재사용), 고정 엔진 표, 말풍선·보호 마스크, split 부모 마스크 표를 만든다."""
    masked_image = image.copy()
    forced_engines = _forced_engine_by_key(inpaint_engine_overrides)
    reused_unboxed_inpaint = False
    if reuse_existing_unboxed_inpaint and base_masked_path:
        base_masked = cv2.imread(base_masked_path)
        if base_masked is not None and base_masked.shape == image.shape:
            masked_image = base_masked.copy()
            reused_unboxed_inpaint = True
    bubble_base_mask = np.zeros(image.shape[:2], dtype=np.uint8)
    protected_mask = np.zeros(image.shape[:2], dtype=np.uint8)
    split_parent_masks: Dict[Tuple[int, int, int, int], np.ndarray] = {}

    return masked_image, forced_engines, reused_unboxed_inpaint, bubble_base_mask, protected_mask, split_parent_masks


# 기호뿐인 TG의 말풍선이라도 TG 밖에 글자 크기 잉크가 이만큼 있으면 CV가 글자를 놓친 것으로 본다.
# 기존 원본 유지 말풍선 4개 중 00041 R8(「かしこまり…」)은 841px, 나머지는 0px였다(2026-12-13).
UNCOVERED_GLYPH_INK_MIN_PX = 200


def _detect_preserve_original_bubble(
    gray: np.ndarray,
    region: Dict[str, Any],
    region_mask: np.ndarray | None,
    groups_by_id: Dict[int, Dict[str, Any]],
) -> Tuple[bool, str | None]:
    """신규 탐색·분할 포함 경계 기반 영역이 기호/말줄임표 전용이라 원본을 유지해야 하는지 판별한다."""
    if region.get("preserve_original") is True:
        return True, str(region.get("preserve_original_reason") or "preserve_original")
    anchor_ids = [int(aid) for aid in (region.get("anchor_ids") or [])]
    anchor_texts = [_tg_text(groups_by_id[aid]).strip() for aid in anchor_ids if aid in groups_by_id]
    joined = "".join(t for t in anchor_texts if t)
    if joined:
        # 사용자가 B 시작점·Edge 박스 등으로 직접 지정한 영역은 기호뿐 판정을 하지 않는다(사용자 결정 2026-12-13).
        # CV가 글자를 놓치고 기호만 잡았어도 사용자가 대사로 지정한 것이므로 OCR에 보낸다.
        if str(region.get("method") or region.get("source_method") or "").startswith("manual_"):
            return False, None
        if _is_symbol_only_text(joined):
            # CV가 글자를 놓치고 기호 하나만 잡았으면(「かしこまり…」→「(」) TG 밖에 글자 잉크가 남는다. 그때는 OCR에 보낸다.
            rects = [_group_rect(groups_by_id[aid]) for aid in anchor_ids if aid in groups_by_id]
            if region_mask is not None and _uncovered_glyph_ink_px(gray, region_mask, rects) >= UNCOVERED_GLYPH_INK_MIN_PX:
                flags = region.setdefault("quality_flags", [])
                if "symbol_tg_with_uncovered_text" not in flags:
                    flags.append("symbol_tg_with_uncovered_text")
                return False, None
            return True, "symbol_only_text"
        return False, None
    if region_mask is not None and _is_ellipsis_dots_only_bubble(gray, region_mask):
        return True, "ellipsis_dots_only"
    return False, None


# 마스크 안쪽 원본 밝기 중앙값이 이 값보다 어둡고, 어두운 픽셀 비율이 이 값 이상이면 검은 말풍선으로 본다.
# 기존 프로젝트의 일반 말풍선 영역 11,155개 중 이 조건에 드는 것은 B 시작점으로 다시 잡은 검은 말풍선 하나뿐이었다(2026-12-13).
DARK_BUBBLE_MEDIAN_LUMA = 80
DARK_BUBBLE_MIN_DARK_RATIO = 0.6


def _mask_interior_is_dark(gray: np.ndarray, region_mask: np.ndarray | None) -> bool:
    """영역 마스크 안쪽이 검은 바탕인지(검은 말풍선을 B 시작점·Edge 박스로 잡은 경우)."""
    if region_mask is None or region_mask.shape[:2] != gray.shape[:2]:
        return False
    values = gray[region_mask > 0]
    if values.size < 500:
        return False
    return float(np.median(values)) < DARK_BUBBLE_MEDIAN_LUMA and float((values < DARK_BUBBLE_MEDIAN_LUMA).mean()) >= DARK_BUBBLE_MIN_DARK_RATIO


# 검은 말풍선의 글자 줄 둘레(글자 묶음 사각형 + 여백) 바탕이 거의 모두 순수한 검정(이 값 미만)이나 흰 글자(이 값 초과)면
# 스크린톤 없는 단색 바탕으로 보고, 흰 획을 LaMa 대신 그 검정으로 덮는다.
SOLID_DARK_BLACK_LUMA = 60
SOLID_DARK_WHITE_LUMA = 150
SOLID_DARK_MIN_BINARY_RATIO = 0.93
SOLID_DARK_LANE_PAD = 24
SOLID_DARK_DILATE_PX = 3


def _fill_bright_text_on_solid_dark(
    image: np.ndarray,
    masked_image: np.ndarray,
    region_mask: np.ndarray | None,
    anchor_groups: List[Dict[str, Any]],
) -> bool:
    """단색 검은 바탕의 흰 글자 획을 바탕색으로 덮는다. 바탕이 단색이 아니면 False(기존 LaMa 지우기를 쓴다).

    LaMa로 지우면 획 자리에 회색 잔상이 남는다(00019 검은 말풍선). 영역 전체를 칠하면 검은 칸 안의 그림까지
    지워지므로(초전자포 v14 00057), 글자 묶음 둘레에서 밝은 획만 덮는다.
    """
    if region_mask is None or region_mask.shape[:2] != image.shape[:2] or not anchor_groups:
        return False
    img_h, img_w = image.shape[:2]
    inside = _fill_mask_holes(region_mask) > 0
    lane = np.zeros((img_h, img_w), dtype=bool)
    for group in anchor_groups:
        gx, gy, gw, gh = _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect"))
        x1, y1 = max(0, gx - SOLID_DARK_LANE_PAD), max(0, gy - SOLID_DARK_LANE_PAD)
        x2, y2 = min(img_w, gx + gw + SOLID_DARK_LANE_PAD), min(img_h, gy + gh + SOLID_DARK_LANE_PAD)
        if x2 > x1 and y2 > y1:
            lane[y1:y2, x1:x2] = True
    lane &= inside
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    values = gray[lane]
    if values.size < 500:
        return False
    black = values < SOLID_DARK_BLACK_LUMA
    bright = values > SOLID_DARK_WHITE_LUMA
    if float((black | bright).mean()) < SOLID_DARK_MIN_BINARY_RATIO or float(black.mean()) < 0.5 or not bright.any():
        return False
    stroke = np.where(lane & (gray > SOLID_DARK_BLACK_LUMA), 255, 0).astype(np.uint8)
    kernel = np.ones((SOLID_DARK_DILATE_PX * 2 + 1, SOLID_DARK_DILATE_PX * 2 + 1), dtype=np.uint8)
    stroke = (cv2.dilate(stroke, kernel, iterations=1) > 0) & inside
    # 앞 단계가 이미 손댄 픽셀(흰칠 등)은 덮지 않는다.
    stroke &= np.all(masked_image == image, axis=-1) if image.ndim == 3 else masked_image == image
    color = np.median(image[lane][black], axis=0).astype(image.dtype)
    masked_image[stroke] = color
    return True


def _build_bubble_crops(
    image: np.ndarray,
    masked_image: np.ndarray,
    groups: List[Dict[str, Any]],
    valid_regions: List[Dict[str, Any]],
    bubble_base_mask: np.ndarray,
    split_parent_masks: Dict[Tuple[int, int, int, int], np.ndarray],
    suppressed_split_parents: set[Tuple[int, int, int, int]] | None = None,
) -> Tuple[List[Dict[str, Any]], int]:
    """Bubble crop: 유효 경계 기반 region마다 흰칠 마스크를 쌓고 OCR crop을 만든다. 어두운 flood는 글자만 지운다. (crops, 다음 region 번호)를 돌려준다."""
    crops: List[Dict[str, Any]] = []
    region_id_counter = 1
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    groups_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}

    # 먼저 각 유효 영역의 마스크와 preserve_original 여부를 평가한다.
    # split 형제 중 하나라도 삭제되거나 preserve_original이면 살아남은 형제가 부모 전체 마스크로 지우지 않게 한다.
    non_erased_parents = set(suppressed_split_parents or set())
    prepared_regions: List[Tuple[Dict[str, Any], np.ndarray | None, bool, str | None]] = []
    for region in valid_regions:
        m = region.get("mask") if isinstance(region.get("mask"), np.ndarray) else _polygon_to_mask(region.get("polygon"), image.shape)
        preserve_original, preserve_reason = _detect_preserve_original_bubble(gray, region, m, groups_by_id)
        if preserve_original:
            split_parent_rect = region.get("split_parent_rect")
            if split_parent_rect and len(split_parent_rect) == 4:
                non_erased_parents.add(tuple(_as_rect(split_parent_rect)))
        prepared_regions.append((region, m, preserve_original, preserve_reason))

    for region, m, preserve_original, preserve_reason in prepared_regions:
        # 검은 말풍선: 자동 dark_flood뿐 아니라 B 시작점·Edge 박스로 잡은 영역도 안쪽이 어두우면 흰칠하지 않고 흰 글자만 지운다.
        is_dark_flood_region = region.get("method") == "dark_flood" or _mask_interior_is_dark(gray, m)
        if is_dark_flood_region and region.get("method") != "dark_flood":
            flags = region.setdefault("quality_flags", [])
            if "dark_background" not in flags:
                flags.append("dark_background")
        split_parent_rect = region.get("split_parent_rect")
        parent_key = tuple(_as_rect(split_parent_rect)) if split_parent_rect and len(split_parent_rect) == 4 else None
        # split 형제 중 일부가 Region 삭제(제외)되거나 원본 유지(preserve_original)라면 부모 전체 마스크를 칠하지 않고 살아남은 자식 마스크만 지운다.
        erasure_region = (
            {**region, "split_parent_mask": None}
            if parent_key is not None and parent_key in non_erased_parents
            else region
        )
        masking_mask = _mask_for_bubble_erasure(erasure_region, m)
        mask_rect = _mask_bounding_rect(m)
        if mask_rect is not None and not region.get("split_parent_rect"):
            region["bubble_rect"] = mask_rect
        if not preserve_original:
            if masking_mask is not None and not is_dark_flood_region:
                bubble_base_mask[masking_mask > 0] = 255
                if parent_key is not None and parent_key not in non_erased_parents:
                    if parent_key not in split_parent_masks:
                        split_parent_masks[parent_key] = np.zeros(image.shape[:2], dtype=np.uint8)
                    split_parent_masks[parent_key][masking_mask > 0] = 255
            else:
                rect = region.get("bubble_rect")
                if rect and not is_dark_flood_region:
                    x, y, w, h = _as_rect(rect)
                    cv2.rectangle(bubble_base_mask, (x, y), (x + w, y + h), 255, -1)

        rect = region.get("bubble_rect")
        if not rect:
            continue
        x, y, w, h = _as_rect(rect)
        crop_rect = region.get("ocr_rect") or rect
        cx, cy, cw, ch = _as_rect(crop_rect)
        ocr_text_rects = region.get("ocr_text_rects") or []
        safe_text_rect, safe_text_rect_quality = _compute_safe_text_rect(m, rect, ocr_text_rects)
        # bubble + mask 있으면 항상 full flood mask 사용
        # ocr_text_rects(TG bbox)는 split 결과용이며, mask가 있는 bubble에는 적용하지 않음
        if m is not None:
            crop_img = np.full((h, w, 3), 255, dtype=np.uint8)
            mask_crop = m[y:y+h, x:x+w]
            image_crop = image[y:y+h, x:x+w]
            crop_img[mask_crop > 0] = image_crop[mask_crop > 0]
        elif ocr_text_rects:
            # mask 없이 split ocr_text_rects만 있는 경우 (bbox_fallback split 결과)
            crop_img = np.full((ch, cw, 3), 255, dtype=np.uint8)
            for text_rect in ocr_text_rects:
                tx, ty, tw, th = _as_rect(text_rect)
                ix1 = max(cx, tx)
                iy1 = max(cy, ty)
                ix2 = min(cx + cw, tx + tw)
                iy2 = min(cy + ch, ty + th)
                if ix2 <= ix1 or iy2 <= iy1:
                    continue
                crop_img[iy1-cy:iy2-cy, ix1-cx:ix2-cx] = image[iy1:iy2, ix1:ix2]
        elif region.get("ocr_rect"):
            crop_img = image[cy:cy+ch, cx:cx+cw].copy()
        else:
            crop_img = image[y:y+h, x:x+w].copy()

        if is_dark_flood_region and not preserve_original:
            anchor_groups = [
                group for idx, group in enumerate(groups, start=1)
                if _tg_id(group, idx) in {int(aid) for aid in region.get("anchor_ids", [])}
            ]
            if not _fill_bright_text_on_solid_dark(image, masked_image, m, anchor_groups):
                _erase_bright_text_on_dark(image, masked_image, rect, anchor_groups)

        crop_item = {
            "region_id": region_id_counter,
            "anchor_ids": region.get("anchor_ids", []),
            "source_rect": rect,
            "ocr_rect": crop_rect if crop_rect != rect else None,
            "ocr_text_rects": ocr_text_rects,
            "crop": crop_img,
            "type": "bubble",
            "sort_rect": region.get("split_parent_rect") or rect,
            "split_order": region.get("split_order", 0),
            "split_line": region.get("split_line"),
            "split_guide_id": region.get("split_guide_id"),
            "split_guide_ids": region.get("split_guide_ids"),
            "source_order": region.get("region_id"),
            "source_method": region.get("method"),
            "source_region_type": region.get("region_type_guess"),
            "guide_id": region.get("guide_id"),
            "split_parent_anchor_ids": region.get("split_parent_anchor_ids"),
            "quality_flags": region.get("quality_flags", []),
            "review_tags": region.get("review_tags", []),
            "black_contour_probe": region.get("black_contour_probe"),
            "polygon": region.get("polygon") or _mask_polygon(m),
            "mask": m,
            "mask_centroid": _compute_mask_centroid(m),
            "safe_text_rect": safe_text_rect,
            "safe_text_rect_quality": safe_text_rect_quality,
        }
        if preserve_original:
            crop_item["preserve_original"] = True
            crop_item["preserve_original_reason"] = preserve_reason
        crops.append(crop_item)
        region_id_counter += 1

    return crops, region_id_counter


def _add_manual_unboxed_crops(
    image: np.ndarray,
    masked_image: np.ndarray,
    crops: List[Dict[str, Any]],
    manual_regions: List[Dict[str, Any]] | None,
    groups: List[Dict[str, Any]],
    img_w: int,
    img_h: int,
    suppressed_regions: List[Dict[str, Any]] | None,
    inpaint_engine_overrides: List[Dict[str, Any]] | None,
    forced_engines: Dict[str, str],
    region_id_counter: int,
) -> Tuple[set[int], int]:
    """수동 텍스트 박스: 제외되지 않은 수동 텍스트 기반 crop을 crops에 넣고 LaMa로 지운다. (수동 박스가 차지한 TG id, 다음 region 번호)를 돌려준다."""
    manual_unboxed_crops = _manual_unboxed_crops(image, manual_regions or [], groups, img_w, img_h)
    manual_unboxed_tg_ids: set[int] = set()
    group_by_id = {_tg_id(group, idx): group for idx, group in enumerate(groups, start=1)}
    for item in manual_unboxed_crops:
        if any(_suppression_matches_region(excluded, item) for excluded in suppressed_regions or [] if excluded.get("target_key") or excluded.get("instance_ref")):
            continue
        crops.append(item)
        manual_unboxed_tg_ids.update(int(tid) for tid in item.get("anchor_ids", []))
        forced_engine = _forced_engine_for_crop(item, inpaint_engine_overrides, forced_engines)
        if forced_engine:
            item["inpaint_engine_override"] = forced_engine
        if not _apply_manual_ubox_lama(image, masked_image, item, group_by_id):
            item["inpaint_skipped"] = True
            item["quality_flags"] = list(dict.fromkeys(
                [str(flag) for flag in item.get("quality_flags", [])] + ["manual_ubox_inpaint_skipped"]
            ))
        region_id_counter += 1

    return manual_unboxed_tg_ids, region_id_counter


def _eligible_unboxed_groups(
    groups: List[Dict[str, Any]],
    valid_regions: List[Dict[str, Any]],
    sheet: Dict[str, Any],
    suppressed_tg_ids: set[int],
    manual_unboxed_tg_ids: set[int],
    style_decisions_by_tg: Dict[int, Dict[str, Any]],
) -> List[Tuple[int, Dict]]:
    """Unboxed 후보: bubble·제외·수동 박스·OCR 제외 사유·노이즈·스타일 제외에 걸리지 않은 TG를 (id, group) 목록으로 돌려준다."""
    # ── 2. Unboxed Text Erase (LaMa) ──
    # valid 버블에 속한 TG는 이미 bubble crop으로 처리됨 → unboxed 후보에서 제외
    valid_bubble_tg_ids: set[int] = set()
    for r in valid_regions:
        valid_bubble_tg_ids.update(int(t) for t in r.get("anchor_ids", []))
    non_ocr_skip_reasons = {
        "bottom_landscape_footer",
        "dark_bg_text",
        "edge_narrow_metadata",   # 페이지 가장자리 side/metadata 텍스트 — 마스킹도 제외
        "english_only_text",
        "large_single_glyph_sfx_like",
        "large_short_kana_sfx_like",
        "short_non_japanese_noise_text",
        "symbol_only_text",
        "tiny_landscape_text_noise",
    }
    non_ocr_tg_ids: set[int] = set()
    for skipped_item in sheet.get("skipped", []):
        if skipped_item.get("reason") in non_ocr_skip_reasons:
            try:
                non_ocr_tg_ids.add(int(skipped_item.get("cluster_id")))
            except (TypeError, ValueError):
                continue

    eligible: List[Tuple[int, Dict]] = []
    for idx, group in enumerate(groups, start=1):
        tid = _tg_id(group, idx)
        if tid in suppressed_tg_ids or tid in valid_bubble_tg_ids or tid in non_ocr_tg_ids or tid in manual_unboxed_tg_ids:
            continue
        if not (_is_textless_detector_group(group) and not _tg_text(group).strip()) and _is_noise(_tg_text(group)):
            continue
        style_decision = style_decisions_by_tg.get(tid, {})
        if style_decision.get("include_policy") == "exclude":
            continue
        eligible.append((tid, group))

    return eligible


def _erase_unboxed_clusters(
    image: np.ndarray,
    gray: np.ndarray,
    masked_image: np.ndarray,
    crops: List[Dict[str, Any]],
    eligible: List[Tuple[int, Dict]],
    img_w: int,
    img_h: int,
    source_meta_by_anchor: Dict[int, Dict[str, Any]],
    protected_mask: np.ndarray,
    style_decisions_by_tg: Dict[int, Dict[str, Any]],
    inpaint_engine_overrides: List[Dict[str, Any]] | None,
    forced_engines: Dict[str, str],
    reused_unboxed_inpaint: bool,
    pad: int,
    lane_pad: int,
    dark_threshold: int,
    min_mask_pixels: int,
    region_id_counter: int,
) -> int:
    """Unboxed 지우기: 인접 TG 묶음마다 글자 마스크를 뽑아 보호 범위 밖만 LaMa·Telea·stripe로 지우고 텍스트 기반 crop을 넣는다. 다음 region 번호를 돌려준다."""
    def _style_meta_for_cluster(cluster: List[Tuple[int, Dict]]) -> Dict[str, Any]:
        decisions = [
            style_decisions_by_tg[int(tid)]
            for tid, _group in cluster
            if int(tid) in style_decisions_by_tg
        ]
        return _aggregate_style_decisions(decisions)

    for cluster in _cluster_adjacent_tgs(eligible):
        cand = _extract_with_lane_retry(
            image, [g for _, g in cluster], pad=pad, lane_pad=lane_pad, dark_threshold=dark_threshold
        )
        if cand["mask_pixels"] < min_mask_pixels or cand["erase_rect"][2] <= 0:
            dark_vertical_cluster: List[Tuple[int, Dict]] = []
            for _tid, group in cluster:
                rect = _as_rect(group.get("fallback_rect") or group.get("tight_rect") or group.get("bounding_rect"))
                if (
                    rect[2] > 0
                    and rect[3] > 0
                    and _is_dark_bg_text(gray, rect)
                    and not _is_horizontal_text_group(group, rect)
                ):
                    dark_vertical_cluster.append((_tid, group))

            if dark_vertical_cluster:
                # 어두운 글자 마스크가 비는 이유는 검은 바탕 위 흰 글자이기 때문이다.
                # 밝은 획을 마스크로 뽑아 LaMa로 지운다(수동 Ubox의 dark_bg 처리와 같은 방향).
                erased = reused_unboxed_inpaint or _erase_dark_bg_cluster(
                    image, masked_image, protected_mask, [g for _, g in dark_vertical_cluster]
                )
                dark_crop = _make_consolidated_unboxed_crop(
                    image,
                    dark_vertical_cluster,
                    img_w,
                    img_h,
                    source_meta_by_anchor,
                    inpaint_skipped=not erased,
                    source_method="unboxed_consolidated" if len(dark_vertical_cluster) > 1 else "dark_bg_vertical_fallback",
                    source_region_type="dark_bg_text",
                    extra_quality_flags=[
                        "dark_background",
                        "dark_flood_candidate",
                        "vertical_dark_bg_allowed",
                        "dark_bg_bright_lama" if erased else "inpaint_skipped_dark_bg",
                    ] + _style_meta_for_cluster(dark_vertical_cluster).get("quality_flags", []),
                    extra_review_tags=["dark_flood_candidate"] + _style_meta_for_cluster(dark_vertical_cluster).get("review_tags", []),
                )
                if erased:
                    dark_crop["inpaint_engine_used"] = DEFAULT_UNBOXED_INPAINT_ENGINE
                    dark_crop["inpaint_engine_source"] = "auto"
                crops.append(dark_crop)
                region_id_counter += 1
            continue

        rx, ry, rw, rh = cand["roi_rect"]
        text_mask, mask_strategy_meta = _select_unboxed_inpaint_mask(cand)
        if cand.get("dash_mask") is not None:
            text_mask = cv2.bitwise_or(text_mask, cand["dash_mask"])  # 글줄 밖으로 나온 줄표까지 지운다
        roi_protected = protected_mask[ry : ry + rh, rx : rx + rw]

        safe_text_mask = np.where((text_mask > 0) & (roi_protected == 0), 255, 0).astype(np.uint8)
        # 영역 키를 먼저 알아야 사용자가 LaMa로 고정한 영역을 가려낼 수 있어, 영역 기록을 지우기 전에 만든다
        unboxed_crop = _make_consolidated_unboxed_crop(
            image,
            cluster,
            img_w,
            img_h,
            source_meta_by_anchor,
            inpaint_skipped=False,
            extra_quality_flags=_style_meta_for_cluster(cluster).get("quality_flags", []),
            extra_review_tags=_style_meta_for_cluster(cluster).get("review_tags", []),
        )
        engine = None
        if safe_text_mask.max() > 0:
            forced_engine = _forced_engine_for_crop(unboxed_crop, inpaint_engine_overrides, forced_engines)
            if forced_engine:
                engine = forced_engine
            else:
                # 텍스트 기반 영역의 기본 지우기 엔진은 LaMa다. Telea는 영역별로 고정했을 때만 쓴다.
                engine = DEFAULT_UNBOXED_INPAINT_ENGINE
            # 이전 지우기 결과를 재사용해도 어떤 엔진이었는지는 화면에 보여 줄 수 있게 기록한다
            unboxed_crop["inpaint_engine_used"] = engine
            unboxed_crop["inpaint_engine_source"] = "forced" if forced_engine else "auto"
        if engine and not reused_unboxed_inpaint:
            if engine == "telea":
                inpaint_roi = cv2.inpaint(
                    cand["roi"],
                    safe_text_mask,
                    int(cand.get("inpaint_radius", 5)),
                    cv2.INPAINT_TELEA,
                )
            elif engine == "stripe":
                inpaint_roi, safe_text_mask = _stripe_fill(cand["roi"], safe_text_mask)
            elif engine == "tone" and (toned := _tone_fill_roi(cand["roi"], safe_text_mask)) is not None:
                inpaint_roi, safe_text_mask = toned
            else:
                if engine == "tone":
                    engine = "lama"  # 둘레가 규칙적인 망점이 아니면 LaMa로 지운다
                    unboxed_crop["inpaint_engine_used"] = "lama"
                    unboxed_crop.setdefault("quality_flags", []).append("tone_engine_fallback_lama")
                lama = _get_lama()
                roi_pil = Image.fromarray(cv2.cvtColor(cand["roi"], cv2.COLOR_BGR2RGB))
                lama_out = lama(roi_pil, Image.fromarray(safe_text_mask))
                inpaint_roi = cv2.cvtColor(np.array(lama_out), cv2.COLOR_RGB2BGR)
            lh, lw = inpaint_roi.shape[:2]
            apply_h, apply_w = min(rh, lh), min(rw, lw)
            roi_slice = masked_image[ry : ry + apply_h, rx : rx + apply_w]
            roi_slice[safe_text_mask[:apply_h, :apply_w] > 0] = inpaint_roi[:apply_h, :apply_w][safe_text_mask[:apply_h, :apply_w] > 0]
        cand.update(mask_strategy_meta)

        ux, uy, uw, uh = _as_rect(cand["erase_rect"])

        # unboxed fallback은 과소 영역보다 과대 영역이 낫다.
        # 인접 TG cluster를 하나의 OCR/overlay region으로 유지해 번역 문맥과 rect를 함께 보존한다.
        crops.append(unboxed_crop)
        region_id_counter += 1

    return region_id_counter


# 말풍선 바탕의 대표 밝기가 이 범위면 흰 말풍선이 아니라 회색으로 칠한 말풍선(또는 칸 배경)으로 본다.
GRAY_BUBBLE_MIN_LUMA = 130
GRAY_BUBBLE_MAX_LUMA = 238
GRAY_BUBBLE_FLAT_RATIO = 0.6


def _paint_bubble_background(image: np.ndarray, masked_image: np.ndarray, bubble_mask: np.ndarray) -> None:
    """글자를 지운 말풍선 안쪽을 흰색으로 칠한다. 고르게 회색인 덩어리는 원래 바탕색으로 칠해 하얀 얼룩이 남지 않게 한다."""
    masked_image[bubble_mask > 0] = (255, 255, 255)
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    count, labels, stats, _centers = cv2.connectedComponentsWithStats((bubble_mask > 0).astype(np.uint8))
    for index in range(1, count):
        x, y, w, h, area = stats[index]
        if area < 200:
            continue
        inside = labels[y:y + h, x:x + w] == index
        values = gray[y:y + h, x:x + w][inside]
        level = int(np.bincount(values, minlength=256).argmax())
        near = np.abs(values.astype(np.int16) - level) <= 10
        if GRAY_BUBBLE_MIN_LUMA <= level < GRAY_BUBBLE_MAX_LUMA and near.mean() >= GRAY_BUBBLE_FLAT_RATIO:
            colour = np.median(image[y:y + h, x:x + w][inside][near], axis=0)
            masked_image[y:y + h, x:x + w][inside] = np.round(colour).astype(np.uint8)


def _finalize_masked_image(
    image: np.ndarray,
    masked_image: np.ndarray,
    bubble_base_mask: np.ndarray,
    protected_mask: np.ndarray,
    split_parent_masks: Dict[Tuple[int, int, int, int], np.ndarray],
    bubble_mask_erode: int,
    custom_masks: List[Dict[str, Any]] | None,
    output_masked_path: str,
) -> Tuple[int, List[Dict[str, Any]], Dict[str, Any] | None]:
    """마스킹 마무리: split 이음매를 메우고 보호 범위를 복원한 뒤 말풍선 흰칠·지우기 보정을 칠해 masked 이미지를 쓴다. (침식 px, 보정 도형, 보정 보고)를 돌려준다."""
    for parent_rect, split_mask in split_parent_masks.items():
        x, y, w, h = parent_rect
        if w <= 0 or h <= 0:
            continue
        crop = split_mask[y:y + h, x:x + w]
        if crop.size == 0 or crop.max() == 0:
            continue
        close_px = int(round(min(w, h) * 0.025))
        close_px = max(3, min(9, close_px))
        kernel_size = close_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
        closed = cv2.morphologyEx(crop, cv2.MORPH_CLOSE, kernel, iterations=1)
        seam_fill = np.where((closed > 0) & (crop == 0), 255, 0).astype(np.uint8)
        if close_px > 0:
            seam_fill[:close_px, :] = 0
            seam_fill[-close_px:, :] = 0
            seam_fill[:, :close_px] = 0
            seam_fill[:, -close_px:] = 0
        bubble_base_mask[y:y + h, x:x + w][seam_fill > 0] = 255

    if np.any(protected_mask):
        masked_image[protected_mask > 0] = image[protected_mask > 0]
    scaled_bubble_mask_erode = _scaled_erode_px(bubble_mask_erode, image.shape)
    bubble_overlay_mask = _erode_mask(bubble_base_mask, scaled_bubble_mask_erode)
    _paint_bubble_background(image, masked_image, bubble_overlay_mask)
    # 지우기 보정은 모든 지우기(말풍선 흰칠·텍스트 LaMa·보호 범위 복원)가 끝난 뒤 마지막에 흰색으로 칠한다.
    # 재사용한 이전 결과 위에도 다시 칠한다(보호 범위 복원이 이전 보정을 되돌렸을 수 있다).
    custom_shapes = _custom_mask_shapes(custom_masks, image.shape)
    custom_mask_report = _whiten_custom_masks(masked_image, custom_shapes)

    # 비파괴 클리닝 레이어(RGBA PNG): 원본과 변경된 픽셀(말풍선 흰칠·LaMa·수동 보정)만 불투명하게 저장한다.
    explicit_mask = bubble_overlay_mask.copy()
    for shape in custom_shapes:
        explicit_mask |= shape["mask"]
    cleaning_rgba = _build_cleaning_layer_rgba(image, masked_image, explicit_mask=explicit_mask)
    _save_rgba_png_atomic(_cleaning_layer_path_for_masked(output_masked_path), cleaning_rgba)

    cv2.imwrite(output_masked_path, masked_image)

    return scaled_bubble_mask_erode, custom_shapes, custom_mask_report


def _build_output_regions(
    crops: List[Dict[str, Any]],
    image_path: str,
    mask_artifact_dir: Path,
    n_crops: int,
    _SHEET_GAP: int,
) -> List[Dict[str, Any]]:
    """OCR sheet 조립: 읽기 순서로 정렬된 crop마다 시트 좌표·타입·좌표·마스크 파일을 담은 출력 region을 만든다."""
    sheet_x = 0
    output_regions = []

    for i, item in enumerate(crops):
        c_img = item["crop"]
        h, w = c_img.shape[:2]

        region_data = {
            "region_id": item["region_id"],
            "anchor_ids": item["anchor_ids"],
            "sheet_rect": [sheet_x, 0, w, h],
            "type": item["type"],
            "processing_basis": region_processing_basis(item),
        }
        if item["type"] == "unboxed":
            region_data["erase_rect"] = item["erase_rect"]
            region_data["unboxed_rect"] = item["source_rect"]
            if item.get("shape_rects"):
                region_data["unboxed_rects"] = item["shape_rects"]
            region_data["consolidated_text_group"] = item.get("consolidated_text_group")
            region_data["inpaint_skipped"] = item.get("inpaint_skipped", False)
            if item.get("inpaint_engine_used"):
                region_data["inpaint_engine_used"] = item["inpaint_engine_used"]
                region_data["inpaint_engine_source"] = item.get("inpaint_engine_source", "auto")
        else:
            region_data["bubble_rect"] = item["source_rect"]
            if item.get("polygon"):
                region_data["contour"] = item["polygon"]
                region_data["polygon"] = item["polygon"]
            if item.get("mask") is not None:
                mask_artifact_dir.mkdir(parents=True, exist_ok=True)
                mask_path = mask_artifact_dir / f"{Path(image_path).stem}_R{item['region_id']}_mask.png"
                cv2.imwrite(str(mask_path), np.where(item["mask"] > 0, 255, 0).astype(np.uint8))
                region_data["mask_ref"] = str(mask_path)
            # mask_centroid: polygon mask 있을 때만 존재. overlay ix/iy 중심 보정용
            if item.get("mask_centroid") is not None:
                region_data["mask_centroid"] = item["mask_centroid"]
            if item.get("safe_text_rect") is not None:
                region_data["safe_text_rect"] = item["safe_text_rect"]
            if item.get("safe_text_rect_quality"):
                region_data["safe_text_rect_quality"] = item["safe_text_rect_quality"]
            if item.get("ocr_rect"):
                region_data["ocr_rect"] = item["ocr_rect"]
            if item.get("ocr_text_rects"):
                region_data["ocr_text_rects"] = item["ocr_text_rects"]
        if item.get("source_method"):
            region_data["source_method"] = item["source_method"]
        if item.get("source_region_type"):
            region_data["source_region_type"] = item["source_region_type"]
        if item.get("quality_flags"):
            region_data["quality_flags"] = item["quality_flags"]
        if item.get("review_tags"):
            region_data["review_tags"] = item["review_tags"]
        if item.get("black_contour_probe"):
            region_data["black_contour_probe"] = item["black_contour_probe"]
        if item.get("sort_rect") and item.get("sort_rect") != item["source_rect"]:
            region_data["split_parent_rect"] = item["sort_rect"]
            region_data["split_order"] = item.get("split_order", 0)
        if item.get("split_line"):
            region_data["split_line"] = item["split_line"]
        if item.get("split_guide_id"):
            region_data["split_guide_id"] = str(item["split_guide_id"])
        if item.get("split_guide_ids"):
            region_data["split_guide_ids"] = [str(v) for v in item["split_guide_ids"]]
        if item.get("guide_id"):
            region_data["region_origin"] = str(item["guide_id"])
        if item.get("split_parent_anchor_ids"):
            region_data["split_parent_anchor_ids"] = [int(v) for v in item["split_parent_anchor_ids"]]
        if item.get("preserve_original"):
            region_data["preserve_original"] = True
            if item.get("preserve_original_reason"):
                region_data["preserve_original_reason"] = str(item["preserve_original_reason"])

        output_regions.append(region_data)
        sheet_x += w + (_SHEET_GAP if i < n_crops - 1 else 0)

    return output_regions


def _split_group_position_hints(rects: List[List[int]]) -> List[str]:
    """분할 형제 사각형들의 상대 위치 설명(예: '오른쪽 위', '왼쪽 아래', '위', '아래')을 돌려준다."""
    n = len(rects)
    if n <= 1:
        return [""] * n
    centers = [(r[0] + r[2] / 2.0, r[1] + r[3] / 2.0) for r in rects]
    xs = [c[0] for c in centers]
    ys = [c[1] for c in centers]
    dx_span = max(xs) - min(xs)
    dy_span = max(ys) - min(ys)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n

    if dy_span >= dx_span * 1.4:
        if n == 2:
            return ["위" if cy <= mean_y else "아래" for _cx, cy in centers]
        ranked = sorted(range(n), key=lambda i: centers[i][1])
        labels = ["가운데"] * n
        labels[ranked[0]] = "위"
        labels[ranked[-1]] = "아래"
        return labels
    if dx_span >= dy_span * 1.4:
        if n == 2:
            return ["오른쪽" if cx >= mean_x else "왼쪽" for cx, _cy in centers]
        ranked = sorted(range(n), key=lambda i: -centers[i][0])
        labels = ["가운데"] * n
        labels[ranked[0]] = "오른쪽"
        labels[ranked[-1]] = "왼쪽"
        return labels

    return [
        f"{'오른쪽' if cx >= mean_x else '왼쪽'} {'위' if cy <= mean_y else '아래'}"
        for cx, cy in centers
    ]


def _prepare_split_ocr_groups(
    image: np.ndarray,
    crops: List[Dict[str, Any]],
    output_regions: List[Dict[str, Any]],
    split_parent_masks: Dict[Tuple[int, int, int, int], np.ndarray],
    suppressed_split_parents: set[Tuple[int, int, int, int]],
) -> None:
    """살아남은 Split 형제(2개 이상)를 하나의 통합 OCR crop으로 묶고 면적 비율·위치 메타를 기록한다.

    각 형제의 배치 박스(bubble_rect, safe_text_rect, mask_ref)는 그대로 유지하고,
    OCR 시트 타일만 안 잘린 합집합 이미지 1장으로 공유해 글자 잘림과 문맥 단절을 막는다.
    """
    groups_by_parent: Dict[Tuple[int, int, int, int], List[int]] = {}
    for idx, region in enumerate(output_regions):
        if region.get("preserve_original") is True:
            continue
        parent = region.get("split_parent_rect")
        if not isinstance(parent, list) or len(parent) != 4:
            continue
        key = tuple(_as_rect(parent))
        groups_by_parent.setdefault(key, []).append(idx)

    img_h, img_w = image.shape[:2]
    for parent_key, member_idxs in groups_by_parent.items():
        if len(member_idxs) < 2:
            continue

        # 통합 마스크: 삭제된 형제가 없고 부모 마스크가 있으면 원본 부모 마스크를 쓰고,
        # 일부 형제가 삭제됐으면 살아남은 형제들의 마스크 합집합을 쓴다.
        union_mask = np.zeros((img_h, img_w), dtype=np.uint8)
        parent_mask = split_parent_masks.get(parent_key)
        if parent_key not in suppressed_split_parents and isinstance(parent_mask, np.ndarray) and parent_mask.shape[:2] == (img_h, img_w):
            union_mask[parent_mask > 0] = 255
        else:
            for idx in member_idxs:
                m = crops[idx].get("mask")
                if isinstance(m, np.ndarray) and m.shape[:2] == (img_h, img_w):
                    union_mask[m > 0] = 255

        union_rect = _mask_bounding_rect(union_mask)
        if union_rect is None:
            rects = [
                _as_rect(output_regions[idx].get("bubble_rect") or output_regions[idx].get("ocr_rect") or crops[idx]["source_rect"])
                for idx in member_idxs
            ]
            x1 = max(0, min(r[0] for r in rects))
            y1 = max(0, min(r[1] for r in rects))
            x2 = min(img_w, max(r[0] + r[2] for r in rects))
            y2 = min(img_h, max(r[1] + r[3] for r in rects))
            if x2 <= x1 or y2 <= y1:
                continue
            union_rect = [x1, y1, x2 - x1, y2 - y1]
            combined_crop = image[y1:y2, x1:x2].copy()
        else:
            ux, uy, uw, uh = union_rect
            combined_crop = np.full((uh, uw, 3), 255, dtype=np.uint8)
            sub_mask = union_mask[uy:uy + uh, ux:ux + uw] > 0
            combined_crop[sub_mask] = image[uy:uy + uh, ux:ux + uw][sub_mask]

        # 형제 중 지우기 보정(custom_mask_ocr)으로 넓어진 영역이 있으면 통합 crop에도 합친다.
        ux, uy, uw, uh = union_rect
        for idx in member_idxs:
            extra_rect = output_regions[idx].get("ocr_crop_rect")
            if not extra_rect or len(extra_rect) != 4:
                continue
            ex, ey, ew, eh = _as_rect(extra_rect)
            if ew <= 0 or eh <= 0:
                continue
            nx1, ny1 = min(ux, ex), min(uy, ey)
            nx2, ny2 = max(ux + uw, ex + ew), max(uy + uh, ey + eh)
            if [nx1, ny1, nx2 - nx1, ny2 - ny1] != [ux, uy, uw, uh]:
                expanded = np.full((ny2 - ny1, nx2 - nx1, 3), 255, dtype=np.uint8)
                expanded[uy - ny1:uy - ny1 + uh, ux - nx1:ux - nx1 + uw] = combined_crop
                c_img = crops[idx]["crop"]
                ch, cw = c_img.shape[:2]
                non_white = np.any(c_img < 250, axis=2) if c_img.ndim == 3 else (c_img < 250)
                target_slice = expanded[ey - ny1:ey - ny1 + ch, ex - nx1:ex - nx1 + cw]
                target_slice[non_white] = c_img[non_white]
                combined_crop = expanded
                ux, uy, uw, uh = nx1, ny1, nx2 - nx1, ny2 - ny1
                union_rect = [ux, uy, uw, uh]

        member_ids = [int(output_regions[idx]["region_id"]) for idx in member_idxs]
        layout_rects = [
            _as_rect(output_regions[idx].get("safe_text_rect") or output_regions[idx].get("bubble_rect") or crops[idx]["source_rect"])
            for idx in member_idxs
        ]
        areas = [max(1, r[2] * r[3]) for r in layout_rects]
        total_area = float(sum(areas))
        shares = [round(area / total_area, 3) for area in areas]
        hints = _split_group_position_hints(layout_rects)

        for idx, share, hint in zip(member_idxs, shares, hints):
            crops[idx]["crop"] = combined_crop
            crops[idx]["ocr_group_key"] = parent_key
            crops[idx]["ocr_group_region_ids"] = list(member_ids)
            output_regions[idx]["ocr_crop_rect"] = list(union_rect)
            output_regions[idx]["ocr_group_region_ids"] = list(member_ids)
            output_regions[idx]["ocr_area_share"] = share
            output_regions[idx]["ocr_position_hint"] = hint


def _write_dialogue_indexed_sheet(
    crops: List[Dict[str, Any]],
    output_regions: List[Dict[str, Any]],
    indexed_label_gutter: int,
    max_height: int,
    n_crops: int,
    _SHEET_GAP: int,
    indexed_output_sheet_path: str,
) -> Tuple[int, int]:
    """Indexed sheet: crop 왼쪽에 R/U 번호·TG 라벨 열을 붙인 시트를 쓰고 각 region에 indexed_sheet_rect를 기록한다. 시트 (너비, 높이)를 돌려준다."""
    # Indexed sheet — 각 crop 왼쪽에 라벨 컬럼 배치 (상단 gutter 제거)
    # Split 형제 묶음(ocr_group_region_ids)은 하나의 통합 타일로 1번만 배치하고 형제들이 같은 좌표를 공유한다.
    _LABEL_W = max(0, indexed_label_gutter)  # 좌측 라벨 열 너비 (기존 파라미터 재활용)

    tiles: List[Dict[str, Any]] = []
    seen_groups: set[Tuple[int, ...]] = set()
    for i, (item, region) in enumerate(zip(crops, output_regions)):
        group_ids = region.get("ocr_group_region_ids")
        if isinstance(group_ids, list) and len(group_ids) >= 2:
            group_key = tuple(int(v) for v in group_ids)
            if group_key in seen_groups:
                continue
            seen_groups.add(group_key)
            member_idxs = [
                j for j, r in enumerate(output_regions)
                if isinstance(r.get("ocr_group_region_ids"), list)
                and tuple(int(v) for v in r["ocr_group_region_ids"]) == group_key
            ]
            tiles.append({"member_idxs": member_idxs, "crop": item["crop"], "is_group": True})
        else:
            tiles.append({"member_idxs": [i], "crop": item["crop"], "is_group": False})

    def _tile_label_height(tile: Dict[str, Any]) -> int:
        if not tile["is_group"]:
            return 44
        return 20 * len(tile["member_idxs"]) + 24

    idx_total_w = max(
        1,
        sum(_LABEL_W + tile["crop"].shape[1] for tile in tiles) + _SHEET_GAP * max(0, len(tiles) - 1),
    )
    idx_total_h = max(
        1,
        max_height,
        max((max(tile["crop"].shape[0], _tile_label_height(tile)) for tile in tiles), default=1),
    )
    indexed = np.full((idx_total_h, idx_total_w, 3), 255, dtype=np.uint8)

    sheet_x = 0
    idx_x = 0
    for tile_i, tile in enumerate(tiles):
        c_img = tile["crop"]
        h, w = c_img.shape[:2]
        tile_h = max(h, _tile_label_height(tile))
        img_x = idx_x + _LABEL_W

        # 이미지 배치
        indexed[0:h, img_x:img_x + w] = c_img

        # 이미지 테두리
        cv2.rectangle(indexed, (img_x, 0), (img_x + w - 1, h - 1), (225, 225, 225), 1)

        # 라벨-이미지 구분선
        if _LABEL_W > 0:
            cv2.line(indexed, (img_x - 1, 0), (img_x - 1, max(0, tile_h - 1)), (180, 180, 180), 1)

        member_regions = [output_regions[m_idx] for m_idx in tile["member_idxs"]]
        primary_region = member_regions[0]
        is_text_based = region_processing_basis(primary_region) == TEXT_BASED
        prefix = "U" if is_text_based else "R"
        color_id = (0, 90, 220) if is_text_based else (0, 0, 220)
        color_tg = (130, 80, 0) if is_text_based else (200, 60, 0)

        if tile["is_group"]:
            y_cursor = 18
            for pos_in_group, m_reg in enumerate(member_regions):
                label = f"{prefix}{m_reg['region_id']}" if pos_in_group == 0 else f"+{prefix}{m_reg['region_id']}"
                cv2.putText(indexed, label, (idx_x + 3, y_cursor), cv2.FONT_HERSHEY_SIMPLEX, 0.52, color_id, 2, cv2.LINE_AA)
                y_cursor += 20
            all_aids = sorted({int(a) for m_reg in member_regions for a in (m_reg.get("anchor_ids") or [])})
            aids = "TG" + ",".join(str(a) for a in all_aids) if all_aids else "TG-"
            cv2.putText(indexed, aids, (idx_x + 3, y_cursor - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.40, color_tg, 1, cv2.LINE_AA)
        else:
            label = f"{prefix}{primary_region['region_id']}"
            aids = "TG" + ",".join(str(a) for a in primary_region["anchor_ids"]) if primary_region["anchor_ids"] else "TG-"
            cv2.putText(indexed, label, (idx_x + 4, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.58, color_id, 2, cv2.LINE_AA)
            cv2.putText(indexed, aids, (idx_x + 4, 37), cv2.FONT_HERSHEY_SIMPLEX, 0.42, color_tg, 1, cv2.LINE_AA)

        for m_reg in member_regions:
            m_reg["sheet_rect"] = [sheet_x, 0, w, h]
            m_reg["indexed_sheet_rect"] = [idx_x, 0, _LABEL_W + w, tile_h]

        gap = _SHEET_GAP if tile_i < len(tiles) - 1 else 0
        sheet_x += w + gap
        idx_x += _LABEL_W + w + gap

    cv2.imwrite(indexed_output_sheet_path, indexed)

    return idx_total_w, idx_total_h


def build_dialogue_sheet(
    image_path: str,
    clusters_json: str,
    output_masked_path: str,
    output_json_path: str,
    indexed_output_sheet_path: str,
    output_vis_path: str | None = None,
    manual_regions: List[Dict[str, Any]] | None = None,
    manual_seed_points: List[Dict[str, Any]] | None = None,
    manual_virtual_walls: List[Dict[str, Any]] | None = None,
    manual_split_guides: List[Dict[str, Any]] | None = None,
    suppressed_regions: List[Dict[str, Any]] | None = None,
    split_merges: List[Dict[str, Any]] | None = None,
    pad: int = 60,
    lane_pad: int = 20,
    dark_threshold: int = 214,
    min_mask_pixels: int = 80,
    bubble_protect_pad: int = 10,
    bubble_mask_erode: int = 2,
    indexed_label_gutter: int = 48,
    base_masked_path: str | None = None,
    reuse_existing_unboxed_inpaint: bool = False,
    inpaint_engine_overrides: List[Dict[str, Any]] | None = None,
    force_standard: bool = False,
    custom_masks: List[Dict[str, Any]] | None = None,
    force_cover: bool = False,
) -> Dict[str, Any]:
    """
    1. Bubble 영역 검출 → 흰색 마스킹
    2. Unboxed 텍스트 검출 → LaMa inpaint로 제거
    3. 두 종류 crop을 모아 indexed OCR sheet 생성

    Returns: regions JSON dict
    """
    image = cv2.imread(image_path)
    if image is None:
        raise FileNotFoundError(image_path)
    img_h, img_w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    if (force_cover or _is_cover_image_path(image_path)) and not force_standard:
        return _write_cover_skip_outputs(
            image,
            image_path,
            clusters_json,
            output_masked_path,
            output_json_path,
            indexed_output_sheet_path,
            output_vis_path,
        )

    groups = _load_json(Path(clusters_json))
    mask_artifact_dir = Path(output_json_path).parent.parent / "masks"
    manual_guidance_report: Dict[str, Any] = {"edge_boxes": []}
    style_baseline = _compute_page_style_baseline(image, groups)
    style_decisions_by_tg: Dict[int, Dict[str, Any]] = {}
    for idx, group in enumerate(groups, start=1):
        tid = _tg_id(group, idx)
        style = _compute_text_group_style(image, group)
        style_decisions_by_tg[tid] = _classify_text_group_style(style, style_baseline)

    sheet, regions, suppressed_tg_ids, source_meta_by_anchor = _detect_and_apply_guides(
        image_path, clusters_json, image, gray, output_vis_path, groups,
        manual_regions, manual_seed_points, manual_virtual_walls, manual_split_guides,
        suppressed_regions, manual_guidance_report, split_merges,
    )

    (
        masked_image, forced_engines, reused_unboxed_inpaint,
        bubble_base_mask, protected_mask, split_parent_masks,
    ) = _init_masking_state(image, reuse_existing_unboxed_inpaint, base_masked_path, inpaint_engine_overrides)

    # 출력 사각형은 마스크 경계로 줄어든다. 화면은 그 출력 사각형으로 제외 키를 저장하므로,
    # 사각형을 맞춘 뒤 제외를 한 번 더 판정해야 제외한 영역이 마스크·OCR·중복 판정에 남지 않는다.
    for region in regions:
        if not region.get("is_valid") or region.get("split_parent_rect"):
            continue
        trimmed = _mask_bounding_rect(region.get("mask") if isinstance(region.get("mask"), np.ndarray) else _polygon_to_mask(region.get("polygon"), image.shape))
        if trimmed is not None:
            region["bubble_rect"] = trimmed
    _invalidate_suppressed_regions(regions, [item for item in suppressed_regions or [] if item.get("target_key") or item.get("instance_ref")])
    suppressed_tg_ids.update(_suppressed_text_group_ids(groups, regions, suppressed_regions or []))

    suppressed_split_parents = {
        tuple(_as_rect(r["split_parent_rect"]))
        for r in regions
        if not r.get("is_valid") and r.get("split_parent_rect") and len(r["split_parent_rect"]) == 4
    }
    valid_regions = [r for r in regions if r.get("is_valid")]
    crops, region_id_counter = _build_bubble_crops(
        image, masked_image, groups, valid_regions, bubble_base_mask, split_parent_masks,
        suppressed_split_parents=suppressed_split_parents,
    )

    manual_unboxed_tg_ids, region_id_counter = _add_manual_unboxed_crops(
        image, masked_image, crops, manual_regions, groups, img_w, img_h,
        suppressed_regions, inpaint_engine_overrides, forced_engines, region_id_counter,
    )

    protected_mask[_expand_mask(bubble_base_mask, bubble_protect_pad) > 0] = 255

    eligible = _eligible_unboxed_groups(
        groups, valid_regions, sheet, suppressed_tg_ids, manual_unboxed_tg_ids, style_decisions_by_tg,
    )

    region_id_counter = _erase_unboxed_clusters(
        image, gray, masked_image, crops, eligible, img_w, img_h, source_meta_by_anchor,
        protected_mask, style_decisions_by_tg, inpaint_engine_overrides, forced_engines,
        reused_unboxed_inpaint, pad, lane_pad, dark_threshold, min_mask_pixels, region_id_counter,
    )

    scaled_bubble_mask_erode, custom_shapes, custom_mask_report = _finalize_masked_image(
        image, masked_image, bubble_base_mask, protected_mask, split_parent_masks,
        bubble_mask_erode, custom_masks, output_masked_path,
    )

    # ── 3. OCR Sheet 조립 ──
    crops = _apply_manual_unboxed_overrides(image, crops, img_w, img_h)
    crops = _dedupe_dialogue_crops(crops)
    crops = _merge_overlapping_auto_text_regions(image, crops, groups)

    # 읽기 순서: 칸 사이 흰 여백으로 칸을 나눠 위→아래, 오른쪽→왼쪽 칸 순서로 보고,
    # 칸 안에서는 세로로 겹치는 말풍선을 한 줄로 묶어 줄은 위→아래, 줄 안은 오른쪽→왼쪽으로 번호를 붙인다.
    # 가로로 긴(2p 스프레드) 이미지는 오른쪽 절반(1p)을 모두 끝내고 왼쪽 절반(2p)으로 넘어간다.
    def _order_entry(item: Dict[str, Any]) -> Dict[str, Any]:
        source_order = item.get("source_order")
        split_order = float(item.get("split_order") or 0)
        # source_order가 있는 분할 서브리전은 미세 offset으로 같은 부모끼리 인접 보장
        sub = (float(source_order) * 1e-4 + split_order * 1e-5) if source_order is not None else (split_order * 1e-5)
        return {"rect": item.get("sort_rect") or item["source_rect"], "sub": sub, "item": item}

    _is_wide_spread = img_h > 0 and (img_w / img_h) >= 1.25
    crops = [entry["item"] for entry in reading_sequence([_order_entry(item) for item in crops], gray, _is_wide_spread)]
    for i, item in enumerate(crops):
        item["region_id"] = i + 1

    _SHEET_GAP = 10

    n_crops = len(crops)
    max_height = max((c["crop"].shape[0] for c in crops), default=1)

    output_regions = _build_output_regions(crops, image_path, mask_artifact_dir, n_crops, _SHEET_GAP)

    # 영역 참조(region_ref): 번호가 아니라 TG 집합·가이드 id로 번역/수동값/화자를 영역에 붙이기 위한 덧붙임 필드.
    # 기존 키(region_id, type, 좌표 등)는 바꾸지 않는다.
    for region_data, annotated in zip(output_regions, annotate_regions(output_regions)):
        for key in ("region_origin", "region_ref", "region_instance_ref", "region_ref_weak", "region_ref_collision"):
            if key in annotated:
                region_data[key] = annotated[key]

    # 지우기 보정을 OCR crop에 합친다. 영역 참조가 붙은 뒤라야 R 지정 기록을 처리 인스턴스로 찾을 수 있다.
    custom_ocr_report = _attach_custom_masks_to_ocr(image, crops, output_regions, custom_shapes)
    if custom_ocr_report and custom_ocr_report["ocr_regions"]:
        sheet_x = 0
        for i, (item, region_data) in enumerate(zip(crops, output_regions)):
            h, w = item["crop"].shape[:2]
            region_data["sheet_rect"] = [sheet_x, 0, w, h]
            sheet_x += w + (_SHEET_GAP if i < n_crops - 1 else 0)
        max_height = max((c["crop"].shape[0] for c in crops), default=1)
    if custom_mask_report is not None and custom_ocr_report is not None:
        custom_mask_report.update(custom_ocr_report)

    # 살아남은 Split 형제(2개 이상)는 OCR 시트에서 안 잘린 통합 이미지 1장으로 묶고 면적 비율·위치 메타를 붙인다.
    _prepare_split_ocr_groups(image, crops, output_regions, split_parent_masks, suppressed_split_parents)
    max_height = max((c["crop"].shape[0] for c in crops), default=1)

    idx_total_w, idx_total_h = _write_dialogue_indexed_sheet(
        crops, output_regions, indexed_label_gutter, max_height, n_crops, _SHEET_GAP, indexed_output_sheet_path,
    )
    _overlay_final_unboxed_regions(image, output_vis_path, output_regions, groups)

    output_data = {
        "image": image_path,
        "clusters": clusters_json,
        "analysis_status": "complete",
        "region_suppression_version": 1,
        "ocr_region_count": len(output_regions),
        "sheet_size": [int(idx_total_w), int(idx_total_h)],
        "bubble_protect_pad": bubble_protect_pad,
        "bubble_mask_erode": scaled_bubble_mask_erode,
        "bubble_mask_erode_base": bubble_mask_erode,
        "manual_guidance_report": manual_guidance_report,
        "reused_unboxed_inpaint": reused_unboxed_inpaint,
        "regions": output_regions,
    }
    if custom_mask_report is not None:
        output_data["custom_masks_applied"] = custom_mask_report
    with open(output_json_path, "w", encoding="utf-8") as f:
        json.dump(storage_json(Path(f.name), output_data), f, ensure_ascii=False, indent=2)

    return output_data


def main() -> None:
    import argparse
    try:
        from pipeline.logging_setup import configure_logging
    except ImportError:  # 저장소 루트가 sys.path에 없이 파일 경로로 직접 실행한 경우
        from logging_setup import configure_logging
    configure_logging()
    parser = argparse.ArgumentParser(description="만화 대사 추출 — Bubble Detect + LaMa + OCR Sheet 생성")
    parser.add_argument("image_path", help="원본 이미지 경로")
    parser.add_argument("clusters_json", help="text_groups JSON 경로")
    parser.add_argument("output_masked_path", help="마스킹 이미지 출력 경로")
    parser.add_argument("output_json_path", help="regions JSON 출력 경로")
    parser.add_argument("indexed_output_sheet_path", help="indexed OCR sheet 이미지 출력 경로")
    parser.add_argument("--output-vis-path", default=None, help="bubble vis 이미지 출력 경로 (선택)")
    parser.add_argument("--force-standard", action="store_true", help="표지도 기존 CV/TG/영역 분석으로 처리")
    parser.add_argument("--force-cover", action="store_true", help="표지로 지정된 페이지: OCR 없이 이미지 생성 대상으로 넘김")
    args = parser.parse_args()

    result = build_dialogue_sheet(
        image_path=args.image_path,
        clusters_json=args.clusters_json,
        output_masked_path=args.output_masked_path,
        output_json_path=args.output_json_path,
        indexed_output_sheet_path=args.indexed_output_sheet_path,
        output_vis_path=args.output_vis_path,
        force_standard=args.force_standard,
        force_cover=args.force_cover,
    )
    n = len(result.get("regions", []))
    print(f"✅ 대사 추출 완료: {n}개 region → {args.output_json_path}")


if __name__ == "__main__":
    main()
