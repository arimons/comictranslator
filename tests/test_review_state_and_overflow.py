"""검수 상태 서버 영속화(/api/review-state) 및 오버레이 넘침/최소 크기 경고 플래그 검증."""

from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

import app as app
from pipeline import render_text_overlay as rto


@pytest.fixture
def review_project(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "ROOT", tmp_path)
    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "data/projects")
    monkeypatch.setattr(app, "ANALYSIS_CACHE_DIR", tmp_path / "data/cache/analysis")
    data = app.ensure_session("vol1")
    img_path = app.session_dir("vol1") / "input/00001.png"
    img_path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (120, 180), "white").save(img_path)
    data["images"] = [app.image_manifest_item(img_path, app.file_sha256(img_path))]
    app.save_session(data)
    return data, TestClient(app.create_app())


def test_review_state_roundtrip_and_home_count(review_project):
    data, client = review_project
    res = client.get("/api/review-state/vol1")
    assert res.status_code == 200
    assert res.json() == {"manual_reviewed": {}, "dialogue_review": {}}

    # 수동 검토 완료 + 대사 검수 저장
    upd = client.post(
        "/api/review-state",
        json={
            "session_id": "vol1",
            "manual_reviewed": {"00001": True},
            "dialogue_review": {
                "00001|tg:1": {"status": "ok", "text": "안녕"},
                "00001|tg:2": {"status": "ask", "text": "확인 필요"},
            },
        },
    )
    assert upd.status_code == 200
    body = upd.json()
    assert body["manual_reviewed"] == {"00001": True}
    assert body["dialogue_review"]["00001|tg:2"]["status"] == "ask"

    # 홈 요약 집계에 수동 검토 완료 수가 반영되는지 확인
    progress = app.session_home_progress(app.session_dir("vol1"), data["images"], 0.0)
    assert progress["manual_reviewed_count"] == 1

    # 항목 해제 확인
    clear = client.post(
        "/api/review-state",
        json={
            "session_id": "vol1",
            "manual_reviewed": {"00001": False},
            "dialogue_review": {"00001|tg:2": None},
        },
    )
    assert clear.status_code == 200
    assert clear.json()["manual_reviewed"] == {}
    assert "00001|tg:2" not in clear.json()["dialogue_review"]
    assert "00001|tg:1" in clear.json()["dialogue_review"]

    progress_after = app.session_home_progress(app.session_dir("vol1"), data["images"], 0.0)
    assert progress_after["manual_reviewed_count"] == 0

    # 없는 세션은 404
    assert client.get("/api/review-state/no_such_session").status_code == 404


def test_overlay_layout_summary_marks_overflow_and_min_font():
    cluster_ok = {"matched_cluster": [1], "sentence_id": 1, "source_region_id": 1}
    cluster_warn = {"matched_cluster": [2], "sentence_id": 2, "source_region_id": 2}
    flood_info = {1: {"region_id": 1}, 2: {"region_id": 2}}

    layout_ok = rto.Layout(
        font_size=rto.MIN_FIT_FONT_SIZE + 8,
        lines=["짧은 대사"],
        inner_rect=(10, 10, 120, 80),
        line_height=28,
        measured_width=90,
        measured_height=30,
        target_lines=1,
    )
    layout_warn = rto.Layout(
        font_size=rto.MIN_FIT_FONT_SIZE,
        lines=["아주 긴 대사가 영역을 넘침"],
        inner_rect=(10, 10, 80, 40),
        line_height=18,
        measured_width=95,
        measured_height=52,
        target_lines=3,
    )
    prepared = [
        (cluster_ok, "짧은 대사", (0, 0, 140, 100), "bubble", layout_ok, 1, Path("font.ttf")),
        (cluster_warn, "아주 긴 대사가 영역을 넘침", (0, 0, 100, 60), "bubble", layout_warn, 1, Path("font.ttf")),
    ]
    summary = rto.overlay_layout_summary(prepared, flood_info)
    r1 = summary["regions"]["1"]
    r2 = summary["regions"]["2"]
    assert r1["overflow"] is False
    assert r1["min_font_clamped"] is False
    assert r2["overflow"] is True
    assert r2["min_font_clamped"] is True
