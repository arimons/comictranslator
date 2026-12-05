"""어두운 배경 위 글자는 기본 흰 외곽선을 굵게(DARK_TEXT_STROKE_WIDTH) 쓰는지 검사한다."""
import unittest

import numpy as np

from pipeline.render_text_overlay import DARK_TEXT_STROKE_WIDTH, TEXT_STROKE_WIDTH, default_stroke_width


class DarkBackgroundStrokeTest(unittest.TestCase):
    def setUp(self):
        self.background = np.full((200, 200, 3), 255, dtype=np.uint8)
        self.background[:, 100:] = 20  # 오른쪽 절반은 검은 배경

    def cluster_at(self, rect):
        return {"matched_cluster_details": [{"bounding_rect": rect}]}

    def test_dark_area_uses_thick_stroke(self):
        self.assertEqual(default_stroke_width(self.cluster_at([120, 20, 40, 100]), self.background), DARK_TEXT_STROKE_WIDTH)

    def test_white_area_keeps_default_stroke(self):
        self.assertEqual(default_stroke_width(self.cluster_at([20, 20, 40, 100]), self.background), TEXT_STROKE_WIDTH)

    def test_detector_flag_still_counts_without_background(self):
        self.assertEqual(default_stroke_width({"quality_flags": ["dark_background"]}, None), DARK_TEXT_STROKE_WIDTH)


if __name__ == "__main__":
    unittest.main()
