# 수동 Bubble guidance가 Step 3 region 후보로 반영되는지 검증한다.

import cv2
import pytest
import numpy as np
from PIL import Image

from pipeline.dialogue_extractor import (
    _apply_manual_ubox_lama,
    _apply_manual_unboxed_overrides,
    build_dialogue_sheet,
    _dedupe_dialogue_crops,
    _invalidate_containing_bubbles,
    _invalidate_regions_replaced_by_manual_edge,
    _invalidate_regions_replaced_by_manual_overrides,
    _invalidate_suppressed_regions,
    _manual_bubble_regions,
    _manual_edge_barrier_regions,
    _padded_context_rect,
    _manual_ubox_text_mask,
    _manual_seed_anchor_ids_from_result,
    _manual_seed_bright_component,
    _manual_seed_bubble_regions,
    _manual_seed_direct_flood,
    _manual_unboxed_crops,
    _mask_for_bubble_erasure,
    _overlay_final_unboxed_regions,
    _select_unboxed_inpaint_mask,
    _seed_point,
    _snap_manual_line_to_defects,
    _split_mask_by_projection_neck,
    _split_manual_seed_regions,
)


def test_manual_bubble_region_collects_overlapping_tg_ids():
    groups = [
        {"text_group_id": 1, "fallback_rect": [20, 20, 20, 20]},
        {"text_group_id": 2, "fallback_rect": [120, 20, 20, 20]},
    ]
    manual = [{"type": "bubble", "bubble_rect": [10, 10, 60, 60]}]

    regions = _manual_bubble_regions(manual, groups)

    assert regions[0]["method"] == "manual_bubble_guide"
    assert regions[0]["anchor_ids"] == [1]
    assert regions[0]["region_type_guess"] == "bubble"


def test_manual_edge_region_is_clipped_to_user_box(monkeypatch):
    image = np.full((120, 180, 3), 245, dtype=np.uint8)
    groups = [{"text_group_id": 9, "fallback_rect": [62, 35, 28, 42], "text": "ありました"}]
    leaked_mask = np.zeros((120, 180), dtype=np.uint8)
    leaked_mask[25:95, 55:160] = 255
    walls = [
        {"box_id": "edge_box_1", "line": [[50, 25], [100, 25]]},
        {"box_id": "edge_box_1", "line": [[100, 25], [100, 95]]},
        {"box_id": "edge_box_1", "line": [[100, 95], [50, 95]]},
        {"box_id": "edge_box_1", "line": [[50, 95], [50, 25]]},
    ]

    def fake_rescue(*args, **kwargs):
        return {
            "success": True,
            "seed": [70, 55],
            "rescue_rect": [55, 25, 105, 70],
            "mask": leaked_mask,
            "score": {"mask_page_ratio": 0.2, "rect_anchor_ratio": 5.0, "rank_score": 1.0},
            "best_label": "fake",
        }

    monkeypatch.setattr("pipeline.edge_barrier_flood_rescue.run_edge_barrier_rescue_auto", fake_rescue)

    regions = _manual_edge_barrier_regions(image, groups, walls)

    assert len(regions) == 1
    assert regions[0]["bubble_rect"] == [55, 25, 45, 70]
    assert np.count_nonzero(regions[0]["mask"][:, 100:] > 0) == 0
    assert regions[0]["anchor_ids"] == [9]


def test_manual_edge_region_uses_box_when_rescue_fails(monkeypatch):
    image = np.full((120, 180, 3), 245, dtype=np.uint8)
    groups = [{"text_group_id": 9, "fallback_rect": [62, 35, 28, 42], "text": "すみません"}]
    diagnostics = []
    walls = [
        {"box_id": "edge_box_1", "line": [[50, 25], [100, 25]]},
        {"box_id": "edge_box_1", "line": [[100, 25], [100, 95]]},
        {"box_id": "edge_box_1", "line": [[100, 95], [50, 95]]},
        {"box_id": "edge_box_1", "line": [[50, 95], [50, 25]]},
    ]

    def fake_rescue(*args, **kwargs):
        return {
            "success": False,
            "reason": "edge_barrier_no_safe_mask",
            "mask": np.zeros((120, 180), dtype=np.uint8),
            "score": {},
            "rescue_rect": [0, 0, 0, 0],
        }

    monkeypatch.setattr("pipeline.edge_barrier_flood_rescue.run_edge_barrier_rescue_auto", fake_rescue)

    regions = _manual_edge_barrier_regions(image, groups, walls, diagnostics=diagnostics)

    assert len(regions) == 1
    assert regions[0]["bubble_rect"] == [50, 25, 50, 70]
    assert np.count_nonzero(regions[0]["mask"][25:95, 50:100] > 0) == 3500
    assert regions[0]["anchor_ids"] == [9]
    assert "manual_edge_box_fallback=edge_barrier_no_safe_mask" in regions[0]["quality_flags"]
    assert diagnostics == [{
        "box_index": 1,
        "box_id": "edge_box_1",
        "ok": True,
        "reason": "edge_barrier_no_safe_mask",
        "rect": [50, 25, 50, 70],
        "region_rect": [50, 25, 50, 70],
        "anchor_ids": [9],
        "used_box_fallback": True,
        "region_id": 11001,
        "wall_count": 4,
    }]


def _box_walls(x, y, w, h):
    return [
        {"box_id": "edge_box_1", "line": [[x, y], [x + w, y]]},
        {"box_id": "edge_box_1", "line": [[x + w, y], [x + w, y + h]]},
        {"box_id": "edge_box_1", "line": [[x + w, y + h], [x, y + h]]},
        {"box_id": "edge_box_1", "line": [[x, y + h], [x, y]]},
    ]


def test_manual_edge_region_fills_box_without_matching_tg():
    # TG가 없어도 박스 안을 채운다. 막힌 곳이 없는 평평한 바탕이면 박스 전체가 된다.
    image = np.full((120, 180, 3), 245, dtype=np.uint8)
    groups = [{"text_group_id": 2, "fallback_rect": [130, 10, 20, 20], "text": "別"}]
    diagnostics = []

    regions = _manual_edge_barrier_regions(image, groups, _box_walls(50, 25, 50, 70), diagnostics=diagnostics)

    assert len(regions) == 1
    bx, by, bw, bh = regions[0]["bubble_rect"]
    assert bx >= 50 and by >= 25 and bx + bw <= 100 and by + bh <= 95 and bw >= 44 and bh >= 64  # 벽 두께만큼만 안쪽
    assert regions[0]["anchor_ids"] == []
    assert diagnostics[0]["used_box_fallback"] is False
    assert not any(flag.startswith("manual_edge_box_fallback") for flag in regions[0]["quality_flags"])


