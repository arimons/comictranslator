"""probe 뒤에 같은 rect를 가진 fallback 글 묶음을 유효 영역에 합칠지 판단하는 규칙."""
import numpy as np

from pipeline.bubble_detector import _merge_fallback_anchors_into_valid

BOX = [10, 10, 80, 180]


def _cluster(x, y, w, h):
    return {"lines": [{"bbox": [x, y, w, h]}], "bbox": [x, y, w, h],
            "tight_rect": [x, y, w, h], "fallback_rect": [x, y, w, h]}


def _grouped():
    mask = np.zeros((300, 300), np.uint8)
    mask[10:190, 10:90] = 255

    def region(anchor, valid, flood):
        return {"bubble_rect": list(BOX), "anchor_ids": [anchor], "is_valid": valid,
                "flood_mode": flood, "quality_flags": [], "mask": mask if valid else None}
    return {("valid",): region(1, True, "strict"), ("fallback",): region(2, False, "bbox_fallback")}


def test_text_inside_the_box_still_joins_it():
    grouped = _grouped()
    _merge_fallback_anchors_into_valid(grouped, {1: _cluster(20, 20, 20, 100), 2: _cluster(50, 20, 20, 100)})
    assert list(grouped) == [("valid",)]
    assert grouped[("valid",)]["anchor_ids"] == [1, 2]


def test_text_of_the_neighbouring_balloon_keeps_its_own_place():
    grouped = _grouped()
    _merge_fallback_anchors_into_valid(grouped, {1: _cluster(20, 20, 20, 100), 2: _cluster(120, 40, 30, 100)})
    assert grouped[("valid",)]["anchor_ids"] == [1]
    left = grouped[("fallback",)]
    assert left["bubble_rect"][0] >= 90
    assert "text_outside_shared_rect" in left["quality_flags"]
