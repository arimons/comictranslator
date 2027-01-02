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
    {"text_override": "한 줄만\n\n\n오른쪽\n", "font_size": 40, "force_horizontal": True, "blank_lines": True, "text_spans": [{"start": 0, "end": 4, "text_align": "right"}]},
    {"text_override": "   앞 공백\n——둘째", "font_size": 40, "force_horizontal": True, "blank_lines": True},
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


def _ink_box(drawn: dict, x0: float, x1: float, y0: float, y1: float) -> int:
    """쪽 좌표 범위 안에 그려진 픽셀 수."""
    alpha = np.asarray(Image.open(io.BytesIO(drawn["image"])).getchannel("A"))
    left, top = drawn["rect"][:2]
    ys, xs = np.nonzero(alpha > 128)
    return int(((xs + left >= x0) & (xs + left < x1) & (ys + top >= y0) & (ys + top < y1)).sum())


@pytest.mark.parametrize("extra", [{}, {"text_align": "left"}, {"stroke_width": 4, "font_bold": True}, {"text_spans": [{"start": 0, "end": 2, "font_scale": 1.6}]}])
def test_horizontal_carets_skip_blank_lines_like_renderer(tmp_path, extra):
    text = "반상회\n봉사활동\n\n\n네 머릿속\n"
    guidance = _page(tmp_path, {"text_override": text, "font_size": 40, "force_horizontal": True, **extra})
    drawn = _live(tmp_path, guidance, text=text)
    carets = drawn["carets"]
    assert len(carets) == len(text) + 1
    # 글자마다 앞뒤 커서 사이에 실제로 그려진 획이 있다.
    for index, char in enumerate(text):
        if not char.isspace():
            (x0, y0, height), (x1, y1, _) = carets[index], carets[index + 1]
            assert y0 == y1 and x0 < x1
            assert _ink_box(drawn, x0, x1, y0, y0 + height) > 40, (index, char)
    assert carets[9] == carets[10] == carets[11]  # 그려지지 않는 빈 줄은 다음 글자 앞
    assert carets[-1][1] > carets[-2][1]  # 글 끝의 새 줄은 아래


def test_typed_blank_lines_keep_their_rows_and_one_line_can_be_aligned(tmp_path):
    """빈 줄을 쳐 첫 줄만 떼어 놓고 그 줄만 오른쪽으로 보낸다(2027-01-02)."""
    text = "게다가\n\n\n유그드라실\n고대수를\n"
    base = {"text_override": text, "font_size": 30, "force_horizontal": True}

    def rows(**extra):
        drawn = _live(tmp_path, _page(tmp_path, {**base, **extra}), text=text)
        starts = [0, 4, 5, 6, 12, 17]  # 줄마다 첫 글자 자리
        return drawn, [drawn["carets"][index] for index in starts]

    _old, before = rows()
    assert before[1] == before[2] == before[3]  # 표시가 없는 예전 글은 그대로 빈 줄을 그리지 않는다
    drawn, kept = rows(blank_lines=True)
    assert drawn["font_size"] == 30 and len(drawn["carets"]) == len(text) + 1
    steps = [b[1] - a[1] for a, b in zip(kept, kept[1:])]
    assert steps[0] > 25 and max(steps) - min(steps) < 0.1  # 여섯 줄이 같은 간격이다
    _drawn, aligned = rows(blank_lines=True, text_spans=[{"start": 0, "end": 3, "text_align": "right"}])
    assert aligned[0][0] > kept[0][0] + 10
    assert [point[1] for point in aligned] == [point[1] for point in kept]  # 줄 높이는 그대로
    assert aligned[3:5] == kept[3:5]  # 다른 줄은 움직이지 않는다


@pytest.mark.parametrize("extra", [{}, {"text_spans": [{"start": 4, "end": 7, "font_color": "#aa0000"}]}])
def test_typed_leading_spaces_push_the_line(tmp_path, extra):
    """가운데 정렬한 줄 앞에 공백을 넣으면 그 줄만 오른쪽으로 밀린다(2027-01-02)."""
    def carets(text, **flags):
        override = {"text_override": text, "font_size": 30, "force_horizontal": True, **flags}
        return _live(tmp_path, _page(tmp_path, override), text=text)["carets"]

    plain = carets("게다가\n유그드라실 ")
    ignored, pushed = carets("    게다가\n유그드라실 "), carets("    게다가\n유그드라실 ", blank_lines=True, **extra)
    assert ignored[4] == plain[0]  # 표시가 없는 예전 글은 그대로
    assert pushed[4][0] > plain[0][0] + 8
    assert [point[0] for point in pushed[:5]] == sorted({point[0] for point in pushed[:5]})  # 공백마다 커서가 움직인다
    assert pushed[8:13] == plain[4:9]  # 다른 줄과 줄 끝 공백은 움직이지 않는다


def test_right_aligned_line_reaches_the_inner_edge(tmp_path):
    override = {"text_override": "게다가\n유그드라실", "font_size": 30, "force_horizontal": True, "text_spans": [{"start": 0, "end": 3, "text_align": "right"}]}
    guidance = _page(tmp_path, override)
    layout = tmp_path / "layout.json"
    rto.apply_text_overlay(
        tmp_path / "p_masked.png", tmp_path / "p_integrated.json", tmp_path / "final.png", regions_json=tmp_path / "p_regions.json",
        overlay_guidance_path=tmp_path / "p_overlay_guidance.json", overlay_layout_output=layout,
    )
    draw = next(r["draw"] for r in json.loads(layout.read_text())["regions"].values() if r["overlay_ref_key"] == "tg:1")
    assert abs(draw["lines"][0]["x"] + draw["lines"][0]["w"] - (draw["inner_rect"][0] + draw["inner_rect"][2])) <= 1


def test_horizontal_carets_match_auto_wrapped_lines():
    lines = [{"text": "가나", "x": 0, "y": 0, "stops": [0, 10, 20]}, {"text": "다.", "x": 0, "y": 30, "stops": [0, 10, 14]}]
    carets = live_text.horizontal_carets("가나 다.", lines, 30, 20, 10)
    assert carets == [[0, 0, 20], [10, 0, 20], [20, 0, 20], [0, 30, 20], [10, 30, 20], [14, 30, 20]]
    assert live_text.horizontal_carets("다른 글자 수", lines, 30, 20, 10) is None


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
