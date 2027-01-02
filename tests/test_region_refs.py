"""pipeline/region_refs.py 단위 테스트. 합성 JSON만 쓴다."""
from __future__ import annotations

import unittest

from pipeline import region_refs as rr


def region(rid: int, tgs: list[int], rect: list[int], **extra) -> dict:
    return {"region_id": rid, "type": "bubble", "anchor_ids": tgs, "bubble_rect": rect, **extra}


def cluster(number: int, tgs: list[int], rect: list[int], segment: int | None = None, sentence: int | None = None) -> dict:
    item = {
        "source_region_id": number,
        "matched_cluster": tgs,
        "union_bbox": rect,
        "sentence_id": sentence if sentence is not None else number * 100 + (segment or 0),
    }
    if segment is not None:
        item["source_segment_index"] = segment
    return item


R_A, R_B, R_C = [10, 10, 100, 80], [200, 10, 100, 80], [10, 200, 100, 80]


class KeyFormatTest(unittest.TestCase):
    def test_parse_overlay_key_kinds(self) -> None:
        self.assertEqual(rr.parse_overlay_key("7"), ("legacy", "7", None))
        self.assertEqual(rr.parse_overlay_key("7:2"), ("legacy", "7", 2))
        self.assertEqual(rr.parse_overlay_key("7-2"), ("legacy", "7", 2))
        self.assertEqual(rr.parse_overlay_key("s:701"), ("legacy_sentence", "701", None))
        self.assertEqual(rr.parse_overlay_key("tg:10,13#2"), ("ref", "tg:10,13", 2))
        self.assertEqual(rr.parse_overlay_key("guide:manual_seed_1"), ("ref", "guide:manual_seed_1", None))

    def test_format_overlay_key_roundtrip(self) -> None:
        self.assertEqual(rr.format_overlay_key("tg:3"), "tg:3")
        self.assertEqual(rr.format_overlay_key("tg:3", 2), "tg:3#2")

    def test_parse_ref(self) -> None:
        self.assertEqual(rr.parse_ref("tg:10,13")["tg_ids"], (10, 13))
        parsed = rr.parse_ref("tg:10,13/s2")
        self.assertEqual((parsed["tg_ids"], parsed["split_order"]), ((10, 13), 2))
        self.assertEqual(rr.parse_ref("guide:manual_seed_5")["guide_id"], "manual_seed_5")
        self.assertEqual(rr.parse_ref("geo:t:120,340")["cx"], 120)
        self.assertEqual(rr.parse_ref("tg:6@edge_box_1")["suffix"], "edge_box_1")


class AnnotateTest(unittest.TestCase):
    def test_tg_ref_ignores_region_number_and_order(self) -> None:
        first = rr.annotate_regions([region(1, [3], R_A), region(2, [10, 13], R_B)])
        shifted = rr.annotate_regions([region(1, [9], R_C), region(2, [10, 13], R_B), region(3, [3], R_A)])
        self.assertEqual([r["region_ref"] for r in first], ["tg:3", "tg:10,13"])
        self.assertEqual(shifted[2]["region_ref"], "tg:3")
        self.assertEqual(shifted[1]["region_ref"], "tg:10,13")

    def test_original_is_not_modified(self) -> None:
        source = [region(1, [3], R_A)]
        rr.annotate_regions(source)
        self.assertNotIn("region_ref", source[0])

    def test_split_child_without_tg_uses_parent_tg_and_order(self) -> None:
        parent = [0, 0, 300, 100]
        regions = [
            region(1, [10], R_A, split_parent_rect=parent, split_order=0),
            {"region_id": 2, "type": "bubble", "bubble_rect": R_B, "split_parent_rect": parent, "split_order": 1},
        ]
        annotated = rr.annotate_regions(regions)
        self.assertEqual(annotated[0]["region_ref"], "tg:10")
        self.assertEqual(annotated[1]["region_ref"], "tg:10/s1")

    def test_manual_region_without_tg_uses_guide_id_then_geo(self) -> None:
        guided = {"region_id": 12001, "type": "bubble", "bubble_rect": R_A, "region_origin": "manual_seed_77"}
        bare = {"region_id": 12002, "type": "bubble", "bubble_rect": R_B, "source_method": "manual_bubble_seed_rescue"}
        annotated = rr.annotate_regions([guided, bare])
        self.assertEqual(annotated[0]["region_ref"], "guide:manual_seed_77")
        self.assertEqual(annotated[1]["region_ref"], "geo:b:250,50")
        self.assertTrue(annotated[1]["region_ref_weak"])

    def test_manual_edge_over_same_tg_shares_content_ref_but_not_instance(self) -> None:
        auto = rr.annotate_regions([region(1, [6], R_A)])[0]
        edge = rr.annotate_regions([region(1, [6], R_A, region_origin="edge_box_9")])[0]
        self.assertEqual(auto["region_ref"], edge["region_ref"])
        self.assertNotEqual(auto["region_instance_ref"], edge["region_instance_ref"])
        self.assertEqual(auto["region_instance_ref"], "auto|tg:6")

    def test_same_ref_collision_keeps_auto_key_and_suffixes_manual(self) -> None:
        annotated = rr.annotate_regions([
            region(1, [6], R_A, region_origin="edge_box_9"),
            region(2, [6], R_B),
        ])
        self.assertEqual(annotated[1]["region_ref"], "tg:6")
        self.assertEqual(annotated[0]["region_ref"], "tg:6@edge_box_9")
        self.assertTrue(annotated[0]["region_ref_collision"])
        self.assertTrue(rr.is_weak_ref(annotated[0]["region_ref"]))


