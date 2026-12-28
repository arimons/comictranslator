from __future__ import annotations

import numpy as np

from scripts.sfx_draw import build_prompt, change_masks


def test_changes_go_to_nearest_box_and_far_changes_are_dropped():
    before = np.full((1200, 800, 3), 255, np.uint8)
    after = before.copy()
    after[100:180, 100:180] = 0    # 첫 상자 안
    after[330:400, 600:680] = 0    # 둘째 상자 바로 아래(상자가 조금 어긋난 경우)
    after[900:980, 100:180] = 0    # 어느 상자와도 멀다
    first, second = change_masks(before, after, [[90, 90, 100, 100], [600, 220, 90, 90]])
    assert first[140, 140] and not first[360, 640]
    assert second[360, 640] and not second[140, 140]
    assert not first[940, 140] and not second[940, 140]


def test_prompt_keeps_pieces_of_one_word_apart():
    text = build_prompt([
        {"group": 1, "reading": "ギィ", "korean": "까", "rect": [0, 0, 80, 120], "big": True},
        {"group": 1, "reading": "ン", "korean": "ㅇ", "rect": [600, 600, 200, 120]},
    ], 800, 1200)
    assert "word 1: ギィ -> 까 (around 5% from the left, 5% from the top" in text
    assert "word 1: ン -> ㅇ (around 88% from the left, 55% from the top" in text


def test_small_change_beside_box_is_kept_but_ignored_elsewhere():
    before = np.full((1200, 800, 3), 255, np.uint8)
    after = before.copy()
    for left in (100, 500):
        for step in (0, 9, 18):
            after[100:125, left + step:left + step + 2] = 0  # 작은 글자의 가는 획
    mask, = change_masks(before, after, [[95, 110, 36, 67]])
    assert mask[110, 105]
    assert not mask[110, 505]
