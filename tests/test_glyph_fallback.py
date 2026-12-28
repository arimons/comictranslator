"""고른 글꼴에 없는 글자(💢 ♪ ♡)를 대체 글꼴로 그리는지 검사한다."""
import unittest

from PIL import Image, ImageDraw

from pipeline.render_text_overlay import (
    FONT_PATH,
    cached_truetype_font,
    draw_tracked_text,
    glyph_font,
    text_size,
)


class GlyphFallbackTest(unittest.TestCase):
    def setUp(self):
        self.font = cached_truetype_font(str(FONT_PATH), 42)
        self.draw = ImageDraw.Draw(Image.new("RGB", (400, 120), "white"))

    def test_missing_glyphs_use_fallback_fonts(self):
        self.assertTrue(glyph_font(self.font, "💢").path.endswith("NotoEmoji.ttf"))
        # 기본 글꼴은 ♡가 있을 수도 있으므로, ♡가 없는 글꼴로 대체를 확인한다.
        without_heart = cached_truetype_font(str(FONT_PATH.parent / "Freesentation-5Medium.ttf"), 42)
        self.assertTrue(glyph_font(without_heart, "♡").path.endswith("Pretendard-Medium.otf"))
        self.assertIs(glyph_font(self.font, "칫"), self.font)
        self.assertIs(glyph_font(self.font, "※"), self.font)

    def test_fallback_glyph_is_measured_and_drawn(self):
        width_plain, _ = text_size(self.draw, self.font, "않으려나")
        width_mark, _ = text_size(self.draw, self.font, "않으려나💢")
        self.assertGreater(width_mark - width_plain, 20)

        def ink_columns(text):
            image = Image.new("L", (400, 120), 255)
            draw_tracked_text(ImageDraw.Draw(image), (10, 20), text, self.font, 0)
            return image.point(lambda v: 255 if v < 128 else 0).getbbox()

        self.assertGreater(ink_columns("칫💢")[2], ink_columns("칫")[2] + 20)


def test_rotated_long_vowel_mark_uses_fallback_font() -> None:
    """세로쓰기에서 돌려 그리는 「ー」도 글꼴에 없으면 대체 글꼴로 그린다(2026-12-28 네모로 그려짐)."""
    from pathlib import Path

    from PIL import Image, ImageDraw

    from pipeline.render_text_overlay import draw_rotated_vertical_glyph, load_font

    font = load_font(Path(__file__).resolve().parent.parent / "Fonts" / "Freesentation-5Medium.ttf", 40)
    page = Image.new("RGB", (100, 100), "white")
    draw_rotated_vertical_glyph(ImageDraw.Draw(page), (30, 30), "ー", font, (0, 0, 0))
    ink = page.convert("L").point(lambda value: 255 if value < 128 else 0)
    left, top, right, bottom = ink.getbbox()
    assert bottom - top > (right - left) * 3  # 네모가 아니라 세로 막대


if __name__ == "__main__":
    unittest.main()