class IntegratedGroupsTest(unittest.TestCase):
    def test_group_ref_is_tg_union_of_same_number(self) -> None:
        integrated = {"clusters": [
            cluster(2, [10], R_A, segment=1),
            cluster(2, [13], R_B, segment=2),
            cluster(3, [4], R_C),
        ]}
        refs = rr.integrated_cluster_refs(integrated)
        self.assertEqual(refs, {0: "tg:10,13", 1: "tg:10,13", 2: "tg:4"})

    def test_stored_source_region_ref_wins(self) -> None:
        item = cluster(1, [5], R_A)
        item["source_region_ref"] = "tg:5,6"
        self.assertEqual(rr.integrated_cluster_refs({"clusters": [item]}), {0: "tg:5,6"})

    def test_tg_less_group_matches_unique_current_region_else_geo(self) -> None:
        item = cluster(1, [], R_A)
        current = [region(1, [], R_A, region_origin="manual_seed_1")]
        self.assertEqual(rr.integrated_cluster_refs({"clusters": [item]}, current), {0: "guide:manual_seed_1"})
        self.assertTrue(rr.integrated_cluster_refs({"clusters": [item]}, None)[0].startswith("geo:"))


class ResolveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.regions = rr.annotate_regions([region(1, [1], R_A), region(2, [3], R_B)])

    def test_exact(self) -> None:
        res = rr.resolve("tg:3", None, self.regions)
        self.assertEqual((res["kind"], res["target_refs"]), (rr.EXACT, ["tg:3"]))

    def test_vanished_tg_is_unmatched_and_never_falls_back_to_a_number(self) -> None:
        res = rr.resolve("tg:2", {"rect": R_B, "region_id": 2}, self.regions)
        self.assertEqual(res["kind"], rr.UNMATCHED)

    def test_shrink_when_part_of_old_tg_set_remains(self) -> None:
        res = rr.resolve("tg:2,3", None, self.regions)
        self.assertEqual((res["kind"], res["target_refs"]), (rr.SHRINK, ["tg:3"]))

    def test_merge_when_old_ref_is_inside_new_region(self) -> None:
        regions = rr.annotate_regions([region(1, [10, 13], R_A)])
        res = rr.resolve("tg:13", None, regions)
        self.assertEqual((res["kind"], res["target_refs"]), (rr.MERGE, ["tg:10,13"]))

    def test_split_when_old_ref_spans_several_new_regions(self) -> None:
        regions = rr.annotate_regions([region(1, [10], R_A), region(2, [13], R_B)])
        res = rr.resolve("tg:10,13", None, regions)
        self.assertEqual((res["kind"], res["target_refs"]), (rr.SPLIT, ["tg:10", "tg:13"]))

    def test_partial_overlap_is_unmatched(self) -> None:
        regions = rr.annotate_regions([region(1, [2, 3], R_A)])
        self.assertEqual(rr.resolve("tg:1,2", None, regions)["kind"], rr.UNMATCHED)

    def test_guide_ref_needs_same_guide(self) -> None:
        regions = rr.annotate_regions([region(1, [], R_A, region_origin="manual_seed_1")])
        self.assertEqual(rr.resolve("guide:manual_seed_1", None, regions)["kind"], rr.EXACT)
        self.assertEqual(rr.resolve("guide:manual_seed_2", None, regions)["kind"], rr.UNMATCHED)

    def test_geo_needs_a_single_close_candidate(self) -> None:
        regions = rr.annotate_regions([region(1, [], R_A, source_method="manual_bubble_seed_rescue")])
        near = rr.resolve("geo:b:62,52", {"rect": [12, 12, 100, 80]}, regions)
        self.assertEqual(near["kind"], rr.GEO)
        self.assertEqual(rr.resolve("geo:b:400,400", None, regions)["kind"], rr.UNMATCHED)

    def test_iou_rematch_opens_only_when_tg_digest_changed(self) -> None:
        snapshot = {"rect": R_B, "tg_digest": "raw:old"}
        self.assertEqual(rr.resolve("tg:99", snapshot, self.regions, "raw:old")["kind"], rr.UNMATCHED)
        self.assertEqual(rr.resolve("tg:99", snapshot, self.regions, None)["kind"], rr.UNMATCHED)
        changed = rr.resolve("tg:99", snapshot, self.regions, "raw:new")
        self.assertEqual((changed["kind"], changed["target_refs"]), (rr.GEO, ["tg:3"]))

    def test_tg_digest_changes_with_ids_or_rects(self) -> None:
        a = rr.tg_digest([{"text_group_id": 1, "bounding_rect": R_A}])
        b = rr.tg_digest([{"text_group_id": 2, "bounding_rect": R_A}])
        self.assertNotEqual(a, b)
        self.assertEqual(a, rr.tg_digest([{"text_group_id": 1, "bounding_rect": R_A}]))


class NormalizeOverlayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.integrated = {"clusters": [
            cluster(1, [1], R_A),
            cluster(2, [2], R_B),
            cluster(3, [3], R_C, segment=1, sentence=301),
            cluster(3, [4], [150, 200, 100, 80], segment=2, sentence=302),
        ]}

    def test_latest_numeric_keys_follow_current_integrated_numbers(self) -> None:
        guidance = {"regions": {"2": {"font_size": 30}, "3:2": {"text_override": "x"}}}
        v1, report = rr.normalize_overlay_guidance(guidance, self.integrated, None, overlay_newer_than_integrated=True)
        self.assertEqual(set(v1["regions_by_ref"]), {"tg:2", "tg:3,4#2"})
        self.assertEqual(v1["regions_by_ref"]["tg:2"]["font_size"], 30)
        self.assertEqual(v1["regions_by_ref"]["tg:2"]["_anchor"]["region_ref"], "tg:2")
        self.assertEqual(report["stashed"], {})

    def test_segment_alias_and_sentence_key(self) -> None:
        guidance = {"regions": {"3-1": {"font_size": 20}, "s:302": {"font_size": 25}}}
        v1, _ = rr.normalize_overlay_guidance(guidance, self.integrated)
        self.assertEqual(v1["regions_by_ref"]["tg:3,4#1"]["font_size"], 20)
        self.assertEqual(v1["regions_by_ref"]["tg:3,4#2"]["font_size"], 25)

    def test_old_overlay_uses_anchor_rect_not_number(self) -> None:
        """번역을 다시 해서 번호가 달라진 뒤의 옛 수동값: 번호가 아니라 저장 때의 위치로 묶음을 찾는다."""
        guidance = {"regions": {"1": {"font_size": 33, "_anchor": {"rect": R_B, "region_id": 1}}}}
        v1, _ = rr.normalize_overlay_guidance(guidance, self.integrated, None, overlay_newer_than_integrated=False)
        self.assertEqual(list(v1["regions_by_ref"]), ["tg:2"])

    def test_old_overlay_with_unmatched_anchor_is_stashed(self) -> None:
        guidance = {"regions": {"2": {"font_size": 33, "_anchor": {"rect": [900, 900, 50, 50], "region_id": 2}}}}
        v1, report = rr.normalize_overlay_guidance(guidance, self.integrated, None, overlay_newer_than_integrated=False)
        self.assertEqual(v1["regions_by_ref"], {})
        self.assertIn("2", v1["unmatched_regions"])
        self.assertEqual(report["stashed"]["2"], "no_overlapping_region")

    def test_old_overlay_without_anchor_reads_current_number_and_is_marked(self) -> None:
        guidance = {"regions": {"2": {"font_size": 33}}}
        v1, _ = rr.normalize_overlay_guidance(guidance, self.integrated, None, overlay_newer_than_integrated=False)
        self.assertEqual(v1["regions_by_ref"]["tg:2"]["_migrated"], "legacy_unanchored")

    def test_number_missing_from_integrated_is_stashed_without_evidence(self) -> None:
        """번역에 없는 번호 키는 위치 기록(_anchor)도 저장 시각 증거도 없으면 번호로 찾지 않고 보관한다."""
        regions = [region(9, [], R_C)]
        v1, report = rr.normalize_overlay_guidance({"regions": {"9": {"text_override": "x"}}}, self.integrated, regions)
        self.assertEqual(v1["regions_by_ref"], {})
        self.assertEqual(report["stashed"]["9"], "legacy_number_unresolved")

    def test_number_missing_from_integrated_follows_current_number_when_saved_after_regions(self) -> None:
        """리뷰 지적 6: overlay가 regions.json보다 나중에 저장됐으면 번역 없는 영역의 직접 입력은 현재 R 번호로 해석한다."""
        regions = [region(9, [], R_C, source_method="manual_bubble_seed_rescue", region_origin="manual_seed_1")]
        v1, report = rr.normalize_overlay_guidance(
            {"regions": {"9": {"text_override": "x"}}}, self.integrated, regions, True, overlay_newer_than_regions=True)
        self.assertEqual(list(v1["regions_by_ref"]), ["guide:manual_seed_1"])
        self.assertEqual(v1["regions_by_ref"]["guide:manual_seed_1"]["_migrated"], "legacy_region_number")
        # 번역 묶음이 이미 그 영역을 쓰고 있으면(번호가 번역 번호) 현재 번호로 보지 않는다.
        v1, _ = rr.normalize_overlay_guidance({"regions": {"7": {"text_override": "x"}}}, self.integrated, [region(7, [2], R_B)], True,
                                              overlay_newer_than_regions=True)
        self.assertEqual(v1["regions_by_ref"], {})

    def test_unrelated_fields_survive(self) -> None:
        guidance = {"regions": {}, "eraser_rects": [[1, 2, 3, 4]], "unmatched_regions": {"7": {"x": 1}}}
        v1, _ = rr.normalize_overlay_guidance(guidance, self.integrated)
        self.assertEqual(v1["eraser_rects"], [[1, 2, 3, 4]])
        self.assertEqual(v1["unmatched_regions"], {"7": {"x": 1}})

    def test_dual_write_then_read_trusts_refs_and_rollback_edit_wins(self) -> None:
        guidance = {"regions": {"2": {"font_size": 30}}}
        v1, _ = rr.normalize_overlay_guidance(guidance, self.integrated)
        saved = rr.dual_write_guidance(v1, self.integrated)
        self.assertEqual(saved["regions"], {"2": {"font_size": 30}})
        # 구 코드가 건드리지 않았으면 신형을 그대로 믿는다.
        again, report = rr.normalize_overlay_guidance(saved, self.integrated)
        self.assertEqual(report["source"], "regions_by_ref")
        self.assertEqual(list(again["regions_by_ref"]), ["tg:2"])
        # 롤백 기간에 구 코드가 regions를 고치면 구형이 이긴다.
        saved["regions"]["1"] = {"font_size": 44}
        edited, report = rr.normalize_overlay_guidance(saved, self.integrated)
        self.assertEqual(report["source"], "legacy_wins_after_rollback")
        self.assertEqual(set(edited["regions_by_ref"]), {"tg:1", "tg:2"})


