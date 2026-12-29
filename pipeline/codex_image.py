# Codex CLI(ChatGPT 로그인)의 내장 이미지 생성 도구로 크롭을 편집한다. API 크레딧이 아니라 ChatGPT 요금제 사용량에서 차감된다
"""Codex 내장 이미지 생성 경로.

앱이 OAuth 토큰을 꺼내 API를 직접 부르지 않고, 설치된 `codex exec`를 하위 프로세스로 실행한다.
Codex가 `~/.codex/generated_images/` 아래에 저장한 결과 경로를 마지막 메시지로 받아 읽는다.

실측(2026-12-22): 675×960 크롭 → 1052×1495 결과(비율 유지), 35초, 에이전트 토큰 약 3만 5천 개.
반환 크기는 요청과 다르므로 비율이 맞는지 확인한 뒤 원래 크기로 줄인다.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from pipeline.image_store import compact_sent_image, save_image

CODEX_IMAGE_MODEL = "codex:image_gen"
TIMEOUT_SEC = 300
# 반환 이미지 비율이 요청과 이만큼 넘게 다르면 그림이 틀어진 것이라 쓰지 않는다
MAX_RATIO_DIFF = 0.03
GENERATED_DIR = Path.home() / ".codex" / "generated_images"


class CodexImageError(RuntimeError):
    pass


def is_codex_model(model_name: str | None) -> bool:
    return model_name == CODEX_IMAGE_MODEL


def codex_binary() -> str:
    """서버(pm2) PATH에는 ~/.local/bin이 없어서 설치 위치를 직접 찾는다."""
    found = shutil.which("codex") or next(
        (str(p) for p in (Path.home() / ".local" / "bin" / "codex", Path("/opt/homebrew/bin/codex")) if p.is_file()), None
    )
    if not found:
        raise CodexImageError("codex CLI를 찾을 수 없습니다. 맥미니에 Codex CLI를 설치하고 로그인하세요")
    return found


def build_codex_prompt(edit_prompt: str) -> str:
    return (
        "Use your built-in image generation tool (image_gen, not the CLI or API fallback) to edit the attached image. "
        "Keep the exact same framing, composition and aspect ratio as the attached image; do not crop, pad or zoom.\n\n"
        f"{edit_prompt}\n\n"
        "Generate exactly one edited image. Do not create or modify any other files. "
        "When finished, reply with only the absolute path of the generated image file."
    )


def _result_path(text: str, started: float) -> Path:
    """마지막 메시지에서 결과 경로를 찾는다. 생성 폴더 밖이나 이번 실행 전 파일은 받지 않는다."""
    root = GENERATED_DIR.resolve()
    for raw in reversed(re.findall(r"(/[^\s`'\"]+\.(?:png|jpg|jpeg|webp))", text)):
        path = Path(raw).resolve()
        if path.is_file() and root in path.parents and path.stat().st_mtime >= started - 1:
            return path
    raise CodexImageError("Codex 응답에서 생성된 이미지 경로를 찾지 못했습니다")


def edit_image(image: np.ndarray, prompt: str, work_dir: Path, *, timeout: int = TIMEOUT_SEC) -> tuple[np.ndarray, dict[str, Any]]:
    """이미지(BGR)를 Codex로 편집해 같은 크기의 결과와 메타를 돌려준다. 비용은 요금제 사용량이라 0으로 둔다."""
    height, width = image.shape[:2]
    work_dir.mkdir(parents=True, exist_ok=True)
    request_path = work_dir / "codex_request.png"
    last_path = work_dir / "codex_last_message.txt"
    cv2.imwrite(str(request_path), image)
    command = [
        codex_binary(), "exec", "--skip-git-repo-check", "--ephemeral", "-C", str(work_dir),
        "-o", str(last_path), build_codex_prompt(prompt), "-i", str(request_path),
    ]
    started = time.time()
    try:
        proc = subprocess.run(
            command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
            env={**os.environ, "NO_COLOR": "1"},
        )
    except subprocess.TimeoutExpired as exc:
        raise CodexImageError(f"Codex 이미지 생성이 {timeout}초 안에 끝나지 않았습니다") from exc
    finally:
        compact_sent_image(request_path)
    elapsed = time.time() - started
    (work_dir / "codex_stdout.txt").write_text((proc.stdout or "")[-20000:] + "\n--- stderr ---\n" + (proc.stderr or "")[-20000:], encoding="utf-8")
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise CodexImageError(f"Codex 실행 실패(코드 {proc.returncode}): {' / '.join(tail)[:300]}")
    last = last_path.read_text(encoding="utf-8") if last_path.exists() else ""
    result_path = _result_path(last + "\n" + (proc.stdout or ""), started)
    generated = cv2.imread(str(result_path), cv2.IMREAD_COLOR)
    if generated is None:
        raise CodexImageError(f"Codex 결과 이미지를 읽을 수 없습니다: {result_path.name}")
    gen_h, gen_w = generated.shape[:2]
    diff = abs((gen_w / gen_h) / (width / height) - 1)
    if diff > MAX_RATIO_DIFF:
        raise CodexImageError(f"Codex 결과 비율이 원본과 {diff * 100:.1f}% 달라 쓰지 않습니다({gen_w}×{gen_h}, 원본 {width}×{height})")
    save_image(work_dir / "crop_model_raw", generated)
    result = cv2.resize(generated, (width, height), interpolation=cv2.INTER_AREA if gen_w > width else cv2.INTER_CUBIC)
    meta = {
        "model": CODEX_IMAGE_MODEL,
        "quality": "codex",
        "request_size": [width, height],
        "response_size": [gen_w, gen_h],
        "elapsed_sec": round(elapsed, 1),
        "input_tokens": 0,
        "output_tokens": 0,
        # ChatGPT 요금제 사용량에서 차감되어 API 비용은 없다
        "estimated_cost_usd": 0.0,
    }
    return result, meta
