"""프로젝트 설정의 이미지 AI 경로: 저장, 작업별 적용, 대체 경로, 연결 확인."""
import json
import types

import pytest
from fastapi.testclient import TestClient

import app
from pipeline import ai_text_erase as ate
from pipeline import image_routes as routes
from pipeline import openai_image_redraw as redraw
from tests.test_background_restore import _wait_job
from tests.test_ai_erase_redraw import _setup

SUNBURST = "gpt-image-2.5-sunburst"
VERTEX = "vertex:gemini-nano-banana-3"
GEMINI = "gemini-nano-banana-3"
CODEX = "codex:image_gen"


def _save(client, **values):
    return client.post("/api/session/image-routes", json={"session_id": "s1", "routes": values})


def test_defaults_and_choices_per_job():
    assert [routes.model_for(job, None) for job in ("translate", "erase", "redraw")] == [VERTEX, CODEX, VERTEX]
    assert set(routes.JOBS["erase"]["routes"]) == {"codex", "openai", "vertex", "gemini"}
    assert set(routes.JOBS["translate"]["routes"]) == {"vertex", "gemini", "openai"}
    assert "한글" in routes.JOBS["translate"]["warnings"]["openai"]


def test_catalog_does_not_expose_key_names(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    data = client.get("/api/ocr-models").json()["image_routes"]
    assert data["jobs"]["erase"]["default"] == "codex"
    assert "API_KEY" not in json.dumps(data)


def test_saved_route_keeps_other_jobs_and_empty_value_resets(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    assert _save(client, erase="gemini").json()["image_routes"] == {"erase": "gemini"}
    assert _save(client, translate="openai").json()["image_routes"] == {"erase": "gemini", "translate": "openai"}
    assert app.load_session("s1")["image_routes"] == {"erase": "gemini", "translate": "openai"}
    assert _save(client, erase="").json()["image_routes"] == {"translate": "openai"}


@pytest.mark.parametrize("values", [{"translate": "codex"}, {"erase": "nope"}, {"other": "openai"}])
def test_unsupported_choice_is_rejected(tmp_path, monkeypatch, values):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    assert _save(client, **values).status_code == 400


@pytest.mark.parametrize("route,model", [("openai", SUNBURST), ("vertex", VERTEX), ("gemini", GEMINI), ("codex", CODEX)])
def test_erase_follows_project_route(tmp_path, monkeypatch, route, model):
    client, _record, calls = _setup(tmp_path, monkeypatch)
    _save(client, erase=route)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1}).json()
    assert _wait_job(client, started["job_id"])["status"] == "done"
    assert [c["model"] for c in calls] == [model]
    # 다시 그리기는 따로 고르므로 지우개 설정의 영향을 받지 않는다
    assert app.ai_erase_model(app.AiEraseRequest(session_id="s1", image_id="p1", region_id=1, mode="redraw")) == VERTEX


def test_one_time_choice_wins_over_project_route(tmp_path, monkeypatch):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    _save(client, erase="openai")
    assert app.ai_erase_model(app.AiEraseRequest(session_id="s1", image_id="p1", engine="gemini")) == GEMINI


@pytest.mark.parametrize("saved,expected", [("", [CODEX, SUNBURST]), ("codex", [CODEX])])
def test_only_the_default_route_falls_back(tmp_path, monkeypatch, saved, expected):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    _save(client, erase=saved)
    seen = []

    def failing(image, work_dir, *, model, **_kw):
        seen.append(model)
        raise ate.AiEraseError("실패")

    monkeypatch.setattr(ate, "erase_page_text", failing)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "region_id": 1}).json()
    assert _wait_job(client, started["job_id"])["status"] == "error"
    assert seen == expected


@pytest.mark.parametrize("saved,explicit,expected", [("", "", VERTEX), ("gemini", "", GEMINI), ("openai", "", SUNBURST), ("openai", VERTEX, VERTEX)])
def test_translation_model_comes_from_project_unless_given(tmp_path, monkeypatch, saved, explicit, expected):
    client, _record, _calls = _setup(tmp_path, monkeypatch)
    _save(client, translate=saved)
    seen = []
    monkeypatch.setattr(app, "redraw_image_with_openai", lambda *_a, **kw: seen.append(kw["model_name"]) or False)
    app.generate_missing_finals_with_openai(app.GenerateMissingFinalRequest(session_id="s1", image_ids=["p1"], model=explicit, force=True))
    list(app.stream_generate_missing_finals(app.GenerateMissingFinalRequest(session_id="s1", image_ids=["p1"], model=explicit, force=True)))
    assert seen == [expected, expected]


def test_layout_guide_uses_vertex_key_for_vertex_model(tmp_path, monkeypatch):
    from google import genai

    image = tmp_path / "p.png"
    image.write_bytes(b"x")
    seen = {}

    class Client:
        def __init__(self, **kwargs):
            seen["client"] = kwargs
            self.models = types.SimpleNamespace(generate_content=lambda **kw: seen.update(model=kw["model"]) or types.SimpleNamespace(text="가이드"))

    monkeypatch.setenv("VERTEX_API_KEY", "v-key")
    monkeypatch.setattr(genai, "Client", Client)
    assert redraw.build_translation_layout_notes(image, model_name="vertex:gemini-3.8-flash") == "가이드"
    assert seen == {"client": {"vertexai": True, "api_key": "v-key"}, "model": "gemini-3.8-flash"}


def test_check_reports_missing_key_and_rejected_key(tmp_path, monkeypatch):
    from google import genai

    client, _record, _calls = _setup(tmp_path, monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert client.post("/api/image-routes/check", json={"route": "openai"}).json()["ok"] is False

    class Denied(Exception):
        code = 403

    def denied(**_kw):
        raise Denied("secret detail")

    monkeypatch.setenv("GEMINI_API_KEY", "g-key")
    monkeypatch.setattr(genai, "Client", lambda **_kw: types.SimpleNamespace(models=types.SimpleNamespace(generate_content=denied)))
    result = client.post("/api/image-routes/check", json={"route": "gemini"}).json()
    assert result["ok"] is False and "거절" in result["message"] and "secret" not in result["message"]
    assert client.post("/api/image-routes/check", json={"route": "none"}).status_code == 400


def test_simultaneous_changes_do_not_lose_each_other(tmp_path, monkeypatch):
    import time
    from concurrent.futures import ThreadPoolExecutor

    client, _record, _calls = _setup(tmp_path, monkeypatch)
    original = app.load_session

    def slow_load(session_id):
        data = original(session_id)
        time.sleep(0.05)
        return data

    monkeypatch.setattr(app, "load_session", slow_load)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda values: _save(client, **values), [{"erase": "gemini"}, {"translate": "openai"}]))
    assert original("s1")["image_routes"] == {"erase": "gemini", "translate": "openai"}