class ReconcileOverlayTest(unittest.TestCase):
    def entry(self, ref: str, **value) -> dict:
        return {"regions_by_ref": {ref: dict(value)}}

    def test_t1_vanished_group_is_stashed_and_other_group_keeps_its_value(self) -> None:
        """00011 구조: 번역 묶음 2(TG2)가 사라지고 3(TG3)이 현재 R2가 되어도 수동값은 대사를 따라간다."""
        guidance = {"regions_by_ref": {
            "tg:2": {"text_override": "", "_anchor": {"rect": R_B}},
            "tg:3": {"font_size": 30},
        }}
        current = [region(1, [1], R_A), region(2, [3], R_C)]
        result, report = rr.reconcile_overlay_guidance(guidance, current)
        self.assertEqual(set(result["regions_by_ref"]), {"tg:3"})
        self.assertEqual(result["regions_by_ref"]["tg:3"]["font_size"], 30)
        self.assertEqual(result["regions_by_ref"]["tg:3"]["_anchor"]["region_id"], 2)
        self.assertIn("tg:2", result["unmatched_regions"])
        self.assertEqual(report["stashed"], {"tg:2": "no_region"})

    def test_t2_renumbering_alone_changes_nothing_but_the_displayed_number(self) -> None:
        guidance = {"regions_by_ref": {"tg:3": {"font_size": 30}}}
        current = [region(1, [9], R_C), region(2, [3], R_B)]
        result, report = rr.reconcile_overlay_guidance(guidance, current)
        self.assertEqual(list(result["regions_by_ref"]), ["tg:3"])
        self.assertEqual(report["moved"], {})
        self.assertEqual(result["regions_by_ref"]["tg:3"]["_anchor"]["region_id"], 2)

    def test_t4_merge_moves_single_source_and_stashes_conflict(self) -> None:
        merged = [region(1, [10, 13], R_A)]
        single, _ = rr.reconcile_overlay_guidance(self.entry("tg:10", font_size=20), merged)
        self.assertEqual(list(single["regions_by_ref"]), ["tg:10,13"])
        both = {"regions_by_ref": {"tg:10": {"font_size": 20}, "tg:13": {"font_size": 22}}}
        result, report = rr.reconcile_overlay_guidance(both, merged)
        self.assertEqual(result["regions_by_ref"], {})
        self.assertEqual(set(report["stashed"].values()), {"merge_conflict"})

    def test_t4b_merge_combines_pinned_text_with_other_piece_translation(self) -> None:
        # 사용자 결정(2026-12-07): 합친 영역은 조각마다 고정 글(없으면 번역문)을 읽기 순서로 이어 붙인다.
        merged = [region(1, [10, 13], [10, 10, 290, 80])]
        texts = {
            "tg:10": {"text": "번역 열", "rect": [200, 10, 100, 80]},   # 오른쪽 → 먼저 읽는다
            "tg:13": {"text": "번역 열셋", "rect": [10, 10, 100, 80]},
        }
        guidance = {"regions_by_ref": {
            "tg:13": {"text_override": "고친 열셋", "font_size": 22, "font_style": "handwritten",
                      "_anchor": {"rect": [10, 10, 100, 80]}},
        }}
        result, report = rr.reconcile_overlay_guidance(guidance, merged, piece_texts=texts)
        value = result["regions_by_ref"]["tg:10,13"]
        self.assertEqual(value["text_override"], "번역 열\n고친 열셋")
        self.assertEqual(value["font_style"], "handwritten")
        self.assertNotIn("font_size", value)
        self.assertEqual(report["stashed"], {"tg:13": "merge_combined"})
        self.assertIn("tg:13", result["unmatched_regions"])

        # 다시 맞춰도 그대로다(합친 값은 이제 정확히 일치하는 값).
        again, _ = rr.reconcile_overlay_guidance(result, merged, piece_texts=texts)
        self.assertEqual(again["regions_by_ref"]["tg:10,13"]["text_override"], "번역 열\n고친 열셋")

        # 고정 글이 없으면 예전처럼(혼자 오는 값은 옮기고, 글은 렌더가 번역문을 합친다).
        style_only, _ = rr.reconcile_overlay_guidance(self.entry("tg:10", font_size=20), merged, piece_texts=texts)
        self.assertEqual(style_only["regions_by_ref"]["tg:10,13"], {**style_only["regions_by_ref"]["tg:10,13"], "font_size": 20})
        self.assertNotIn("text_override", style_only["regions_by_ref"]["tg:10,13"])

    def test_t5_split_stashes_whole_value(self) -> None:
        split = [region(1, [10], R_A), region(2, [13], R_B)]
        result, report = rr.reconcile_overlay_guidance(self.entry("tg:10,13", font_size=20), split)
        self.assertEqual(result["regions_by_ref"], {})
        self.assertEqual(report["stashed"], {"tg:10,13": "split"})

    def test_t5b_shrink_moves_with_marker(self) -> None:
        current = [region(1, [3], R_A)]
        result, report = rr.reconcile_overlay_guidance(self.entry("tg:2,3#1", font_size=20), current)
        self.assertEqual(list(result["regions_by_ref"]), ["tg:3#1"])
        self.assertEqual(result["regions_by_ref"]["tg:3#1"]["_migrated"], "shrink")
        self.assertEqual(report["moved"], {"tg:2,3#1": "tg:3#1"})

    def test_t6_seed_region_follows_guide_id_and_is_stashed_when_deleted(self) -> None:
        guidance = self.entry("guide:manual_seed_5", font_size=20)
        moved = [region(1, [], R_B, region_origin="manual_seed_5")]
        result, _ = rr.reconcile_overlay_guidance(guidance, moved)
        self.assertEqual(list(result["regions_by_ref"]), ["guide:manual_seed_5"])
        gone = [region(1, [4], R_A)]
        result, report = rr.reconcile_overlay_guidance(guidance, gone)
        self.assertEqual(result["regions_by_ref"], {})
        self.assertIn("guide:manual_seed_5", report["stashed"])

    def test_t7_tg_less_split_child_stays_with_parent_and_order(self) -> None:
        parent = [0, 0, 300, 100]
        children = [
            region(1, [10], R_A, split_parent_rect=parent, split_order=0),
            {"region_id": 2, "type": "bubble", "bubble_rect": R_B, "split_parent_rect": parent, "split_order": 1},
        ]
        result, _ = rr.reconcile_overlay_guidance(self.entry("tg:10/s1", font_size=20), children)
        self.assertEqual(list(result["regions_by_ref"]), ["tg:10/s1"])

    def test_empty_current_regions_leaves_guidance_untouched(self) -> None:
        guidance = self.entry("tg:3", font_size=20)
        result, report = rr.reconcile_overlay_guidance(guidance, [])
        self.assertEqual(result, guidance)
        self.assertEqual(report["stashed"], {})

    def test_stash_keys_do_not_overwrite_earlier_stash(self) -> None:
        guidance = {"regions_by_ref": {"tg:2": {"font_size": 1}}, "unmatched_regions": {"tg:2": {"font_size": 99}}}
        result, _ = rr.reconcile_overlay_guidance(guidance, [region(1, [1], R_A)])
        self.assertEqual(result["unmatched_regions"]["tg:2"]["font_size"], 99)
        self.assertEqual(result["unmatched_regions"]["tg:2~2"]["font_size"], 1)

    def test_to_legacy_regions_uses_current_integrated_numbers(self) -> None:
        integrated = {"clusters": [cluster(5, [3], R_B), cluster(6, [4], R_C, segment=1)]}
        v1 = {"regions_by_ref": {"tg:3": {"font_size": 30}, "tg:4#1": {"text_override": "a"}, "tg:77": {"font_size": 1}}}
        legacy = rr.to_legacy_regions(v1, integrated)
        self.assertEqual(legacy, {"5": {"font_size": 30}, "6:1": {"text_override": "a"}})


