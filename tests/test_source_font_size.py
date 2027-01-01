"""원본 글자 크기 기반 글자 크기 상한(2026-12-04)."""
import json

from pipeline.source_font_size import source_font_cap, source_glyph_px_by_anchor, text_group_glyph_px


def _group(tg_id, widths, orientation="vertical", height=200):
    return {"text_group_id": tg_id, "orientation": orientation,
            "lines": [{"bbox": [100 - i * 40, 50, w, height]} for i, w in enumerate(widths)]}


def test_vertical_lines_use_width_and_ignore_ruby():
    size, lines = text_group_glyph_px(_group(1, [28, 27, 9]))  # 9px 줄은 후리가나
    assert lines == 2 and size == 27.5


def test_region_sizes_keep_differences_and_skip_large_text(tmp_path):
    groups = [_group(1, [24, 24]), _group(2, [34, 34]), _group(3, [30, 30]), _group(4, [110], height=300)]
    (tmp_path / "tg.json").write_text(json.dumps(groups))
    regions = {"clusters": "tg.json", "regions": [{"anchor_ids": [i]} for i in (1, 2, 3, 4)]}
    path = tmp_path / "regions.json"
    path.write_text(json.dumps(regions))
    sizes = source_glyph_px_by_anchor(path)
    assert sizes[1] == 24 and sizes[2] == 34  # 영역마다 원본 크기 차이가 남는다
    assert 4 not in sizes  # 효과음처럼 큰 글자는 상한을 걸지 않는다


def test_single_short_line_is_pulled_toward_page_median(tmp_path):
    groups = [_group(1, [28, 28]), _group(2, [30, 30]), _group(3, [50])]  # CTD가 짧은 줄을 넓게 잡은 경우
    (tmp_path / "tg.json").write_text(json.dumps(groups))
    path = tmp_path / "regions.json"
    path.write_text(json.dumps({"clusters": "tg.json", "regions": [{"anchor_ids": [i]} for i in (1, 2, 3)]}))
    assert source_glyph_px_by_anchor(path)[3] == 30 * 1.35


def test_font_cap_scale_and_minimum():
    assert source_font_cap(30) == 33
    assert source_font_cap(10) == 16
    assert source_font_cap(None) is None


def test_font_scale_preset_saves_and_rerenders_drawn_pages(tmp_path, monkeypatch):
    from pathlib import Path

    from fastapi.testclient import TestClient
    from PIL import Image

    import app

    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    data = app.ensure_session("book")
    pages = []
    for name in ("00001", "00002"):
        original = app.session_dir("book") / f"input/{name}.png"
        Image.new("RGB", (40, 60), "white").save(original)
        pages.append(app.image_manifest_item(original, app.file_sha256(original)))
    data["images"] = pages
    app.save_session(data)
    # 00001만 이미 그린 페이지다(번역·마스크·최종 출력 있음).
    record = app.image_record("book", Path(pages[0]["input_path"]), pages[0]["image_sha256"])
    for key in ("integrated_json", "masked_jpg", "final_jpg"):
        Path(record[key]).parent.mkdir(parents=True, exist_ok=True)
        Path(record[key]).write_text("x")
    rendered = []
    monkeypatch.setattr(app, "render_overlay_for_record", lambda rec, font, *a, **k: rendered.append((rec["id"], app.project_font_scale_for_record(rec))))
    client = TestClient(app.create_app())

    assert client.post("/api/session/overlay-font-scale", json={"session_id": "book", "preset": "huge"}).status_code == 400
    response = client.post("/api/session/overlay-font-scale", json={"session_id": "book", "preset": "mobile"})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert events[-1] == {"type": "complete", "rendered": 1, "failed": 0, "skipped_ai": 0, "skipped_missing": 0}
    assert rendered == [("00001", 1.3)]
    assert app.load_session("book")["overlay_font_scale_preset"] == "mobile"


