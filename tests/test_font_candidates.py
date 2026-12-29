# 글꼴 후보 창: 후보 고르기와 비교 그림 렌더를 검증하는 테스트
import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi import HTTPException

import app
from pipeline import render_text_overlay as rto
from pipeline.font_candidates import CANDIDATE_FONTS, candidate_pool, pick_candidates, render_tiles
from pipeline.font_sets import DEFAULT_FONT_SET, FONTS_DIR, font_set_style_filenames
from routers.final import FontCandidateRequest, build_router

POOL = [{"name": f"{family}{i}", "label": "", "family": family, "path": ""} for family in ("a", "b", "c") for i in range(4)]


def names(items):
    return [item["name"] for item in items]


class FontCandidatePickTest(unittest.TestCase):
    def test_first_page_puts_favorites_first_then_alternates_families(self) -> None:
        picked, remaining = pick_candidates(POOL, 6, [], ["c3", "없음", "c3"])
        self.assertEqual(names(picked), ["c3", "a0", "b0", "c0", "a1", "b1"])
        self.assertEqual(remaining, 6)

    def test_more_pages_are_random_and_never_repeat(self) -> None:
        shown = names(pick_candidates(POOL, 5, [], [])[0])
        while True:
            picked, remaining = pick_candidates(POOL, 5, shown, [], shuffle=True, seed=3)
            self.assertFalse(set(names(picked)) & set(shown))
            shown += names(picked)
            if not remaining:
                break
        self.assertEqual(sorted(shown), sorted(names(POOL)))
        self.assertEqual(pick_candidates(POOL, 5, shown, [], shuffle=True), ([], 0))

    def test_pool_skips_missing_files_and_fonts_already_on_style_buttons(self) -> None:
        self.assertEqual(len({name for name, _label, _family in CANDIDATE_FONTS}), len(CANDIDATE_FONTS))
        pool = candidate_pool("앗!", None)
        self.assertFalse(set(names(pool)) & set(font_set_style_filenames(None).values()))
        self.assertTrue(all(Path(item["path"]).exists() for item in pool))


class FontCandidateRouteTest(unittest.TestCase):
    def test_uses_the_masked_jpg_when_there_is_no_restore_preview(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            masked = Path(folder) / "p_masked.jpg"
            cv2.imwrite(str(masked), np.full((400, 300, 3), 255, dtype=np.uint8))
            route = next(r for r in build_router(app).routes if r.path == "/api/overlay/font-candidates")
            request = FontCandidateRequest(session_id="s", image_id="p", text="앗!", font_size=30, inner_rect=[50, 50, 100, 80], count=1)
            with (
                patch.object(app, "_restore_record", return_value={"masked_jpg": str(masked)}),
                patch.object(app, "ensure_restore_preview", return_value=None),
                patch.object(app, "load_session", return_value={}),
            ):
                self.assertIn("candidates", route.endpoint(request))
                masked.unlink()
                with self.assertRaises(HTTPException) as caught:
                    route.endpoint(request)
            self.assertEqual(caught.exception.status_code, 409)


@unittest.skipUnless((FONTS_DIR / "Pretendard-Black.otf").exists(), "font not found")
class FontCandidateRenderTest(unittest.TestCase):
    def tile(self, name="Pretendard-Black.otf", **kwargs):
        page = np.full((1920, 1350, 3), 255, dtype=np.uint8)
        fonts = [{"name": name, "label": "", "family": "", "path": str(FONTS_DIR / name)}]
        options = {"text": "앗!\n뭐야", "font_size": 40, "inner_rect": [600, 300, 200, 160], "override": {}, "stroke_width": 0, **kwargs}
        [tile] = render_tiles(page, fonts, **options)
        return cv2.imdecode(np.frombuffer(base64.b64decode(tile["image"].split(",")[1]), np.uint8), cv2.IMREAD_COLOR).astype(int)

    def test_tiles_differ_by_font_and_follow_the_box_style(self) -> None:
        black = self.tile()
        self.assertTrue((black < 90).any())
        self.assertTrue((black != self.tile("Pretendard-Thin.otf")).any())
        red = self.tile(override={"font_color": "#ff0000"})
        self.assertTrue(((red[:, :, 2] - red[:, :, 1]) > 120).any())

    def test_vertical_text_is_taller_than_wide(self) -> None:
        ys, xs = np.where(self.tile(text="안녕하세요", vertical=True, inner_rect=[600, 300, 160, 320]).max(axis=2) < 120)
        self.assertGreater(np.ptp(ys), np.ptp(xs) * 3)

    def test_page_edge_box_and_renderer_state(self) -> None:
        self.assertGreater(self.tile(inner_rect=[-20, -10, 120, 80]).size, 0)
        self.assertEqual(rto._PAGE_SCALE, 1.0)
        self.assertEqual(rto.active_font_set(), DEFAULT_FONT_SET)


if __name__ == "__main__":
    unittest.main()