class SpeakerReconcileTest(unittest.TestCase):
    def test_binding_key_seed_then_follow_renumbering(self) -> None:
        from pipeline.region_types import region_binding_key
        regions = [region(1, [3], R_A)]
        store = {"by_region": {region_binding_key(regions[0]): "hero"}}
        result, report = rr.reconcile_speakers(store, regions)
        self.assertEqual(result["by_region_ref"], {"tg:3": "hero"})
        renumbered = [region(5, [9], R_B), region(6, [3], R_A)]
        result, _ = rr.reconcile_speakers(result, renumbered)
        self.assertEqual(result["by_region_ref"], {"tg:3": "hero"})

    def test_a1_split_copies_to_all_children(self) -> None:
        store = {"by_region_ref": {"tg:10,13": "hero"}, "context_by_region_ref": {"tg:10,13": "memo"}}
        regions = [region(1, [10], R_A), region(2, [13], R_B)]
        result, report = rr.reconcile_speakers(store, regions)
        self.assertEqual(result["by_region_ref"], {"tg:10": "hero", "tg:13": "hero"})
        self.assertEqual(result["context_by_region_ref"], {"tg:10": "memo", "tg:13": "memo"})
        self.assertIn("tg:10,13", report["copied"])

    def test_a2_merge_keeps_equal_clears_different(self) -> None:
        regions = [region(1, [10, 13], R_A)]
        same, _ = rr.reconcile_speakers({"by_region_ref": {"tg:10": "hero", "tg:13": "hero"}}, regions)
        self.assertEqual(same["by_region_ref"], {"tg:10,13": "hero"})
        diff, report = rr.reconcile_speakers({"by_region_ref": {"tg:10": "hero", "tg:13": "rival"}}, regions)
        self.assertEqual(diff["by_region_ref"], {})
        self.assertEqual(report["cleared"], {"tg:10": "hero", "tg:13": "rival"})

    def test_unmatched_entry_stays_dormant_and_comes_back(self) -> None:
        store = {"by_region_ref": {"tg:2": "hero"}}
        gone, report = rr.reconcile_speakers(store, [region(1, [1], R_A)])
        self.assertEqual(gone["by_region_ref"], {"tg:2": "hero"})
        self.assertEqual(report["dormant"], ["tg:2"])
        back, _ = rr.reconcile_speakers(gone, [region(1, [1], R_A), region(2, [2], R_B)])
        self.assertEqual(back["by_region_ref"], {"tg:2": "hero"})


class ResolveClusterRefsTest(unittest.TestCase):
    def test_segments_attach_to_split_children_and_vanished_is_flagged(self) -> None:
        integrated = {"clusters": [
            cluster(1, [10], R_A, segment=1),
            cluster(1, [13], R_B, segment=2),
            cluster(1, [20], R_C, segment=3),
        ]}
        # 영역 {10,13,20}이 {10}, {13}으로 갈라지고 TG20은 사라졌다.
        current = [region(1, [10], R_A), region(2, [13], R_B)]
        refs = rr.resolve_cluster_refs(integrated, current)
        self.assertEqual([(r["ref"], r["kind"]) for r in refs], [("tg:10", rr.EXACT), ("tg:13", rr.EXACT), (None, rr.UNMATCHED)])
        self.assertEqual([r["vanished"] for r in refs], [False, False, True])

    def test_cluster_spanning_two_children_goes_to_the_one_with_most_tgs_then_reading_order(self) -> None:
        current = [region(1, [10, 11], R_A), region(2, [12], R_B)]
        spanning = {"clusters": [cluster(1, [10, 11, 12], R_A)]}
        self.assertEqual(rr.resolve_cluster_refs(spanning, current)[0]["ref"], "tg:10,11")
        tie = {"clusters": [cluster(1, [10, 12], R_A)]}
        tie_current = [region(1, [10], R_A), region(2, [12], R_B)]
        self.assertEqual(rr.resolve_cluster_refs(tie, tie_current)[0]["ref"], "tg:10")

    def test_no_current_regions_keeps_source_refs_and_never_flags_vanished(self) -> None:
        refs = rr.resolve_cluster_refs({"clusters": [cluster(1, [10], R_A)]}, [])
        self.assertEqual((refs[0]["ref"], refs[0]["vanished"]), ("tg:10", False))


class ProjectPageTest(unittest.TestCase):
    def test_projection_attaches_refs_without_touching_inputs(self) -> None:
        payload = {"regions": [region(1, [1], R_A), region(2, [3], R_B)]}
        integrated = {"clusters": [cluster(1, [1], R_A), cluster(5, [2, 3], R_B)], "glossary": {"x": 1}}
        overlay = {"regions": {"5": {"font_size": 30}}, "eraser_rects": [[1, 2, 3, 4]]}
        out = rr.project_page(payload, integrated, overlay, None, [{"text_group_id": 1, "bounding_rect": R_A}])

        self.assertEqual([r["region_ref"] for r in out["regions"]["regions"]], ["tg:1", "tg:3"])
        refs = [(c["source_region_ref"], c["resolved_region_ref"]) for c in out["integrated"]["clusters"]]
        self.assertEqual(refs, [("tg:1", "tg:1"), ("tg:2,3", "tg:3")])
        self.assertEqual(out["integrated"]["glossary"], {"x": 1})
        # 번역 묶음 5(TG2,3)의 수동값은 TG2가 사라진 뒤 현재 영역 tg:3으로 따라간다.
        self.assertEqual(list(out["overlay_guidance_v1"]["regions_by_ref"]), ["tg:3"])
        self.assertEqual(out["overlay_guidance_v1"]["eraser_rects"], [[1, 2, 3, 4]])
        self.assertNotIn("region_ref", payload["regions"][0])
        self.assertNotIn("resolved_region_ref", integrated["clusters"][0])
        self.assertEqual(overlay, {"regions": {"5": {"font_size": 30}}, "eraser_rects": [[1, 2, 3, 4]]})

    def test_projection_tolerates_missing_files(self) -> None:
        out = rr.project_page({}, [], {}, {}, [])
        self.assertEqual(out["overlay_guidance_v1"]["regions_by_ref"], {})
        self.assertEqual(out["integrated"], [])
        out = rr.project_page({"regions": []}, {"skipped": True}, None)
        self.assertEqual(out["integrated"], {"skipped": True})