def test_redraw_all_without_changing_settings(tmp_path, monkeypatch):
    # 홈의 전체 다시 그리기: 설정을 저장하지 않고, 한 쪽이 깨져도 나머지를 그리며, AI 통번역 쪽은 건너뛴다.
    from pathlib import Path

    from fastapi.testclient import TestClient
    from PIL import Image

    import app

    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    data = app.ensure_session("book")
    data["images"] = []
    for name in ("00001", "00002", "00003", "00004", "00005"):
        original = app.session_dir("book") / f"input/{name}.png"
        Image.new("RGB", (40, 60), "white").save(original)
        item = app.image_manifest_item(original, app.file_sha256(original))
        data["images"].append(item)
        record = app.image_record("book", original, item["image_sha256"])
        for key in ("integrated_json", "masked_jpg", "final_jpg"):
            Path(record[key]).parent.mkdir(parents=True, exist_ok=True)
            Path(record[key]).write_text("x")
        if name == "00003":
            Path(record["export_recovery_json"]).write_text(json.dumps({"status": "generated"}))
        if name == "00004":  # 글자가 없어 번역을 건너뛴 쪽은 실패로 세지 않는다
            Path(record["integrated_json"]).write_text(json.dumps({"skipped": True, "reason": "no text"}))
        if name == "00005":
            Path(record["masked_jpg"]).unlink()
    app.save_session(data)
    client = TestClient(app.create_app())
    body = {"session_id": "book", "redraw": True}
    during = []

    def render(record, font, *args, **kwargs):
        during.append(client.post("/api/session/overlay-font-scale", json=body).status_code)
        if record["id"] == "00001":
            raise ValueError("깨진 파일")

    monkeypatch.setattr(app, "render_overlay_for_record", render)
    response = client.post("/api/session/overlay-font-scale", json=body)
    events = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert events[-1] == {"type": "complete", "rendered": 1, "failed": 1, "skipped_ai": 1, "skipped_missing": 1}
    assert during == [409, 409]  # 그리는 동안 겹친 요청은 거절한다
    saved = app.load_session("book")
    assert not saved.get("overlay_font_set") and not saved.get("overlay_font_scale_preset")
    assert not app._OVERLAY_REDRAW_SESSIONS
    recent = app.recent_sessions_page(None)[0][0]
    assert recent["font_set"] == "editorial_kopub" and recent["font_scale_preset"]


def test_legacy_project_without_preset_keeps_fill_mode():
    # 2026-12-05: 프리셋 도입 전 프로젝트(사망플래그 2권)가 박스 하나만 고쳐도 페이지 전체 글자가 1.1배 상한에 걸려 줄었다.
    from pipeline.source_font_size import effective_font_scale_preset, font_scale_for_preset

    legacy = {"created_at": "2026-05-30T14:41:10"}
    assert effective_font_scale_preset(legacy) == "fill"
    assert font_scale_for_preset(effective_font_scale_preset(legacy)) is None
    assert effective_font_scale_preset({}) == "fill"
    assert effective_font_scale_preset({"created_at": "2026-12-05T10:00:00"}) == "commercial"
    # 직접 고른 값은 만든 시점과 관계없이 그대로 쓴다.
    assert effective_font_scale_preset({**legacy, "overlay_font_scale_preset": "commercial"}) == "commercial"


def test_body_font_snaps_only_nearby_sizes():
    from pipeline.source_font_size import body_font_pt, snaps_to_body_font

    assert [size for size in (28, 29, 36, 43, 44) if snaps_to_body_font(size, 36)] == [29, 43]
    assert not snaps_to_body_font(30, None)
    # 정하지 않은 프로젝트는 만든 시점과 상관없이 꺼져 있다(작품마다 알맞은 크기가 다르다)
    assert body_font_pt({"overlay_body_font_pt": 36}) == 36
    assert body_font_pt({"created_at": "2026-12-23T09:00:00"}) is None and body_font_pt({"overlay_body_font_pt": 0}) is None


