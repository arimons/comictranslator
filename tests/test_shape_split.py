"""맞붙은 말풍선을 글자 묶음 수와 상관없이 모양만으로 나누는 규칙."""
import cv2
import numpy as np

from pipeline import bubble_detector as detector
from pipeline import render_text_overlay as rto
from pipeline.flood_split import split_mask_by_shape


def _stepped_boxes():
    mask = np.zeros((420, 420), dtype=np.uint8)
    mask[20:240, 190:390] = 255
    mask[140:400, 30:220] = 255
    right = [[330, 50, 24, 150], [290, 50, 24, 120]]
    left = [[150, 190, 24, 170], [110, 190, 24, 120]]
    return mask, right, left


def test_stepped_boxes_split_without_losing_pixels():
    mask, right, left = _stepped_boxes()
    pieces = split_mask_by_shape(mask, right + left)
    assert pieces is not None and len(pieces) == 2
    assert sorted(len(p["line_rects"]) for p in pieces) == [2, 2]
    total = sum((p["sub_mask"] > 0).astype(np.uint8) for p in pieces)
    assert np.array_equal(total, (mask > 0).astype(np.uint8))  # 빠짐도 겹침도 없다


def test_touching_ellipses_split():
    mask = np.zeros((420, 420), dtype=np.uint8)
    cv2.ellipse(mask, (280, 130), (100, 110), 0, 0, 360, 255, -1)
    cv2.ellipse(mask, (140, 270), (100, 110), 0, 0, 360, 255, -1)
    assert len(split_mask_by_shape(mask, [[290, 70, 24, 120], [130, 210, 24, 120]]) or []) == 2


def test_plain_bubble_tail_and_one_sided_text_stay_whole():
    ellipse = np.zeros((420, 420), dtype=np.uint8)
    cv2.ellipse(ellipse, (210, 200), (150, 160), 0, 0, 360, 255, -1)
    cv2.fillPoly(ellipse, [np.array([[150, 330], [190, 340], [120, 410]])], 255)
    assert split_mask_by_shape(ellipse, [[250, 100, 24, 180], [150, 100, 24, 180]]) is None
    # 한쪽 칸에 글이 없으면 나눠도 빈 영역만 생기므로 그대로 둔다.
    mask, right, _left = _stepped_boxes()
    assert split_mask_by_shape(mask, right) is None


def test_single_text_group_is_shared_by_line_position():
    mask, right, left = _stepped_boxes()
    clusters = {7: {"lines": [{"bbox": r} for r in right + left]}}
    pieces = detector._split_region_by_shape({"mask": mask, "anchor_ids": [7]}, clusters)
    assert pieces is not None
    assert sorted(p["anchor_ids"] for p in pieces) == [[], [7]]
    assert all(p["line_rects"] for p in pieces)


def test_piece_without_text_group_follows_parent_text_size():
    assert rto.source_size_anchor_ids({"matched_cluster": [3], "overlay_ref": "tg:3"}) == [3]
    assert rto.source_size_anchor_ids({"matched_cluster": [], "overlay_ref": "tg:2,5/s1#0"}) == [2, 5]
    assert rto.source_size_anchor_ids({"matched_cluster": [], "overlay_ref": "guide:abc"}) == []


def test_three_balloons_in_a_row_split_at_every_notch():
    """한쪽 면에 오목한 점이 둘이어도 모두 찾는다. 윤곽 시작점이 어디든 같은 결과여야 한다."""
    mask = np.zeros((420, 820), np.uint8)
    for x, y, rx, ry in ((170, 220, 150, 190), (400, 190, 130, 165), (640, 200, 150, 190)):
        cv2.ellipse(mask, (x, y), (rx, ry), 0, 0, 360, 255, -1)
    lines = [[x, 120, 26, 170] for x in (110, 160, 210, 360, 420, 600, 650, 700)]
    assert [len(piece["line_rects"]) for piece in sorted(split_mask_by_shape(mask, lines) or [], key=lambda p: p["bubble_rect"][0])] == [3, 2, 3]
    flipped = [[420 - 120 - 170, x, 170, 26] for x in (110, 160, 210, 360, 420, 600, 650, 700)]
    assert len(split_mask_by_shape(cv2.rotate(mask, cv2.ROTATE_90_CLOCKWISE), flipped) or []) == 3
