# 원본 일본어 서체 판정과 자동 스타일 적용을 검증하는 테스트
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import app
from pipeline import source_font_match as matcher

TEXT = "俺たちは特別な\nことをしていた"


def draw_page(font_name: str, size: int = 34):
    """세로쓰기 두 줄을 그린 쪽과, 그 줄 상자를 돌려준다."""
    path, index = matcher.reference_fonts()[font_name]
    font = ImageFont.truetype(path, size, index=index)
    image = Image.new("L", (400, 500), 255)
    draw = ImageDraw.Draw(image)
    lines = []
    for column, line in enumerate(TEXT.split("\n")):
        x = 260 - column * int(size * 1.6)
        for row, char in enumerate(line):
            draw.text((x, 80 + (row + 0.5) * size), char, font=font, fill=0, anchor="mm")
        lines.append({"bbox": [x - size // 2, 80, size, len(line) * size]})
    cluster = {"text": TEXT, "orientation": "vertical", "matched_cluster": [1], "source_region_ref": "tg:1", "bounding_rect": [100, 40, 260, 400]}
    return np.array(image), cluster, {1: {"text_group_id": 1, "lines": lines}}


@unittest.skipUnless(matcher.reference_fonts(), "일본어 기준 글꼴이 없음")
class SourceFontMatchTest(unittest.TestCase):
    def kind(self, name, mutate=None):
        gray, cluster, groups = draw_page(name)
        if mutate:
            mutate(cluster, groups)
        return matcher.classify(matcher.measure_cluster(gray, cluster, groups))["kind"]

    def test_tells_families_and_weight_apart(self) -> None:
        for name, kind in (("gothic5", "gothic_medium"), ("gothic3", "gothic"), ("antique", "antique"), ("mincho3", "mincho"), ("gothic8", "heavy")):
            self.assertEqual(self.kind(name), kind, name)

    def test_finds_lines_when_boxes_are_out_of_order_or_extra(self) -> None:
        def mutate(cluster, groups):
            groups[1]["lines"] = [{"bbox": [20, 60, 30, 200]}, *reversed(groups[1]["lines"])]

        self.assertEqual(self.kind("antique", mutate), "antique")

    def test_split_piece_uses_the_parent_group(self) -> None:
        self.assertEqual(self.kind("antique", lambda cluster, _: cluster.update(matched_cluster=[], source_region_ref="tg:1/s0")), "antique")

    def test_measures_glyph_size(self) -> None:
        for size in (26, 34, 50):
            gray, cluster, groups = draw_page("antique", size)
            groups[1]["lines"][0]["bbox"][2] += 14  # 후리가나까지 묶인 넓은 상자
            self.assertAlmostEqual(matcher.classify(matcher.measure_cluster(gray, cluster, groups))["glyph_px"], size, delta=size * 0.05)

    def test_text_without_lines_is_unknown(self) -> None:
        self.assertEqual(self.kind("antique", lambda _, groups: groups.clear()), "unknown")


class SourceFontStyleTest(unittest.TestCase):
    def test_styles_replace_the_old_automatic_choice(self) -> None:
        clusters = [
            {"render_hint_final": "memory_serif", "source_font": {"kind": "gothic"}},
            {"render_hint_final": "normal", "source_font": {"kind": "heavy"}},
            {"render_hint_final": "memory_serif", "source_font": {"kind": "unknown"}},
            {"render_hint_final": "serif_emphasis", "processing_basis": "boundary_based", "source_font": {"kind": "unknown"}},
            {"render_hint_final": "serif_emphasis", "processing_basis": "text_based", "source_font": {"kind": "unknown"}},
            {"render_hint_final": "impact"},
        ]
        integrated = {"clusters": clusters}
        self.assertTrue(matcher.apply_styles(integrated, matcher.styles_for(None)))
        self.assertEqual([c["render_hint_final"] for c in clusters], ["normal", "bold", "normal", "bold", "serif_emphasis", "impact"])
        self.assertFalse(matcher.apply_styles(integrated, matcher.styles_for(None)))
        # 대응표를 바꿔도 처음의 자동 판정에서 다시 정한다.
        matcher.apply_styles(integrated, matcher.styles_for({"heavy": "impact", "unknown": "normal"}))
        self.assertEqual([c["render_hint_final"] for c in clusters], ["normal", "impact", "normal", "normal", "normal", "impact"])

    def test_unknown_styles_fall_back_to_defaults(self) -> None:
        self.assertEqual(matcher.styles_for({"gothic": "etc", "heavy": "auto", "없음": "bold"}), matcher.DEFAULT_STYLES)

    def test_saving_keeps_user_edits_newer_than_the_translation(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            integrated, guidance = Path(folder) / "p_integrated.json", Path(folder) / "p_overlay_guidance.json"
            integrated.write_text("{}", encoding="utf-8")
            guidance.write_text("{}", encoding="utf-8")
            os.utime(integrated, ns=(10**18, 10**18))
            os.utime(guidance, ns=(10**18 + 10**6, 10**18 + 10**6))
            app.write_integrated_keeping_time(integrated, {"clusters": []})
            self.assertEqual(json.loads(integrated.read_text(encoding="utf-8")), {"clusters": []})
            self.assertGreater(integrated.stat().st_mtime_ns, 10**18)
            self.assertTrue(app._overlay_is_newer_than_integrated(guidance, integrated))

    def test_only_new_pages_or_projects_with_a_table_change(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "project" / "work" / "json" / "p_integrated.json"
            path.parent.mkdir(parents=True)
            source = {"clusters": [{"text": "あ", "render_hint_final": "normal", "source_font": {"kind": "heavy", "version": matcher.VERSION}}]}
            record = {"id": "p", "integrated_json": str(path)}
            for session, new_page, expected in (({}, False, "normal"), ({}, True, "bold"), ({"overlay_source_fonts": {"heavy": "impact"}}, False, "impact")):
                path.write_text(json.dumps(source), encoding="utf-8")
                with patch.object(app, "load_session", return_value=session), patch.object(matcher, "reference_fonts", return_value={"x": ("", 0)}):
                    app.apply_source_fonts(record, new_page)
                self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["clusters"][0]["render_hint_final"], expected)


if __name__ == "__main__":
    unittest.main()
