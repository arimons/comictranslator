import numpy as np

from pipeline.bubble_detector import _prefilter_text_group


def run(lines, rect):
    skipped = []
    gray = np.full((2000, 1400), 255, np.uint8)
    cluster = {"orientation": "vertical", "detector": "ctd_onnx", "text": "", "lines": [{"text": "", "bbox": box} for box in lines]}
    passed = _prefilter_text_group(cluster, rect, rect, 1, gray, 1400, 2000, 90, [], skipped, [])
    return passed, [item["reason"] for item in skipped]


def test_joined_balloons_at_page_bottom_are_dialogue():
    columns = [[200 + 60 * n, 1650, 34, 260] for n in range(8)]
    passed, reasons = run(columns, [200, 1650, 454, 260])
    assert passed is not None and "bottom_landscape_footer" not in reasons


def test_printed_line_at_page_bottom_is_still_skipped():
    passed, reasons = run([[300, 1930, 600, 30], [300, 1965, 560, 30]], [300, 1930, 600, 65])
    assert passed is None and reasons == ["bottom_landscape_footer"]
