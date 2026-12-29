# Gemini 이미지 모델(Nano Banana 3)로 페이지를 편집한다. 글자 지우기·통번역 재생성의 Gemini 경로.
# AI Studio 키(gemini-*)는 Interactions API, Vertex 키(vertex:gemini-*)는 generate_content로 보낸다.
"""Gemini 이미지 편집.

OCR·번역 모델로 Gemini를 고른 세션은 이미지 작업도 Gemini로 보낸다(OpenAI 경로는 gpt-image).
이 모델은 픽셀 크기를 받지 않고 비율 프리셋(aspect_ratio)과 해상도 등급(1K/2K/4K)만 받는다.
그래서 원본 오른쪽·아래를 가장 가까운 비율 프리셋까지 가장자리 픽셀로 덧대 보내고,
받은 이미지를 덧댄 크기로 같은 배율 축소한 뒤 덧댄 만큼 잘라 원본 크기로 되돌린다(그림 비율은 그대로).

공식 문서(2026-10-21 확인): https://ai.google.dev/gemini-api/docs/image-generation
- Interactions API 사용, 응답 형식은 image/jpeg만 받는다.
- 단가(Standard): 입력 $1.50, 출력 이미지 $30 / 100만 토큰. 장당 1K $0.0336, 2K $0.0504, 4K $0.113.
  Nano Banana 3도 같은 단가로 정리돼 있다(2026-12-21, 제3자 자료 기준·공식 가격표 미확인).
  생각 토큰은 텍스트 단가로 센다(Nano Banana 3의 생각 토큰 단가는 미확인).
"""

from __future__ import annotations

import base64
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np

from pipeline.image_store import save_image

