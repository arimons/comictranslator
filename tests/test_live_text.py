# 편집 중 글자 그림(pipeline/live_text.py)이 완성본과 같은 모양인지, 커서 자리가 맞는지 확인한다.
import io
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from pipeline import live_text
from pipeline import render_text_overlay as rto

FONT = rto.FONT_PATH


def _page(tmp_path: Path, override: dict) -> dict:
    background = np.full((1921, 1301, 3), 255, dtype=np.uint8)
    background[:, 700:] = (190, 200, 210)
    cv2.imwrite(str(tmp_path / "p_masked.png"), background)
    regions, clusters = [], []
    for index, rect in enumerate(([401, 303, 301, 501], [803, 1001, 251, 401]), start=1):
        regions.append({"region_id": index, "type": "bubble", "bubble_rect": rect, "safe_text_rect": rect, "source_rect": rect, "anchor_ids": [index]})
        clusters.append({
            "matched_cluster": [index], "source_region_id": index, "location": "bubble", "text_translated": f"대사 {index}번입니다",
            "union_bbox": rect, "matched_cluster_details": [{"bounding_rect": rect, "text": "あ", "lines": [{"bbox": rect}]}],
        })
    (tmp_path / "p_regions.json").write_text(json.dumps({"regions": regions}), encoding="utf-8")
    (tmp_path / "p_integrated.json").write_text(json.dumps({"clusters": clusters}), encoding="utf-8")
    guidance = {"key_scheme": "region_ref_v1", "regions": {"tg:1": override}}
    (tmp_path / "p_overlay_guidance.json").write_text(json.dumps(guidance), encoding="utf-8")
    return guidance


def _live(tmp_path: Path, guidance: dict, **extra) -> dict:
    return live_text.render({
        "background": str(tmp_path / "p_masked.png"), "integrated_json": str(tmp_path / "p_integrated.json"),
        "regions_json": str(tmp_path / "p_regions.json"), "overlay_guidance": guidance, "key": "tg:1", "font_path": str(FONT), **extra,
    })


@pytest.mark.parametrize("override", [
    {"text_override": "가로로 쓴\n대사…!", "font_size": 40},
    {"text_override": "세로로—\n쓴 대사…!", "font_size": 41, "force_vertical": True},
    {"text_override": "외곽선\n굵게", "font_size": 44, "stroke_width": 4, "font_bold": True, "font_color": "#cc2244"},
    {"text_override": "돌린\n글자", "font_size": 44, "rotation_deg": 13, "font_italic": True},
    {"text_override": "떨리는 글", "font_size": 40, "text_tremble": 0.6, "char_size_jitter": 0.2},
    {"text_override": "부분 스타일", "font_size": 40, "text_spans": [{"start": 0, "end": 2, "font_scale": 1.5, "font_color": "#1144cc"}]},
    {},
])
def test_live_layer_matches_final_render(tmp_path, override):
    guidance = _page(tmp_path, override)
    output = tmp_path / "final.png"
    rto.apply_text_overlay(
        tmp_path / "p_masked.png", tmp_path / "p_integrated.json", output, regions_json=tmp_path / "p_regions.json",
        overlay_guidance_path=tmp_path / "p_overlay_guidance.json",
    )
    drawn = _live(tmp_path, guidance, source_font_scale=rto.SOURCE_FONT_SCALE)
    assert not override or drawn["font_size"] == override["font_size"]
    page = Image.open(tmp_path / "p_masked.png").convert("RGBA")
    page.alpha_composite(Image.open(io.BytesIO(drawn["image"])), tuple(drawn["rect"][:2]))
    final = np.asarray(Image.open(output).convert("RGB"), dtype=int)[:900]  # 아래쪽은 다른 박스다
    ours = np.asarray(page.convert("RGB"), dtype=int)[:900]
    assert (final < 100).any()
    assert np.abs(final - ours).max() <= 6


def test_empty_draft_returns_no_image(tmp_path):
    guidance = _page(tmp_path, {"text_override": " ", "font_size": 40})
    assert _live(tmp_path, guidance)["image"] is None


def test_vertical_carets_follow_drawn_units(tmp_path):
    text = "가 나…\n다😀!?\n"
    guidance = _page(tmp_path, {"text_override": text, "font_size": 40, "force_vertical": True})
    carets = _live(tmp_path, guidance, text=text, vertical=True)["carets"]
    assert len(carets) == len(text.encode("utf-16-le")) // 2 + 1  # 브라우저 글자 번호와 같은 수
    first, second, empty = carets[:5], carets[5:11], carets[11]
    assert len({x for x, _ in first}) == 1 and [y for _, y in first] == sorted(y for _, y in first)
    # 다음 줄은 왼쪽 열, 아직 빈 새 줄은 그보다 더 왼쪽이다.
    assert empty[0] < second[0][0] < first[0][0]


def test_only_skips_other_boxes(tmp_path, monkeypatch):
    guidance = _page(tmp_path, {"text_override": "하나", "font_size": 40})
    seen = []
    original = rto.cluster_line_count
    monkeypatch.setattr(rto, "cluster_line_count", lambda cluster: seen.append(cluster["matched_cluster"]) or original(cluster))
    _live(tmp_path, guidance)
    assert seen and all(item == [1] for item in seen)


def test_client_draws_in_separate_process(tmp_path):
    guidance = _page(tmp_path, {"text_override": "따로 그림", "font_size": 40})
    client = live_text.LiveTextClient()
    job = {
        "background": str(tmp_path / "p_masked.png"), "integrated_json": str(tmp_path / "p_integrated.json"),
        "regions_json": str(tmp_path / "p_regions.json"), "overlay_guidance": guidance, "key": "tg:1", "font_path": str(FONT),
    }
    try:
        assert client(job)["image"] == live_text.render(job)["image"]
        with pytest.raises(RuntimeError):
            client({**job, "background": str(tmp_path / "none.png")})
        assert client(job)["image"]  # 한 번 실패해도 프로세스는 이어서 쓴다
    finally:
        client.release()
