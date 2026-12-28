from __future__ import annotations

import cv2
import numpy as np

from scripts.sfx_screen import clean_items, page_path


def test_box_2d_is_read_as_y_first_and_bad_items_are_dropped():
    data = {"items": [
        {"group": 1, "kind": "sfx", "reading": "ン", "full": "ギン", "korean": "ㅇ", "box_2d": [500, 750, 600, 1000]},
        {"reading": "좌표 없음"},
        {"reading": "넓이 없음", "box_2d": [10, 10, 10, 10]},
    ]}
    items = clean_items(data, 800, 1200)
    assert [item["rect"] for item in items] == [[600, 600, 200, 120]]
    assert items[0]["full"] == "ギン"


def test_page_without_dialogue_falls_back_to_original(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "output/final").mkdir(parents=True)
    for name in ("input/p1.png", "input/p2.png", "output/final/p1_final.jpg"):
        cv2.imwrite(str(tmp_path / name), np.zeros((8, 8, 3), np.uint8))
    assert page_path(tmp_path, "p1").name == "p1_final.jpg"
    assert page_path(tmp_path, "p2").name == "p2.png"
