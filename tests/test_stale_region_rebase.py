"""영역을 다시 분석한 뒤 번역(integrated)이 옛 영역을 가리킬 때, 현재 영역 기준으로 박스를 잡는지 검사한다."""
import unittest

from pipeline.render_text_overlay import cluster_region_is_stale, rebase_cluster_on_region


class StaleRegionRebaseTest(unittest.TestCase):
    def test_old_panel_sized_region_is_stale(self):
        # 사망플래그 2권 00022: 패널 전체를 말풍선으로 본 옛 영역 → 지금은 글자 하나짜리 텍스트 기반 영역
        cluster = {"location": "bubble", "source_region_rect": [143, 907, 689, 364]}
        region = {"type": "unboxed", "unboxed_rect": [328, 1057, 65, 108], "erase_rect": [336, 1070, 38, 82]}
        self.assertTrue(cluster_region_is_stale(cluster, region))
        rebased = rebase_cluster_on_region(cluster, region, shares_region=False)
        self.assertEqual(rebased["location"], "unboxed")
        self.assertEqual(rebased["unboxed_rect"], [328, 1057, 65, 108])
        self.assertEqual(rebased["union_bbox"], [328, 1057, 65, 108])

    def test_region_grown_around_old_position_is_not_stale(self):
        # 사망플래그 2권 00011: Edge 박스로 영역을 넓혔다. 옛 위치가 원문 자리라 그대로 쓴다.
        cluster = {"location": "unboxed", "source_region_rect": [410, 1074, 83, 291]}
        region = {"type": "bubble", "bubble_rect": [363, 1016, 163, 608]}
        self.assertFalse(cluster_region_is_stale(cluster, region))

    def test_small_shift_is_not_stale(self):
        cluster = {"location": "bubble", "source_region_rect": [937, 83, 272, 558]}
        region = {"type": "bubble", "bubble_rect": [934, 80, 278, 564]}
        self.assertFalse(cluster_region_is_stale(cluster, region))

    def test_shared_text_region_uses_segment_text_rect(self):
        cluster = {
            "location": "bubble",
            "source_region_rect": [0, 0, 1000, 1000],
            "matched_cluster_details": [{"bounding_rect": [2000, 100, 30, 80]}],
        }
        region = {"type": "unboxed", "unboxed_rect": [1990, 90, 200, 200]}
        rebased = rebase_cluster_on_region(cluster, region, shares_region=True)
        self.assertEqual(rebased["unboxed_rect"], [1992, 92, 46, 96])


if __name__ == "__main__":
    unittest.main()
