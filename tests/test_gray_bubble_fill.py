import numpy as np

from pipeline.dialogue_extractor import _paint_bubble_background


def test_flat_gray_balloon_keeps_its_colour_and_white_stays_white():
    image = np.full((200, 400, 3), 255, np.uint8)
    image[:, 200:] = 216
    image[80:120, 40:60] = 0
    image[80:120, 260:280] = 0
    mask = np.zeros((200, 400), np.uint8)
    mask[20:180, 20:180] = 255
    mask[20:180, 220:380] = 255
    masked = image.copy()
    _paint_bubble_background(image, masked, mask)
    assert (masked[mask > 0].reshape(-1, 3)[:, 0] >= 216).all()
    assert (masked[100, 50] == 255).all() and (masked[100, 270] == 216).all()


def test_textured_balloon_is_still_painted_white():
    rng = np.random.default_rng(0)
    image = np.repeat(rng.integers(100, 250, (100, 100, 1), np.uint8), 3, axis=2)
    mask = np.full((100, 100), 255, np.uint8)
    masked = image.copy()
    _paint_bubble_background(image, masked, mask)
    assert (masked == 255).all()