def test_manual_edge_without_tg_follows_bubble_outline_on_hatching():
    # 빗금 바탕 위 타원 말풍선을 TG 없이 박스로만 감싸도 박스 사각형이 아니라 말풍선 모양을 찾는다.
    image = np.full((240, 240, 3), 255, dtype=np.uint8)
    for k in range(-240, 480, 8):
        cv2.line(image, (k, 0), (k + 240, 240), (0, 0, 0), 2)
    cv2.ellipse(image, (120, 120), (60, 90), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(image, (120, 120), (60, 90), 0, 0, 360, (0, 0, 0), 3)
    cv2.putText(image, "AB", (95, 125), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 3)
    diagnostics = []

    regions = _manual_edge_barrier_regions(image, [], _box_walls(50, 20, 140, 200), diagnostics=diagnostics)

    assert diagnostics[0]["used_box_fallback"] is False
    mask = regions[0]["mask"]
    assert mask[120, 120] > 0 and mask[125, 110] > 0  # 말풍선 가운데와 글자 자리
    assert mask[25, 55] == 0 and mask[215, 185] == 0  # 박스 모서리의 빗금은 들어가지 않는다
    box_area = 140 * 200
    assert 0.5 < np.count_nonzero(mask) / box_area < 0.65  # 타원 넓이 비율(약 0.6)


def test_non_overlapping_manual_edge_boxes_are_reported_independently(monkeypatch):
    image = np.full((120, 220, 3), 245, dtype=np.uint8)
    groups = [
        {"text_group_id": 1, "fallback_rect": [22, 25, 20, 30], "text": "左"},
        {"text_group_id": 2, "fallback_rect": [142, 25, 20, 30], "text": "右"},
    ]
    calls = []
    walls = [
        {"box_id": "edge_box_left", "line": [[10, 10], [70, 10]]},
        {"box_id": "edge_box_left", "line": [[70, 10], [70, 80]]},
        {"box_id": "edge_box_left", "line": [[70, 80], [10, 80]]},
        {"box_id": "edge_box_left", "line": [[10, 80], [10, 10]]},
        {"box_id": "edge_box_right", "line": [[130, 10], [190, 10]]},
        {"box_id": "edge_box_right", "line": [[190, 10], [190, 80]]},
        {"box_id": "edge_box_right", "line": [[190, 80], [130, 80]]},
        {"box_id": "edge_box_right", "line": [[130, 80], [130, 10]]},
    ]

    def fake_rescue(_image, target_groups, source_rect, virtual_walls=None, **kwargs):
        calls.append({
            "target_ids": [item["text_group_id"] for item in target_groups],
            "source_rect": source_rect,
            "box_ids": sorted({item.get("box_id") for item in virtual_walls or []}),
        })
        return {
            "success": False,
            "reason": "edge_barrier_no_safe_mask",
            "mask": np.zeros((120, 220), dtype=np.uint8),
            "score": {},
            "rescue_rect": [0, 0, 0, 0],
        }

    monkeypatch.setattr("pipeline.edge_barrier_flood_rescue.run_edge_barrier_rescue_auto", fake_rescue)

    regions = _manual_edge_barrier_regions(image, groups, walls)

    assert [item["anchor_ids"] for item in regions] == [[1], [2]]
    assert calls == [
        {"target_ids": [1], "source_rect": [10, 10, 60, 70], "box_ids": ["edge_box_left"]},
        {"target_ids": [2], "source_rect": [130, 10, 60, 70], "box_ids": ["edge_box_right"]},
    ]


def test_manual_bubble_is_kept_when_it_contains_auto_bubble():
    manual = {"is_valid": True, "method": "manual_bubble_guide", "bubble_rect": [0, 0, 100, 100]}
    auto = {"is_valid": True, "method": "edge_barrier_rescue", "bubble_rect": [20, 20, 20, 20]}
    regions = [manual, auto]

    _invalidate_containing_bubbles(regions)

    assert manual["is_valid"] is True
    assert auto["is_valid"] is False


def test_suppressed_region_invalidates_matching_auto_region():
    auto = {
        "is_valid": True,
        "method": "edge_barrier_rescue",
        "region_id": 12,
        "bubble_rect": [20, 20, 80, 120],
    }
    unrelated = {
        "is_valid": True,
        "method": "flood",
        "region_id": 13,
        "bubble_rect": [200, 20, 80, 120],
    }

    _invalidate_suppressed_regions([auto, unrelated], [{"source_region_id": 12, "rect": [20, 20, 80, 120]}])

    assert auto["is_valid"] is False
    assert unrelated["is_valid"] is True
    assert "manual_region_suppressed" in auto["quality_flags"]


def test_suppressed_region_does_not_invalidate_manual_region():
    manual = {
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "region_id": 12,
        "bubble_rect": [20, 20, 80, 120],
    }

    _invalidate_suppressed_regions([manual], [{"source_region_id": 12, "rect": [20, 20, 80, 120]}])

    assert manual["is_valid"] is True


def test_anchorless_child_does_not_invalidate_anchored_parent_bubble():
    anchored = {"is_valid": True, "method": "flood", "anchor_ids": [5, 7], "bubble_rect": [140, 904, 690, 365]}
    orphan = {"is_valid": True, "method": "flood", "anchor_ids": [], "bubble_rect": [700, 1056, 99, 120]}
    regions = [anchored, orphan]

    _invalidate_containing_bubbles(regions)

    assert anchored["is_valid"] is True
    assert orphan["is_valid"] is False


def test_complex_unboxed_lama_uses_tg_rect_mask_without_extra_dilate():
    text_mask = np.zeros((80, 40), dtype=np.uint8)
    text_mask[10:25, 10:20] = 255
    candidate = {
        "text_mask": text_mask,
        "lane_mask": np.full((80, 40), 255, dtype=np.uint8),
        "roi": np.full((80, 40, 3), 255, dtype=np.uint8),
        "roi_rect": [100, 200, 40, 80],
        "tg_rect": [110, 215, 20, 45],
        "background_class": "mixed_line_art",
        "recommended_inpaint_engine": "lama",
    }

    selected, meta = _select_unboxed_inpaint_mask(candidate)

    assert meta["mask_strategy"] == "tg_rect_lama"
    assert meta["extra_dilate"] == 0
    assert selected[15, 12] == 255
    assert selected[58, 28] == 255
    assert selected[5, 5] == 0


def test_complex_unboxed_with_visible_text_uses_ubox_style_stroke_mask():
    # 검은 그림 위 흰 글자: 사각형 전체가 아니라 글자 획(+확장)만 지운다.
    roi = np.zeros((120, 60, 3), dtype=np.uint8)
    cv2.rectangle(roi, (26, 30), (32, 80), (255, 255, 255), -1)
    candidate = {
        "text_mask": np.zeros((120, 60), dtype=np.uint8),
        "lane_mask": np.full((120, 60), 255, dtype=np.uint8),
        "roi": roi,
        "roi_rect": [100, 200, 60, 120],
        "tg_rect": [120, 225, 20, 60],
        "background_class": "dark_bg",
        "recommended_inpaint_engine": "lama",
    }

    selected, meta = _select_unboxed_inpaint_mask(candidate)

    assert meta["mask_strategy"] == "ubox_style_stroke_lama"
    assert selected[55, 29] == 255  # 글자 획
    assert selected[55, 36] == 255  # 확장으로 덮인 외곽
    assert selected[30, 15] == 0    # 사각형 안이지만 글자에서 먼 배경은 남긴다


def test_furigana_pass_uses_rect_plus_furigana_lama_mask():
    text_mask = np.zeros((80, 50), dtype=np.uint8)
    text_mask[10:25, 10:20] = 255
    text_mask[30:45, 35:40] = 255
    candidate = {
        "text_mask": text_mask,
        "lane_mask": np.full((80, 50), 255, dtype=np.uint8),
        "roi": np.full((80, 50, 3), 255, dtype=np.uint8),
        "roi_rect": [100, 200, 50, 80],
        "tg_rect": [110, 210, 18, 45],
        "background_class": "white_flat",
        "recommended_inpaint_engine": "telea",
        "furigana_added_pixels": 40,
    }

    selected, meta = _select_unboxed_inpaint_mask(candidate)

    assert meta["mask_strategy"] == "tg_rect_plus_furigana_lama"
    assert meta["recommended_inpaint_engine_override"] == "lama"
    assert selected[20, 12] == 255
    assert selected[35, 37] == 255
    assert selected[5, 5] == 0


def test_manual_edge_walls_do_not_leak_into_auto_detector(tmp_path, monkeypatch):
    image_path = tmp_path / "page.jpg"
    clusters_path = tmp_path / "groups.json"
    masked_path = tmp_path / "masked.jpg"
    regions_path = tmp_path / "regions.json"
    sheet_path = tmp_path / "sheet.jpg"
    vis_path = tmp_path / "vis.jpg"
    cv2.imwrite(str(image_path), np.full((80, 80, 3), 255, dtype=np.uint8))
    clusters_path.write_text("[]", encoding="utf-8")
    captured = {}

    def fake_build_ocr_region_sheet(*args, manual_virtual_walls=None, **kwargs):
        captured["manual_virtual_walls"] = manual_virtual_walls
        return {"regions": []}

    monkeypatch.setattr("pipeline.dialogue_extractor.build_ocr_region_sheet", fake_build_ocr_region_sheet)
    monkeypatch.setattr("pipeline.dialogue_extractor._manual_edge_barrier_regions", lambda *args, **kwargs: [])

    build_dialogue_sheet(
        str(image_path),
        str(clusters_path),
        str(masked_path),
        str(regions_path),
        str(sheet_path),
        str(vis_path),
        manual_virtual_walls=[{"line": [[10, 10], [50, 10]], "box_id": "edge_box_1"}],
    )

    assert captured["manual_virtual_walls"] == []


def test_manual_ubox_region_becomes_unboxed_crop():
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    groups = [{"text_group_id": 7, "fallback_rect": [25, 25, 20, 20], "text": "あ"}]
    manual = [{"type": "unboxed", "unboxed_rect": [20, 20, 50, 40]}]

    crops = _manual_unboxed_crops(image, manual, groups, 120, 120)

    assert crops[0]["type"] == "unboxed"
    assert crops[0]["source_method"] == "manual_ubox_guide"
    assert crops[0]["source_region_type"] == "manual_ubox"
    assert crops[0]["anchor_ids"] == [7]
    assert crops[0]["source_rect"] == [20, 20, 50, 40]
    assert crops[0]["inpaint_skipped"] is False
    assert crops[0]["inpaint_engine_override"] is None

    forced = _manual_unboxed_crops(image, [{**manual[0], "inpaint_engine": "lama"}], groups, 120, 120)
    assert forced[0]["inpaint_engine_override"] == "lama"


def test_manual_ubox_text_mask_covers_full_manual_rect_for_furigana():
    image = np.full((90, 90, 3), 255, dtype=np.uint8)
    cv2.rectangle(image, (25, 25), (35, 55), (0, 0, 0), -1)
    cv2.rectangle(image, (70, 25), (78, 55), (0, 0, 0), -1)
    cv2.line(image, (58, 20), (58, 60), (215, 215, 215), 1)
    groups = [{"text_group_id": 7, "fallback_rect": [24, 24, 14, 34], "text": "あ"}]

    rect, mask = _manual_ubox_text_mask(image, [20, 20, 65, 45], groups)

    assert rect == [20, 20, 65, 45]
    assert mask is not None
    assert mask[10, 10] > 0
    assert mask[10, 38] > 0
    assert mask[10, 54] > 0


def test_padded_context_rect_expands_manual_ubox_outward():
    image = np.zeros((100, 120, 3), dtype=np.uint8)

    rect = _padded_context_rect([40, 30, 20, 10], image.shape, padding=12)

    assert rect == [28, 18, 44, 34]


def test_manual_ubox_lama_erases_bright_text_on_dark_background(monkeypatch):
    image = np.full((140, 140, 3), 20, dtype=np.uint8)
    cv2.rectangle(image, (70, 65), (80, 85), (245, 245, 245), -1)
    masked = image.copy()
    item = {
        "type": "unboxed",
        "source_rect": [66, 61, 22, 30],
        "erase_rect": [66, 61, 22, 30],
        "anchor_ids": [7],
        "quality_flags": ["manual_ubox"],
    }
    group_by_id = {7: {"text_group_id": 7, "fallback_rect": [68, 62, 16, 28], "text": "あ"}}
    captured = {}

    class FakeLama:
        def __call__(self, image_pil, mask_pil):
            roi = np.array(image_pil).copy()
            mask = np.array(mask_pil)
            captured["roi_shape"] = roi.shape[:2]
            captured["mask_shape"] = mask.shape
            roi[mask > 0] = [180, 180, 180]
            return Image.fromarray(roi)

    monkeypatch.setattr("pipeline.dialogue_extractor._get_lama", lambda: FakeLama())

    applied = _apply_manual_ubox_lama(image, masked, item, group_by_id)

    assert applied is True
    assert item["inpaint_skipped"] is False
    assert item["manual_inpaint_background_class"] == "dark_bg"
    assert item["manual_inpaint_engine"] == "lama"
    assert item["manual_mask_polarity"] == "bright"
    assert "manual_ubox_lama" in item["quality_flags"]
    assert item["inpaint_context_rect"] == [42, 37, 70, 78]
    assert item["inpaint_context_rect"][2] > item["erase_rect"][2]
    assert captured["roi_shape"] == captured["mask_shape"]
    assert (masked[75, 75] == [180, 180, 180]).all()
    assert (masked[12, 22] == [20, 20, 20]).all()


def test_manual_ubox_uses_lama_by_default_even_on_white_background(monkeypatch):
    image = np.full((140, 140, 3), 255, dtype=np.uint8)
    cv2.rectangle(image, (70, 65), (80, 85), (0, 0, 0), -1)
    masked = image.copy()
    item = {
        "type": "unboxed",
        "source_rect": [66, 61, 22, 30],
        "erase_rect": [66, 61, 22, 30],
        "anchor_ids": [7],
        "quality_flags": ["manual_ubox"],
    }
    group_by_id = {7: {"text_group_id": 7, "fallback_rect": [68, 62, 16, 28], "text": "あ"}}

    def fake_lama():
        def run(roi_pil, mask_pil):
            out = np.array(roi_pil).copy()
            out[np.array(mask_pil) > 0] = [210, 210, 210]
            return Image.fromarray(out)
        return run

    monkeypatch.setattr("pipeline.dialogue_extractor._get_lama", fake_lama)
    monkeypatch.setattr("pipeline.dialogue_extractor.cv2.inpaint", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Telea should not be used")))

    applied = _apply_manual_ubox_lama(image, masked, item, group_by_id)

    assert applied is True
    assert item["manual_inpaint_background_class"] == "white_flat"
    assert item["manual_inpaint_engine"] == "lama"
    assert item["inpaint_engine_source"] == "auto"
    assert (masked[75, 75] == [210, 210, 210]).all()


def test_manual_ubox_lama_override_beats_white_background_telea(monkeypatch):
    image = np.full((140, 140, 3), 255, dtype=np.uint8)
    cv2.rectangle(image, (70, 65), (80, 85), (0, 0, 0), -1)
    masked = image.copy()
    item = {
        "type": "unboxed",
        "source_rect": [66, 61, 22, 30],
        "erase_rect": [66, 61, 22, 30],
        "anchor_ids": [7],
        "quality_flags": ["manual_ubox"],
        "inpaint_engine_override": "lama",
    }
    group_by_id = {7: {"text_group_id": 7, "fallback_rect": [68, 62, 16, 28], "text": "あ"}}

    class FakeLama:
        def __call__(self, image_pil, mask_pil):
            arr = np.array(image_pil).copy()
            arr[np.array(mask_pil) > 0] = [200, 200, 200]
            return Image.fromarray(arr)

    monkeypatch.setattr("pipeline.dialogue_extractor.cv2.inpaint", lambda *a: (_ for _ in ()).throw(AssertionError("Telea should not be used")))
    monkeypatch.setattr("pipeline.dialogue_extractor._get_lama", lambda: FakeLama())

    assert _apply_manual_ubox_lama(image, masked, item, group_by_id) is True
    assert item["manual_inpaint_background_class"] == "white_flat"
    assert item["manual_inpaint_engine"] == "lama"
    assert (masked[75, 75] == [200, 200, 200]).all()


def test_manual_ubox_does_not_consolidate_with_adjacent_unboxed_crop():
    image = np.zeros((140, 140, 3), dtype=np.uint8)
    manual = {
        "type": "unboxed",
        "source_rect": [20, 20, 40, 40],
        "erase_rect": [20, 20, 40, 40],
        "crop": image[20:60, 20:60].copy(),
        "anchor_ids": [1],
        "consolidated_text_group": {"text_group_ids": [1], "text": "あ", "lines": [], "tight_rect": [20, 20, 40, 40]},
        "source_method": "manual_ubox_guide",
        "source_region_type": "manual_ubox",
        "quality_flags": ["manual_ubox"],
        "review_tags": ["manual_ubox"],
    }
    auto = {
        "type": "unboxed",
        "source_rect": [64, 22, 35, 38],
        "erase_rect": [64, 22, 35, 38],
        "crop": image[22:60, 64:99].copy(),
        "anchor_ids": [2],
        "consolidated_text_group": {"text_group_ids": [2], "text": "い", "lines": [], "tight_rect": [64, 22, 35, 38]},
        "source_method": "bbox_fallback",
        "source_region_type": "bbox_fallback",
        "quality_flags": [],
        "review_tags": [],
    }

    crops = _apply_manual_unboxed_overrides(image, [manual, auto], 140, 140)

    assert len(crops) == 2
    assert [item["source_rect"] for item in crops] == [[20, 20, 40, 40], [64, 22, 35, 38]]


def test_manual_ubox_replaces_fully_overlapped_unboxed_crop():
    image = np.zeros((160, 160, 3), dtype=np.uint8)
    manual = {
        "type": "unboxed",
        "source_rect": [20, 20, 100, 100],
        "erase_rect": [20, 20, 100, 100],
        "crop": image[20:120, 20:120].copy(),
        "anchor_ids": [1, 2],
        "consolidated_text_group": {"text_group_ids": [1, 2], "text": "あい", "lines": [], "tight_rect": [20, 20, 100, 100]},
        "source_method": "manual_ubox_guide",
        "source_region_type": "manual_ubox",
        "quality_flags": ["manual_ubox"],
        "review_tags": ["manual_ubox"],
    }
    auto = {
        "type": "unboxed",
        "source_rect": [42, 44, 30, 36],
        "erase_rect": [42, 44, 30, 36],
        "crop": image[44:80, 42:72].copy(),
        "anchor_ids": [1],
        "consolidated_text_group": {"text_group_ids": [1], "text": "あ", "lines": [], "tight_rect": [42, 44, 30, 36]},
        "source_method": "bbox_fallback",
        "source_region_type": "bbox_fallback",
        "quality_flags": [],
        "review_tags": [],
    }

    crops = _apply_manual_unboxed_overrides(image, [manual, auto], 160, 160)

    assert len(crops) == 1
    assert crops[0]["source_rect"] == [20, 20, 100, 100]
    assert crops[0]["anchor_ids"] == [1, 2]
    assert "manual_ubox_replaced_overlapped_u" in crops[0]["quality_flags"]


def test_manual_ubox_does_not_consolidate_with_distant_unboxed_crop():
    image = np.zeros((200, 200, 3), dtype=np.uint8)
    manual = {
        "type": "unboxed",
        "source_rect": [10, 10, 20, 20],
        "erase_rect": [10, 10, 20, 20],
        "crop": image[10:30, 10:30].copy(),
        "anchor_ids": [1],
        "consolidated_text_group": {"text_group_ids": [1], "text": "あ", "lines": [], "tight_rect": [10, 10, 20, 20]},
        "source_method": "manual_ubox_guide",
        "source_region_type": "manual_ubox",
        "quality_flags": ["manual_ubox"],
        "review_tags": ["manual_ubox"],
    }
    distant = {
        "type": "unboxed",
        "source_rect": [120, 120, 20, 20],
        "erase_rect": [120, 120, 20, 20],
        "crop": image[120:140, 120:140].copy(),
        "anchor_ids": [2],
        "consolidated_text_group": {"text_group_ids": [2], "text": "い", "lines": [], "tight_rect": [120, 120, 20, 20]},
        "source_method": "bbox_fallback",
        "source_region_type": "bbox_fallback",
        "quality_flags": [],
        "review_tags": [],
    }

    crops = _apply_manual_unboxed_overrides(image, [manual, distant], 200, 200)

    assert len(crops) == 2


def test_manual_bubble_seed_replaces_region_containing_seed():
    manual = {"is_valid": True, "method": "manual_bubble_seed_rescue", "anchor_ids": [], "seed_points": [[30, 30]]}
    auto = {"is_valid": True, "method": "edge_barrier_rescue", "anchor_ids": [1], "bubble_rect": [10, 10, 50, 50]}
    regions = [manual, auto]

    _invalidate_regions_replaced_by_manual_edge(regions)

    assert manual["is_valid"] is True
    assert auto["is_valid"] is False
    assert "replaced_by_manual_rescue" in auto["quality_flags"]


def test_manual_bubble_seed_regions_do_not_invalidate_each_other():
    left = {
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "anchor_ids": [1, 2],
        "seed_points": [[35, 50]],
        "bubble_rect": [10, 10, 60, 90],
    }
    right = {
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "anchor_ids": [1, 2],
        "seed_points": [[135, 50]],
        "bubble_rect": [110, 10, 60, 90],
    }
    auto = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [1],
        "bubble_rect": [12, 12, 55, 85],
        "quality_flags": [],
    }
    regions = [left, right, auto]

    _invalidate_regions_replaced_by_manual_edge(regions)

    assert left["is_valid"] is True
    assert right["is_valid"] is True
    assert auto["is_valid"] is False


def test_manual_edge_replaces_overlapped_auto_split_children():
    manual = {
        "is_valid": True,
        "method": "manual_edge_barrier_rescue",
        "anchor_ids": [],
        "bubble_rect": [10, 10, 120, 120],
        "quality_flags": [],
    }
    split_child = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [],
        "bubble_rect": [20, 20, 40, 50],
        "split_parent_rect": [15, 15, 100, 100],
        "quality_flags": ["auto_split_child"],
    }
    distant = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [],
        "bubble_rect": [180, 20, 40, 50],
        "quality_flags": [],
    }

    _invalidate_regions_replaced_by_manual_edge([manual, split_child, distant])

    assert split_child["is_valid"] is False
    assert "replaced_by_manual_rescue" in split_child["quality_flags"]
    assert distant["is_valid"] is True


