# CV 기반 폰트 스타일 판정 규칙을 검증하는 테스트
import unittest
import unicodedata
from pathlib import Path

from pipeline.font_style_analyzer import (
    _final_render_hint,
    _normalized_render_hint,
    _should_preserve_original_by_style,
)
from pipeline.render_text_overlay import font_path_for_cluster, font_path_for_style


class FontStyleAnalyzerTest(unittest.TestCase):
    def test_memory_serif_keeps_thin_small_lines_together(self) -> None:
        features = {
            "line_style_features": {
                "line_count": 2,
                "char_count": 10,
                "line_width_px": 25.0,
                "font_size_estimate": 26.1,
                "weight_ratio": 0.077,
                "line_stroke_width_px": 2.0,
                "line_ink_density": 0.224,
                "line_width_rel": 0.833,
                "line_ink_density_rel": 1.107,
                "line_shape_complexity_rel": 1.459,
            }
        }

        self.assertEqual(_final_render_hint("normal", features), "memory_serif")

    def test_memory_serif_does_not_steal_heavier_normal_dialogue(self) -> None:
        features = {
            "line_style_features": {
                "line_count": 3,
                "char_count": 18,
                "line_width_px": 37.0,
                "font_size_estimate": 38.0,
                "weight_ratio": 0.091,
                "line_stroke_width_px": 4.0,
                "line_ink_density": 0.225,
                "line_width_rel": 1.233,
                "line_ink_density_rel": 1.111,
                "line_shape_complexity_rel": 0.728,
            }
        }

        self.assertEqual(_final_render_hint("normal", features), "normal")

    def test_legacy_efx_hint_normalizes_to_serif_emphasis(self) -> None:
        self.assertEqual(_normalized_render_hint("efx"), "serif_emphasis")
        self.assertEqual(_final_render_hint("efx", {}), "serif_emphasis")

    def test_memory_serif_maps_to_nanum_square_round_regular_font(self) -> None:
        font_path = font_path_for_cluster(
            {"render_hint_final": "memory_serif"}, Path("Fonts/Freesentation-5Medium.ttf"), font_set="editorial_light"
        )

        self.assertEqual(font_path.resolve(), Path("Fonts/SqRoundCondR.ttf").resolve())

    def test_legacy_efx_cluster_maps_to_serif_emphasis_font(self) -> None:
        default_font = Path("Fonts/Freesentation-5Medium.ttf")
        font_path = font_path_for_cluster({"render_hint_final": "efx"}, default_font)
        emphasis_path = font_path_for_style("serif_emphasis", default_font)

        self.assertEqual(font_path, emphasis_path)

    def test_overlay_manual_serif_maps_to_nanum_square_round_regular_font(self) -> None:
        font_path = font_path_for_style("memory_serif", Path("Fonts/Freesentation-5Medium.ttf"))

        self.assertEqual(font_path.resolve(), Path("Fonts/SqRoundCondR.ttf").resolve())

    def test_overlay_manual_efx_and_serif_emphasis_map_to_atractor_font(self) -> None:
        # a트랙터는 재배포할 수 없어 git으로 추적하지 않는다(Fonts/README.md). 없는 환경에서는 건너뛴다.
        if not any(unicodedata.normalize("NFC", p.name) == "a트랙터.ttf" for p in Path("Fonts").glob("*.ttf")):
            self.skipTest("a트랙터.ttf 없음")
        default_font = Path("Fonts/Freesentation-5Medium.ttf")
        efx_path = font_path_for_style("efx", default_font)
        emphasis_path = font_path_for_style("serif_emphasis", default_font)

        self.assertEqual(efx_path, emphasis_path)
        self.assertTrue(efx_path.exists())
        self.assertEqual(unicodedata.normalize("NFC", efx_path.name), "a트랙터.ttf")

    def test_overlay_manual_handwritten_maps_to_nanum_gibbeum_font(self) -> None:
        font_path = font_path_for_style("handwritten", Path("Fonts/Freesentation-5Medium.ttf"))

        self.assertEqual(font_path.resolve(), Path("Fonts/NanumGiBbeumBarkEum.ttf").resolve())

    def test_long_dialogue_text_is_not_preserved_by_sparse_single_style_false_positive(self) -> None:
        features = {
            "line_style_features": {
                "line_count": 1,
                "char_count": 1,
                "line_width_rel": 3.714,
                "weight_ratio": 0.0215,
                "line_ink_density_rel": 0.129,
            }
        }

        preserve, reason = _should_preserve_original_by_style("口答えするな", features)

        self.assertFalse(preserve)
        self.assertIsNone(reason)


if __name__ == "__main__":
    unittest.main()


class WeightRuleTest(unittest.TestCase):
    """2026-12-04: 자동 semibold 제거, bold는 페이지 대사 대비 상대 기준."""

    def _features(self, ratio):
        return {"line_style_features": {"weight_ratio": ratio, "font_size_estimate": 26.0, "char_count": 15, "line_count": 3,
                                        "line_stroke_width_px": ratio * 26.0, "line_ink_density": 0.3}}

    def test_borderline_weight_is_normal(self) -> None:
        # 예전에는 0.105 이상이면 semibold였다(측정 잡음 범위).
        self.assertEqual(_final_render_hint("normal", self._features(0.117), page_weight_ratio=0.092), "normal")

    def test_clearly_heavier_than_page_is_bold(self) -> None:
        self.assertEqual(_final_render_hint("normal", self._features(0.14), page_weight_ratio=0.092), "bold")

    def test_without_page_baseline_only_model_bold_counts(self) -> None:
        self.assertEqual(_final_render_hint("normal", self._features(0.14)), "normal")
        self.assertEqual(_final_render_hint("bold", self._features(0.13)), "bold")


def test_render_hint_px_thresholds_follow_page_resolution():
    """2026-12-06: 판정의 px 기준값은 세로 1920px 기준이라 저해상도 페이지에서는 그만큼 줄여 본다."""
    from pipeline.font_style_analyzer import _final_render_hint, page_dialogue_weight_ratio

    big_short = {"line_style_features": {"short_label_candidate": True, "font_size_estimate": 50.0, "char_count": 3, "line_count": 1, "weight_ratio": 0.06}}
    assert _final_render_hint("normal", big_short) == "normal"  # 1920px 기준 50px는 큰 제목이 아니다
    low_res = {"line_style_features": {**big_short["line_style_features"], "page_scale": 0.5625}}
    assert _final_render_hint("normal", low_res) == "serif_emphasis"  # 1080px 페이지의 50px는 1920 기준 89px

    lines = {"weight_ratio": 0.08, "font_size_estimate": 40.0, "page_scale": 0.5}
    regions = {i: {"anchor_style_features": {1: dict(lines)}} for i in range(3)}
    assert page_dialogue_weight_ratio(regions) is None  # 0.5배 페이지에서 40px는 대사 기준(60px×0.5) 밖
    regions = {i: {"anchor_style_features": {1: {**lines, "page_scale": 1.0}}} for i in range(3)}
    assert page_dialogue_weight_ratio(regions) == 0.08
