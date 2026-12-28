# Gemini 이미지 모델 경로(글자 지우기·통번역 재생성)를 검증한다 (모델 호출은 가짜).
import base64
import types

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

import app
from pipeline import ai_text_erase as ate
from pipeline import gemini_image as gi
from pipeline import openai_image_redraw as redraw
from tests.test_background_restore import _session_with_image, _wait_job


class FakeInteractions:
    """요청 이미지를 받은 비율 그대로 두 배 크기로 키워 회색으로 칠해 돌려준다. 요청을 기록한다."""

    def __init__(self, out_size=None):
        self.calls = []
        self.out_size = out_size

    def create(self, *, model, input, response_format):
        self.calls.append({"model": model, "response_format": response_format})
        arr = cv2.imdecode(np.frombuffer(base64.b64decode(input[1]["data"]), np.uint8), cv2.IMREAD_COLOR)
        h, w = arr.shape[:2]
        out = np.full((h * 2, w * 2, 3), 128, np.uint8)
        if self.out_size:
            out = cv2.resize(out, self.out_size)
        ok, buf = cv2.imencode(".jpg", out)
        return types.SimpleNamespace(
            output_image=types.SimpleNamespace(data=base64.b64encode(buf.tobytes()).decode()),
            usage=types.SimpleNamespace(total_input_tokens=1000, total_output_tokens=1680, total_thought_tokens=0),
        )


def _client(interactions):
    return types.SimpleNamespace(interactions=interactions)


def test_aspect_ratio_picks_least_padding():
    assert gi.fit_aspect_ratio(1350, 1920) == ("2:3", 1350, 2025)  # 아래로 105px만 덧댄다
    assert gi.fit_aspect_ratio(1000, 1000) == ("1:1", 1000, 1000)


def test_image_model_follows_ocr_provider():
    assert gi.image_model_for("gemini-3.8-flash", "gpt-image-2.5-sunburst") == gi.GEMINI_IMAGE_MODEL
    assert gi.image_model_for("gpt-6.1-sol", "gpt-image-2.5-sunburst") == "gpt-image-2.5-sunburst"
    assert gi.image_model_for(None, "gpt-image-2.5-sunburst") == "gpt-image-2.5-sunburst"


def test_erase_with_gemini_model_crops_back_to_original(tmp_path):
    page = np.full((1920, 1350, 3), 255, np.uint8)
    fake = FakeInteractions()

    erased, meta = ate.erase_page_text(page, tmp_path, model=gi.GEMINI_IMAGE_MODEL, client=_client(fake))

    fmt = fake.calls[0]["response_format"]
    assert fake.calls[0]["model"] == gi.GEMINI_IMAGE_MODEL
    assert fmt["aspect_ratio"] == "2:3" and fmt["image_size"] == "2K" and fmt["mime_type"] == "image/jpeg"
    assert erased.shape == page.shape
    assert abs(int(erased.mean()) - 128) <= 2
    assert meta["request_size"] == [1350, 2025]
    assert meta["estimated_cost_usd"] == pytest.approx(1000 * 1.5e-6 + 1680 * 30e-6, abs=1e-4)


def test_gemini_response_with_other_ratio_is_rejected(tmp_path):
    page = np.full((1920, 1350, 3), 255, np.uint8)
    with pytest.raises(ate.AiEraseError, match="다른 응답"):
        ate.erase_page_text(page, tmp_path, model=gi.GEMINI_IMAGE_MODEL, client=_client(FakeInteractions(out_size=(1024, 1024))))