def test_manual_edge_with_empty_seed_points_does_not_crash():
    manual = {
        "is_valid": True,
        "method": "manual_edge_barrier_rescue",
        "anchor_ids": [],
        "seed_points": [],
        "bubble_rect": [10, 10, 120, 120],
        "quality_flags": [],
    }
    distant = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [],
        "bubble_rect": [180, 20, 40, 50],
        "quality_flags": [],
    }

    _invalidate_regions_replaced_by_manual_edge([manual, distant])

    assert manual["is_valid"] is True
    assert distant["is_valid"] is True


def test_split_child_uses_parent_mask_for_bubble_erasure():
    parent = np.zeros((80, 100), dtype=np.uint8)
    parent[10:70, 10:90] = 255
    child = np.zeros_like(parent)
    child[10:70, 10:48] = 255
    region = {
        "method": "manual_edge_barrier_rescue",
        "split_parent_rect": [10, 10, 80, 60],
        "split_parent_mask": parent,
    }

    erasure_mask = _mask_for_bubble_erasure(region, child)

    assert erasure_mask[40, 75] == 255
    assert erasure_mask[40, 25] == 255


def test_suppressed_split_sibling_does_not_get_erased_by_parent_mask():
    """split된 말풍선 중 한쪽 형제를 Region 삭제하면 살아남은 형제가 부모 전체 마스크로 삭제된 형제까지 지우면 안 된다."""
    from pipeline.dialogue_extractor import _build_bubble_crops

    image = np.full((80, 120, 3), 255, dtype=np.uint8)
    image[25:55, 75:95] = 0  # 삭제된 오른쪽 형제(s0)의 글자
    image[25:55, 20:40] = 0  # 살아남은 왼쪽 형제(s1)의 글자
    masked_image = image.copy()

    parent = np.zeros((80, 120), dtype=np.uint8)
    parent[10:70, 10:110] = 255
    child_s1 = np.zeros_like(parent)
    child_s1[10:70, 10:55] = 255

    surviving = {
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "bubble_rect": [10, 10, 45, 60],
        "mask": child_s1,
        "split_parent_rect": [10, 10, 100, 60],
        "split_parent_mask": parent,
        "split_order": 1,
        "anchor_ids": [],
    }
    bubble_base_mask = np.zeros((80, 120), dtype=np.uint8)
    split_parent_masks = {}

    _build_bubble_crops(
        image,
        masked_image,
        [],
        [surviving],
        bubble_base_mask,
        split_parent_masks,
        suppressed_split_parents={(10, 10, 100, 60)},
    )

    assert bubble_base_mask[40, 30] == 255  # 살아남은 형제(s1)는 마스킹됨
    assert bubble_base_mask[40, 85] == 0    # 삭제된 형제(s0) 자리는 마스킹되지 않고 원본 유지
    assert (10, 10, 100, 60) not in split_parent_masks


def test_ellipsis_dots_only_bubble_marks_preserve_original_and_skips_masking():
    """말줄임표 점(…………)만 있는 split 형제는 자동으로 preserve_original=True가 되고 마스킹에서 제외된다."""
    from pipeline.bubble_text_filters import is_ellipsis_dots_only_bubble
    from pipeline.dialogue_extractor import _build_bubble_crops

    image = np.full((260, 260, 3), 255, dtype=np.uint8)
    # 오른쪽 형제(s0): 세로로 6개의 둥근 점(5x5)만 그림
    for idx in range(6):
        cv2.circle(image, (185, 55 + idx * 20), 2, (0, 0, 0), -1)
    # 왼쪽 형제(s1): 점 3개 + 큰 글자 획(20x20)
    for idx in range(3):
        cv2.circle(image, (75, 55 + idx * 20), 2, (0, 0, 0), -1)
    cv2.rectangle(image, (65, 130), (85, 152), (0, 0, 0), 2)

    parent = np.zeros((260, 260), dtype=np.uint8)
    parent[20:220, 30:230] = 255
    mask_s0 = np.zeros_like(parent)
    mask_s0[20:220, 135:230] = 255
    mask_s1 = np.zeros_like(parent)
    mask_s1[20:220, 30:125] = 255

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    assert is_ellipsis_dots_only_bubble(gray, mask_s0) is True
    assert is_ellipsis_dots_only_bubble(gray, mask_s1) is False

    r_s0 = {
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "bubble_rect": [135, 20, 95, 200],
        "mask": mask_s0,
        "split_parent_rect": [30, 20, 200, 200],
        "split_parent_mask": parent,
        "split_order": 0,
        "anchor_ids": [],
    }
    r_s1 = {
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "bubble_rect": [30, 20, 95, 200],
        "mask": mask_s1,
        "split_parent_rect": [30, 20, 200, 200],
        "split_parent_mask": parent,
        "split_order": 1,
        "anchor_ids": [],
    }
    bubble_base_mask = np.zeros((260, 260), dtype=np.uint8)
    split_parent_masks = {}
    crops, _ = _build_bubble_crops(image, image.copy(), [], [r_s0, r_s1], bubble_base_mask, split_parent_masks)

    assert crops[0].get("preserve_original") is True
    assert crops[0].get("preserve_original_reason") == "ellipsis_dots_only"
    assert not crops[1].get("preserve_original")
    # s0(원본 유지)는 마스킹되지 않고, s1만 마스킹된다
    assert bubble_base_mask[100, 185] == 0
    assert bubble_base_mask[140, 75] == 255


