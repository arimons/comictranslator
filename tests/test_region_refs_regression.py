"""영역 참조(region_ref) 회귀 fixture.

Step 3 재분석마다 영역 R 번호가 읽기 순서로 다시 매겨져, 번역(integrated)의 번호 공간과
현재 regions.json의 번호 공간이 어긋난다. 렌더러가 두 번호 공간을 같은 dict에서 섞으면
수동값·복원 억제가 다른 영역에 조용히 붙는다.

이 파일은 합성 JSON만 쓴다(실제 만화 번역문 없음).
- 특성 테스트: 지금도 통과해야 하는 동작(번호가 일치하는 정상 경로, 구형 숫자 키 호환)
- 사고 재현: 번역 번호와 현재 번호가 어긋난 경우. 단계 1에서는 expectedFailure였고
  단계 5(렌더러가 영역 참조로 전환)에서 통과로 바꿨다.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from pipeline import region_refs as rr
from pipeline import render_text_overlay as rto

PAGE_W, PAGE_H = 360, 240
ORIGINAL_GRAY = 60  # 원본 픽셀. 복원되면 이 값이 보인다.
MASKED_GRAY = 255  # 마스킹된(지워진) 픽셀

RECTS = {
    "A": [20, 20, 100, 80],
    "B": [140, 20, 100, 80],
    "C": [260, 20, 80, 80],
    "D": [20, 130, 100, 80],
}


def _region(region_id: int, tg: int, rect_key: str) -> dict:
    rect = RECTS[rect_key]
    return {
        "region_id": region_id,
        "type": "bubble",
        "anchor_ids": [tg],
        "bubble_rect": list(rect),
        "safe_text_rect": list(rect),
        "source_method": "synthetic",
    }


def _cluster(source_region_id: int, tg: int, rect_key: str, text: str = "테스트") -> dict:
    rect = RECTS[rect_key]
    return {
        "matched_cluster": [tg],
        "source_region_id": source_region_id,
        "sentence_id": source_region_id * 100,
        "location": "bubble",
        "text_translated": text,
        "bounding_rect": list(rect),
        "union_bbox": list(rect),
    }


def _cluster_multi(number: int, tgs: list[int], rect_key: str, segment: int | None = None, text: str = "테스트") -> dict:
    item = _cluster(number, tgs[0], rect_key, text)
    item["matched_cluster"] = list(tgs)
    if segment is not None:
        item["source_segment_index"] = segment
        item["sentence_id"] = number * 100 + segment
    return item


def _render(
    clusters: list[dict],
    regions: list[dict],
    overlay: dict | None = None,
    overlay_older: bool = False,
    manual_guidance: dict | None = None,
) -> tuple[np.ndarray, dict]:
    """합성 입력으로 apply_text_overlay를 돌려 (결과 이미지, overlay_layout)을 돌려준다."""
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        masked = np.full((PAGE_H, PAGE_W, 3), MASKED_GRAY, dtype=np.uint8)
        original = np.full((PAGE_H, PAGE_W, 3), ORIGINAL_GRAY, dtype=np.uint8)
        cv2.imwrite(str(tmp / "masked.png"), masked)
        cv2.imwrite(str(tmp / "original.png"), original)
        (tmp / "integrated.json").write_text(
            json.dumps({"clusters": clusters}, ensure_ascii=False), encoding="utf-8"
        )
        (tmp / "regions.json").write_text(
            json.dumps({"regions": regions}, ensure_ascii=False), encoding="utf-8"
        )
        guidance_path = None
        if overlay is not None:
            guidance_path = tmp / "overlay_guidance.json"
            guidance_path.write_text(json.dumps(overlay, ensure_ascii=False), encoding="utf-8")
            if overlay_older:  # regions.json·integrated보다 오래된 수동값(저장 시각 증거 없음)
                import os
                os.utime(guidance_path, (1_000_000, 1_000_000))
        guidance_kwargs = {}
        if manual_guidance is not None:
            (tmp / "manual_guidance.json").write_text(json.dumps(manual_guidance), encoding="utf-8")
            guidance_kwargs["manual_guidance_path"] = tmp / "manual_guidance.json"
        rto.apply_text_overlay(
            tmp / "masked.png",
            tmp / "integrated.json",
            tmp / "final.png",
            regions_json=tmp / "regions.json",
            original_image_path=tmp / "original.png",
            overlay_guidance_path=guidance_path,
            overlay_layout_output=tmp / "layout.json",
            **guidance_kwargs,
        )
        final = cv2.imread(str(tmp / "final.png"))
        layout = json.loads((tmp / "layout.json").read_text(encoding="utf-8"))
        return final, layout


def _corner_pixel(final: np.ndarray, rect_key: str) -> int:
    """영역 사각형의 왼쪽 위 모서리 안쪽 픽셀. 글자가 닿지 않아 복원 여부만 드러난다."""
    x, y, _w, _h = RECTS[rect_key]
    return int(final[y + 1, x + 1, 0])


def _layout_entry_for_rect(layout: dict, rect_key: str) -> dict | None:
    target = RECTS[rect_key]
    for entry in layout.get("regions", {}).values():
        bbox = entry.get("bbox")
        if bbox and abs(bbox[0] - target[0]) <= 2 and abs(bbox[1] - target[1]) <= 2:
            return entry
    return None


class CurrentBehaviorTest(unittest.TestCase):
    """번호가 일치하는 정상 경로. 영역 참조 전환 뒤에도 같은 결과여야 한다."""

    def test_numeric_override_applies_to_matching_translation_group(self) -> None:
        clusters = [_cluster(1, 1, "A"), _cluster(2, 2, "B")]
        regions = [_region(1, 1, "A"), _region(2, 2, "B")]
        _final, layout = _render(clusters, regions, {"regions": {"2": {"font_size": 30}}})

        self.assertEqual(_layout_entry_for_rect(layout, "B")["font_size"], 30)
        self.assertNotEqual(_layout_entry_for_rect(layout, "A")["font_size"], 30)

    def test_empty_text_override_hides_only_that_group(self) -> None:
        clusters = [_cluster(1, 1, "A"), _cluster(2, 2, "B")]
        regions = [_region(1, 1, "A"), _region(2, 2, "B")]
        final, layout = _render(clusters, regions, {"regions": {"2": {"text_override": ""}}})

        self.assertIsNone(_layout_entry_for_rect(layout, "B"))
        self.assertIsNotNone(_layout_entry_for_rect(layout, "A"))
        # 빈 text_override는 원본 복원도 끈다.
        self.assertEqual(_corner_pixel(final, "B"), MASKED_GRAY)

    def test_untranslated_region_is_restored_when_numbers_agree(self) -> None:
        clusters = [_cluster(1, 1, "A")]
        regions = [_region(1, 1, "A"), _region(2, 2, "B")]
        final, _layout = _render(clusters, regions)

        self.assertEqual(_corner_pixel(final, "B"), ORIGINAL_GRAY)

    def test_renumbered_regions_do_not_move_translation_overrides(self) -> None:
        """영역이 하나 앞에 추가되어 regions 번호가 +1 되어도, 번역 번호 기준 수동값은 같은 대사에 남는다."""
        clusters = [_cluster(1, 1, "A"), _cluster(2, 2, "B")]
        regions = [_region(1, 9, "D"), _region(2, 1, "A"), _region(3, 2, "B")]
        _final, layout = _render(clusters, regions, {"regions": {"2": {"font_size": 30}}})

        self.assertEqual(_layout_entry_for_rect(layout, "B")["font_size"], 30)
        self.assertNotEqual(_layout_entry_for_rect(layout, "A")["font_size"], 30)


class FreeTextBoxTest(unittest.TestCase):
    """번역과 영역에 매칭되지 않아도 글자 입히기에서 직접 그린 자유 텍스트 박스("free:N")."""

    def test_free_box_is_drawn_where_no_region_exists(self) -> None:
        clusters = [_cluster(1, 1, "A")]
        regions = [_region(1, 1, "A")]
        overlay = {"key_scheme": rr.SCHEME, "regions": {"free:1": {"text_override": "자유", "safe_text_rect": RECTS["D"]}}}
        final, layout = _render(clusters, regions, overlay)

        entry = layout["regions"].get("free:1")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["overlay_ref_key"], "free:1")
        self.assertEqual(entry["bbox"], RECTS["D"])
        self.assertIsNone(entry["region_id"])
        x, y, w, h = RECTS["D"]
        self.assertLess(int(final[y:y + h, x:x + w].min()), MASKED_GRAY)
        # 번역 영역은 그대로 그려진다.
        self.assertIsNotNone(_layout_entry_for_rect(layout, "A"))

    def test_free_box_default_font_size_follows_page_dialogue(self) -> None:
        """큰 박스를 그려도 기본 글자 크기는 이 쪽 대사를 그린 크기(중앙값)를 넘지 않는다. 직접 정한 크기는 그대로다."""
        clusters = [_cluster(1, 1, "A", "가나"), _cluster(2, 2, "B", "다라")]
        regions = [_region(1, 1, "A"), _region(2, 2, "B")]
        big = [130, 110, 220, 125]
        overlay = {"key_scheme": rr.SCHEME, "regions": {"free:1": {"text_override": "자유", "safe_text_rect": big}}}
        _final, layout = _render(clusters, regions, overlay)
        dialogue = sorted(_layout_entry_for_rect(layout, key)["font_size"] for key in ("A", "B"))
        free_size = layout["regions"]["free:1"]["font_size"]
        self.assertLessEqual(free_size, max(dialogue))
        self.assertGreaterEqual(free_size, min(dialogue) - 1)

        # 비교: 대사가 없는 쪽에서는 상한 없이 박스를 채워 훨씬 크다(이 테스트 페이지에는 원본 글자 크기 정보가 없다).
        _final, alone = _render([], [_region(1, 1, "A")], overlay)
        self.assertGreater(alone["regions"]["free:1"]["font_size"], free_size)

        overlay["regions"]["free:1"]["font_size"] = 60
        _final, manual = _render(clusters, regions, overlay)
        self.assertEqual(manual["regions"]["free:1"]["font_size"], 60)

    def test_chosen_direction_wins_over_short_line_guess(self) -> None:
        """「……나…」가 좁은 상자에서 두 줄이 되면 가로를 골라도 점이 세로로 서던 문제(2027-01-02)."""
        def entry(**mode) -> dict:
            box = {"text_override": "……\n나…", "safe_text_rect": RECTS["D"], **mode}
            return _render([], [_region(1, 1, "A")], {"key_scheme": rr.SCHEME, "regions": {"free:1": box}})[1]["regions"]["free:1"]

        auto = entry()
        self.assertTrue(auto["draw"]["vertical_dot_run"])
        # 자동 배치가 점을 세워 그렸으면 편집기에도 세로로 알리고, 첫 편집 때 한 열로 고정되게 한다.
        self.assertEqual((auto["writing_mode"], auto["text_layout"]), ("vertical", "……나…"))
        for extra in ({}, {"font_size": 20}):
            chosen = entry(force_horizontal=True, **extra)
            self.assertFalse(chosen["draw"]["vertical_dot_run"])
            self.assertEqual((chosen["writing_mode"], chosen["lines"]), ("horizontal", ["……", "나…"]))
        self.assertTrue(entry(force_vertical=True)["draw"]["vertical_dot_run"])

    def test_free_box_without_text_is_not_drawn(self) -> None:
        overlay = {"key_scheme": rr.SCHEME, "regions": {"free:1": {"text_override": "", "safe_text_rect": RECTS["D"]}}}
        _final, layout = _render([_cluster(1, 1, "A")], [_region(1, 1, "A")], overlay)
        self.assertNotIn("free:1", layout["regions"])

    def test_reconcile_keeps_free_box_after_regions_change(self) -> None:
        guidance = {"key_scheme": rr.SCHEME, "regions_by_ref": {
            "free:1": {"text_override": "자유", "safe_text_rect": RECTS["D"]},
            "tg:1": {"font_size": 30},
        }}
        # 영역이 바뀌어 tg:1이 사라져도 자유 박스는 보관함으로 가지 않는다.
        result, report = rr.reconcile_overlay_guidance(guidance, [_region(1, 2, "B")])
        self.assertEqual(result["regions_by_ref"]["free:1"], guidance["regions_by_ref"]["free:1"])
        self.assertNotIn("free:1", report["stashed"])
        self.assertNotIn("free:1", result.get(rr.UNMATCHED_FIELD) or {})

    def test_normalize_treats_free_key_as_ref(self) -> None:
        result, report = rr.normalize_overlay_guidance({"regions": {"free:3": {"text_override": "x"}}}, {"clusters": []}, [])
        self.assertIn("free:3", result["regions_by_ref"])
        self.assertEqual(report["stashed"], {})


class NumberSpaceCollisionTest(unittest.TestCase):
    """번역 번호와 현재 regions 번호가 어긋난 사고. 설계안 단계 5 뒤에 통과해야 한다."""

    def test_new_region_sharing_a_translation_number_is_still_restored(self) -> None:
        """번역은 {1:TG1}뿐인데 현재 R1이 다른 영역(TG9)이면, TG9 영역은 번역이 없으니 원본을 복원해야 한다.

        지금은 번역의 source_region_id 1과 현재 region_id 1이 같다고 보고 복원을 건너뛴다.
        """
        clusters = [_cluster(1, 1, "A")]
        regions = [_region(1, 9, "D"), _region(2, 1, "A")]
        final, _layout = _render(clusters, regions)

        self.assertEqual(_corner_pixel(final, "D"), ORIGINAL_GRAY)

    def test_suppression_of_a_vanished_group_does_not_hide_another_region(self) -> None:
        """00011 사고 구조: 번역 묶음 2(TG2)의 빈 text_override가, TG2가 사라진 뒤 현재 R2(TG9)의 복원을 막는다."""
        clusters = [_cluster(1, 1, "A"), _cluster(2, 2, "B")]
        regions = [_region(1, 1, "A"), _region(2, 9, "D")]
        # TG2는 비활성화되어 현재 regions에 없고, 번호 2는 새 영역(TG9)이 가져갔다.
        # 번역 묶음 2(B)는 integrated에 남아 있어 그대로 그려진다.
        overlay = {"regions": {"2": {"text_override": ""}}}
        final, _layout = _render(clusters, regions, overlay)

        # 억제는 번역 묶음 2(B 자리)에만 적용되어야 한다. 현재 R2(D)는 번역이 없으니 원본이 복원되어야 한다.
        self.assertEqual(_corner_pixel(final, "D"), ORIGINAL_GRAY)


class RefRendererTest(unittest.TestCase):
    """영역 참조 전환 뒤 렌더러 동작(설계안 T1, T5, T5b, T12)."""

    def test_t1_vanished_group_is_not_drawn_and_other_group_keeps_its_value(self) -> None:
        """00011 구조: TG2가 비활성화되고 TG3이 현재 R2가 되어도 폰트는 TG3 대사에 붙고, TG2의 묵은 번역은 그려지지 않는다."""
        clusters = [_cluster(1, 1, "A"), _cluster(2, 2, "B"), _cluster(3, 3, "C")]
        regions = [_region(1, 1, "A"), _region(2, 3, "C")]
        overlay = {"regions": {"2": {"text_override": ""}, "3": {"font_size": 30}}}
        _final, layout = _render(clusters, regions, overlay)

        self.assertEqual(_layout_entry_for_rect(layout, "C")["font_size"], 30)
        self.assertEqual(_layout_entry_for_rect(layout, "C")["region_id"], 2)  # 표시 번호는 현재 R 번호
        self.assertEqual(_layout_entry_for_rect(layout, "C")["region_ref"], "tg:3")
        self.assertIsNotNone(_layout_entry_for_rect(layout, "A"))
        self.assertIsNone(_layout_entry_for_rect(layout, "B"))

    def test_t2_renumbered_regions_keep_overrides_on_the_same_dialogue(self) -> None:
        clusters = [_cluster(1, 1, "A"), _cluster(2, 2, "B")]
        regions = [_region(1, 9, "D"), _region(2, 1, "A"), _region(3, 2, "B")]
        final, layout = _render(clusters, regions, {"regions": {"2": {"font_size": 30}}})

        self.assertEqual(_layout_entry_for_rect(layout, "B")["font_size"], 30)
        self.assertEqual(_layout_entry_for_rect(layout, "B")["region_id"], 3)
        self.assertEqual(_corner_pixel(final, "D"), ORIGINAL_GRAY)

    def test_legacy_number_without_translation_is_not_drawn_into_a_different_region(self) -> None:
        """번역에 없는 번호 키의 text_override가 번호만 같은 다른 현재 영역에 그려지던 문제."""
        clusters = [_cluster(2, 2, "B")]
        regions = [_region(1, 9, "D"), _region(2, 2, "B")]
        final, layout = _render(clusters, regions, {"regions": {"1": {"text_override": "수동"}}}, overlay_older=True)

        self.assertIsNone(_layout_entry_for_rect(layout, "D"))
        self.assertEqual(_corner_pixel(final, "D"), ORIGINAL_GRAY)

    def test_legacy_direct_input_saved_after_regions_follows_current_number(self) -> None:
        """리뷰 지적 6: regions.json보다 나중에 저장된 번호 키는 번역 없는 영역의 현재 R 번호로 해석한다."""
        clusters = [_cluster(2, 2, "B")]
        regions = [_region(1, 9, "D"), _region(2, 2, "B")]
        _final, layout = _render(clusters, regions, {"regions": {"1": {"text_override": "수동"}}})

        self.assertEqual(_layout_entry_for_rect(layout, "D")["text_source"], "수동")

    def test_ref_keyed_text_override_draws_into_untranslated_region(self) -> None:
        clusters = [_cluster(1, 1, "A")]
        regions = [_region(1, 1, "A"), _region(2, 9, "D")]
        guidance = rr.dual_write_guidance({"regions_by_ref": {"tg:9": {"text_override": "수동"}}}, {"clusters": clusters}, regions)
        _final, layout = _render(clusters, regions, guidance)

        entry = _layout_entry_for_rect(layout, "D")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["text_source"], "수동")
        self.assertEqual(entry["region_ref"], "tg:9")

    def test_t5_split_region_attaches_segments_to_children_and_stashes_group_value(self) -> None:
        clusters = [_cluster_multi(1, [10], "A", segment=1, text="앞"), _cluster_multi(1, [13], "B", segment=2, text="뒤")]
        regions = [_region(1, 10, "A"), _region(2, 13, "B")]
        _final, layout = _render(clusters, regions, {"regions": {"1": {"font_size": 31}}})

        self.assertEqual(_layout_entry_for_rect(layout, "A")["text_source"], "앞")
        self.assertEqual(_layout_entry_for_rect(layout, "B")["text_source"], "뒤")
        # 갈라지기 전 영역 전체에 걸린 수동값은 어느 자식에도 자동으로 붙지 않는다(A1).
        self.assertNotEqual(_layout_entry_for_rect(layout, "A")["font_size"], 31)
        self.assertNotEqual(_layout_entry_for_rect(layout, "B")["font_size"], 31)

    def test_t5b_shrunk_region_moves_override_to_remaining_tg(self) -> None:
        """TG2,3이 한 영역이었다가 TG2가 빠져 TG3만 남아도 수동값은 남은 영역에 붙는다."""
        clusters = [_cluster_multi(1, [2, 3], "C")]
        regions = [_region(1, 3, "C")]
        _final, layout = _render(clusters, regions, {"regions": {"1": {"font_size": 30}}})

        self.assertEqual(_layout_entry_for_rect(layout, "C")["font_size"], 30)

    def test_without_regions_json_falls_back_to_number_keys(self) -> None:
        """regions.json이 없으면(구형 실행) 예전처럼 번역 번호 키로 찾는다."""
        cluster = _cluster(2, 2, "B")
        self.assertEqual(rto.overlay_override_for_cluster(cluster, {}, {"2": {"font_size": 30}}), {"font_size": 30})
        self.assertIsNone(rto.build_ref_context([cluster], None, {}))


class OldFileSeedRegionTest(unittest.TestCase):
    """재검토 N1: 구 regions.json의 TG 없는 수동 영역은 앱 projection과 렌더러가 같은 참조를 써야 한다."""

    GUIDANCE = {"manual_seed_points": [{"id": "manual_seed_1", "point": [60, 170]}]}
    SEED = {"region_id": 12001, "type": "bubble", "bubble_rect": list(RECTS["D"]), "anchor_ids": [],
            "source_method": "manual_bubble_seed_rescue"}

    def test_projection_and_renderer_agree_and_direct_input_is_drawn(self) -> None:
        app_ref = rr.annotate_regions([self.SEED], self.GUIDANCE)[0]["region_ref"]
        self.assertEqual(app_ref, "guide:manual_seed_1")
        overlay = {"key_scheme": "region_ref_v1", "regions_by_ref": {app_ref: {"text_override": "직접"}}, "regions": {}}
        overlay["legacy_digest"] = rr.legacy_digest({})
        clusters = [_cluster(1, 1, "A")]
        _final, layout = _render(clusters, [_region(1, 1, "A"), self.SEED], overlay, manual_guidance=self.GUIDANCE)
        self.assertEqual(_layout_entry_for_rect(layout, "D")["text_source"], "직접")

    def test_empty_text_override_hides_the_seed_region_and_blocks_restore(self) -> None:
        overlay = {"key_scheme": "region_ref_v1", "regions_by_ref": {"guide:manual_seed_1": {"text_override": ""}}, "regions": {},
                   "legacy_digest": rr.legacy_digest({})}
        final, layout = _render([_cluster(1, 1, "A")], [_region(1, 1, "A"), self.SEED], overlay, manual_guidance=self.GUIDANCE)
        self.assertIsNone(_layout_entry_for_rect(layout, "D"))
        self.assertEqual(_corner_pixel(final, "D"), MASKED_GRAY)


if __name__ == "__main__":
    unittest.main()


class RenderHintRefreshTest(unittest.TestCase):
    def test_refresh_does_not_rewrite_translation_numbers_or_refs(self) -> None:
        """update_integrated_render_hints가 source_region_id를 현재 R 번호로 덮어쓰지 않는다(번호 공간 혼용 방지)."""
        from pipeline import font_style_analyzer as fsa

        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            (tmp / "regions.json").write_text(json.dumps({"regions": [_region(1, 9, "D"), _region(2, 3, "C")]}), encoding="utf-8")
            integrated = {"clusters": [{**_cluster(3, 3, "C"), "source_region_ref": "tg:3"}]}
            (tmp / "integrated.json").write_text(json.dumps(integrated), encoding="utf-8")
            original = fsa._measure_region_style_features
            fsa._measure_region_style_features = lambda *a, **k: {2: {"anchor_style_features": {}}}
            try:
                fsa.update_integrated_render_hints(str(tmp / "integrated.json"), "sheet.jpg", str(tmp / "regions.json"))
            finally:
                fsa._measure_region_style_features = original
            cluster = json.loads((tmp / "integrated.json").read_text(encoding="utf-8"))["clusters"][0]
            self.assertEqual(cluster["source_region_id"], 3)
            self.assertEqual(cluster["source_region_ref"], "tg:3")


class RendererDigestTest(unittest.TestCase):
    def test_renderer_uses_the_same_raw_tg_digest_as_the_app(self) -> None:
        """재검토 v3 B: 앱이 TG 재부여로 보관한 값을 렌더러가 같은 참조 문자열의 다른 말풍선에 다시 붙이지 않는다."""
        old = rr.tg_digest([{"text_group_id": 2, "bounding_rect": RECTS["B"]}])
        overlay = {"key_scheme": "region_ref_v1", "legacy_digest": rr.legacy_digest({}), "regions": {},
                   "regions_by_ref": {"tg:2": {"font_size": 31, "_anchor": {"rect": RECTS["B"], "tg_digest": old}}}}
        clusters = [_cluster(1, 2, "D")]
        regions = [_region(1, 2, "D")]  # TG2가 전혀 다른 말풍선(D)이 됐다
        with tempfile.TemporaryDirectory() as raw:
            tmp = Path(raw)
            groups = [{"text_group_id": 2, "bounding_rect": RECTS["D"]}]
            (tmp / "p_text_groups.json").write_text(json.dumps(groups), encoding="utf-8")
            (tmp / "p_regions.json").write_text(json.dumps({"regions": regions}), encoding="utf-8")
            self.assertEqual(rto._load_raw_text_groups(tmp / "p_regions.json"), groups)  # apply_text_overlay가 읽는 경로
            ctx = rto.build_ref_context(clusters, tmp / "p_regions.json", overlay, text_groups=groups)
        self.assertEqual(ctx["overlay_guidance"]["regions_by_ref"], {})
