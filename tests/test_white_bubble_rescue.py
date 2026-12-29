import cv2
import numpy as np

from pipeline.bubble_detector import _rescue_white_bubbles
from pipeline.white_bubble_rescue import find_white_bubble


def group(cluster_id, *rects):
    return {"cluster_id": cluster_id, "lines": [{"bbox": list(rect)} for rect in rects]}


def write(gray, rect):
    """줄 상자 안에 글자처럼 떨어진 획을 채운다."""
    x, y, w, h = rect
    for top in range(y + 2, y + h - 18, 24):
        cv2.rectangle(gray, (x + 4, top), (x + w - 5, top + 16), 0, 3)


def page():
    return np.full((700, 700), 150, np.uint8)


def balloon(gray, center, axes):
    cv2.ellipse(gray, center, axes, 0, 0, 360, 255, -1)
    cv2.ellipse(gray, center, axes, 0, 0, 360, 0, 3)


LEFT, RIGHT = (250, 335, 30, 120), (350, 245, 30, 120)


def joined_page():
    gray = page()
    for center in ((265, 390), (365, 310)):
        cv2.ellipse(gray, center, (58, 100), 0, 0, 360, 0, 8)
    for center in ((265, 390), (365, 310)):
        cv2.ellipse(gray, center, (58, 100), 0, 0, 360, 255, -1)
    write(gray, LEFT)
    write(gray, RIGHT)
    return gray


def test_joined_balloons_are_found_and_split_by_shape():
    found = find_white_bubble(joined_page(), [group(1, RIGHT, LEFT)])
    assert found["mask"] is not None, found["reason"]
    assert found["pieces"] == 2


def test_small_gap_in_the_outline_does_not_leak():
    gray = np.full((700, 700), 255, np.uint8)
    cv2.ellipse(gray, (350, 350), (70, 110), 0, 0, 360, 0, 4)
    gray[346:352, 414:426] = 255  # 테두리에 난 작은 틈
    rect = (335, 280, 30, 140)
    write(gray, rect)
    found = find_white_bubble(gray, [group(1, rect)])
    assert found["mask"] is not None, found["reason"]
    assert found["mask"][350, 600] == 0


def test_text_on_artwork_stays_text_based():
    gray = page()
    rect = (335, 280, 30, 140)
    write(gray, rect)
    assert find_white_bubble(gray, [group(1, rect)])["mask"] is None
    open_page = np.full((700, 700), 255, np.uint8)
    write(open_page, rect)
    assert find_white_bubble(open_page, [group(1, rect)])["mask"] is None


def test_white_halo_around_letters_is_not_a_balloon():
    gray = page()
    rect = (335, 280, 30, 140)
    cv2.rectangle(gray, (333, 278), (366, 421), 255, -1)
    write(gray, rect)
    assert find_white_bubble(gray, [group(1, rect)])["reason"] == "halo"


def fallback(*anchor_ids):
    return {"anchor_ids": list(anchor_ids), "is_valid": False, "region_type": "bbox_fallback", "method": "bbox_fallback",
            "bubble_rect": [0, 0, 700, 700], "mask": None, "quality_flags": []}


def test_merged_region_is_checked_group_by_group():
    gray = page()
    balloon(gray, (200, 200), (60, 100))
    inside, outside = (185, 140, 30, 120), (500, 450, 30, 120)
    write(gray, inside)
    write(gray, outside)
    clusters = {1: group(1, inside), 2: group(2, outside)}
    grouped = {("page",): fallback(1, 2)}
    _rescue_white_bubbles(grouped, gray, clusters)
    assert [(region["anchor_ids"], region["is_valid"]) for region in grouped.values()] == [([2], False), ([1], True)]


def test_does_not_make_the_same_balloon_twice():
    gray = page()
    balloon(gray, (200, 200), (60, 100))
    rect = (185, 140, 30, 120)
    write(gray, rect)
    mask = np.zeros(gray.shape, np.uint8)
    cv2.ellipse(mask, (200, 200), (58, 98), 0, 0, 360, 255, -1)
    grouped = {("a",): {"anchor_ids": [], "is_valid": True, "mask": mask}, ("b",): fallback(1)}
    _rescue_white_bubbles(grouped, gray, {1: group(1, rect)})
    assert grouped[("b",)]["is_valid"] is False