def test_step4_skips_llm_for_preserve_original_regions_and_marks_symbol_only_outputs(tmp_path, monkeypatch):
    """Step 4는 preserve_original=True 영역은 LLM 호출을 건너뛰고, LLM이 순수 기호만 반환한 영역도 preserve_original=True로 표시한다."""
    import json
    import pipeline.gemini_ocr_translate_v5 as ocr
    import pipeline.render_text_overlay as rto

    sheet_img = np.full((120, 320, 3), 255, dtype=np.uint8)
    sheet_img_path = tmp_path / "p1_indexed_sheet.jpg"
    cv2.imwrite(str(sheet_img_path), sheet_img)
    regions_path = tmp_path / "p1_regions.json"
    regions_path.write_text(json.dumps({
        "regions": [
            {
                "region_id": 1,
                "type": "bubble",
                "processing_basis": "boundary_based",
                "bubble_rect": [10, 10, 60, 80],
                "indexed_sheet_rect": [0, 0, 100, 100],
                "anchor_ids": [],
                "preserve_original": True,
                "preserve_original_reason": "ellipsis_dots_only",
            },
            {
                "region_id": 2,
                "type": "bubble",
                "processing_basis": "boundary_based",
                "bubble_rect": [100, 10, 60, 80],
                "indexed_sheet_rect": [110, 0, 100, 100],
                "anchor_ids": [1],
            },
            {
                "region_id": 3,
                "type": "bubble",
                "processing_basis": "boundary_based",
                "bubble_rect": [180, 10, 60, 80],
                "indexed_sheet_rect": [220, 0, 100, 100],
                "anchor_ids": [2],
            },
        ],
    }), encoding="utf-8")
    cv_path = tmp_path / "p1_text_groups.json"
    cv_path.write_text(json.dumps([
        {"cluster_id": 1, "text": "！？", "bounding_rect": [105, 15, 30, 50], "lines": []},
        {"cluster_id": 2, "text": "うーん", "bounding_rect": [185, 15, 30, 50], "lines": []},
    ]), encoding="utf-8")
    out_integrated = tmp_path / "p1_integrated.json"

    called_images = []
    def fake_run(image_paths, prompt, temperature, **_kw):
        called_images.extend(image_paths)
        return {
            "regions": [
                {"region_id": 2, "ocr_text": "！？", "text_translated": "!?"},
                {"region_id": 3, "ocr_text": "うーん", "text_translated": "으음"},
            ]
        }, 0.1

    monkeypatch.setattr(ocr, "_run_model_json", fake_run)
    res = ocr._process_sheet_ocr(
        str(sheet_img_path), str(regions_path), str(cv_path), str(out_integrated)
    )
    assert res["success"] is True
    assert len(called_images) == 1
    # R1(preserve_original)이 빠졌으므로 원본 시트가 아니라 chunk 시트를 잘라 보냈다
    assert called_images[0] != str(sheet_img_path)

    integ = json.loads(out_integrated.read_text(encoding="utf-8"))
    by_rid = {c["source_region_id"]: c for c in integ["clusters"]}
    assert by_rid[1]["preserve_original"] is True
    assert by_rid[1]["preserve_original_reason"] == "ellipsis_dots_only"
    assert by_rid[2]["preserve_original"] is True
    assert by_rid[2]["preserve_original_reason"] == "symbol_only_text"
    assert not by_rid[3].get("preserve_original")
    # Step 5에서도 기존 순수 기호 클러스터를 원본 보존 대상으로 판정한다
    assert rto._should_preserve_original_cluster({"text": "…………", "text_translated": "…………"}) is True
    assert rto._should_preserve_original_cluster({"text": "……う", "text_translated": "……으"}) is False


def test_edge_erasure_mask_closes_small_internal_gap():
    mask = np.zeros((120, 120), dtype=np.uint8)
    mask[20:100, 20:100] = 255
    mask[20:100, 58:62] = 0
    region = {"method": "manual_edge_barrier_rescue"}

    erasure_mask = _mask_for_bubble_erasure(region, mask)

    assert erasure_mask[60, 60] == 255


def test_manual_edge_does_not_replace_other_manual_guides_by_overlap():
    edge = {
        "is_valid": True,
        "method": "manual_edge_barrier_rescue",
        "anchor_ids": [],
        "bubble_rect": [10, 10, 120, 120],
    }
    manual_bubble = {
        "is_valid": True,
        "method": "manual_bubble_guide",
        "anchor_ids": [],
        "bubble_rect": [20, 20, 40, 50],
        "quality_flags": [],
    }

    _invalidate_regions_replaced_by_manual_edge([edge, manual_bubble])

    assert manual_bubble["is_valid"] is True


def test_manual_ubox_override_invalidates_overlapped_auto_bubble():
    auto = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [1],
        "bubble_rect": [20, 20, 80, 100],
        "quality_flags": [],
    }

    _invalidate_regions_replaced_by_manual_overrides(
        [auto],
        [{"type": "unboxed", "unboxed_rect": [15, 15, 90, 110]}],
        [],
    )

    assert auto["is_valid"] is False
    assert "manual_unboxed_override" in auto["quality_flags"]


def test_manual_edge_box_alone_does_not_invalidate_auto_split_parent():
    split_child = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [],
        "bubble_rect": [30, 30, 30, 40],
        "split_parent_rect": [20, 20, 90, 100],
        "quality_flags": [],
    }
    walls = [
        {"box_id": "edge_box_1", "line": [[10, 10], [120, 10]]},
        {"box_id": "edge_box_1", "line": [[120, 10], [120, 140]]},
        {"box_id": "edge_box_1", "line": [[120, 140], [10, 140]]},
        {"box_id": "edge_box_1", "line": [[10, 140], [10, 10]]},
    ]

    _invalidate_regions_replaced_by_manual_overrides([split_child], [], walls)

    assert split_child["is_valid"] is True
    assert "manual_edge_override" not in split_child["quality_flags"]


def test_small_manual_edge_box_inside_large_auto_bubble_does_not_kill_parent():
    large_auto = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [2, 3, 8, 9],
        "bubble_rect": [40, 40, 260, 360],
        "quality_flags": [],
    }
    walls = [
        {"box_id": "edge_box_1", "line": [[245, 270], [315, 270]]},
        {"box_id": "edge_box_1", "line": [[315, 270], [315, 370]]},
        {"box_id": "edge_box_1", "line": [[315, 370], [245, 370]]},
        {"box_id": "edge_box_1", "line": [[245, 370], [245, 270]]},
    ]

    _invalidate_regions_replaced_by_manual_overrides([large_auto], [], walls)

    assert large_auto["is_valid"] is True


def test_small_manual_edge_rescue_inside_large_auto_bubble_does_not_kill_parent():
    manual = {
        "is_valid": True,
        "method": "manual_edge_barrier_rescue",
        "anchor_ids": [],
        "bubble_rect": [245, 270, 70, 100],
        "quality_flags": [],
    }
    large_auto = {
        "is_valid": True,
        "method": "bubble",
        "anchor_ids": [2, 3, 8, 9],
        "bubble_rect": [40, 40, 260, 360],
        "quality_flags": [],
    }

    _invalidate_regions_replaced_by_manual_edge([manual, large_auto])

    assert large_auto["is_valid"] is True


def test_manual_seed_anchor_ids_are_refined_by_rescue_mask():
    mask = np.zeros((120, 220), dtype=np.uint8)
    mask[15:95, 10:80] = 255
    groups = [
        {"text_group_id": 1, "fallback_rect": [25, 35, 18, 32]},
        {"text_group_id": 2, "fallback_rect": [145, 35, 18, 32]},
    ]

    anchor_ids = _manual_seed_anchor_ids_from_result([10, 15, 70, 80], mask, groups)

    assert anchor_ids == [1]


