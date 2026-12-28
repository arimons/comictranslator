"""어두운 배경 위 글자는 기본 흰 외곽선을 굵게(DARK_TEXT_STROKE_WIDTH) 쓰는지 검사한다."""
import unittest

import numpy as np

from pipeline.render_text_overlay import (
    DARK_TEXT_STROKE_WIDTH,
    FONT_PATH,
    TEXT_STROKE_WIDTH,
    Layout,
    apply_draw_stroke,
    default_stroke_width,
    set_page_scale,
    set_stroke_tracking,
)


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

    def stroke_for_text_at(self, x, override=None):
        """원문 자리는 밝고, 한글은 x부터 폭 60에 놓인 경우의 외곽선 두께."""
        layout = Layout(font_size=20, lines=["가나다"], inner_rect=(x, 40, 60, 30), line_height=24,
                        measured_width=60, measured_height=24, target_lines=1)
        try:
            return apply_draw_stroke(override, self.cluster_at([10, 20, 40, 60]), self.background, layout, (x, 40, 60, 30), FONT_PATH, False)
        finally:
            set_stroke_tracking(0)

    def test_text_spilling_onto_dark_art_gets_stroke(self):
        self.assertEqual(self.stroke_for_text_at(20), 0)
        self.assertEqual(self.stroke_for_text_at(70), DARK_TEXT_STROKE_WIDTH)

    def test_manual_zero_stroke_is_kept_when_spilling(self):
        self.assertEqual(self.stroke_for_text_at(70, {"stroke_width": 0}), 0)

    def test_dark_stroke_does_not_jump_between_resolutions(self):
        from pipeline import render_text_overlay as renderer
        try:
            widths = []
            for height in (1080, 1400, 1536, 1600, 1920, 2160, 4096):
                set_page_scale(height)
                widths.append(renderer.DARK_TEXT_STROKE_WIDTH)
        finally:
            set_page_scale(None)
        self.assertEqual(widths, [3, 3, 3, 3, 3, 3, 5])


if __name__ == "__main__":
    unittest.main()
