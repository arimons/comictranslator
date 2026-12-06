"""프로젝트별 마지막으로 보던 페이지를 서버에 기억한다(2026-12-06: 여러 기기에서 원격으로 같은 프로젝트를 이어 감)."""
import cv2
import numpy as np
from fastapi.testclient import TestClient

import app


def _session_with_pages(tmp_path, monkeypatch, ids):
    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    monkeypatch.setattr(app, "INPUT_CACHE_DIR", tmp_path / "input_cache")
    data = app.ensure_session("s1")
    input_dir = app.session_dir("s1") / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    images = []
    for image_id in ids:
        path = input_dir / f"{image_id}.png"
        cv2.imwrite(str(path), np.full((40, 30, 3), 255, np.uint8))
        images.append({"id": image_id, "name": f"{image_id}.png", "input_path": str(path)})
    data["images"] = images
    app.save_session(data)


def test_last_page_is_saved_on_server_and_shown_in_session_and_home(tmp_path, monkeypatch):
    _session_with_pages(tmp_path, monkeypatch, ["00001", "00002", "00003"])
    client = TestClient(app.create_app())
    assert client.get("/api/session/s1").json().get("last_image_id") is None

    saved = client.post("/api/session/last-page", json={"session_id": "s1", "image_id": "00003"}).json()
    assert saved["last_page"]["page_number"] == 3
    assert client.get("/api/session/s1").json()["last_image_id"] == "00003"
    # project.json은 건드리지 않고 따로 둔다
    assert "last_image_id" not in app.load_session("s1")

    home = next(item for item in app.list_recent_sessions() if item["session_id"] == "s1")
    assert home["last_image_id"] == "00003" and home["last_page_number"] == 3

    assert client.post("/api/session/last-page", json={"session_id": "s1", "image_id": "nope"}).status_code == 404
