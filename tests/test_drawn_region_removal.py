"""AI 그림에 자리를 내주려고 영역만 떼어 낼 때 지켜야 할 것."""
import json

import cv2
import numpy as np

import app
from pipeline.region_refs import annotate_regions
from scripts.retire_drawn_regions import drawn_over_refs


def _box(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def test_detach_keeps_shared_cache_and_split_piece_ref(tmp_path):
    original, erased = np.full((200, 200, 3), 90, np.uint8), np.full((200, 200, 3), 255, np.uint8)
    cv2.imwrite(str(tmp_path / "input.png"), original)
    cached = tmp_path / "cached_masked.jpg"
    cv2.imwrite(str(cached), erased)
    before = cached.read_bytes()
    masked = tmp_path / "00001_masked.jpg"
    masked.symlink_to(cached)
    parent = [20, 20, 60, 160]
    regions = annotate_regions([
        {"region_id": 1, "type": "bubble", "bubble_rect": [20, 20, 60, 70], "polygon": _box(20, 20, 60, 70), "anchor_ids": [2], "split_parent_rect": parent, "split_order": 1},
        {"region_id": 2, "type": "bubble", "bubble_rect": [20, 110, 60, 70], "polygon": _box(20, 110, 60, 70), "anchor_ids": [], "split_parent_rect": parent, "split_order": 0},
    ])
    assert regions[1]["region_ref"] == "tg:2/s0"
    path = tmp_path / "regions.json"
    path.write_text(json.dumps({"regions": regions}))

    app._detach_regions({"regions_json": str(path), "masked_jpg": str(masked), "input_path": str(tmp_path / "input.png")}, regions[:1])

    assert cached.read_bytes() == before and not masked.is_symlink()
    page = cv2.imread(str(masked))
    assert abs(int(page[50, 50, 0]) - 90) < 6 and page[150, 50, 0] > 249
    left = annotate_regions(json.loads(path.read_text())["regions"])
    assert [r["region_ref"] for r in left] == ["tg:2/s0"]


def test_bubble_rewritten_with_text_boxes_is_not_retired():
    region = {"region_ref": "tg:4", "type": "bubble", "bubble_rect": [10, 10, 100, 100], "polygon": _box(10, 10, 100, 100)}
    patches = [{"redraw_text": "달칵", "scope": "area", "area_rects": [[10, 10, 100, 100]]}]
    texts = {"tg:4": {"text_override": ""}}
    assert drawn_over_refs([region], patches, texts) == {"tg:4"}
    texts["free:1"] = {"text_override": "대사", "safe_text_rect": [30, 30, 40, 40]}
    assert drawn_over_refs([region], patches, texts) == set()