def test_body_font_unifies_auto_sizes_and_keeps_manual_size():
    import numpy as np

    from pipeline.render_text_overlay import prepare_page_layouts

    image = np.full((1920, 1350, 3), 255, np.uint8)
    caps = {1: 30, 2: 41, 3: 24, 4: 30}  # 3은 작은 혼잣말, 4는 사람이 크기를 정한 대사
    clusters, flood = [], {}
    for tg, cap in caps.items():
        rect = [100, 100 + 420 * (tg - 1), 320, 340]
        clusters.append({"matched_cluster": [tg], "text_translated": "오늘은 날씨가 좋아서 산책을 했다", "location": "bubble",
                         "matched_cluster_details": [{"bounding_rect": rect, "lines": [{"bbox": rect}]}]})
        flood[tg] = {"region_id": tg, "anchor_ids": [tg], "safe_text_rect": rect, "bubble_rect": rect,
                     "is_valid": True, "region_type_guess": "bubble", "source_font_cap": cap}
    guidance = {"regions": {"4": {"font_size": 30}}}

    def sizes(**kwargs):
        prepared = prepare_page_layouts(image, clusters, flood_info_by_anchor=flood, overlay_guidance=guidance, **kwargs)
        return [item[4].font_size for item in prepared]

    assert sizes() == [30, 41, 24, 30]
    assert sizes(body_font_pt=36) == [36, 36, 24, 30]


