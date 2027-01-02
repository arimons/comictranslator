"""배경이 비치는 말풍선이 하얗게 칠해진 곳을 찾아 원본 배경을 되살리는 규칙."""
import cv2
import numpy as np

from scripts.balloon_background import fill_letters, letter_mask, whitened


def _balloon(tone: int) -> tuple[np.ndarray, np.ndarray]:
    gray = np.full((1500, 1000), 255, np.uint8)
    area = np.zeros_like(gray)
    cv2.ellipse(area, (400, 400), (120, 180), 0, 0, 360, 255, -1)
    gray[area > 0] = tone
    return gray, area


def test_gray_balloon_painted_white_is_found_but_white_one_is_not():
    gray, area = _balloon(200)
    white, _ = _balloon(255)
    assert whitened(gray, white, area)
    assert not whitened(white, white, area)
    assert not whitened(gray, gray, area)


def test_letters_and_lone_dash_are_masked_but_screentone_dots_are_not():
    gray, area = _balloon(220)
    cv2.rectangle(gray, (390, 300), (410, 330), 0, -1)  # 글자
    cv2.rectangle(gray, (398, 420), (401, 480), 0, -1)  # 글줄 밖의 줄표
    cv2.circle(gray, (330, 400), 1, 0, -1)  # 망점
    mask = letter_mask(gray, area, [[380, 290, 40, 50]], None, 1500)
    assert mask[315, 400] and mask[450, 400]
    assert not mask[400, 330]


def test_filled_letters_take_the_balloon_tone_and_leave_the_rest_alone():
    gray, area = _balloon(200)
    image = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
    letters = np.zeros_like(gray)
    cv2.rectangle(letters, (385, 385), (415, 430), 255, -1)
    image[letters > 0] = 0
    filled = fill_letters(image, letters, area)
    assert abs(int(filled[405, 400].mean()) - 200) < 12
    assert np.array_equal(filled[letters == 0], image[letters == 0])