def test_ai_erase_job_uses_gemini_when_session_ocr_is_gemini(tmp_path, monkeypatch):
    _session_with_image(tmp_path, monkeypatch)
    client = TestClient(app.create_app())
    seen = {}

    def fake_erase(page, work_dir, *, model, quality, **_kw):
        # 기본 경로는 Codex다. Codex가 실패하면 세션 OCR 모델에 맞는 API 이미지 모델로 넘어간다.
        if model == "codex:image_gen":
            raise ate.AiEraseError("Codex 실패")
        seen["model"] = model
        return page.copy(), {"model": model, "quality": quality, "request_size": [160, 240], "elapsed_sec": 1.0,
                             "input_tokens": 1, "output_tokens": 1, "estimated_cost_usd": 0.05}

    monkeypatch.setattr(ate, "erase_page_text", fake_erase)
    started = client.post("/api/restore/ai-erase", json={"session_id": "s1", "image_id": "p1", "ocr_model": "gemini-3.8-flash"}).json()
    job = _wait_job(client, started["job_id"])
    assert job["status"] == "done", job
    assert seen["model"] == gi.GEMINI_IMAGE_MODEL
    assert job["meta"]["params"]["quality"] == "low"  # Gemini 글자 지우기 기본은 1K
    assert job["meta"]["params"]["model"] == gi.GEMINI_IMAGE_MODEL

    models = client.get("/api/ocr-models").json()
    assert models["image_models"]["gemini"] == gi.GEMINI_IMAGE_MODEL


def test_redraw_with_gemini_model_writes_original_size(tmp_path, monkeypatch):
    src = tmp_path / "page.png"
    cv2.imwrite(str(src), np.full((1920, 1350, 3), 255, np.uint8))
    out = tmp_path / "final.jpg"
    fake = FakeInteractions()
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(gi, "_client", lambda client: _client(fake))

    ok = redraw.redraw_image_with_openai(src, out, model_name=gi.GEMINI_IMAGE_MODEL, analyze_first=False)

    assert ok
    assert fake.calls[0]["model"] == gi.GEMINI_IMAGE_MODEL
    assert cv2.imread(str(out)).shape == (1920, 1350, 3)


def test_cost_prices_only_image_modality_at_image_rate(tmp_path):
    fake = FakeInteractions()
    original = fake.create

    def create(**kw):
        response = original(**kw)
        response.usage = types.SimpleNamespace(
            total_input_tokens=1200, total_output_tokens=1700, total_thought_tokens=580,
            output_tokens_by_modality=[types.SimpleNamespace(modality="image", tokens=1120),
                                       types.SimpleNamespace(modality="text", tokens=580)],
        )
        return response

    fake.create = create
    page = np.full((1080, 960, 3), 255, np.uint8)
    _, meta = gi.edit_image(page, "erase", tmp_path, quality="low", client=_client(fake))

    assert meta["image_tokens"] == 1120
    # 이미지 1,120은 이미지 단가, 텍스트 580 + 생각 580은 텍스트 단가
    assert meta["estimated_cost_usd"] == pytest.approx(1200 * 1.5e-6 + 1120 * 30e-6 + 1160 * 7.5e-6, abs=1e-4)


def test_default_client_requires_pinned_sdk_internals(monkeypatch):
    """SDK 내부 속성이 사라지면 AttributeError 대신 원인을 알려 주는 오류를 낸다."""
    from types import SimpleNamespace

    from google import genai

    monkeypatch.setenv("GEMINI_API_KEY", "fixture-key")
    monkeypatch.setattr(genai, "Client", lambda api_key: SimpleNamespace())
    with pytest.raises(gi.GeminiImageError, match="고정 버전"):
        gi._client(None)


class FakeVertexModels:
    """Vertex generate_content 대역. 요청 이미지를 두 배로 키운 회색 PNG와 usage_metadata를 돌려준다."""

    def __init__(self):
        self.calls = []

    def generate_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": contents, "config": config})
        arr = cv2.imdecode(np.frombuffer(contents[0].inline_data.data, np.uint8), cv2.IMREAD_COLOR)
        h, w = arr.shape[:2]
        ok, buf = cv2.imencode(".png", np.full((h * 2, w * 2, 3), 128, np.uint8))
        part = types.SimpleNamespace(inline_data=types.SimpleNamespace(data=buf.tobytes()), text=None)
        usage = types.SimpleNamespace(
            prompt_token_count=1400, candidates_token_count=1680, thoughts_token_count=2000,
            candidates_tokens_details=[types.SimpleNamespace(modality="IMAGE", token_count=1680)],
        )
        return types.SimpleNamespace(
            candidates=[types.SimpleNamespace(content=types.SimpleNamespace(parts=[part]))],
            usage_metadata=usage, model_version="gemini-nano-banana-3",
        )