def test_body_font_request_keeps_preset_and_can_be_turned_off(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app

    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    app.save_session({**app.ensure_session("book"), "overlay_font_scale_preset": "mobile"})
    client = TestClient(app.create_app())

    def post(**body):
        return client.post("/api/session/overlay-font-scale", json={"session_id": "book", **body}).status_code

    assert post(body_font_pt=5) == 400 and post() == 400
    assert post(body_font_pt=36) == 200
    saved = app.load_session("book")
    assert (saved["overlay_font_scale_preset"], saved["overlay_body_font_pt"]) == ("mobile", 36)
    assert post(body_font_pt=0) == 200
    assert app.project_body_font_pt_for_record({"integrated_json": str(app.session_dir("book") / "work/json/x.json")}) is None


def test_grow_into_safe_rect_uses_padding_but_not_beyond():
    from PIL import Image, ImageDraw

    from pipeline.render_text_overlay import FONT_PATH, Layout, grow_into_safe_rect

    draw = ImageDraw.Draw(Image.new("RGB", (600, 600), "white"))
    layout = Layout(30, ["오늘은 날씨가", "참 좋다"], (120, 118, 160, 64), 34, 150, 64, 2)
    grown = grow_into_safe_rect(draw, layout, FONT_PATH, 36, [90, 100, 220, 100])
    assert grown.font_size == 36 and grown.lines == layout.lines
    assert grown.measured_width <= grown.inner_rect[2] and grown.measured_height <= grown.inner_rect[3]
    assert grow_into_safe_rect(draw, layout, FONT_PATH, 36, [118, 116, 164, 68]) is None


def test_font_set_api_and_fonts_metadata(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import app

    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    app.save_session({**app.ensure_session("book"), "overlay_font_scale_preset": "commercial"})
    client = TestClient(app.create_app())

    fonts_res = client.get("/api/fonts")
    assert fonts_res.status_code == 200
    payload = fonts_res.json()
    assert payload["default_font_set"] == "editorial_kopub"
    assert [item["id"] for item in payload["font_sets"]] == [
        "editorial_light",
        "editorial_regular",
        "legacy_freesentation",
        "editorial_kopub",
    ]
    kopub = payload["font_sets"][-1]
    assert (kopub["styles"]["normal"], kopub["bold_styles"]["normal"]) == ("KpDotumT-Light.ttf", "KpDotumT-Medium.ttf")
    if (app.ROOT / "Fonts/HanGothicCond-Heavy.otf").exists():
        assert kopub["bold_styles"]["bold"] == "HanGothicCond-Heavy.otf"
    assert payload["styles"]["gungseo"] == "ChosunGs.ttf"
    assert "SCoreDreamCond-3Light.otf" in payload["scales"]
    assert 0.85 <= payload["scales"]["SCoreDreamCond-3Light.otf"] <= 0.96

    assert client.post("/api/session/overlay-font-scale", json={"session_id": "book", "font_set": "unknown_set"}).status_code == 400
    ok_res = client.post("/api/session/overlay-font-scale", json={"session_id": "book", "font_set": "editorial_regular"})
    assert ok_res.status_code == 200
    assert app.load_session("book")["overlay_font_set"] == "editorial_regular"
    assert app.project_font_set_for_record({"integrated_json": str(app.session_dir("book") / "work/json/x.json")}) == "editorial_regular"

    session_res = client.get("/api/session/book")
    assert session_res.status_code == 200
    assert session_res.json()["font_set"] == "editorial_regular"



def test_body_size_is_the_most_common_size():
    from pipeline.source_font_size import body_glyph_pt

    assert body_glyph_pt([31, 30.6, 31.2, 25, 25.1, 50, 48, 46, 44]) == 31
    assert body_glyph_pt([]) is None


def test_target_keeps_emphasis_ratio_and_unifies_ordinary_text():
    from pipeline.source_font_size import source_target_px

    # 본문 30px을 27px로 그릴 때: 조금 작은 독백과 조금 큰 글은 본문에 맞추고, 외침은 비율대로 키운다.
    assert [source_target_px(px, 30, 27) for px in (15, 24, 30, 36, 45, 60)] == [19, 27, 27, 27, 40, 54]


def test_source_size_overrides_line_box_estimate():
    from pipeline.render_text_overlay import attach_source_font_sizes

    def target(size, **kwargs):
        cluster = {"matched_cluster": [1], **({"source_size": size} if size else {})}
        attach_source_font_sizes({1: {}}, None, kwargs.pop("scale", 0.9), [cluster], **kwargs)
        return cluster.get("source_target_px")

    assert target({"px": 40.0, "body_px": 40.0}) == 36
    assert target({"px": 40.0, "body_px": 40.0}, body_font_pt=28) == 28
    assert target({"px": 80.0, "body_px": 40.0}) == 72
    assert target({"px": None, "body_px": 40.0}) is None  # 크기를 못 잰 글에는 상한을 걸지 않는다
    assert target({"px": 40.0, "body_px": 40.0}, scale=None) is None  # 말풍선 채우기
    assert target(None) is None


def test_source_sizes_are_saved_and_can_be_turned_off(tmp_path, monkeypatch):
    import json

    import app

    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    app.save_session(app.ensure_session("book"))
    folder = app.session_dir("book") / "work" / "json"
    folder.mkdir(parents=True, exist_ok=True)
    font = {"kind": "antique", "version": 2, "glyph_px": 62.0, "page_h": 3840}
    (folder / "p_integrated.json").write_text(json.dumps({"clusters": [{"source_font": font}] * 3}), encoding="utf-8")

    def saved(**body):
        list(app.stream_overlay_font_scale(app.SessionFontScaleRequest(session_id="book", **body)))
        return app.load_session("book")["overlay_source_body_pt"]

    assert saved(source_sizes=True) == 31.0
    assert saved(source_sizes=False) == 0

    from pipeline.source_font_match import apply_sizes

    page = {"clusters": [{"source_font": font}]}
    assert apply_sizes(page, 31.0) and page["clusters"][0]["source_size"] == {"px": 62.0, "body_px": 62.0}
    assert not apply_sizes(page, 31.0)
    assert apply_sizes(page, 0) and "source_size" not in page["clusters"][0]


def test_auto_size_keeps_the_rows_a_person_typed():
    import numpy as np

    from pipeline.render_text_overlay import prepare_page_layouts

    image = np.full((1920, 1350, 3), 255, np.uint8)
    rect = [100, 100, 320, 700]

    def lines(text, **override):
        cluster = {"matched_cluster": [1], "text_translated": "번역", "location": "bubble", "source_target_px": 30,
                   "matched_cluster_details": [{"bounding_rect": rect, "lines": [{"bbox": rect}]}]}
        flood = {1: {"region_id": 1, "anchor_ids": [1], "safe_text_rect": rect, "bubble_rect": rect, "is_valid": True, "region_type_guess": "bubble"}}
        guidance = {"regions": {"1": {"text_override": text, **override}}}
        [item] = prepare_page_layouts(image, [cluster], flood_info_by_anchor=flood, overlay_guidance=guidance)
        return item[4].lines, item[4].font_size

    assert lines("때\n는\n \n왔\n다", force_vertical=True) == (["때", "는", " ", "왔", "다"], 30)
    assert lines("제\n발\n!\n!", force_vertical=True) == (["제", "발", "!!"], 30)
    assert lines("대답해!!", force_vertical=True) == (["대", "답", "해", "!!"], 30)
    assert lines("이런\n세련된 길에", force_horizontal=True) == (["이런", "세련된 길에"], 30)


def test_medium_style_is_one_step_above_normal():
    from pipeline import render_text_overlay as rto

    rto.set_active_font_set("editorial_kopub")
    try:
        path = rto.font_path_for_cluster({"render_hint_final": "medium"}, rto.FONT_PATH)
        bold_normal, _ = rto.resolve_overlay_font({"font_bold": True}, rto.FONT_PATH, {"render_hint_final": "normal"})
        # 자동 Medium은 Normal에 B가 켜진 것이다: B를 다시 켜도 그대로고, 끄면 Normal로 돌아간다
        medium = {"render_hint_final": "medium"}
        assert rto.resolve_overlay_font({"font_bold": True}, rto.FONT_PATH, medium)[0] == path
        assert rto.resolve_overlay_font({}, rto.FONT_PATH, medium)[0] == path
        assert rto.resolve_overlay_font({"font_bold": False}, rto.FONT_PATH, medium) == rto.resolve_overlay_font({"font_style": "normal"}, rto.FONT_PATH, medium)
        explicit_normal, _ = rto.resolve_overlay_font({"font_style": "normal"}, rto.FONT_PATH, {"render_hint_final": "medium"})
    finally:
        rto.set_active_font_set(None)
    assert path == bold_normal != explicit_normal


def test_side_alignment_keeps_text_off_the_box_edge():
    from pipeline.render_text_overlay import Layout, inset_for_text_align

    def inner(align, width=200, lines=("가나다", "라마")):
        layout = Layout(font_size=40, lines=list(lines), inner_rect=(100, 50, 300, 100), line_height=46, measured_width=width, measured_height=86, target_lines=2)
        return inset_for_text_align(layout, align).inner_rect

    assert inner("center") == (100, 50, 300, 100)
    assert inner("right") == (100, 50, 276, 100)
    assert inner("left") == (114, 50, 286, 100)
    assert inner("right", width=290) == (100, 50, 290, 100)  # 남는 폭만큼만 띄운다
    assert inner("right", width=320) == (100, 50, 300, 100)
    assert inner("right", lines=("가", "나")) == (100, 50, 300, 100)  # 세로쓰기의 정렬은 위아래다


def test_thin_pen_keeps_every_stroke_and_has_a_bold_partner():
    import numpy as np
    from PIL import ImageFont

    from pipeline.font_sets import TRUE_BOLD_NEXT_BY_FILENAME
    from pipeline.paths import REPO_ROOT

    assert TRUE_BOLD_NEXT_BY_FILENAME["PenThin.ttf"] == "Nanum-Rose.ttf"
    font = ImageFont.truetype(str(REPO_ROOT / "Fonts" / "PenThin.ttf"), 100)
    # 윤곽이 겹친 글자에서 첫소리 획이 사라지던 문제: 글자 위쪽 절반에도 획이 있어야 한다.
    for char in "닙풍익홀촬죠큐":
        mask = np.array(font.getmask(char)).reshape(font.getmask(char).size[::-1])
        ys, xs = np.nonzero(mask > 128)
        assert xs.min() < mask.shape[1] * 0.1 and ys.min() < mask.shape[0] * 0.1, char
        assert (mask[: mask.shape[0] // 2] > 128).mean() > 0.08, char
