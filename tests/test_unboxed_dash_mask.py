# 글줄 밖으로 나온 줄표(――)를 지우기 마스크가 끝까지 덮는지 검증합니다.
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from pipeline.unboxed_text_detector import extract_unboxed_text_candidate


def _page():
    page = np.full((400, 300, 3), 255, dtype=np.uint8)
    for top in range(170, 260, 30):
        cv2.rectangle(page, (142, top), (164, top + 20), (0, 0, 0), 2)
    return page


def _group(orientation="vertical"):
    line, tight = [140, 165, 28, 95], [140, 105, 28, 155]
    if orientation == "horizontal":
        line, tight = ([r[1], r[0], r[3], r[2]] for r in (line, tight))
    return [{"text_group_id": 1, "orientation": orientation, "tight_rect": tight,
             "lines": [{"bbox": line, "fragments": [{"bbox": line, "text": ""}]}]}]


def _uncovered(page, group, rect):
    found = extract_unboxed_text_candidate(page, group)
    x0, y0, _w, _h = found["roi_rect"]
    x, y, w, h = rect
    return int(np.count_nonzero(found["text_mask"][y - y0:y - y0 + h, x - x0:x - x0 + w] == 0))


def test_dash_sticking_out_of_the_line_is_fully_covered():
    page = _page()
    page[108:160, 152:155] = 0
    assert _uncovered(page, _group(), (152, 108, 3, 52)) == 0


def test_horizontal_dash_is_fully_covered():
    page = cv2.transpose(_page())
    page[152:155, 108:160] = 0
    assert _uncovered(page, _group("horizontal"), (108, 152, 52, 3)) == 0


def test_parallel_lines_are_artwork_not_a_dash():
    page = _page()
    for x in range(134, 175, 6):
        page[100:160, x:x + 2] = 0
    found = extract_unboxed_text_candidate(page, _group())
    assert not found["dash_mask"].any()
