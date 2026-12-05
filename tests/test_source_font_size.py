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
    assert events[-1] == {"type": "complete", "rendered": 1, "failed": 0}
    assert rendered == [("00001", 1.3)]
    assert app.load_session("book")["overlay_font_scale_preset"] == "mobile"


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