class ReviewFixesTest(unittest.TestCase):
    """적대적 리뷰 지적 2·3·4·7."""

    def test_rollback_keeps_values_legacy_cannot_express_in_the_stash(self) -> None:
        """지적 3: 롤백 중 구 코드가 regions를 고치면 구형이 이기되, 구형에 없던 참조 전용 값은 보관함으로 간다."""
        integrated = {"clusters": [cluster(1, [1], R_A), cluster(2, [2], R_B, segment=1), cluster(2, [3], R_C, segment=2)]}
        v1 = {"regions_by_ref": {"tg:1": {"font_size": 10}, "tg:2,3#1": {"font_size": 20}, "tg:9": {"text_override": "직접"}}}
        saved = rr.dual_write_guidance(v1, integrated, [region(1, [1], R_A), region(3, [2, 3], R_B), region(2, [9], R_C)])
        self.assertIn("1", saved["regions"])
        self.assertNotIn("tg:9", {rr.format_overlay_key(k) for k in saved["regions"]})
        saved["regions"]["1"] = {"font_size": 99}  # 구 코드가 고침
        out, report = rr.normalize_overlay_guidance(saved, integrated, [region(1, [1], R_A), region(3, [2, 3], R_B), region(2, [9], R_C)])
        self.assertEqual(report["source"], "legacy_wins_after_rollback")
        self.assertEqual(out["regions_by_ref"]["tg:1"]["font_size"], 99)
        stashed_refs = {v.get("_unmatched_ref") for v in out["unmatched_regions"].values()}
        self.assertIn("tg:9", stashed_refs)

    def test_stashed_value_returns_when_the_region_comes_back(self) -> None:
        """지적 4: 분할로 보관된 값은 원상복구 재분석 때 다시 붙는다."""
        guidance = {"regions_by_ref": {"tg:2,3": {"font_size": 30}}}
        split = [region(1, [2], R_A), region(2, [3], R_B)]
        out, _ = rr.reconcile_overlay_guidance(guidance, split)
        self.assertEqual(out["regions_by_ref"], {})
        back, report = rr.reconcile_overlay_guidance(out, [region(1, [2, 3], R_A)])
        self.assertEqual(back["regions_by_ref"]["tg:2,3"]["font_size"], 30)
        self.assertEqual(back["regions_by_ref"]["tg:2,3"]["_migrated"], "restored")
        self.assertEqual(back["unmatched_regions"], {})
        # 아직 안 돌아온 값은 그대로 보관된다.
        still, _ = rr.reconcile_overlay_guidance(out, [region(1, [2], R_A)])
        self.assertEqual(still["regions_by_ref"], {})
        self.assertEqual(len(still["unmatched_regions"]), 1)

    def test_restore_never_overwrites_a_newer_value(self) -> None:
        guidance = {"regions_by_ref": {"tg:2,3": {"font_size": 30}}}
        out, _ = rr.reconcile_overlay_guidance(guidance, [region(1, [2], R_A), region(2, [3], R_B)])
        out["regions_by_ref"]["tg:2,3"] = {"font_size": 44}
        back, _ = rr.reconcile_overlay_guidance(out, [region(1, [2, 3], R_A)])
        self.assertEqual(back["regions_by_ref"]["tg:2,3"]["font_size"], 44)
        self.assertEqual(len(back["unmatched_regions"]), 1)

    def test_t8_segment_that_no_longer_exists_is_stashed_and_returns(self) -> None:
        """지적 7(T8): 재번역으로 세그먼트가 줄면 그 #k 값만 보관한다."""
        regions = [region(1, [3], R_A)]
        guidance = {"regions_by_ref": {"tg:3#1": {"font_size": 1}, "tg:3#2": {"font_size": 2}}}
        two = {"clusters": [cluster(1, [3], R_A, segment=1), cluster(1, [3], R_A, segment=2)]}
        one = {"clusters": [cluster(1, [3], R_A, segment=1)]}
        out, report = rr.reconcile_overlay_guidance(guidance, regions, segments=rr.segment_index_by_ref(one, regions))
        self.assertEqual(list(out["regions_by_ref"]), ["tg:3#1"])
        self.assertEqual(report["stashed"], {"tg:3#2": "segment_missing"})
        self.assertNotIn("2", rr.to_legacy_regions(out, one, regions))
        none = {"clusters": [cluster(1, [3], R_A)]}
        out2, _ = rr.reconcile_overlay_guidance(guidance, regions, segments=rr.segment_index_by_ref(none, regions))
        self.assertEqual(out2["regions_by_ref"], {})
        back, _ = rr.reconcile_overlay_guidance(out, regions, segments=rr.segment_index_by_ref(two, regions))
        self.assertEqual(set(back["regions_by_ref"]), {"tg:3#1", "tg:3#2"})
        # 번역이 없는 영역(세그먼트 정보 없음)은 #k도 건드리지 않는다.
        free, _ = rr.reconcile_overlay_guidance(guidance, regions, segments={})
        self.assertEqual(len(free["regions_by_ref"]), 2)

    def test_legacy_mirror_never_lets_direct_input_clobber_or_be_clobbered(self) -> None:
        """지적 2: 번역 번호와 현재 R 번호가 같은 숫자여도 구형 regions에서 서로 덮지 않는다."""
        integrated = {"clusters": [cluster(3, [4], R_B)]}
        regions = [region(1, [9], R_A), region(2, [8], R_C), region(3, [3], R_C), region(4, [4], R_B)]
        v1 = {"regions_by_ref": {"tg:3": {"text_override": "직접"}, "tg:4": {"font_size": 40}}}
        legacy = rr.to_legacy_regions(v1, integrated, regions)
        self.assertEqual(legacy, {"3": {"font_size": 40}})
        self.assertEqual(rr.legacy_key_map(v1, integrated, regions), {"tg:4": "3"})