def test_manual_seed_direct_flood_uses_seed_region_not_tg_sized_roi():
    image = np.full((280, 180, 3), 238, dtype=np.uint8)
    cv2.ellipse(image, (90, 140), (54, 108), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(image, (90, 140), (54, 108), 0, 0, 360, (0, 0, 0), 3)
    cv2.putText(image, "A", (78, 122), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 2, cv2.LINE_AA)

    result = _manual_seed_direct_flood(image, [94, 150])

    assert result["success"] is True
    x, y, w, h = result["rescue_rect"]
    assert x <= 40
    assert y <= 35
    assert w >= 95
    assert h >= 195
    assert result["reason"] == "manual_seed_bright_component_ok"


def test_manual_seed_direct_flood_rejects_panel_sized_leak():
    image = np.full((240, 360, 3), (225, 242, 255), dtype=np.uint8)
    cv2.rectangle(image, (4, 4), (356, 236), (0, 0, 0), 3)
    cv2.ellipse(image, (290, 72), (34, 58), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(image, (290, 72), (34, 58), 0, 0, 360, (0, 0, 0), 3)
    cv2.putText(image, "oi", (276, 76), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2, cv2.LINE_AA)

    result = _manual_seed_direct_flood(image, [292, 80])

    assert result["success"] is True
    x, y, w, h = result["rescue_rect"]
    assert w < 120
    assert h < 150
    assert result["score"]["mask_page_ratio"] < 0.12


def test_manual_seed_bright_component_prefers_closed_white_bubble():
    image = np.zeros((160, 160, 3), dtype=np.uint8)
    cv2.rectangle(image, (0, 0), (159, 159), (235, 235, 235), -1)
    cv2.ellipse(image, (82, 78), (34, 52), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(image, (82, 78), (34, 52), 0, 0, 360, (0, 0, 0), 4)
    cv2.putText(image, "oi", (68, 86), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 2, cv2.LINE_AA)

    result = _manual_seed_bright_component(image, [96, 96])

    assert result is not None
    assert result["reason"] == "manual_seed_bright_component_ok"
    x, y, w, h = result["rescue_rect"]
    assert 40 <= x <= 55
    assert 20 <= y <= 35
    assert 55 <= w <= 75
    assert 90 <= h <= 115
    assert result["score"]["mask_page_ratio"] < 0.25


def test_manual_seed_regions_drop_panel_sized_fallback(monkeypatch):
    image = np.full((240, 360, 3), 245, dtype=np.uint8)
    groups = [{"text_group_id": 1, "fallback_rect": [20, 20, 40, 120], "text": "あ"}]

    monkeypatch.setattr(
        "pipeline.dialogue_extractor._manual_seed_direct_flood",
        lambda *args, **kwargs: {"success": False, "reason": "forced"},
    )
    monkeypatch.setattr(
        "pipeline.edge_barrier_flood_rescue.run_edge_barrier_rescue_auto",
        lambda *args, **kwargs: {
            "success": True,
            "reason": "leaked_panel",
            "seed": [200, 100],
            "rescue_rect": [5, 5, 350, 220],
            "mask": np.full((240, 360), 255, dtype=np.uint8),
            "score": {"mask_page_ratio": 0.89, "rect_anchor_ratio": 0.0, "rank_score": 1.0},
            "best_label": "panel",
        },
    )

    regions = _manual_seed_bubble_regions(image, groups, [{"point": [200, 100]}], [])

    assert regions == []


def test_seed_point_accepts_bubble_seed_guidance():
    assert _seed_point({"point": [12, 34]}) == [12, 34]


def test_manual_bubble_seed_region_can_be_split_after_flood():
    mask = np.zeros((120, 120), dtype=np.uint8)
    mask[10:110, 10:110] = 255
    regions = [{
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "anchor_ids": [1, 2],
        "seed_points": [[30, 50]],
        "bubble_rect": [10, 10, 100, 100],
        "mask": mask,
        "quality_flags": ["manual_bubble_seed"],
    }]
    groups = [
        {"text_group_id": 1, "fallback_rect": [20, 40, 16, 20]},
        {"text_group_id": 2, "fallback_rect": [82, 42, 16, 20]},
    ]
    split_guides = [{"line": [[60, 0], [60, 120]]}]

    split = _split_manual_seed_regions(regions, groups, split_guides)

    assert len(split) == 2
    assert [item["split_parent_rect"] for item in split] == [[10, 10, 100, 100], [10, 10, 100, 100]]
    assert all(item["split_line"] == [[60, 0], [60, 120]] for item in split)
    assert sorted([tuple(item["anchor_ids"]) for item in split]) == [(1,), (2,)]
    assert all("manual_split_guide" in item["quality_flags"] for item in split)


def test_manual_split_guide_drops_empty_rect_fallback_piece():
    mask = np.zeros((120, 160), dtype=np.uint8)
    mask[15:105, 20:140] = 255
    regions = [{
        "is_valid": True,
        "method": "manual_edge_barrier_rescue",
        "anchor_ids": [4, 7],
        "bubble_rect": [20, 15, 120, 90],
        "mask": mask,
        "quality_flags": ["manual_edge_barrier"],
    }]
    groups = [
        {"text_group_id": 4, "fallback_rect": [94, 35, 22, 34]},
        {"text_group_id": 7, "fallback_rect": [42, 36, 22, 36]},
    ]
    split_guides = [{"line": [[76, 103], [134, 103]]}]

    split = _split_manual_seed_regions(regions, groups, split_guides)

    assert len(split) == 1
    assert split[0]["anchor_ids"] == [4, 7]
    assert split[0]["split_parent_rect"] == [20, 15, 120, 90]
    assert split[0]["split_line"] == [[76, 103], [134, 103]]
    assert "manual_split_rect_fallback" in split[0]["quality_flags"]


def test_manual_split_guide_splits_region_without_mask_by_rect():
    regions = [{
        "is_valid": True,
        "source_method": "edge_barrier_rescue",
        "anchor_ids": [4, 7],
        "bubble_rect": [776, 844, 400, 353],
        "quality_flags": ["edge_barrier_rescue"],
    }]
    groups = [
        {"text_group_id": 4, "fallback_rect": [1046, 878, 98, 224]},
        {"text_group_id": 7, "fallback_rect": [825, 885, 125, 310]},
    ]
    split_guides = [{"line": [[997, 870], [999, 1136]]}]

    split = _split_manual_seed_regions(regions, groups, split_guides)

    assert len(split) == 2
    assert sorted([tuple(item["anchor_ids"]) for item in split]) == [(4,), (7,)]
    assert all(item["split_parent_rect"] == [776, 844, 400, 353] for item in split)
    assert all(item["split_line"] == [[997, 870], [999, 1136]] for item in split)
    assert all("manual_split_rect_fallback" in item["quality_flags"] for item in split)


def test_manual_split_guide_uses_missing_tg_inside_parent_rect():
    regions = [{
        "is_valid": True,
        "source_method": "edge_barrier_rescue",
        "anchor_ids": [5],
        "bubble_rect": [768, 135, 290, 365],
        "quality_flags": ["edge_barrier_rescue"],
    }]
    groups = [
        {"text_group_id": 1, "fallback_rect": [998, 170, 31, 128]},
        {"text_group_id": 5, "fallback_rect": [822, 258, 111, 188]},
    ]
    split_guides = [{"line": [[962, 236], [998, 327]]}]

    split = _split_manual_seed_regions(regions, groups, split_guides, image_shape=(1200, 1200))

    assert len(split) == 2
    assert sorted([tuple(item["anchor_ids"]) for item in split]) == [(1,), (5,)]
    assert all(item["split_parent_rect"] == [768, 135, 290, 365] for item in split)
    assert all("manual_split_rect_fallback" in item["quality_flags"] for item in split)


def test_manual_split_guide_splits_geometry_even_with_single_anchor_region():
    regions = [{
        "is_valid": True,
        "source_method": "edge_barrier_rescue",
        "anchor_ids": [5],
        "bubble_rect": [768, 135, 290, 365],
        "quality_flags": ["edge_barrier_rescue"],
    }]
    groups = [
        {"text_group_id": 5, "fallback_rect": [822, 258, 111, 188]},
    ]
    split_guides = [{"line": [[962, 236], [998, 327]]}]

    split = _split_manual_seed_regions(regions, groups, split_guides, image_shape=(1200, 1200))

    # 사용자가 그은 선은 TG가 하나뿐이어도 그대로 가르고, TG 없는 조각도 남긴다(필요 없으면 사용자가 지운다)
    assert len(split) == 2
    assert sorted([tuple(item["anchor_ids"]) for item in split]) == [(), (5,)]
    assert all(item["split_parent_rect"] == [768, 135, 290, 365] for item in split)


def test_manual_split_line_snaps_to_nearby_defect_pair():
    mask = np.zeros((140, 180), dtype=np.uint8)
    cv2.ellipse(mask, (60, 75), (42, 55), 0, 0, 360, 255, -1)
    cv2.ellipse(mask, (120, 65), (38, 45), 0, 0, 360, 255, -1)
    cv2.rectangle(mask, (86, 54), (96, 76), 255, -1)
    anchor_centers = [(55, 75), (123, 64)]
    anchor_rects = [[45, 65, 18, 24], [115, 52, 18, 24]]

    p1, p2, source = _snap_manual_line_to_defects(
        mask,
        anchor_centers,
        anchor_rects,
        (82, 55),
        (98, 85),
    )

    assert source == "manual_split_defect_snap"
    assert [p1, p2] != [(82, 55), (98, 85)]
    assert abs(p1[0] - p2[0]) <= 12
    assert p1[1] < 45
    assert p2[1] > 95


def _two_joined_bubbles():
    """큰 말풍선 오른쪽 위에 작은 말풍선이 붙은 모양. 목은 위 (175, 65), 아래 (199, 145) 근처다."""
    mask = np.zeros((900, 520), dtype=np.uint8)
    cv2.ellipse(mask, (110, 220), (90, 190), 0, 0, 360, 255, -1)
    cv2.ellipse(mask, (215, 95), (45, 75), 0, 0, 360, 255, -1)
    return mask


def _seed_region(mask):
    x, y, w, h = cv2.boundingRect(mask)
    return {"is_valid": True, "method": "manual_bubble_seed_rescue", "anchor_ids": [1], "bubble_rect": [x, y, w, h], "mask": mask, "quality_flags": []}


@pytest.mark.parametrize("line", [
    [[186, 98], [188, 115]],  # 목 안에 짧게
    [[180, 80], [191, 118]],  # 절반쯤
    [[165, 30], [212, 190]],  # 목을 지나 길게
])
def test_manual_split_draft_snaps_to_neck_whatever_its_length(line):
    mask = _two_joined_bubbles()
    groups = [{"text_group_id": 1, "fallback_rect": [70, 120, 60, 180]}]

    split = _split_manual_seed_regions([_seed_region(mask)], groups, [{"id": "s1", "line": line}], image_shape=mask.shape)

    assert len(split) == 2
    assert all("manual_split_defect_snap" in item["quality_flags"] for item in split)
    big, small = sorted(split, key=lambda item: -np.count_nonzero(item["mask"]))
    assert big["anchor_ids"] == [1] and small["anchor_ids"] == []
    # 선을 끝까지 늘여 큰 말풍선을 세로로 자르지 않는다: 아래쪽 몸통은 온전히 큰 조각에 남는다
    assert np.array_equal(big["mask"][220:], mask[220:])
    assert np.count_nonzero(big["mask"]) + np.count_nonzero(small["mask"]) == np.count_nonzero(mask)


def test_manual_split_line_ending_inside_neighbour_leaves_it_whole():
    joined = _two_joined_bubbles()
    neighbour = np.zeros_like(joined)
    cv2.ellipse(neighbour, (400, 700), (90, 150), 0, 0, 360, 255, -1)
    regions = [_seed_region(joined), {**_seed_region(neighbour), "method": "flood", "anchor_ids": []}]

    split = _split_manual_seed_regions(regions, [], [{"id": "s1", "line": [[172, 55], [390, 690]]}], image_shape=joined.shape)

    assert sum(1 for item in split if item.get("split_guide_id") == "s1") == 2
    assert [item for item in split if item["method"] == "flood"] == [regions[1]]


def test_manual_split_redrawn_draft_wins_and_all_drafts_are_recorded():
    mask = _two_joined_bubbles()
    guides = [{"id": "old", "line": [[165, 30], [212, 190]]}, {"id": "new", "line": [[186, 98], [188, 115]]}]

    split = _split_manual_seed_regions([_seed_region(mask)], [], guides, image_shape=mask.shape)

    assert len(split) == 2
    assert all(item["split_guide_id"] == "new" and set(item["split_guide_ids"]) == {"old", "new"} for item in split)


def test_manual_seed_projection_neck_split_recovers_orphan_lobe():
    mask = np.zeros((120, 150), dtype=np.uint8)
    cv2.ellipse(mask, (45, 62), (32, 45), 0, 0, 360, 255, -1)
    cv2.ellipse(mask, (105, 48), (30, 34), 0, 0, 360, 255, -1)
    cv2.rectangle(mask, (70, 44), (82, 64), 255, -1)

    split = _split_mask_by_projection_neck(mask, [13], [(45, 62)])

    assert split is not None
    assert len(split) == 2
    assert sorted([tuple(item["anchor_ids"]) for item in split]) == [(), (13,)]
    assert all(item["split_line"] for item in split)


def test_final_analysis_overlay_fills_bubble_and_edge_regions(tmp_path):
    image = np.zeros((80, 100, 3), dtype=np.uint8)
    bubble_mask = np.zeros((80, 100), dtype=np.uint8)
    edge_mask = np.zeros((80, 100), dtype=np.uint8)
    bubble_mask[38:65, 10:35] = 255
    edge_mask[45:70, 55:85] = 255
    bubble_mask_path = tmp_path / "bubble_mask.png"
    edge_mask_path = tmp_path / "edge_mask.png"
    cv2.imwrite(str(bubble_mask_path), bubble_mask)
    cv2.imwrite(str(edge_mask_path), edge_mask)
    vis_path = tmp_path / "vis.jpg"

    _overlay_final_unboxed_regions(
        image,
        str(vis_path),
        [
            {
                "region_id": 1,
                "type": "bubble",
                "bubble_rect": [10, 38, 25, 27],
                "mask_ref": str(bubble_mask_path),
                "source_method": "bubble",
            },
            {
                "region_id": 2,
                "type": "bubble",
                "bubble_rect": [55, 45, 30, 25],
                "mask_ref": str(edge_mask_path),
                "source_method": "edge_barrier_rescue",
            },
        ],
    )

    vis = cv2.imread(str(vis_path))
    bubble_px = vis[50, 20]
    edge_px = vis[55, 65]

    assert bubble_px[0] > bubble_px[1]
    assert edge_px[1] > edge_px[0]


def test_dedupe_removes_unboxed_crop_inside_bubble():
    bubble = {
        "type": "bubble",
        "source_rect": [10, 10, 100, 100],
        "anchor_ids": [4],
        "source_method": "edge_barrier_rescue",
    }
    unboxed = {
        "type": "unboxed",
        "source_rect": [30, 30, 20, 30],
        "erase_rect": [30, 30, 20, 30],
        "anchor_ids": [2],
        "source_method": "bbox_fallback",
    }

    crops = _dedupe_dialogue_crops([bubble, unboxed])

    assert crops == [bubble]


def test_dedupe_removes_short_unboxed_fragment_inside_unboxed_parent():
    fragment = {
        "type": "unboxed",
        "source_rect": [1031, 844, 55, 57],
        "erase_rect": [1031, 844, 55, 57],
        "anchor_ids": [1],
        "source_method": "bbox_fallback",
        "consolidated_text_group": {"text": "を"},
    }
    parent = {
        "type": "unboxed",
        "source_rect": [928, 578, 209, 326],
        "erase_rect": [928, 578, 209, 326],
        "anchor_ids": [2],
        "source_method": "bbox_fallback",
        "consolidated_text_group": {"text": "星詠族はそのアストラル体を人間とは違った扱い方をする種族だ"},
    }

    crops = _dedupe_dialogue_crops([fragment, parent])

    assert crops == [parent]
    assert "deduped_contained_unboxed_fragment" in parent["quality_flags"]


def test_dedupe_keeps_long_unboxed_child_inside_unboxed_parent():
    child = {
        "type": "unboxed",
        "source_rect": [100, 100, 80, 120],
        "erase_rect": [100, 100, 80, 120],
        "anchor_ids": [1],
        "source_method": "bbox_fallback",
        "consolidated_text_group": {"text": "長い台詞"},
    }
    parent = {
        "type": "unboxed",
        "source_rect": [80, 80, 180, 220],
        "erase_rect": [80, 80, 180, 220],
        "anchor_ids": [2],
        "source_method": "bbox_fallback",
        "consolidated_text_group": {"text": "別の長い台詞"},
    }

    crops = _dedupe_dialogue_crops([child, parent])

    assert crops == [child, parent]


def test_dedupe_prefers_edge_rescue_over_overlapping_bubble():
    regular = {
        "type": "bubble",
        "source_rect": [20, 20, 80, 120],
        "anchor_ids": [4],
        "source_method": "bubble",
    }
    edge = {
        "type": "bubble",
        "source_rect": [18, 18, 86, 126],
        "anchor_ids": [4],
        "source_method": "edge_barrier_rescue",
    }

    crops = _dedupe_dialogue_crops([regular, edge])

    assert crops == [edge]


def test_lama_process_slot_holds_exclusive_lock(tmp_path, monkeypatch):
    fcntl = pytest.importorskip("fcntl")
    import pipeline.dialogue_extractor as de

    monkeypatch.setattr(de, "_LAMA_SLOT_DIR", tmp_path)
    monkeypatch.setattr(de, "_lama_slot_handle", None)
    monkeypatch.setenv("LAMA_MAX_PROCESSES", "1")

    de._acquire_lama_process_slot()
    try:
        assert de._lama_slot_handle is not None
        # 다른 프로세스처럼 같은 슬롯 파일을 따로 열면 잠글 수 없어야 한다.
        with open(tmp_path / "slot0.lock", "a") as other:
            with pytest.raises(OSError):
                fcntl.flock(other.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    finally:
        de._lama_slot_handle.close()


@pytest.mark.parametrize("valid", [True, False])
def test_region_exclusion_never_resurrects_as_unboxed(tmp_path, monkeypatch, valid):
    """Region Off는 경계 검출과 텍스트 기반 fallback 모두에서 제외한다."""
    import json
    import pipeline.dialogue_extractor as de
    image = np.full((180, 180, 3), 255, dtype=np.uint8)
    image_path = tmp_path / "page.png"
    cv2.imwrite(str(image_path), image)
    groups = [{"text_group_id": 3, "fallback_rect": [40, 40, 30, 60], "text": "こんにちは"}]
    groups_path = tmp_path / "groups.json"
    (tmp_path / "json").mkdir()
    groups_path.write_text(json.dumps(groups))
    region = {"region_id": 8, "anchor_ids": [3], "is_valid": valid,
              "method": "bbox_fallback", "bubble_rect": [35, 35, 40, 70]}
    monkeypatch.setattr(de, "build_ocr_region_sheet", lambda **kwargs: {"regions": [region]})
    monkeypatch.setattr(de, "_classify_text_group_style", lambda *args: {"include_policy": "include"})
    captured = []
    def cluster(items, **kwargs):
        captured.extend(items)
        return []
    monkeypatch.setattr(de, "_cluster_adjacent_tgs", cluster)
    monkeypatch.setattr(de, "_get_lama", lambda: pytest.fail("삭제한 영역에 LaMa를 호출하면 안 됩니다"))
    result = de.build_dialogue_sheet(str(image_path), str(groups_path), str(tmp_path / "masked.png"),
        str(tmp_path / "json/regions.json"), str(tmp_path / "sheet.png"), str(tmp_path / "vis.png"),
        suppressed_regions=[{"source_region_id": 8, "anchor_ids": [3], "rect": [35, 35, 40, 70]}])
    assert captured == []
    assert result["regions"] == [] and result["ocr_region_count"] == 0
    assert np.array_equal(cv2.imread(str(tmp_path / "masked.png")), image)


def test_unboxed_exclusion_uses_saved_anchors_and_geometry():
    from pipeline.dialogue_extractor import _suppressed_text_group_ids
    groups = [{"text_group_id": 3, "fallback_rect": [20, 20, 30, 40]},
              {"text_group_id": 4, "fallback_rect": [20, 20, 30, 40]},
              {"text_group_id": 5, "fallback_rect": [130, 20, 30, 40]}]
    assert _suppressed_text_group_ids(groups, [], [{"anchor_ids": [3, 5], "rect": [10, 10, 60, 60]}]) == {3}


def test_manual_split_guide_splits_seed_region_without_any_tg():
    # TG 없이 seed만 찍은 말풍선도 사용자가 그은 선으로 나뉘어야 한다.
    mask = np.zeros((120, 200), dtype=np.uint8)
    mask[10:110, 10:190] = 255
    regions = [{
        "is_valid": True,
        "method": "manual_bubble_seed_rescue",
        "anchor_ids": [],
        "seed_points": [[50, 60]],
        "bubble_rect": [10, 10, 180, 100],
        "mask": mask,
        "quality_flags": ["manual_bubble_seed"],
    }]
    split = _split_manual_seed_regions(regions, [], [{"line": [[100, 0], [100, 120]]}])

    assert len(split) == 2
    assert all(item["anchor_ids"] == [] for item in split)
    left, right = sorted(item["bubble_rect"][0] for item in split)
    assert left == 10 and right in (100, 101)
    assert all(item["split_parent_rect"] == [10, 10, 180, 100] for item in split)


def test_manual_guide_ids_are_carried_to_regions():
    groups = [{"text_group_id": 1, "fallback_rect": [20, 20, 20, 20]}]
    bubbles = _manual_bubble_regions([{"id": "manual_bubble_5", "type": "bubble", "bubble_rect": [10, 10, 60, 60]}], groups)
    assert bubbles[0]["guide_id"] == "manual_bubble_5"
    assert "guide_id" not in _manual_bubble_regions([{"type": "bubble", "bubble_rect": [10, 10, 60, 60]}], groups)[0]
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    crops = _manual_unboxed_crops(image, [{"id": "manual_ubox_7", "type": "unboxed", "unboxed_rect": [20, 20, 50, 40]}], groups, 120, 120)
    assert crops[0]["guide_id"] == "manual_ubox_7"


def test_step3_output_regions_carry_region_ref_fields(tmp_path, monkeypatch):
    """Step 3 출력에 region_ref·region_instance_ref·region_origin이 덧붙는다(기존 키는 그대로)."""
    import json
    import pipeline.dialogue_extractor as de
    image = np.full((200, 200, 3), 255, dtype=np.uint8)
    image_path = tmp_path / "page.png"
    cv2.imwrite(str(image_path), image)
    groups = [{"text_group_id": 4, "fallback_rect": [40, 40, 30, 60], "text": "こんにちは"}]
    groups_path = tmp_path / "groups.json"
    (tmp_path / "json").mkdir()
    groups_path.write_text(json.dumps(groups))
    monkeypatch.setattr(de, "build_ocr_region_sheet", lambda **kwargs: {"regions": []})
    monkeypatch.setattr(de, "_classify_text_group_style", lambda *args: {"include_policy": "include"})
    monkeypatch.setattr(de, "_cluster_adjacent_tgs", lambda items, **kwargs: [])
    result = de.build_dialogue_sheet(
        str(image_path), str(groups_path), str(tmp_path / "masked.png"),
        str(tmp_path / "json/regions.json"), str(tmp_path / "sheet.png"), str(tmp_path / "vis.png"),
        manual_regions=[{"id": "manual_bubble_9", "type": "bubble", "bubble_rect": [30, 30, 60, 90]}],
    )
    assert len(result["regions"]) == 1
    region = result["regions"][0]
    assert region["anchor_ids"] == [4] and region["region_id"] == 1
    assert region["region_ref"] == "tg:4"
    assert region["region_origin"] == "manual_bubble_9"
    assert region["region_instance_ref"] == "manual_bubble_9|tg:4"
    saved = json.loads((tmp_path / "json/regions.json").read_text(encoding="utf-8"))["regions"][0]
    assert saved["region_ref"] == "tg:4"


def test_suppression_by_instance_ref_separates_auto_and_manual_region_with_same_tg():
    """00021 패턴: 자동 영역을 제외한 뒤 같은 TG로 다시 그린 수동 Edge 영역에는 그 제외가 걸리지 않는다."""
    from pipeline.dialogue_extractor import _suppression_matches_region
    from pipeline.region_refs import instance_ref_of
    auto = {"region_id": 3, "is_valid": True, "method": "bbox_fallback", "anchor_ids": [6], "bubble_rect": [10, 10, 80, 80]}
    edge = {"region_id": 11001, "is_valid": True, "method": "manual_edge_barrier_rescue", "guide_id": "edge_box_9",
            "anchor_ids": [6], "bubble_rect": [12, 12, 70, 70]}
    exclude_auto = {"instance_ref": instance_ref_of(auto), "target_key": "legacy-key", "rect": [10, 10, 80, 80], "anchor_ids": [6]}
    exclude_edge = {"instance_ref": instance_ref_of(edge), "rect": [12, 12, 70, 70], "anchor_ids": [6]}
    assert instance_ref_of(auto) == "auto|tg:6" and instance_ref_of(edge) == "edge_box_9|tg:6"
    assert _suppression_matches_region(exclude_auto, auto) is True
    assert _suppression_matches_region(exclude_auto, edge) is False
    assert _suppression_matches_region(exclude_edge, edge) is True
    assert _suppression_matches_region(exclude_edge, auto) is False
    # 같은 인스턴스는 사각형·검출 방법이 달라져도 계속 제외된다.
    shifted = {**auto, "method": "flood", "bubble_rect": [14, 14, 60, 60]}
    assert _suppression_matches_region(exclude_auto, shifted) is True
    # 인스턴스 참조가 없는 예전 기록은 구형 키 판정을 그대로 쓴다.
    from pipeline.region_types import region_binding_key
    legacy = {"target_key": region_binding_key(auto)}
    assert _suppression_matches_region(legacy, auto) is True
    assert _suppression_matches_region(legacy, shifted) is False


def test_forced_engine_follows_instance_ref_and_falls_back_to_legacy_key():
    from pipeline.dialogue_extractor import _forced_engine_by_key, _forced_engine_for_crop, _crop_binding_key
    from pipeline.region_refs import instance_ref_of
    manual = {"type": "unboxed", "source_method": "manual_ubox_guide", "guide_id": "manual_ubox_7", "anchor_ids": [3], "source_rect": [10, 10, 40, 40]}
    auto = {"type": "unboxed", "source_method": "bbox_fallback", "anchor_ids": [3], "source_rect": [10, 10, 40, 40]}
    overrides = [{"target_key": _crop_binding_key(manual), "instance_ref": instance_ref_of(manual), "engine": "telea"}]
    by_key = _forced_engine_by_key(overrides)
    assert _forced_engine_for_crop(manual, overrides, by_key) == "telea"
    assert _forced_engine_for_crop(auto, overrides, by_key) is None
    # 사각형이 조금 달라져 구형 키가 어긋나도 같은 인스턴스면 유지된다.
    moved = {**manual, "source_rect": [12, 12, 40, 40]}
    assert _forced_engine_for_crop(moved, overrides, by_key) == "telea"
    old = [{"target_key": _crop_binding_key(manual), "engine": "lama"}]
    assert _forced_engine_for_crop(manual, old, _forced_engine_by_key(old)) == "lama"


def test_old_regions_json_instance_ref_still_matches_after_step3_gets_guide_id():
    """지적 1 재현: 구 파일에서 화면이 기록한 instance_ref가 새 Step 3 내부 영역(guide_id 있음)과 맞아야 한다."""
    from pipeline.dialogue_extractor import _suppression_matches_region, _forced_engine_for_crop, _crop_binding_key
    from pipeline.region_refs import annotate_regions
    from pipeline.region_types import region_binding_key
    guidance = {"manual_regions": [{"id": "manual_ubox_9", "type": "unboxed", "unboxed_rect": [10, 10, 40, 40]}]}
    old_file_region = {"region_id": 5, "type": "unboxed", "source_method": "manual_ubox_guide", "unboxed_rect": [10, 10, 40, 40], "anchor_ids": [4]}
    for g in (guidance, {}):  # 파생 성공 / 실패(약한 참조)
        shown = annotate_regions([old_file_region], g)[0]
        crop = {"type": "unboxed", "source_method": "manual_ubox_guide", "guide_id": "manual_ubox_9", "anchor_ids": [4], "source_rect": [10, 10, 40, 40]}
        exclusion = {"instance_ref": shown["region_instance_ref"], "target_key": region_binding_key(old_file_region)}
        assert _suppression_matches_region(exclusion, crop) is True, g
        pin = [{"instance_ref": shown["region_instance_ref"], "target_key": _crop_binding_key(crop), "engine": "lama"}]
        assert _forced_engine_for_crop(crop, pin, {pin[0]["target_key"]: "lama"}) == "lama", g
    # 가이드 id를 모르는 내부 영역(예전 guidance에 id가 없음)과 강한 기록도 구형 키로 내려간다.
    crop_no_id = {"type": "unboxed", "source_method": "manual_ubox_guide", "anchor_ids": [4], "source_rect": [10, 10, 40, 40]}
    strong = {"instance_ref": "manual_ubox_9|tg:4", "target_key": region_binding_key(old_file_region)}
    assert _suppression_matches_region(strong, crop_no_id) is True


def test_manual_edge_without_tg_covers_text_touching_outline():
    # TG가 없을 때 테두리에 붙은 굵은 글자가 테두리와 한 덩어리 장벽이 돼도 그 글자 자리를 영역에 넣는다.
    image = np.full((500, 400, 3), 255, dtype=np.uint8)
    for k in range(-500, 900, 9):
        cv2.line(image, (k, 0), (k + 500, 500), (0, 0, 0), 2)
    cv2.ellipse(image, (200, 250), (70, 160), 0, 0, 360, (255, 255, 255), -1)
    cv2.ellipse(image, (200, 250), (70, 160), 0, 0, 360, (0, 0, 0), 3)
    # 글자 몇 개가 테두리에 닿아 있다(왼쪽 위·왼쪽 아래·위쪽 가운데). 나머지 글자는 떨어져 있다.
    for (gx, gy) in ((134, 150), (134, 300), (178, 96), (205, 200)):
        cv2.line(image, (gx, gy), (gx + 36, gy + 36), (0, 0, 0), 7)
        cv2.line(image, (gx + 36, gy), (gx, gy + 36), (0, 0, 0), 7)
    inside = np.zeros(image.shape[:2], np.uint8)
    cv2.ellipse(inside, (200, 250), (66, 156), 0, 0, 360, 255, -1)
    x, y, w, h = 128, 95, 144, 330
    inside[:, :x] = 0
    inside[:, x + w:] = 0
    inside[:y] = 0
    inside[y + h:] = 0

    regions = _manual_edge_barrier_regions(image, [], _box_walls(x, y, w, h))

    mask = regions[0]["mask"] > 0
    assert np.count_nonzero(mask & (inside > 0)) / np.count_nonzero(inside) > 0.95
    assert np.count_nonzero(mask & (inside == 0)) / np.count_nonzero(inside) < 0.01  # 테두리·빗금은 넣지 않는다


def test_manual_split_keeps_piece_without_tg_on_masked_region():
    # 말풍선 두 개가 한 영역으로 잡혔고 TG는 한쪽에만 있다. 분할선을 그으면 두 조각이 모두 남아야 한다.
    mask = np.zeros((300, 200), dtype=np.uint8)
    cv2.ellipse(mask, (100, 80), (60, 70), 0, 0, 360, 255, -1)
    cv2.ellipse(mask, (100, 220), (50, 70), 0, 0, 360, 255, -1)
    regions = [{
        "is_valid": True,
        "method": "flood",
        "anchor_ids": [3],
        "bubble_rect": [40, 10, 120, 280],
        "mask": mask,
        "quality_flags": [],
    }]
    groups = [{"text_group_id": 3, "fallback_rect": [85, 180, 30, 80]}]
    split_guides = [{"line": [[20, 150], [180, 150]]}]

    split = _split_manual_seed_regions(regions, groups, split_guides)

    assert len(split) == 2
    assert sorted(tuple(item["anchor_ids"]) for item in split) == [(), (3,)]
    upper = next(item for item in split if not item["anchor_ids"])
    assert upper["bubble_rect"][1] < 150 and upper["bubble_rect"][1] + upper["bubble_rect"][3] <= 152


def test_stripe_fill_continues_horizontal_lines_through_text_mask():
    import numpy as np
    from pipeline.dialogue_extractor import _stripe_fill

    roi = np.full((60, 80, 3), 255, np.uint8)
    roi[::6, :] = 0  # 가로줄 배경
    mask = np.zeros((60, 80), np.uint8)
    mask[20:40, 30:50] = 255
    roi[20:40, 30:50] = 128  # 글자 자리
    out, widened = _stripe_fill(roi, mask)
    expected = np.full((60, 80, 3), 255, np.uint8)
    expected[::6, :] = 0
    assert (widened >= mask).all() and widened.sum() > mask.sum()
    assert np.array_equal(out[widened > 0], expected[widened > 0])


def test_stripe_fill_follows_vertical_lines():
    import numpy as np
    from pipeline.dialogue_extractor import _stripe_fill

    roi = np.full((80, 60, 3), 255, np.uint8)
    roi[:, ::6] = 0  # 세로줄 배경
    mask = np.zeros((80, 60), np.uint8)
    mask[30:50, 20:40] = 255
    roi[30:50, 20:40] = 128
    out, widened = _stripe_fill(roi, mask)
    expected = np.full((80, 60, 3), 255, np.uint8)
    expected[:, ::6] = 0
    assert np.array_equal(out[widened > 0], expected[widened > 0])



def _tg(rect):
    return {"bounding_rect": rect}


def test_dark_bubble_from_manual_seed_erases_white_text_with_black():
    """B 시작점·Edge 박스로 잡은 검은 말풍선도 검은 말풍선으로 처리한다(00019): 흰 글자 획을 바탕 검정으로 덮는다."""
    from pipeline.dialogue_extractor import _fill_bright_text_on_solid_dark, _mask_interior_is_dark

    image = np.zeros((240, 240, 3), dtype=np.uint8)
    image[:, :] = 255
    cv2.rectangle(image, (20, 20), (220, 220), (8, 8, 8), -1)
    cv2.putText(image, "AB", (120, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)
    # 글자와 떨어진 흰 선 그림(검은 칸 안의 인물 그림 대신)
    cv2.circle(image, (60, 180), 25, (255, 255, 255), 2)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    mask = np.zeros((240, 240), dtype=np.uint8)
    cv2.rectangle(mask, (22, 22), (218, 218), 255, -1)
    assert _mask_interior_is_dark(gray, mask)

    masked = image.copy()
    assert _fill_bright_text_on_solid_dark(image, masked, mask, [_tg([118, 50, 70, 40])])
    assert int(masked[45:95, 115:195].max()) <= 10  # 흰 글자가 남지 않는다
    assert int(masked[155, 60].max()) == 255  # 글자 둘레 밖의 그림은 그대로
    assert int(masked[5, 5].min()) == 255  # 영역 밖은 그대로

    white = np.full((240, 240), 250, dtype=np.uint8)
    assert not _mask_interior_is_dark(white, mask)


def test_toned_dark_bubble_is_not_solid_filled():
    """스크린톤이 섞인 어두운 바탕은 단색으로 덮지 않는다(기존 LaMa 지우기로 넘긴다)."""
    from pipeline.dialogue_extractor import _fill_bright_text_on_solid_dark

    rng = np.random.default_rng(0)
    tone = rng.integers(40, 140, size=(200, 200), dtype=np.uint8)
    image = cv2.cvtColor(tone, cv2.COLOR_GRAY2BGR)
    mask = np.zeros((200, 200), dtype=np.uint8)
    cv2.circle(mask, (100, 100), 80, 255, -1)
    masked = image.copy()
    assert not _fill_bright_text_on_solid_dark(image, masked, mask, [_tg([60, 60, 80, 80])])
    assert np.array_equal(masked, image)


def test_symbol_tg_bubble_with_missed_text_is_not_preserved():
    """CV가 「かしこまり…」를 「(」 하나로만 잡아도 TG 밖에 글자 잉크가 있으면 원본 유지하지 않는다(00041 R8)."""
    from pipeline.dialogue_extractor import _detect_preserve_original_bubble

    gray = np.full((300, 200), 255, dtype=np.uint8)
    mask = np.zeros((300, 200), dtype=np.uint8)
    cv2.ellipse(mask, (100, 150), (80, 140), 0, 0, 360, 255, -1)
    for y in (50, 100, 150):  # TG가 못 잡은 글자
        cv2.putText(gray, "K", (85, y), cv2.FONT_HERSHEY_SIMPLEX, 1.2, 0, 3)
    cv2.putText(gray, "(", (90, 230), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
    groups = {1: {"text": "(", "bounding_rect": [85, 205, 30, 35]}}
    region = {"anchor_ids": [1]}
    assert _detect_preserve_original_bubble(gray, region, mask, groups) == (False, None)
    assert "symbol_tg_with_uncovered_text" in region["quality_flags"]

    # 기호 말고 다른 잉크가 없으면 예전처럼 원본 유지
    plain = np.full((300, 200), 255, dtype=np.uint8)
    cv2.putText(plain, "(", (90, 230), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
    assert _detect_preserve_original_bubble(plain, {"anchor_ids": [1]}, mask, groups) == (True, "symbol_only_text")


def test_manual_region_skips_symbol_only_preserve():
    """직접 지정한 영역(B 시작점 등)은 TG가 기호뿐이어도 원본 유지하지 않는다. 자동 영역은 예전처럼 원본 유지."""
    from pipeline.dialogue_extractor import _detect_preserve_original_bubble

    gray = np.full((300, 200), 255, dtype=np.uint8)
    cv2.putText(gray, "(", (90, 230), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 0, 2)
    mask = np.zeros((300, 200), dtype=np.uint8)
    cv2.ellipse(mask, (100, 150), (80, 140), 0, 0, 360, 255, -1)
    groups = {1: {"text": "…!?", "bounding_rect": [85, 205, 30, 35]}}
    manual = {"anchor_ids": [1], "method": "manual_bubble_seed_rescue"}
    assert _detect_preserve_original_bubble(gray, manual, mask, groups) == (False, None)
    auto = {"anchor_ids": [1], "method": "flood"}
    assert _detect_preserve_original_bubble(gray, auto, mask, groups) == (True, "symbol_only_text")


def test_tone_engine_fills_text_on_regular_halftone_and_skips_irregular():
    """지우기 엔진 "톤": 규칙적인 망점 위 글자는 망점 간격에 맞춰 채우고, 망점이 아니면 None(LaMa로 넘김)."""
    from pipeline.dialogue_extractor import _tone_fill_roi

    yy, xx = np.mgrid[0:200, 0:200]
    dots = ((yy % 6) < 3) & ((xx % 6) < 3)
    gray = np.where(dots, 90, 220).astype(np.uint8)
    truth = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    roi = truth.copy()
    mask = np.zeros((200, 200), dtype=np.uint8)
    cv2.putText(mask, "AB", (60, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.5, 255, 4)
    roi[mask > 0] = 0
    result = _tone_fill_roi(roi, mask)
    assert result is not None
    out, widened = result
    assert widened.sum() > mask.sum()
    assert np.abs(out.astype(int) - truth.astype(int))[widened > 0].mean() < 10

    noise = np.random.default_rng(2).integers(0, 255, size=(200, 200, 3), dtype=np.uint8)
    assert _tone_fill_roi(noise, mask) is None


def test_split_merge_rejoins_auto_split_siblings():
    """사용자가 지운 자동 분할: 같은 split_parent_rect 조각을 한 영역으로 합치고 다른 영역은 그대로 둔다."""
    from pipeline.dialogue_extractor import _merge_split_siblings

    left = {"is_valid": True, "method": "flood", "anchor_ids": [2], "bubble_rect": [10, 10, 40, 80],
            "polygon": [[10, 10], [49, 10], [49, 89], [10, 89]], "split_parent_rect": [10, 10, 82, 80], "split_order": 0,
            "split_line": [[50, 10], [50, 90]], "quality_flags": []}
    right = {**left, "anchor_ids": [3], "bubble_rect": [52, 10, 40, 80],
             "polygon": [[52, 10], [91, 10], [91, 89], [52, 89]], "split_order": 1}
    other = {"is_valid": True, "method": "flood", "anchor_ids": [5], "bubble_rect": [120, 10, 30, 30], "polygon": [[120, 10], [149, 10], [149, 39], [120, 39]]}
    regions = [left, right, other]
    assert _merge_split_siblings(regions, [], (120, 160)) is regions

    out = _merge_split_siblings(regions, [{"parent_rect": [10, 10, 82, 80]}], (120, 160))
    assert len(out) == 2
    merged = out[0]
    assert merged["anchor_ids"] == [2, 3]
    assert "split_parent_rect" not in merged and "split_line" not in merged
    assert merged["mask"][50, 50] == 255  # 분할선 자리 틈도 메운다
    assert "manual_split_merged" in merged["quality_flags"]
    assert out[1] is other


def test_multi_rect_text_box_erases_only_inside_union_shape():
    """여러 사각형으로 이어 그린 텍스트 박스(T자): 합집합 안 글자만 지우고, 바깥 사각형의 빈 모서리 글자는 남긴다."""
    from pipeline.dialogue_extractor import _apply_manual_ubox_lama, _manual_unboxed_crops

    image = np.full((200, 200, 3), 255, dtype=np.uint8)
    cv2.putText(image, "TOP", (40, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)    # T의 가로 막대 안
    cv2.putText(image, "I", (92, 120), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)     # T의 세로 막대 안
    cv2.putText(image, "X", (20, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)     # 바깥 사각형의 빈 모서리
    item = {"id": "manual_ubox_1", "type": "unboxed", "source_method": "manual_ubox_guide",
            "unboxed_rects": [[10, 10, 180, 45], [75, 55, 50, 120]], "unboxed_rect": [10, 10, 180, 165],
            "inpaint_engine": "telea"}
    crops = _manual_unboxed_crops(image, [item], [], 200, 200)
    assert len(crops) == 1
    crop = crops[0]
    assert crop["source_rect"] == [10, 10, 180, 165]
    assert crop["shape_rects"] == item["unboxed_rects"]
    # OCR crop에서 모양 밖 모서리(X)는 흰색으로 가린다
    assert int(crop["crop"][150 - 10 - 8:150 - 10, 20 - 10:40 - 10].min()) == 255

    masked = image.copy()
    assert _apply_manual_ubox_lama(image, masked, crop, {})
    assert int(masked[25:42, 40:100].min()) > 150      # TOP 지움
    assert int(masked[100:122, 90:110].min()) > 150    # I 지움
    assert int(masked[132:152, 18:42].min()) < 80      # X는 그대로


def test_overlapping_auto_text_regions_merge_into_union_shape():
    """자동 텍스트 기반 영역끼리 글자 사각형(erase_rect)이 겹치면 사각형 합집합 모양의 한 영역으로 합친다(4권 00095).
    화면 사각형(여백 포함)만 겹치는 바로 옆 영역과 수동 U 박스는 합치지 않는다."""
    from pipeline.dialogue_extractor import _merge_overlapping_auto_text_regions

    image = np.full((300, 300, 3), 255, dtype=np.uint8)

    def crop(tg, source, erase, method="bbox_fallback"):
        return {"type": "unboxed", "anchor_ids": [tg], "source_rect": source, "erase_rect": erase,
                "sort_rect": source, "source_method": method, "quality_flags": [], "review_tags": [],
                "crop": image[0:1, 0:1].copy(), "consolidated_text_group": {}}

    upper = crop(10, [50, 40, 60, 90], [58, 48, 44, 74])
    lower = crop(8, [40, 100, 100, 100], [48, 108, 84, 84])      # upper와 글자 사각형이 겹침
    near = crop(5, [150, 100, 60, 100], [158, 108, 44, 84])      # 화면 사각형만 닿음(여백), 글자 사각형은 떨어짐
    manual = crop(7, [45, 120, 50, 50], [50, 125, 40, 40], method="manual_ubox_guide")
    out = _merge_overlapping_auto_text_regions(image, [upper, lower, near, manual], [])
    assert len(out) == 3
    merged = out[0]
    assert merged["anchor_ids"] == [8, 10]
    assert merged["shape_rects"] == [[50, 40, 60, 90], [40, 100, 100, 100]]
    assert merged["source_rect"] == [40, 40, 100, 160]
    assert "unboxed_overlap_merged" in merged["quality_flags"]
    assert out[1] is near and out[2] is manual


def test_slightly_overlapping_manual_edge_boxes_assign_shared_tg_to_wider_owner(monkeypatch):
    """살짝 겹친 두 수동 Edge 박스가 같은 TG를 걸치면 더 넓게 포함하는 쪽에만 귀속되고 두 영역 모두 살아남는다."""
    from pipeline.dialogue_extractor import _dedupe_dialogue_crops

    image = np.full((240, 240, 3), 245, dtype=np.uint8)
    # TG1은 위 박스에 거의 전부 포함되고 아래 박스에는 20% 정도만 스친다.
    groups = [
        {"text_group_id": 1, "fallback_rect": [90, 20, 40, 80], "text": "上"},
        {"text_group_id": 2, "fallback_rect": [25, 115, 45, 80], "text": "下"},
    ]
    walls = [
        {"box_id": "edge_box_top", "line": [[80, 10], [180, 10]]},
        {"box_id": "edge_box_top", "line": [[180, 10], [180, 110]]},
        {"box_id": "edge_box_top", "line": [[180, 110], [80, 110]]},
        {"box_id": "edge_box_top", "line": [[80, 110], [80, 10]]},
        # 위 박스와 [80..115, 80..110] 모서리만 살짝 겹침 (TG1 아래쪽을 20x25 정도 스침)
        {"box_id": "edge_box_bot", "line": [[15, 80], [115, 80]]},
        {"box_id": "edge_box_bot", "line": [[115, 80], [115, 210]]},
        {"box_id": "edge_box_bot", "line": [[115, 210], [15, 210]]},
        {"box_id": "edge_box_bot", "line": [[15, 210], [15, 80]]},
    ]

    def fake_rescue(_image, _target_groups, source_rect, **_kwargs):
        x, y, w, h = source_rect
        mask = np.zeros((240, 240), dtype=np.uint8)
        mask[y:y + h, x:x + w] = 255
        return {
            "success": True,
            "seed": [x + w // 2, y + h // 2],
            "rescue_rect": source_rect,
            "mask": mask,
            "score": {"mask_page_ratio": 0.1, "rect_anchor_ratio": 2.0, "rank_score": 1.0},
            "best_label": "fake",
        }

    monkeypatch.setattr("pipeline.edge_barrier_flood_rescue.run_edge_barrier_rescue_auto", fake_rescue)

    diagnostics = []
    regions = _manual_edge_barrier_regions(image, groups, walls, diagnostics=diagnostics)

    assert len(regions) == 2
    assert regions[0]["anchor_ids"] == [1]
    assert regions[1]["anchor_ids"] == [2]
    assert [d["anchor_ids"] for d in diagnostics] == [[1], [2]]

    crops = [
        {
            "type": "bubble",
            "source_method": r["method"],
            "source_rect": r["bubble_rect"],
            "anchor_ids": r["anchor_ids"],
            "quality_flags": r["quality_flags"],
        }
        for r in regions
    ]
    deduped = _dedupe_dialogue_crops(crops)
    assert len(deduped) == 2


def test_manual_split_guide_attaches_split_guide_id_to_children():
    """수동 split_guides가 반영되면 자식 영역에 split_guide_id가 기록된다."""
    from pipeline.dialogue_extractor import _split_region_variants

    mask = np.zeros((200, 120), dtype=np.uint8)
    mask[20:180, 20:100] = 255
    region = {
        "is_valid": True,
        "method": "flood",
        "bubble_rect": [20, 20, 80, 160],
        "mask": mask,
        "anchor_ids": [1, 2],
    }
    groups_by_id = {
        1: {"text_group_id": 1, "fallback_rect": [35, 35, 50, 45]},
        2: {"text_group_id": 2, "fallback_rect": [35, 115, 50, 45]},
    }
    split_guides = [{"id": "split_999", "line": [[10, 100], [110, 100]]}]

    variants = _split_region_variants(region, groups_by_id, split_guides, image_shape=(200, 120))
    assert len(variants) == 2
    assert all(item.get("split_guide_id") == "split_999" for item in variants)
    assert all(item.get("split_line") for item in variants)


def test_split_siblings_share_unsplit_ocr_tile_and_keep_layout_rects(tmp_path):
    """살아남은 Split 형제는 배치 박스는 유지하고, OCR 시트만 안 잘린 통합 1타일로 공유한다."""
    from pipeline.dialogue_extractor import _prepare_split_ocr_groups, _write_dialogue_indexed_sheet

    image = np.full((260, 260, 3), 255, dtype=np.uint8)
    # 계단형 연결 말풍선 경계에 걸치는 글자 픽셀(검정)을 찍어 둔다.
    image[115:135, 115:135] = 0

    parent_mask = np.zeros((260, 260), dtype=np.uint8)
    parent_mask[20:140, 110:230] = 255   # 오른쪽 위 칸
    parent_mask[100:240, 20:150] = 255   # 왼쪽 아래 칸

    mask_top = np.zeros((260, 260), dtype=np.uint8)
    mask_top[20:140, 110:230] = 255
    mask_bot = np.zeros((260, 260), dtype=np.uint8)
    mask_bot[100:240, 20:150] = 255

    parent_rect = [20, 20, 210, 220]
    parent_key = tuple(parent_rect)
    crops = [
        {"region_id": 1, "source_rect": [110, 20, 120, 120], "mask": mask_top, "crop": np.full((120, 120, 3), 255, dtype=np.uint8)},
        {"region_id": 2, "source_rect": [20, 100, 130, 140], "mask": mask_bot, "crop": np.full((140, 130, 3), 255, dtype=np.uint8)},
    ]
    output_regions = [
        {
            "region_id": 1,
            "type": "bubble",
            "anchor_ids": [1],
            "bubble_rect": [110, 20, 120, 120],
            "safe_text_rect": [130, 30, 80, 100],   # 8,000
            "split_parent_rect": parent_rect,
        },
        {
            "region_id": 2,
            "type": "bubble",
            "anchor_ids": [1],
            "bubble_rect": [20, 100, 130, 140],
            "safe_text_rect": [30, 110, 100, 120],  # 12,000
            "split_parent_rect": parent_rect,
        },
    ]

    _prepare_split_ocr_groups(image, crops, output_regions, {parent_key: parent_mask}, set())

    # 배치 박스는 각자 유지, OCR 메타·통합 crop만 공유
    assert output_regions[0]["safe_text_rect"] == [130, 30, 80, 100]
    assert output_regions[1]["safe_text_rect"] == [30, 110, 100, 120]
    assert output_regions[0]["ocr_group_region_ids"] == [1, 2]
    assert output_regions[1]["ocr_group_region_ids"] == [1, 2]
    assert output_regions[0]["ocr_area_share"] == pytest.approx(0.4, abs=0.01)
    assert output_regions[1]["ocr_area_share"] == pytest.approx(0.6, abs=0.01)
    assert [r["ocr_position_hint"] for r in output_regions] == ["오른쪽 위", "왼쪽 아래"]
    assert output_regions[0]["ocr_crop_rect"] == parent_rect
    assert output_regions[1]["ocr_crop_rect"] == parent_rect
    # 경계 위 글자 픽셀이 통합 crop에 잘리지 않고 살아 있다.
    assert int(crops[0]["crop"][125 - 20, 125 - 20].min()) == 0

    sheet_path = tmp_path / "indexed.jpg"
    total_w, total_h = _write_dialogue_indexed_sheet(crops, output_regions, 48, 220, len(crops), 10, str(sheet_path))
    # 2개 타일이 아니라 1개 통합 타일 너비(라벨 48 + 통합 폭 210)
    assert total_w == 48 + 210
    assert total_h == 220
    assert output_regions[0]["indexed_sheet_rect"] == output_regions[1]["indexed_sheet_rect"] == [0, 0, 258, 220]
    assert output_regions[0]["sheet_rect"] == output_regions[1]["sheet_rect"] == [0, 0, 210, 220]


def test_single_surviving_split_sibling_stays_standalone():
    """형제 중 하나가 삭제돼 1개만 남으면 통합 타일로 묶지 않는다."""
    from pipeline.dialogue_extractor import _prepare_split_ocr_groups

    image = np.full((200, 200, 3), 255, dtype=np.uint8)
    mask = np.zeros((200, 200), dtype=np.uint8)
    mask[20:100, 20:100] = 255
    crops = [{"region_id": 1, "source_rect": [20, 20, 80, 80], "mask": mask, "crop": np.full((80, 80, 3), 255, dtype=np.uint8)}]
    output_regions = [{"region_id": 1, "type": "bubble", "bubble_rect": [20, 20, 80, 80], "split_parent_rect": [20, 20, 80, 160]}]

    _prepare_split_ocr_groups(image, crops, output_regions, {}, set())
    assert "ocr_group_region_ids" not in output_regions[0]
