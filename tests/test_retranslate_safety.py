"""다시 번역하다 실패해도 이전 결과를 잃지 않고, 진행 중인 페이지에 다른 작업이 겹치지 않는지 확인한다."""
import json
import os
from pathlib import Path
import threading

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import app
from pipeline import source_library
from pipeline.running_pages import OutputBackup, RunningPages

SESSION = "retranslate_safety"
OLD = {"integrated_json": b'{"clusters": [{"id": 1}]}', "final_jpg": b"old final", "ocr_status_json": b'{"status": "done", "regions_signature": "sig"}'}


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    monkeypatch.setattr(app, "RUNNING_PAGES", RunningPages())
    monkeypatch.setattr(app, "export_directory", lambda: tmp_path / "exports")
    base = app.session_dir(SESSION)
    (base / "input").mkdir(parents=True)
    session = app.ensure_session(SESSION)
    session["images"] = []
    for name in ("page1", "page2", "page3"):
        path = base / "input" / f"{name}.jpg"
        path.write_bytes(name.encode())
        session["images"].append({"id": name, "name": f"{name}.jpg", "input_path": str(path)})
    app.save_session(session)
    return base


def record_of(name="page1"):
    return app.image_record(SESSION, Path(app.get_image(SESSION, name)["input_path"]))


def write_old_result(record):
    regions = Path(record["regions_json"])
    regions.parent.mkdir(parents=True, exist_ok=True)
    regions.write_text('{"analysis_status": "complete", "ocr_region_count": 1, "regions": [{"region_id": 1}]}', encoding="utf-8")
    for key in ("text_groups_json", "masked_jpg", "indexed_sheet_jpg"):
        path = Path(record[key])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"{}" if key.endswith("json") else b"x")
    for key, data in OLD.items():
        path = Path(record[key])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def test_failed_retranslation_keeps_previous_result(project, monkeypatch):
    record = record_of()
    write_old_result(record)
    seen = {}

    def failing(*_args, **_kwargs):
        seen["called"] = True
        Path(record["integrated_json"]).write_text("half written", encoding="utf-8")
        raise RuntimeError("model down")

    monkeypatch.setattr(app, "run_subprocess_stream", failing)
    events = [json.loads(line) for line in app.stream_run_final(app.RunFinalRequest(session_id=SESSION, image_id="page1", force=True))]

    assert seen["called"]
    assert any(event.get("status") == "failed" for event in events)
    assert Path(record["integrated_json"]).read_bytes() == OLD["integrated_json"]
    assert Path(record["final_jpg"]).read_bytes() == OLD["final_jpg"]
    status = json.loads(Path(record["ocr_status_json"]).read_text(encoding="utf-8"))
    assert (status["status"], status["regions_signature"]) == ("failed", "sig")
    # 이전 번역이 남아 있어도 실패한 페이지는 재시도 대상이다.
    assert app.ocr_completed_for_record(record) is False
    assert not (Path(record["work_dir"]) / "retranslate_backup" / "page1").exists()
    assert app.RUNNING_PAGES.active(SESSION) == {}


def test_result_is_recovered_after_server_stops_mid_translation(project):
    record = record_of()
    write_old_result(record)
    app.retranslate_backup(record).save()
    for key in OLD:
        Path(record[key]).unlink()

    assert app.recover_interrupted_retranslations() == 1
    assert Path(record["final_jpg"]).read_bytes() == OLD["final_jpg"]
    assert app.recover_interrupted_retranslations() == 0


def test_backup_removes_files_that_did_not_exist_before(tmp_path):
    kept, created = tmp_path / "a.json", tmp_path / "b.json"
    kept.write_text("old", encoding="utf-8")
    backup = OutputBackup(tmp_path / "backup", [kept, created])
    backup.save()
    kept.write_text("new", encoding="utf-8")
    created.write_text("new", encoding="utf-8")
    assert backup.restore() is True
    assert kept.read_text(encoding="utf-8") == "old" and not created.exists()


