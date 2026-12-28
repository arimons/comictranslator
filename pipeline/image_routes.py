# 이미지 작업(통번역·AI 지우개·효과음 다시 그리기)을 어느 창구로 보낼지 정하는 목록과 규칙
"""프로젝트 설정의 이미지 AI 경로.

project.json의 `image_routes`에 작업별 경로 id를 저장한다. 저장값이 없으면 작업별 기본 경로를 쓴다.
기본 경로로 보낸 지우기·다시 그리기만 실패 때 다른 경로로 넘어가고, 직접 고른 경로는 그 경로에서 그대로 실패한다
(고르지 않은 창구로 과금되지 않게).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

from pipeline import codex_image
from pipeline.gemini_image import GEMINI_IMAGE_MODEL, TRANSLATE_IMAGE_MODEL, VERTEX_IMAGE_MODEL, is_vertex_image_model
from pipeline.openai_tasks import IMAGE_MODEL

ROUTES: dict[str, dict[str, str]] = {
    "vertex": {"label": "Nano Banana 3 · Vertex", "model": VERTEX_IMAGE_MODEL,
               "billing": "Google Cloud 청구. 체험판 크레딧을 쓸 수 있습니다", "key": "VERTEX_API_KEY"},
    "gemini": {"label": "Nano Banana 3 · Gemini API", "model": GEMINI_IMAGE_MODEL,
               "billing": "Google AI Studio 청구. Vertex 체험판 크레딧과는 별개입니다", "key": "GEMINI_API_KEY"},
    "openai": {"label": "GPT Image 2.5 Sunburst · OpenAI API", "model": IMAGE_MODEL,
               "billing": "OpenAI API 청구", "key": "OPENAI_API_KEY"},
    "codex": {"label": "Codex · ChatGPT 요금제", "model": codex_image.CODEX_IMAGE_MODEL,
              "billing": "API 비용 없이 ChatGPT 요금제 사용량에서 차감됩니다", "key": ""},
}

_HANGUL_WARNING = "한글이 깨지거나 다른 글자로 바뀔 수 있습니다. 결과의 글자를 꼭 확인하세요."

JOBS: dict[str, dict[str, Any]] = {
    "translate": {
        "label": "AI 통번역",
        "default": "vertex" if is_vertex_image_model(TRANSLATE_IMAGE_MODEL) else "gemini",
        "routes": ["vertex", "gemini", "openai"],
        "recommended": ["vertex", "gemini"],
        "note": "한글이 정확한 Nano Banana 3를 권장합니다.",
        "warnings": {"openai": f"{_HANGUL_WARNING} 같은 6쪽을 비교했을 때 62문장 중 11문장 이상에서 한글 오류가 있었습니다(Nano Banana 3는 0문장)."},
    },
    "erase": {
        "label": "AI 지우개",
        "default": "codex",
        "routes": ["codex", "openai", "vertex", "gemini"],
        "recommended": [],
        "note": "기본값은 Codex로 보내고, 실패하면 API로 다시 보내므로 비용이 생길 수 있습니다. 경로를 직접 고르면 다른 경로로 넘어가지 않습니다.",
        "warnings": {"codex": "그림이 비치는 반투명 말풍선을 흰색으로 채울 때가 있습니다. 그런 곳은 Nano Banana 3로 지워 보세요."},
    },
    "redraw": {
        "label": "효과음 다시 그리기",
        "default": "vertex",
        "routes": ["vertex", "gemini", "codex", "openai"],
        "recommended": ["vertex", "gemini"],
        "note": "한글을 그리는 작업이라 Nano Banana 3를 권장합니다. 기본값은 실패하면 Codex로 다시 보냅니다.",
        "warnings": {"openai": _HANGUL_WARNING, "codex": _HANGUL_WARNING},
    },
}


class ImageRouteError(ValueError):
    pass


def clean_routes(routes: Any) -> dict[str, str]:
    """저장된 값에서 지금 쓸 수 있는 선택만 남긴다. 모르는 작업·경로는 기본값으로 돌아가게 뺀다."""
    if not isinstance(routes, dict):
        return {}
    return {job: routes[job] for job, spec in JOBS.items() if routes.get(job) in spec["routes"]}


def update_routes(current: Any, changes: dict[str, str]) -> dict[str, str]:
    """바꾼 작업만 덮어쓴 새 설정. 빈 값은 기본값으로 되돌린다."""
    result = clean_routes(current)
    for job, route in changes.items():
        if job not in JOBS:
            raise ImageRouteError(f"알 수 없는 이미지 작업입니다: {job}")
        if not route:
            result.pop(job, None)
        elif route in JOBS[job]["routes"]:
            result[job] = route
        else:
            raise ImageRouteError(f"{JOBS[job]['label']}에 쓸 수 없는 경로입니다: {route}")
    return result


def model_for(job: str, route: str | None) -> str:
    return ROUTES[route or JOBS[job]["default"]]["model"]


def route_ready(route: str) -> bool:
    """키(Codex는 설치와 로그인 파일)가 있는지만 본다. 실제로 통하는지는 check_route가 확인한다."""
    if route == "codex":
        try:
            codex_image.codex_binary()
        except codex_image.CodexImageError:
            return False
        return (Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "auth.json").is_file()
    return bool(os.getenv(ROUTES[route]["key"]))


def catalog() -> dict[str, Any]:
    """화면에 보낼 목록. 키 이름과 값은 보내지 않는다."""
    routes = {rid: {"label": r["label"], "model": r["model"], "billing": r["billing"], "ready": route_ready(rid)} for rid, r in ROUTES.items()}
    return {"routes": routes, "jobs": JOBS}


def _failure_reason(exc: Exception) -> str:
    text = str(exc)
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in (401, 403) or "PERMISSION_DENIED" in text:
        return "키가 거절됐습니다. 키의 API 사용 권한과 결제 상태를 확인하세요."
    if code == 429 or "RESOURCE_EXHAUSTED" in text:
        return "키는 통하지만 지금은 요청 한도나 잔액에 걸려 있습니다."
    return f"연결하지 못했습니다({type(exc).__name__})."


def check_route(route: str) -> dict[str, Any]:
    """이미지를 만들지 않고 창구가 응답하는지 확인한다. Google 경로는 아주 짧은 텍스트 요청 한 번을 보낸다."""
    if route not in ROUTES:
        raise ImageRouteError(f"알 수 없는 이미지 경로입니다: {route}")
    if route == "codex":
        try:
            proc = subprocess.run([codex_image.codex_binary(), "login", "status"], stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=20)
        except (codex_image.CodexImageError, OSError, subprocess.TimeoutExpired):
            return {"ok": False, "message": "Codex CLI를 실행하지 못했습니다. 서버가 도는 컴퓨터에 설치했는지 확인하세요."}
        output = f"{proc.stdout}\n{proc.stderr}"
        if proc.returncode != 0:
            return {"ok": False, "message": "로그인이 필요합니다. 서버가 도는 컴퓨터에서 codex login을 실행하세요."}
        if "ChatGPT" not in output:
            return {"ok": True, "message": "로그인돼 있지만 ChatGPT 계정이 아닙니다. API 비용이 청구될 수 있습니다."}
        return {"ok": True, "message": "ChatGPT 계정으로 로그인돼 있습니다."}
    api_key = os.getenv(ROUTES[route]["key"])
    if not api_key:
        return {"ok": False, "message": f"서버 .env에 {ROUTES[route]['key']}가 없습니다."}
    try:
        if route == "openai":
            from openai import OpenAI

            OpenAI(api_key=api_key, timeout=20, max_retries=0).models.retrieve(IMAGE_MODEL)
        else:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key, vertexai=route == "vertex", http_options=types.HttpOptions(timeout=20_000))
            client.models.generate_content(model="gemini-3.5-flash-lite", contents="ok",
                                           config=types.GenerateContentConfig(max_output_tokens=16))
    except Exception as exc:  # noqa: BLE001 - 어떤 실패든 화면에 이유로 알려 준다
        return {"ok": False, "message": _failure_reason(exc)}
    return {"ok": True, "message": "연결됐습니다. 이미지 생성 한도까지 확인한 것은 아닙니다."}
