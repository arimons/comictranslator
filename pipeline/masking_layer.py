#!/usr/bin/env python3
"""비파괴 마스킹(클리닝) 레이어(RGBA) 생성·추출·합성 유틸리티.

Step 3이 원본 이미지에 바로 구워 저장하던 masked.jpg와 별도로,
변경된 픽셀만 불투명(alpha=255)으로 담은 투명 RGBA 클리닝 레이어(`*_cleaning_layer.png`)를
생성·합성한다. 기존 프로젝트처럼 클리닝 레이어 PNG가 아직 없는 경우에는
원본 이미지와 masked.jpg의 픽셀 차이로 즉석 복원한다.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import cv2
import numpy as np


def cleaning_layer_path_for_masked(masked_path: str | Path) -> Path:
    """`{stem}_masked.jpg` 경로에서 대응하는 `{stem}_cleaning_layer.png` 경로를 만든다."""
    p = Path(masked_path)
    stem = p.stem
    if stem.endswith("_masked"):
        base = stem[: -len("_masked")]
    else:
        base = stem
    return p.with_name(f"{base}_cleaning_layer.png")


def build_cleaning_layer_rgba(
    original_bgr: np.ndarray,
    masked_bgr: np.ndarray,
    explicit_mask: np.ndarray | None = None,
    *,
    diff_threshold: int = 4,
) -> np.ndarray:
    """원본(BGR)과 마스킹 결과(BGR)에서 변경된 영역만 담은 RGBA(H, W, 4) 레이어를 만든다.

    - explicit_mask가 주어지면 해당 마스크 내부(말풍선 흰칠·수동 보정 등)는 무조건 불투명(255)으로 포함한다.
    - LaMa/Telea 인페인팅처럼 explicit_mask에 포함되지 않은 픽셀 변경도 원본과의 L∞ 차이로 자동 포착한다.
    - 반환 배열은 RGBA 순서(uint8)다.
    """
    if original_bgr.shape[:2] != masked_bgr.shape[:2]:
        raise ValueError(
            f"원본과 마스킹 이미지 크기가 다릅니다: {original_bgr.shape[:2]} vs {masked_bgr.shape[:2]}"
        )
    h, w = original_bgr.shape[:2]
    orig = original_bgr if original_bgr.ndim == 3 else cv2.cvtColor(original_bgr, cv2.COLOR_GRAY2BGR)
    masked = masked_bgr if masked_bgr.ndim == 3 else cv2.cvtColor(masked_bgr, cv2.COLOR_GRAY2BGR)

    diff = np.max(np.abs(masked.astype(np.int16) - orig.astype(np.int16)), axis=2)
    alpha = (diff > int(diff_threshold)).astype(np.uint8) * 255
    if explicit_mask is not None and explicit_mask.shape[:2] == (h, w):
        alpha[explicit_mask > 0] = 255

    rgb = cv2.cvtColor(masked, cv2.COLOR_BGR2RGB)
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb
    rgba[:, :, 3] = alpha
    # 완전 투명 픽셀의 RGB는 0으로 정리해 PNG 압축률과 PSD 호환성을 높인다.
    rgba[alpha == 0, :3] = 0
    return rgba


def extract_cleaning_layer_from_diff(
    original_bgr: np.ndarray,
    masked_bgr: np.ndarray,
    *,
    diff_threshold: int = 8,
) -> np.ndarray:
    """클리닝 레이어 PNG가 없는 구버전 프로젝트에서 원본과 masked.jpg 차이로 RGBA 레이어를 복원한다.

    JPEG 재압축 노이즈를 걸러내기 위해 기본 diff_threshold=8을 사용하고,
    고립된 1~2px JPEG 아티팩트를 형태학 열기(opening)로 완화한다.
    """
    if original_bgr.shape[:2] != masked_bgr.shape[:2]:
        masked_bgr = cv2.resize(
            masked_bgr,
            (original_bgr.shape[1], original_bgr.shape[0]),
            interpolation=cv2.INTER_LINEAR,
        )
    orig = original_bgr if original_bgr.ndim == 3 else cv2.cvtColor(original_bgr, cv2.COLOR_GRAY2BGR)
    masked = masked_bgr if masked_bgr.ndim == 3 else cv2.cvtColor(masked_bgr, cv2.COLOR_GRAY2BGR)

    diff = np.max(np.abs(masked.astype(np.int16) - orig.astype(np.int16)), axis=2)
    raw = (diff > int(diff_threshold)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    cleaned = cv2.morphologyEx(raw, cv2.MORPH_OPEN, kernel, iterations=1)
    # 열기 후 경계 1px을 살짝 복구해 말풍선·획 가장자리가 잘리지 않게 한다.
    alpha = cv2.dilate(cleaned, kernel, iterations=1)

    rgb = cv2.cvtColor(masked, cv2.COLOR_BGR2RGB)
    rgba = np.zeros((orig.shape[0], orig.shape[1], 4), dtype=np.uint8)
    rgba[:, :, :3] = rgb
    rgba[:, :, 3] = alpha
    rgba[alpha == 0, :3] = 0
    return rgba


def composite_rgba_over_bgr(base_bgr: np.ndarray, layer_rgba: np.ndarray, opacity: float = 1.0) -> np.ndarray:
    """원본 BGR 이미지 위에 RGBA 레이어를 알파 합성해 BGR 결과를 반환한다."""
    if base_bgr.shape[:2] != layer_rgba.shape[:2]:
        raise ValueError(
            f"합성 이미지 크기가 다릅니다: {base_bgr.shape[:2]} vs {layer_rgba.shape[:2]}"
        )
    base = base_bgr if base_bgr.ndim == 3 else cv2.cvtColor(base_bgr, cv2.COLOR_GRAY2BGR)
    op = max(0.0, min(1.0, float(opacity)))
    alpha = (layer_rgba[:, :, 3].astype(np.float32) / 255.0) * op
    alpha_3 = alpha[:, :, None]
    layer_bgr = cv2.cvtColor(layer_rgba[:, :, :3], cv2.COLOR_RGB2BGR).astype(np.float32)
    out = base.astype(np.float32) * (1.0 - alpha_3) + layer_bgr * alpha_3
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def save_rgba_png_atomic(path: str | Path, rgba: np.ndarray) -> Path:
    """RGBA numpy 배열을 원자적(tmp + os.replace)으로 PNG 저장한다."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    bgra = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp.png")
    try:
        if not cv2.imwrite(str(tmp), bgra):
            raise OSError(f"RGBA PNG 저장 실패: {target}")
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


def load_rgba_png(path: str | Path) -> np.ndarray | None:
    """RGBA PNG를 읽어 RGBA(H, W, 4) uint8 배열로 반환한다."""
    p = Path(path)
    if not p.is_file():
        return None
    raw = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    if raw is None:
        return None
    if raw.ndim == 2:
        rgb = cv2.cvtColor(raw, cv2.COLOR_GRAY2RGB)
        alpha = np.full(raw.shape[:2], 255, dtype=np.uint8)
        return np.dstack([rgb, alpha])
    if raw.shape[2] == 3:
        rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
        alpha = np.full(raw.shape[:2], 255, dtype=np.uint8)
        return np.dstack([rgb, alpha])
    return cv2.cvtColor(raw, cv2.COLOR_BGRA2RGBA)