class RawDigestTest(unittest.TestCase):
    """재검토 v3 S·B: digest는 원본 TG 재부여 신호로만 쓴다."""

    def test_tg_off_cycle_keeps_value_when_digest_is_unchanged(self) -> None:
        d = rr.tg_digest([{"text_group_id": 3, "bounding_rect": R_A}, {"text_group_id": 5, "bounding_rect": R_B}])
        guidance = {"regions_by_ref": {"tg:3,5": {"font_size": 44, "_anchor": {"rect": R_A, "tg_digest": d}}}}
        shrunk, _ = rr.reconcile_overlay_guidance(guidance, [region(8, [5], [391, 682, 44, 50])], d)
        self.assertEqual(shrunk["regions_by_ref"]["tg:5"]["font_size"], 44)
        back, _ = rr.reconcile_overlay_guidance(shrunk, [region(8, [3, 5], R_A)], d)
        self.assertEqual(back["regions_by_ref"]["tg:3,5"]["font_size"], 44)
        self.assertEqual(back["unmatched_regions"], {})

    def test_legacy_effective_digest_is_ignored_and_false_stash_returns(self) -> None:
        d = rr.tg_digest([{"text_group_id": 3, "bounding_rect": R_A}])
        legacy_live = {"regions_by_ref": {"tg:3,5": {"font_size": 44, "_anchor": {"rect": R_A, "tg_digest": "978a07d296a6384f"}}}}
        out, _ = rr.reconcile_overlay_guidance(legacy_live, [region(8, [5], [391, 682, 44, 50])], d)
        self.assertEqual(out["regions_by_ref"]["tg:5"]["font_size"], 44)
        stash = {"unmatched_regions": {"tg:5": {"font_size": 44, "_unmatched_ref": "tg:5", "_unmatched_key": "tg:5",
                                                  "_unmatched_reason": "tg_digest_changed", "_anchor": {"rect": R_B, "tg_digest": "7ec7f60844478a11"}}},
                 "regions_by_ref": {}}
        back, report = rr.reconcile_overlay_guidance(stash, [region(8, [3, 5], R_A)], d)
        self.assertEqual(back["regions_by_ref"]["tg:3,5"]["font_size"], 44)
        self.assertEqual(back["unmatched_regions"], {})

    def test_reissued_raw_tg_numbers_still_use_iou_only(self) -> None:
        old = rr.tg_digest([{"text_group_id": 2, "bounding_rect": R_B}])
        new = rr.tg_digest([{"text_group_id": 2, "bounding_rect": R_C}])
        guidance = {"regions_by_ref": {"tg:2": {"font_size": 30, "_anchor": {"rect": R_B, "tg_digest": old}}}}
        out, _ = rr.reconcile_overlay_guidance(guidance, [region(1, [2], R_C)], new)
        self.assertEqual(out["regions_by_ref"], {})


class PolicyTableTest(unittest.TestCase):
    def test_every_kind_has_a_policy_for_every_consumer(self) -> None:
        for kind in (rr.EXACT, rr.SHRINK, rr.MERGE, rr.SPLIT, rr.GEO, rr.UNMATCHED):
            for consumer in ("overlay", "speaker", "context"):
                self.assertIn((kind, consumer), rr.POLICY)


if __name__ == "__main__":
    unittest.main()


class LegacyOriginDerivationTest(unittest.TestCase):
    """리뷰 지적 1: 가이드 id가 없는 구 regions.json은 guidance에서 id를 파생하고, 실패하면 약한 참조로 취급한다."""

    def test_ubox_seed_edge_and_bubble_ids_are_derived_from_guidance(self) -> None:
        guidance = {
            "manual_regions": [
                {"id": "manual_ubox_1", "type": "unboxed", "unboxed_rect": [100, 100, 50, 60]},
                {"id": "manual_bubble_2", "type": "bubble", "bubble_rect": [300, 300, 80, 80]},
            ],
            "manual_seed_points": [{"id": "manual_seed_3", "point": [520, 520]}, {"id": "manual_seed_4", "point": [900, 900]}],
            "virtual_walls": [
                {"box_id": "edge_box_5", "line": [[700, 700], [780, 700]]},
                {"box_id": "edge_box_5", "line": [[700, 780], [780, 780]]},
            ],
        }
        regions = [
            {"region_id": 1, "type": "unboxed", "unboxed_rect": [100, 100, 50, 60], "anchor_ids": [4], "source_method": "manual_ubox_guide"},
            {"region_id": 2, "type": "bubble", "bubble_rect": [300, 300, 80, 80], "anchor_ids": [], "method": "manual_bubble_guide"},
            {"region_id": 3, "type": "bubble", "bubble_rect": [480, 480, 100, 100], "anchor_ids": [], "source_method": "manual_bubble_seed_rescue"},
            {"region_id": 4, "type": "bubble", "bubble_rect": [690, 690, 110, 110], "anchor_ids": [7], "source_method": "manual_edge_barrier_rescue"},
        ]
        out = rr.annotate_regions(regions, guidance)
        self.assertEqual([r["region_origin"] for r in out], ["manual_ubox_1", "manual_bubble_2", "manual_seed_3", "edge_box_5"])
        self.assertEqual(out[0]["region_instance_ref"], "manual_ubox_1|tg:4")
        self.assertEqual(out[2]["region_ref"], "guide:manual_seed_3")

    def test_underivable_origin_is_weak_and_never_compared_strictly(self) -> None:
        region = {"region_id": 1, "type": "unboxed", "unboxed_rect": [1, 1, 5, 5], "anchor_ids": [4], "source_method": "manual_ubox_guide"}
        out = rr.annotate_regions([region], {})[0]
        self.assertEqual(out["region_instance_ref"], "method:manual_ubox_guide|tg:4")
        self.assertTrue(rr.instance_ref_is_weak(out["region_instance_ref"]))
        self.assertTrue(rr.instance_ref_is_weak(rr.instance_ref_of(region)))