GEMINI_IMAGE_MODEL = "gemini-nano-banana-3"
# Vertex(Cloud 청구) 경로. OCR·번역의 vertex: 접두사와 같은 규칙이다.
VERTEX_PREFIX = "vertex:"
VERTEX_IMAGE_MODEL = VERTEX_PREFIX + GEMINI_IMAGE_MODEL
# 통번역 재생성 기본 모델. Vertex 체험 크레딧이 끝나면 GEMINI_IMAGE_MODEL(AI Studio)로 바꾼다.
# AI 글자 지우기는 이 값을 쓰지 않고 image_model_for(OCR·번역 제공자 기준)를 따른다.
TRANSLATE_IMAGE_MODEL = VERTEX_IMAGE_MODEL
PRICE_PER_INPUT_TOKEN = 1.5 / 1_000_000
PRICE_PER_IMAGE_TOKEN = 30 / 1_000_000  # 출력 이미지 토큰
PRICE_PER_TEXT_TOKEN = 7.5 / 1_000_000  # 출력 텍스트·생각 토큰
# 문서에 나열된 비율 프리셋. 모델이 받지 않는 비율이 있으면 400으로 돌아온다.
ASPECT_RATIOS = ("1:1", "3:2", "2:3", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")
# 기존 quality 선택지(low/medium/high)를 해상도 등급으로 옮긴다
IMAGE_SIZE_FOR_QUALITY = {"low": "1K", "medium": "2K", "high": "4K"}


class GeminiImageError(RuntimeError):
    pass


def is_gemini_model(model_name: str | None) -> bool:
    return bool(model_name) and str(model_name).startswith("gemini-")


def is_vertex_image_model(model_name: str | None) -> bool:
    return bool(model_name) and str(model_name).startswith(VERTEX_PREFIX + "gemini-")


def uses_gemini_image(model_name: str | None) -> bool:
    """이미지 모델 이름이 Gemini 이미지 경로(AI Studio 또는 Vertex)로 가는지. OCR 모델 판정(is_gemini_model)과 다르다."""
    return is_gemini_model(model_name) or is_vertex_image_model(model_name)


def image_model_for(text_model: str | None, openai_image_model: str) -> str:
    """세션의 OCR·번역 모델 제공자에 맞는 이미지 모델. Gemini를 골랐으면 Gemini 이미지 모델로 간다."""
    return GEMINI_IMAGE_MODEL if is_gemini_model(text_model) else openai_image_model


def fit_aspect_ratio(width: int, height: int) -> tuple[str, int, int]:
    """덧대기만으로 맞출 수 있는 비율 중 덧댈 픽셀이 가장 적은 프리셋과 덧댄 뒤 크기."""
    best: tuple[int, str, int, int] | None = None
    for ratio in ASPECT_RATIOS:
        rw, rh = (int(v) for v in ratio.split(":"))
        if width * rh >= height * rw:  # 원본이 더 넓다 → 아래로 덧댄다
            pad_w, pad_h = width, -(-width * rh // rw)
        else:
            pad_w, pad_h = -(-height * rw // rh), height
        added = pad_w * pad_h - width * height
        if best is None or added < best[0]:
            best = (added, ratio, pad_w, pad_h)
    assert best is not None
    return best[1], best[2], best[3]


def estimate_cost(input_tokens: int, image_tokens: int, text_tokens: int = 0) -> float:
    """추정치. 이미지 출력은 이미지 단가, 나머지 출력(텍스트·생각)은 텍스트 단가로 센다."""
    return input_tokens * PRICE_PER_INPUT_TOKEN + image_tokens * PRICE_PER_IMAGE_TOKEN + text_tokens * PRICE_PER_TEXT_TOKEN


def _image_output_tokens(usage: Any) -> int | None:
    """응답의 종류별 출력 토큰에서 이미지 몫만 꺼낸다. 내역이 없으면 None."""
    items = getattr(usage, "output_tokens_by_modality", None)
    if not items:
        return None
    return sum(int(getattr(item, "tokens", 0) or 0) for item in items if getattr(item, "modality", None) == "image")


def _client(client: Any) -> Any:
    if client is not None:
        return client
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise GeminiImageError("GEMINI_API_KEY 환경 변수가 필요합니다")
    from google import genai

    # SDK 자동 재시도는 끈다. 시간 초과·5xx 뒤 같은 요청이 다시 나가면 이미지 편집이 이중 과금될 수 있다.
    # google-genai 2.6은 HttpRetryOptions(attempts=0)을 1로 바꿔 interactions에 재시도 1회가 남으므로,
    # interactions 전용 클라이언트에서 직접 0으로 맞춘다. 원래 Client가 수거되면 HTTP 연결이 닫히므로 함께 붙잡아 둔다.
    owner = genai.Client(api_key=api_key)
    nextgen_client = getattr(owner, "_nextgen_client", None)
    if nextgen_client is None:
        # SDK 내부 속성에 기대는 부분이라 버전이 바뀌면 사라질 수 있다. 원인을 바로 알 수 있게 막는다.
        raise GeminiImageError("google-genai 버전이 바뀌어 interactions 클라이언트를 만들 수 없습니다. requirements.txt의 고정 버전을 사용하세요")
    nextgen = nextgen_client.with_options(max_retries=0, timeout=300)
    return SimpleNamespace(interactions=nextgen.interactions, _owner=owner)


def edit_image(
    image: np.ndarray,
    prompt: str,
    work_dir: Path,
    *,
    model: str = GEMINI_IMAGE_MODEL,
    quality: str = "medium",
    client: Any = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """페이지(BGR)를 편집해 같은 크기의 결과와 메타(시간·토큰·추정 비용)를 돌려준다."""
    image_size = IMAGE_SIZE_FOR_QUALITY.get(quality)
    if image_size is None:
        raise GeminiImageError(f"지원하지 않는 quality입니다: {quality}")
    height, width = image.shape[:2]
    ratio, pad_w, pad_h = fit_aspect_ratio(width, height)
    padded = cv2.copyMakeBorder(image, 0, pad_h - height, 0, pad_w - width, cv2.BORDER_REPLICATE)
    work_dir.mkdir(parents=True, exist_ok=True)
    ok, request_png = cv2.imencode(".png", padded)  # 보내는 형식은 PNG이고, 디스크에는 무손실 WebP 사본만 남긴다
    if not ok:
        raise GeminiImageError("요청 이미지를 만들 수 없습니다")
    save_image(work_dir / "gemini_image_request", padded)

    if is_vertex_image_model(model):
        return _edit_image_vertex(request_png.tobytes(), prompt, model, quality, image_size, ratio, (width, height), (pad_w, pad_h), client)

    client = _client(client)
    started = time.perf_counter()
    response = client.interactions.create(
        model=model,
        input=[
            {"type": "text", "text": prompt},
            {"type": "image", "data": base64.b64encode(request_png.tobytes()).decode("ascii"), "mime_type": "image/png"},
        ],
        response_format={"type": "image", "mime_type": "image/jpeg", "aspect_ratio": ratio, "image_size": image_size},
    )
    elapsed = time.perf_counter() - started

    output = getattr(response, "output_image", None)
    data = getattr(output, "data", None) if output is not None else None
    if not data:
        raise GeminiImageError("이미지 응답이 비어 있습니다")
    generated = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)
    if generated is None:
        raise GeminiImageError("이미지 응답을 읽을 수 없습니다")
    gen_h, gen_w = generated.shape[:2]
    if abs(gen_w / gen_h - pad_w / pad_h) > 0.02:
        # 요청 비율과 다르게 오면 늘이면 그림이 틀어지므로 쓰지 않는다
        raise GeminiImageError(f"요청 비율({ratio})과 다른 응답({gen_w}×{gen_h})")
    interpolation = cv2.INTER_AREA if gen_w >= pad_w else cv2.INTER_CUBIC
    result = cv2.resize(generated, (pad_w, pad_h), interpolation=interpolation)[:height, :width].copy()

    usage = getattr(response, "usage", None)
    input_tokens = int(getattr(usage, "total_input_tokens", 0) or 0)
    output_tokens = int(getattr(usage, "total_output_tokens", 0) or 0)
    thought_tokens = int(getattr(usage, "total_thought_tokens", 0) or 0)
    # 출력 합계에 생각 토큰이 들어 있는지 문서로 확인되지 않아, 종류별 내역의 이미지 몫만 이미지 단가로 센다.
    # 내역이 없으면 출력 합계를 이미지로 본다(높게 잡힌다).
    image_tokens = _image_output_tokens(usage)
    if image_tokens is None:
        image_tokens = output_tokens
    text_tokens = max(0, output_tokens - image_tokens) + thought_tokens
    meta = {
        "model": model,
        "quality": quality,
        "image_size": image_size,
        "aspect_ratio": ratio,
        "request_size": [pad_w, pad_h],
        "response_size": [gen_w, gen_h],
        "elapsed_sec": round(elapsed, 1),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thought_tokens": thought_tokens,
        "image_tokens": image_tokens,
        "estimated_cost_usd": round(estimate_cost(input_tokens, image_tokens, text_tokens), 4),
    }
    return result, meta


def _vertex_client(client: Any) -> Any:
    if client is not None:
        return client
    api_key = os.getenv("VERTEX_API_KEY")
    if not api_key:
        raise GeminiImageError("VERTEX_API_KEY 환경 변수가 필요합니다")
    from google import genai
    from google.genai import types

    # 시간 초과·5xx 뒤 자동 재시도로 이중 과금되지 않게 재시도는 두지 않는다(SDK 기본값도 재시도 없음).
    return genai.Client(vertexai=True, api_key=api_key, http_options=types.HttpOptions(timeout=300_000))


def _empty_reason(response: Any) -> str:
    """이미지가 없는 응답의 사유(안전 필터 차단 등)를 괄호로 돌려준다. 사유가 없으면 빈 문자열."""
    candidates = getattr(response, "candidates", None) or []
    raw = [getattr(getattr(response, "prompt_feedback", None), "block_reason", None)]
    raw += [getattr(candidates[0], "finish_reason", None), getattr(candidates[0], "finish_message", None)] if candidates else []
    reasons = [str(getattr(value, "value", value)) for value in raw if value]
    return f" (사유: {', '.join(reasons)})" if reasons else ""


def _edit_image_vertex(
    request_png: bytes,
    prompt: str,
    model: str,
    quality: str,
    image_size: str,
    ratio: str,
    original_size: tuple[int, int],
    padded_size: tuple[int, int],
    client: Any,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Vertex generate_content 경로. 응답 처리(비율 확인·축소·잘라내기)는 AI Studio 경로와 같다."""
    from google.genai import types

    width, height = original_size
    pad_w, pad_h = padded_size
    client = _vertex_client(client)
    started = time.perf_counter()
    response = client.models.generate_content(
        model=model[len(VERTEX_PREFIX):],
        contents=[types.Part.from_bytes(data=request_png, mime_type="image/png"), prompt],
        config=types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio=ratio, image_size=image_size),
        ),
    )
    elapsed = time.perf_counter() - started
    data = None
    for part in (response.candidates[0].content.parts if response.candidates and response.candidates[0].content else []) or []:
        inline = getattr(part, "inline_data", None)
        if inline is not None and inline.data:
            data = inline.data
            break
    if not data:
        raise GeminiImageError(f"이미지 응답이 비어 있습니다{_empty_reason(response)}")
    generated = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if generated is None:
        raise GeminiImageError("이미지 응답을 읽을 수 없습니다")
    gen_h, gen_w = generated.shape[:2]
    if abs(gen_w / gen_h - pad_w / pad_h) > 0.02:
        raise GeminiImageError(f"요청 비율({ratio})과 다른 응답({gen_w}×{gen_h})")
    interpolation = cv2.INTER_AREA if gen_w >= pad_w else cv2.INTER_CUBIC
    result = cv2.resize(generated, (pad_w, pad_h), interpolation=interpolation)[:height, :width].copy()

    usage = getattr(response, "usage_metadata", None)
    input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
    output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)
    thought_tokens = int(getattr(usage, "thoughts_token_count", 0) or 0)
    details = getattr(usage, "candidates_tokens_details", None) or []
    image_tokens = sum(int(getattr(d, "token_count", 0) or 0) for d in details if str(getattr(d, "modality", "")).upper().endswith("IMAGE"))
    if not details:
        image_tokens = output_tokens
    text_tokens = max(0, output_tokens - image_tokens) + thought_tokens
    meta = {
        "model": model,
        "model_version": getattr(response, "model_version", None),
        "quality": quality,
        "image_size": image_size,
        "aspect_ratio": ratio,
        "request_size": [pad_w, pad_h],
        "response_size": [gen_w, gen_h],
        "elapsed_sec": round(elapsed, 1),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thought_tokens": thought_tokens,
        "image_tokens": image_tokens,
        "estimated_cost_usd": round(estimate_cost(input_tokens, image_tokens, text_tokens), 4),
    }
    return result, meta
