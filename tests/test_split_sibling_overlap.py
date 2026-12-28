"""비스듬히 나눈 말풍선 두 칸의 글자가 서로 겹치지 않는지 확인한다."""
from __future__ import annotations

import unittest

import numpy as np
from PIL import Image, ImageDraw

from pipeline import render_text_overlay as rto

# 환생대성녀 7권 00009에서 겹쳤던 두 칸을 단순화한 좌표
PARENT = [355, 890, 340, 335]
RIGHT = {
    "region_id": 5, "region_ref": "tg:6/s0", "type": "bubble", "anchor_ids": [],
    "bubble_rect": [501, 890, 194, 245], "split_parent_rect": PARENT,
    "polygon": [[501, 903], [566, 1134], [655, 1101], [695, 1000], [680, 930], [620, 890], [516, 890]],
}
LEFT = {
    "region_id": 6, "region_ref": "tg:6", "type": "bubble", "anchor_ids": [6],
    "bubble_rect": [355, 895, 211, 330], "split_parent_rect": PARENT,
    "polygon": [[500, 903], [565, 1134], [540, 1200], [450, 1224], [380, 1180], [355, 1052], [386, 945], [448, 897]],
}


def _cluster(region: dict, text: str) -> dict:
    return {
        "overlay_ref_mode": True, "overlay_ref": region["region_ref"], "location": "bubble",
        "matched_cluster": region["anchor_ids"], "text_translated": text, "overlay_rect": region["bubble_rect"],
        "bounding_rect": region["bubble_rect"],
    }


class SplitSiblingOverlapTest(unittest.TestCase):
    def setUp(self):
        # 겹침이 재현되던 폭의 글꼴로 고정한다. 기본 세트의 글꼴은 더 좁아 이 좌표에서는 겹치지 않는다.
        rto.set_active_font_set("editorial_light")
        self.addCleanup(rto.set_active_font_set, rto.DEFAULT_FONT_SET)

    def prepare(self, overrides: dict | None = None, separate: bool = True):
        image = np.full((1920, 1344, 3), 255, np.uint8)
        clusters = [_cluster(RIGHT, "…피아 당신 안의 대성녀님 상은"), _cluster(LEFT, "세상의 모든 것에 화내고 있는 설정인 건가요?")]
        original = rto.separate_split_siblings
        if not separate:
            rto.separate_split_siblings = lambda *args, **kwargs: None
        try:
            return rto.prepare_page_layouts(
                image, clusters, region_info_by_ref={r["region_ref"]: r for r in (RIGHT, LEFT)},
                overlay_guidance={"regions": overrides or {}}, body_font_pt=36,
            )
        finally:
            rto.separate_split_siblings = original

    @staticmethod
    def boxes(prepared):
        draw = ImageDraw.Draw(Image.new("RGB", (8, 8)))
        return [rto.layout_line_boxes(draw, item[4], item[6]) for item in prepared]

    def test_auto_layouts_overlap_without_the_pass_and_not_with_it(self):
        self.assertTrue(rto._line_boxes_collide(*self.boxes(self.prepare(separate=False)), 0))
        self.assertFalse(rto._line_boxes_collide(*self.boxes(self.prepare()), 0))

    def test_manually_placed_text_stays_where_the_user_put_it(self):
        rect = [500, 900, 180, 220]
        overrides = {"tg:6/s0": {"safe_text_rect": rect}}
        before = self.prepare(overrides, separate=False)
        after = self.prepare(overrides)
        self.assertEqual(before[0][4].inner_rect, after[0][4].inner_rect)

    def test_already_separate_texts_are_untouched(self):
        image = np.full((1920, 1344, 3), 255, np.uint8)
        clusters = [_cluster(RIGHT, "응"), _cluster(LEFT, "그래")]
        refs = {r["region_ref"]: r for r in (RIGHT, LEFT)}
        kept = rto.prepare_page_layouts(image, clusters, region_info_by_ref=refs, body_font_pt=36)
        expected = rto.prepare_page_layouts(image, clusters, region_info_by_ref=None, body_font_pt=36)
        self.assertEqual([i[4].inner_rect for i in kept], [i[4].inner_rect for i in expected])


if __name__ == "__main__":
    unittest.main()