class ReviewMergeMemoTest(unittest.TestCase):
    def test_merge_with_different_memos_keeps_all_of_them_in_a_stash(self) -> None:
        """리뷰 지적 5(A2): 합침 때 서로 다른 번역 메모는 비우지 않고 전부 보관한다. 화자는 설계대로 비운다."""
        regions = [region(1, [10, 13], R_A)]
        store = {"context_by_region_ref": {"tg:10": "메모A", "tg:13": "메모B"}, "by_region_ref": {"tg:10": "a", "tg:13": "b"}}
        out, report = rr.reconcile_speakers(store, regions)
        self.assertEqual(out["context_by_region_ref"], {})
        self.assertEqual(out["unmatched_context_by_region_ref"], {"tg:10": "메모A", "tg:13": "메모B"})
        self.assertEqual(out["by_region_ref"], {})
        self.assertNotIn("unmatched_context_by_region_ref", rr.reconcile_speakers({"context_by_region_ref": {"tg:10": "같음", "tg:13": "같음"}}, regions)[0])


class McpIntegratedRefTest(unittest.TestCase):
    def test_resolve_cluster_refs_gives_current_ref_for_mcp_payload(self) -> None:
        integrated = {"clusters": [cluster(4, [5], R_A)]}
        refs = rr.resolve_cluster_refs(integrated, [region(2, [5], R_A)])
        self.assertEqual(refs[0]["ref"], "tg:5")


class TgDigestGuardTest(unittest.TestCase):
    """재검토 R1: TG 번호가 전부 새로 매겨졌으면(digest 변경) 같은 참조 문자열이어도 바로 붙이지 않는다(설계 A7)."""

    def test_exact_ref_with_changed_digest_goes_through_iou(self) -> None:
        snap = {"rect": R_B, "tg_digest": "raw:old"}
        other_place = [region(1, [2], R_C)]  # 같은 TG2지만 전혀 다른 말풍선
        res = rr.resolve("tg:2", snap, other_place, "raw:new")
        self.assertEqual(res["kind"], rr.UNMATCHED)
        same_place = [region(1, [2], R_B)]
        self.assertEqual(rr.resolve("tg:2", snap, same_place, "raw:new")["kind"], rr.GEO)
        self.assertEqual(rr.resolve("tg:2", snap, other_place, "raw:old")["kind"], rr.EXACT)
        # 현재 digest를 모르면(렌더러 등) 예전처럼 정확 일치로 본다.
        self.assertEqual(rr.resolve("tg:2", snap, other_place, None)["kind"], rr.EXACT)

    def test_live_value_after_tg_renumbering_is_not_kept_on_another_bubble(self) -> None:
        guidance = {"regions_by_ref": {"tg:2": {"font_size": 30, "_anchor": {"rect": R_B, "tg_digest": "raw:old"}}}}
        out, report = rr.reconcile_overlay_guidance(guidance, [region(1, [2], R_C)], "raw:new")
        self.assertEqual(out["regions_by_ref"], {})
        self.assertEqual(len(out["unmatched_regions"]), 1)

    def test_stash_does_not_return_to_a_different_bubble_after_renumbering(self) -> None:
        stash = {"tg:2": {"font_size": 30, "_unmatched_ref": "tg:2", "_unmatched_key": "tg:2", "_unmatched_reason": "no_region",
                          "_anchor": {"rect": R_B, "tg_digest": "raw:old"}}}
        moved = {"unmatched_regions": stash, "regions_by_ref": {}}
        out, _ = rr.reconcile_overlay_guidance(moved, [region(1, [2], R_C)], "raw:new")
        self.assertEqual(out["regions_by_ref"], {})
        same, _ = rr.reconcile_overlay_guidance(moved, [region(1, [2], R_C)], "raw:old")
        self.assertIn("tg:2", same["regions_by_ref"])  # digest가 같으면 원래대로 돌아온다

    def test_stash_without_digest_returns_only_if_geometry_agrees(self) -> None:
        """digest가 없는 예전 보관분: 현재 digest를 알 때는 위치가 맞을 때만 돌아온다(보수적)."""
        def stash(rect):
            return {"unmatched_regions": {"tg:2": {"font_size": 30, "_unmatched_ref": "tg:2", "_unmatched_key": "tg:2", "_anchor": {"rect": rect}}},
                    "regions_by_ref": {}}
        out, _ = rr.reconcile_overlay_guidance(stash(R_B), [region(1, [2], R_C)], "raw:new")
        self.assertEqual(out["regions_by_ref"], {})
        near, _ = rr.reconcile_overlay_guidance(stash(R_B), [region(1, [2], R_B)], "raw:new")
        self.assertIn("tg:2", near["regions_by_ref"])
        unknown, _ = rr.reconcile_overlay_guidance(stash(R_B), [region(1, [2], R_C)], None)
        self.assertIn("tg:2", unknown["regions_by_ref"])

    def test_snapshot_records_the_digest(self) -> None:
        out, _ = rr.reconcile_overlay_guidance({"regions_by_ref": {"tg:2": {"font_size": 1}}}, [region(1, [2], R_B)], "raw:abc")
        self.assertEqual(out["regions_by_ref"]["tg:2"]["_anchor"]["tg_digest"], "raw:abc")


def test_split_piece_vanishes_with_its_parent_text():
    """나눈 조각은 자기 TG가 없다. 부모 대사의 영역을 지우면 조각의 앱 글자도 사라진다(제발 3권 10쪽 `같은 곳`)."""
    from pipeline.region_refs import resolve_cluster_refs

    clusters = [
        {"matched_cluster": [5], "source_region_ref": "tg:5", "source_region_id": 4, "source_region_rect": [857, 830, 85, 170]},
        {"matched_cluster": [], "source_region_ref": "tg:5/s1", "source_region_id": 5, "source_region_rect": [851, 901, 78, 216]},
    ]
    other = {"region_id": 1, "region_ref": "tg:3", "anchor_ids": [3], "type": "bubble", "bubble_rect": [0, 0, 50, 50]}
    assert [item["vanished"] for item in resolve_cluster_refs({"clusters": clusters}, [other])] == [True, True]
