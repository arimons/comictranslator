"""글자 입히기 '박스 삭제'가 그 조각 자리를 원본으로 되돌리는지 검사한다."""
import unittest

import numpy as np

from pipeline.render_text_overlay import deleted_box_restore_rect, restore_deleted_overlay_boxes


def cluster(ref, segment, text_rect):
    return {
        "overlay_ref_mode": True,
        "overlay_ref": ref,
        "source_segment_index": segment,
        "matched_cluster_details": [{"bounding_rect": text_rect}],
    }


class DeletedBoxRestoreTest(unittest.TestCase):
    def test_text_based_single_segment_restores_erased_range(self):
        region = {"type": "unboxed", "erase_rect": [90, 90, 40, 60], "unboxed_rect": [88, 88, 44, 64]}
        rect = deleted_box_restore_rect(cluster("tg:7", 2, [100, 100, 20, 30]), region, shares_region=False)
        self.assertEqual(rect, [90, 90, 40, 60])

    def test_shared_bubble_restores_only_own_text_inside_bubble(self):
        region = {"type": "bubble", "bubble_rect": [50, 50, 200, 100]}
        rect = deleted_box_restore_rect(cluster("tg:5,7", 2, [60, 60, 20, 30]), region, shares_region=True)
        # 글자 bbox + 10px 여백, 말풍선 밖(왼쪽·위)은 잘라 낸다
        self.assertEqual(rect, [50, 50, 40, 50])

    def test_restores_only_deleted_segment_pixels(self):
        image = np.zeros((200, 300, 3), dtype=np.uint8)
        original = np.full((200, 300, 3), 255, dtype=np.uint8)
        clusters = [cluster("tg:5", 1, [20, 20, 20, 20]), cluster("tg:7", 2, [200, 100, 20, 20])]
        guidance = {"key_scheme": "region_ref_v1", "regions_by_ref": {"tg:7#2": {"restore_original": True, "text_override": "칫"}}}
        restored = restore_deleted_overlay_boxes(image, original, clusters, {}, guidance, {})
        self.assertEqual(restored, 1)
        self.assertEqual(int(image[110, 210, 0]), 255)
        self.assertEqual(int(image[30, 30, 0]), 0)


if __name__ == "__main__":
    unittest.main()
