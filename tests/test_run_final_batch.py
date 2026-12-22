# 확인한 페이지만 모아 백그라운드로 OCR/번역하는 요청(image_id="batch")을 검증한다 (모델 호출은 가짜).
import json

import cv2
import numpy as np
from fastapi.testclient import TestClient

import app


def _session_with_pages(tmp_path, monkeypatch, count=4):
    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    monkeypatch.setattr(app, "INPUT_CACHE_DIR", tmp_path / "input_cache")
    data = app.ensure_session("s1")
    input_dir = app.session_dir("s1") / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    images = []
    for index in range(1, count + 1):
        path = input_dir / f"p{index}.png"
        cv2.imwrite(str(path), np.full((200, 160, 3), 255, np.uint8))
        images.append({"id": f"p{index}", "name": f"p{index}.png", "input_path": str(path)})
    data["images"] = images
    app.save_session(data)


def _events(response):
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def test_batch_runs_only_requested_pages_and_skips_finished_ones(tmp_path, monkeypatch):
    _session_with_pages(tmp_path, monkeypatch)
    called = []

    def fake_run_final(session_id, item, *args, **kwargs):
        called.append((item["id"], args[3], kwargs.get("replace_overlay")))  # overlay_guidance, replace
        return {"id": item["id"], "integrated": {}}

    monkeypatch.setattr(app, "run_final_for_item", fake_run_final)
    monkeypatch.setattr(app, "ocr_completed_for_record", lambda record: record["id"] == "p3")  # p3는 이미 번역됨

    client = TestClient(app.create_app())
    response = client.post("/api/run-final-stream", json={
        "session_id": "s1", "image_id": "batch", "image_ids": ["p3", "p1", "p2"],
        "overlay_guidance": {"regions": {"x": 1}}, "replace": True,
    })
    assert response.status_code == 200, response.text
    events = _events(response)

    assert sorted(item[0] for item in called) == ["p1", "p2"]  # p4는 요청에 없고 p3은 이미 끝남
    # 여러 페이지 요청은 페이지별 overlay 편집값을 받아 덮어쓰지 않는다
    assert all(item[1] is None and item[2] is False for item in called)
    done = {e["image_id"] for e in events if e.get("type") == "image_status" and e.get("status") == "done"}
    assert done == {"p1", "p2"}
    assert events[-1]["type"] == "complete" and events[-1]["ok"] is True


def test_batch_with_unknown_or_empty_ids_does_nothing(tmp_path, monkeypatch):
    _session_with_pages(tmp_path, monkeypatch)
    monkeypatch.setattr(app, "run_final_for_item", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    client = TestClient(app.create_app())
    for ids in ([], ["nope"]):
        response = client.post("/api/run-final-stream", json={"session_id": "s1", "image_id": "batch", "image_ids": ids})
        events = _events(response)
        assert events[-1]["type"] == "complete" and events[-1]["ok"] is True
        assert any("OCR/번역할 이미지가 없습니다" in e.get("message", "") for e in events)


def _write_analysis(image_id):
    record = app.image_record("s1", app.session_dir("s1") / "input" / f"{image_id}.png")
    for key, content in (("regions_json", '{"analysis_status": "complete", "regions": [{"region_id": 1}]}'), ("indexed_sheet_jpg", "sheet")):
        path = app.Path(record[key])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def test_all_leaves_unanalyzed_pages_untouched(tmp_path, monkeypatch):
    _session_with_pages(tmp_path, monkeypatch)
    _write_analysis("p1")
    called = []
    monkeypatch.setattr(app, "run_final_for_item", lambda session_id, item, *a, **k: called.append(item["id"]) or {"id": item["id"], "integrated": {}})
    client = TestClient(app.create_app())
    events = _events(client.post("/api/run-final-stream", json={"session_id": "s1", "image_id": "all"}))

    assert called == ["p1"]
    assert {e["image_id"] for e in events if e.get("type") == "image_status"} == {"p1"}
    assert any("영역 분석 전인 3개 파일" in e.get("message", "") for e in events)
    assert events[-1]["type"] == "complete" and events[-1]["ok"] is True


def test_page_skipped_before_analysis_is_translatable_after_analysis(tmp_path, monkeypatch):
    # 예전 일괄 실행이 미분석 페이지에 남긴 '건너뜀' 표시가, 분석을 마친 뒤 번역을 막지 않아야 한다.
    _session_with_pages(tmp_path, monkeypatch, count=1)
    path = app.session_dir("s1") / "input" / "p1.png"
    app.run_final_for_item("s1", {"id": "p1", "name": "p1.png", "input_path": str(path)}, "", None)
    for detail in (True, False):
        record = app.image_record("s1", path, include_detail=detail)
        assert record["ocr_status"] == {} and not record["has_integrated_json"] and not record["integrated_skipped"]

    _write_analysis("p1")
    called = []
    monkeypatch.setattr(app, "run_final_for_item", lambda session_id, item, *a, **k: called.append(item["id"]) or {"id": item["id"], "integrated": {}})
    client = TestClient(app.create_app())
    client.post("/api/run-final-stream", json={"session_id": "s1", "image_id": "batch", "image_ids": ["p1"]})
    assert called == ["p1"]


def test_ai_translated_final_survives_batch_and_skip(tmp_path, monkeypatch):
    # 글자 영역이 없는 표지에 AI 통번역 이미지를 적용한 페이지: 일괄 실행도, 한 장 실행의 '건너뜀'도 그 이미지를 지우지 않는다.
    _session_with_pages(tmp_path, monkeypatch, count=1)
    path = app.session_dir("s1") / "input" / "p1.png"
    record = app.image_record("s1", path)
    final = app.Path(record["final_jpg"])
    final.parent.mkdir(parents=True, exist_ok=True)
    final.write_bytes(b"ai image")
    app.write_json(app.Path(record["regions_json"]), {"analysis_status": "complete", "regions": []})
    app.write_json(app.Path(record["export_recovery_json"]), {"status": "generated"})

    client = TestClient(app.create_app())
    events = _events(client.post("/api/run-final-stream", json={"session_id": "s1", "image_id": "all"}))
    assert not [e for e in events if e.get("type") == "image_status"]
    app.run_final_for_item("s1", {"id": "p1", "name": "p1.png", "input_path": str(path)}, "", None)
    assert final.read_bytes() == b"ai image"
