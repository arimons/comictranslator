# 한 박스 안 부분 스타일(text_spans)의 해석·배치·그리기를 검증하는 테스트
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pipeline.render_text_overlay import (
    FONT_PATH,
    draw_text_block_pil,
    layout_from_manual_lines_with_font_size,
    overlay_rich_lines,
)
from pipeline.text_spans import baseline_offsets, char_styles, styled_runs_for_lines

RED = "#ff0000"


class TextSpansParseTest(unittest.TestCase):
    def test_runs_follow_stripped_and_blank_lines(self) -> None:
        text = " 안녕 하세요 \n\n반갑다"
        spans = [{"start": 4, "end": 7, "font_color": RED}, {"start": 10, "end": 11, "font_bold": True}]
        runs = styled_runs_for_lines(text, spans, ["안녕 하세요", "반갑다"])
        self.assertEqual(runs, [
            [("안녕 ", {}), ("하세요", {"font_color": RED})],
            [("반", {"font_bold": True}), ("갑다", {})],
        ])

    def test_rewrapped_lines_keep_styles_and_changed_text_is_rejected(self) -> None:
        spans = [{"start": 2, "end": 4, "font_scale": 1.5}]
        self.assertEqual(styled_runs_for_lines("가나 다라", spans, ["가나", "다라"]), [[("가나", {})], [("다", {"font_scale": 1.5}), ("라", {})]])
        self.assertIsNone(styled_runs_for_lines("가나 다라", spans, ["가나", "마라"]))

    def test_offsets_are_utf16_and_invalid_values_are_ignored(self) -> None:
        self.assertEqual(char_styles("😀가나", [{"start": 2, "end": 3, "font_color": RED}]), [{}, {"font_color": RED}, {}])
        for bad in (None, "x", [], [{"start": 0, "end": 9}], [{"start": "a", "end": 2, "font_color": RED}], [{"start": 0, "end": 2, "font_color": "red"}]):
            self.assertIsNone(char_styles("가나", bad))

    def test_uniform_lines_keep_the_plain_line_height(self) -> None:
        self.assertEqual([round(v, 6) for v in baseline_offsets(50, [1, 1, 1])], [0, 50, 100])
        self.assertEqual([round(v, 6) for v in baseline_offsets(50, [1, 2, 1])], [0, 90, 150])


@unittest.skipUnless(Path(FONT_PATH).exists(), "font not found")
class RichRenderTest(unittest.TestCase):
    def render(self, spans, text="안녕하세요\n반갑습니다", fill=(0, 0, 0), stroke=0, inner=(150, 100, 300, 200), **extra):
        image = Image.new("RGB", (600, 400), "white")
        layout = layout_from_manual_lines_with_font_size(ImageDraw.Draw(image), text.splitlines(), inner, Path(FONT_PATH), 40)
        override = {"text_override": text, "font_style": "normal", "text_spans": spans, **extra}
        rich = overlay_rich_lines(override, layout, Path(FONT_PATH), {}, fill)
        record: dict = {}
        image, _ = draw_text_block_pil(
            image, text, list(inner), Path(FONT_PATH), layout=layout, text_fill=fill,
            text_stroke_width=stroke, text_stroke_fill=(255, 255, 255), draw_record=record, rich_lines=rich,
        )
        return np.array(image).astype(int), record, rich

    @staticmethod
    def red(image):
        return (image[:, :, 0] - image[:, :, 1]) > 120

    def test_without_spans_nothing_changes(self) -> None:
        for spans in (None, [], [{"start": 0, "end": 2}]):
            self.assertIsNone(self.render(spans)[2])

    def test_color_only_span_keeps_every_glyph_in_place(self) -> None:
        for stroke in (0, 3):
            plain, _, _ = self.render(None, stroke=stroke)
            colored, record, _ = self.render([{"start": 0, "end": 2, "font_color": RED}], stroke=stroke)
            self.assertTrue(record["rich"])
            red = self.red(colored)
            self.assertTrue(red[:, :300].any())
            self.assertFalse(red[200:].any())
            # 색을 뺀 잉크 자리는 부분 스타일이 없을 때와 거의 같다
            moved = np.abs((plain[:, :, 1] < 128).astype(int) - (colored[:, :, 1] < 128).astype(int)).sum()
            self.assertLess(moved, (plain[:, :, 1] < 128).sum() * 0.12)

    def test_bigger_span_shares_the_baseline_and_overflows_without_shrinking(self) -> None:
        image, record, rich = self.render([{"start": 0, "end": 2, "font_scale": 3.0, "font_color": RED}], text="안녕하세요", inner=(200, 100, 200, 200))
        self.assertEqual([run.font_size for run in rich[0]], [120, 40])
        self.assertGreater(record["lines"][0]["w"], 200)
        self.assertGreater(record["lines"][0]["h"], 100)
        red_rows = np.where(self.red(image).any(axis=1))[0]
        self.assertGreater(red_rows.max() - red_rows.min(), 80)
        dark = image.max(axis=2) < 100
        dark_rows = np.where(dark.any(axis=1))[0]
        # 기준선이 같으므로 작은 글자의 아래쪽은 큰 글자의 아래쪽 근처, 위쪽은 훨씬 아래다
        self.assertLess(abs(int(red_rows.max()) - int(dark_rows.max())), 25)
        self.assertGreater(dark_rows.min() - red_rows.min(), 40)

    def test_soft_bold_keeps_each_color(self) -> None:
        # 굵게(번짐)를 켜도 부분 글자색이 한 색으로 덮이지 않는다
        image, _, rich = self.render([{"start": 0, "end": 2, "font_color": RED, "font_bold": True, "font_style": "etc"},
                                      {"start": 2, "end": 5, "font_color": "#0000ff"}], stroke=3, font_bold=True)
        self.assertTrue(self.red(image).any())
        self.assertTrue(((image[:, :, 2] - image[:, :, 1]) > 120).any())
        self.assertTrue((image.max(axis=2) < 100).any())

    def test_vertical_writing_ignores_spans(self) -> None:
        self.assertIsNone(self.render([{"start": 0, "end": 2, "font_color": RED}], force_vertical=True)[2])


if __name__ == "__main__":
    unittest.main()