def test_vertex_image_model_routes_to_generate_content(tmp_path):
    page = np.full((1920, 1350, 3), 255, np.uint8)
    models = FakeVertexModels()

    result, meta = gi.edit_image(page, "번역해", tmp_path, model=gi.VERTEX_IMAGE_MODEL, quality="medium",
                                 client=types.SimpleNamespace(models=models))

    call = models.calls[0]
    assert call["model"] == "gemini-nano-banana-3"  # vertex: 접두사를 떼고 보낸다
    assert call["contents"][1] == "번역해"
    assert call["config"].image_config.aspect_ratio == "2:3"
    assert call["config"].image_config.image_size == "2K"
    assert result.shape == page.shape
    assert meta["model_version"] == "gemini-nano-banana-3"
    assert meta["image_tokens"] == 1680
    # 이미지 1680 × $30/M + 입력 1400 × $1.5/M + 생각 2000 × $7.5/M
    assert meta["estimated_cost_usd"] == round(1680 * 30e-6 + 1400 * 1.5e-6 + 2000 * 7.5e-6, 4)


def test_vertex_image_model_does_not_change_ai_erase_routing():
    # AI 글자 지우기는 OCR 모델 제공자를 따르므로 vertex: 세션은 그대로 OpenAI 이미지 모델이다
    assert gi.image_model_for("vertex:gemini-3.8-flash", "gpt-image-2.5-sunburst") == "gpt-image-2.5-sunburst"
    assert gi.uses_gemini_image(gi.TRANSLATE_IMAGE_MODEL)
    assert not gi.is_gemini_model(gi.VERTEX_IMAGE_MODEL)


def test_redraw_needs_vertex_key_for_vertex_model(tmp_path, monkeypatch):
    monkeypatch.delenv("VERTEX_API_KEY", raising=False)
    src = tmp_path / "p.jpg"
    cv2.imwrite(str(src), np.full((100, 70, 3), 255, np.uint8))
    logs = []
    ok = redraw.redraw_image_with_openai(src, tmp_path / "out.jpg", model_name=gi.VERTEX_IMAGE_MODEL, log_callback=logs.append)
    assert not ok
    assert any("VERTEX_API_KEY" in line for line in logs)


def test_redraw_waits_and_retries_only_on_rate_limit(tmp_path, monkeypatch):
    from pipeline import openai_image_redraw as redraw

    source = tmp_path / "in.png"
    cv2.imwrite(str(source), np.full((60, 40, 3), 255, np.uint8))
    monkeypatch.setenv("VERTEX_API_KEY", "x")
    waits, logs, calls = [], [], []
    monkeypatch.setattr(redraw.time, "sleep", waits.append)

    def edit(image, prompt, work, model, quality):
        calls.append(model)
        if len(calls) < 3:
            raise RuntimeError("429 RESOURCE_EXHAUSTED. Please try again later")
        return image, {"elapsed_sec": 1, "estimated_cost_usd": 0.1}

    monkeypatch.setattr(redraw.gemini_image, "edit_image", edit)
    out = tmp_path / "out.jpg"
    assert redraw.redraw_image_with_openai(source, out, model_name="vertex:gemini-nano-banana-3", log_callback=logs.append)
    assert waits == list(redraw.RATE_LIMIT_WAITS[:2]) and out.exists()
    assert any("15초 뒤 다시 시도" in line for line in logs)

    # 한도 초과가 아닌 오류는 기다리지 않고 바로 실패로 알린다
    waits.clear()
    monkeypatch.setattr(redraw.gemini_image, "edit_image", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("400 bad request")))
    assert not redraw.redraw_image_with_openai(source, out, model_name="vertex:gemini-nano-banana-3", log_callback=logs.append)
    assert waits == []


def test_empty_vertex_response_shows_refusal_reason():
    from types import SimpleNamespace as NS

    blocked = NS(prompt_feedback=None, candidates=[NS(finish_reason=NS(value="IMAGE_SAFETY"), finish_message=None)])
    assert gi._empty_reason(blocked) == " (사유: IMAGE_SAFETY)"
    assert gi._empty_reason(NS(prompt_feedback=NS(block_reason="PROHIBITED_CONTENT"), candidates=[])) == " (사유: PROHIBITED_CONTENT)"
    assert gi._empty_reason(NS()) == ""