def test_batch_skips_page_already_running(project, monkeypatch):
    calls = []
    monkeypatch.setattr(app, "run_final_for_item", lambda _sid, item, *a, **k: calls.append(item["id"]) or record_of(item["id"]))
    app.RUNNING_PAGES.claim(SESSION, "page1", "ocr")
    list(app.stream_run_final(app.RunFinalRequest(session_id=SESSION, image_id="batch", image_ids=["page1", "page2"])))
    assert calls == ["page2"]
    # 다른 요청이 잡고 있는 페이지의 표시는 지우지 않는다.
    assert list(app.RUNNING_PAGES.active(SESSION)) == ["page1"]

    events = [json.loads(line) for line in app.stream_run_final(app.RunFinalRequest(session_id=SESSION, image_id="page1", force=True))]
    assert events[-1]["type"] == "error" and "이미" in events[-1]["message"]


def test_cancel_stops_only_pages_not_started(project, monkeypatch):
    started, resume = threading.Event(), threading.Event()
    calls = []

    def slow(_sid, item, *_args, **_kwargs):
        calls.append(item["id"])
        started.set()
        assert resume.wait(5)
        return record_of(item["id"])

    monkeypatch.setattr(app, "run_final_for_item", slow)
    events = []
    request = app.RunFinalRequest(session_id=SESSION, image_id="batch", image_ids=["page1", "page2", "page3"], max_workers=1)
    worker = threading.Thread(target=lambda: events.extend(json.loads(line) for line in app.stream_run_final(request)))
    worker.start()
    assert started.wait(5)
    client = TestClient(app.app)
    assert set(client.get(f"/api/session/{SESSION}/running").json()["pages"]) == {"page1", "page2", "page3"}
    assert client.post("/api/session/renumber", json={"session_id": SESSION}).status_code == 409
    assert client.post("/api/image/remove", json={"session_id": SESSION, "image_id": "page1"}).status_code == 409
    assert client.post("/api/run-final/cancel", json={"session_id": SESSION}).json()["cancelled_batches"] == 1
    resume.set()
    worker.join(5)

    assert calls == ["page1"]
    assert [event["image_id"] for event in events if event.get("status") == "cancelled"] == ["page2", "page3"]
    assert app.RUNNING_PAGES.active(SESSION) == {}


def test_export_is_prepared_before_download(project):
    client = TestClient(app.app)
    prepared = client.post(f"/api/session/{SESSION}/export/prepare", json={"kind": "images"})
    assert prepared.status_code == 200
    assert client.get(prepared.json()["url"]).content[:2] == b"PK"
    assert client.get(f"/api/session/{SESSION}/export-file", params={"path": "../../sessions/x.zip"}).status_code == 403


def test_input_link_can_be_replaced_while_another_request_reads_it(tmp_path, monkeypatch):
    target, alias = tmp_path / "source.jpg", tmp_path / "input" / "page.jpg"
    target.write_bytes(b"x")
    alias.parent.mkdir()
    alias.symlink_to(tmp_path / "missing.jpg")

    def racing_exists(self, **_kwargs):
        raise OSError(22, "Invalid argument")

    monkeypatch.setattr(source_library.Path, "exists", racing_exists)
    source_library.atomic_link(target, alias)
    monkeypatch.undo()
    assert os.path.samefile(alias, target)
    with pytest.raises(ValueError):
        source_library.atomic_link(tmp_path / "other.jpg", target)


def test_running_pages_refuse_second_claim():
    pages = RunningPages()
    assert pages.claim("s", "p", "ocr") and not pages.claim("s", "p", "image")
    pages.release("s", "p")
    assert pages.claim("s", "p", "image")


def test_refuse_while_running_reports_count(project):
    app.RUNNING_PAGES.claim(SESSION, "page2", "image")
    app.refuse_while_running(SESSION, "지울", "page1")
    with pytest.raises(HTTPException):
        app.refuse_while_running(SESSION, "지울", "page2")
