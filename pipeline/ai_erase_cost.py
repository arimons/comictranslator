"""AI 지우기 비용을 보내기 전에 추정한다.

실제 비용은 API가 돌려준 토큰 수로 계산하므로 보내기 전에는 알 수 없다. 대신 지금까지 적용한 AI 지움 기록
(프로젝트마다 work/restore/*/state.json의 패치 usage)에서 같은 모델의 "요청 크기 → 비용" 관계를
비용 = a + b × √(메가픽셀)로 맞춰 쓴다. 2026-12-06 기록 1,450건(gpt-image)에서 중앙값 오차 1% 미만,
실제/추정 비율 10-90% 구간이 0.84-1.15였다.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

MIN_SAMPLES = 10
_CACHE_TTL_SEC = 600
_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}


def request_size_for(model: str, width: int, height: int) -> tuple[int, int]:
    """모델에 실제로 보내는 이미지 크기(덧대기 포함). erase_page_text와 같은 규칙이다."""
    from pipeline import gemini_image
    from pipeline.ai_text_erase import padded_size

    if gemini_image.uses_gemini_image(model):
        _ratio, pad_w, pad_h = gemini_image.fit_aspect_ratio(int(width), int(height))
        return int(pad_w), int(pad_h)
    return padded_size(int(width), int(height))


def collect_samples(projects_dir: Path, model: str) -> list[tuple[float, float]]:
    """(메가픽셀, 비용 USD) 목록. 같은 모델로 적용한 AI 지움 패치만 쓴다."""
    samples: list[tuple[float, float]] = []
    for state_path in Path(projects_dir).glob("*/work/restore/*/state.json"):
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for patch in state.get("patches", []) if isinstance(state, dict) else []:
            usage = patch.get("usage") or {}
            params = patch.get("params") or {}
            size = usage.get("request_size")
            cost = usage.get("estimated_cost_usd")
            if patch.get("engine") != "ai-erase" or params.get("model") != model or not size or not cost:
                continue
            try:
                megapixels = float(size[0]) * float(size[1]) / 1e6
                samples.append((megapixels, float(cost)))
            except (TypeError, ValueError, IndexError):
                continue
    return samples


def fit_cost_model(samples: list[tuple[float, float]]) -> dict[str, Any] | None:
    """비용 = a + b·√MP 최소제곱 맞춤과 실제/추정 비율의 10·90 백분위."""
    if len(samples) < MIN_SAMPLES:
        return None
    xs = [math.sqrt(mp) for mp, _ in samples]
    ys = [cost for _, cost in samples]
    n = len(xs)
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x <= 0:
        b = 0.0
        a = mean_y
    else:
        b = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / var_x
        a = mean_y - b * mean_x
    ratios = sorted(y / (a + b * x) for x, y in zip(xs, ys) if a + b * x > 0)
    if not ratios:
        return None

    def pct(q: float) -> float:
        return ratios[min(len(ratios) - 1, max(0, int(round(q * (len(ratios) - 1)))))]

    return {"a": a, "b": b, "low_ratio": pct(0.1), "high_ratio": pct(0.9), "samples": n}


def cost_model_for(projects_dir: Path, model: str) -> dict[str, Any] | None:
    """모델별 맞춤을 10분 동안 기억한다(기록 파일을 매번 훑지 않게)."""
    key = f"{projects_dir}|{model}"
    cached = _cache.get(key)
    now = time.time()
    if cached and now - cached[0] < _CACHE_TTL_SEC:
        return cached[1]
    fit = fit_cost_model(collect_samples(projects_dir, model))
    _cache[key] = (now, fit)
    return fit


def estimate_cost(fit: dict[str, Any] | None, request_w: int, request_h: int) -> dict[str, Any] | None:
    if not fit:
        return None
    mid = fit["a"] + fit["b"] * math.sqrt(request_w * request_h / 1e6)
    if mid <= 0:
        return None
    return {
        "estimated_cost_usd": round(mid, 4),
        "low_usd": round(mid * fit["low_ratio"], 4),
        "high_usd": round(mid * fit["high_ratio"], 4),
        "samples": fit["samples"],
    }
