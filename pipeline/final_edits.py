"""AI 통번역으로 만든 최종 출력에서 지정한 곳만 다시 그린 그림을 얹고 되돌린다.

통번역 이미지는 글자와 배경이 한 장이라 배경 복원 패치(원본 위에 얹음)를 쓸 수 없다. 그래서 통번역 이미지를 바탕(base)으로
보관하고, 다시 그린 조각을 그 위에 얹어 최종 출력을 만든다. 되돌리면 조각만 빠지고, 모두 빠지면 바탕 파일이 그대로 돌아온다.
저장한 뒤 최종 출력이 다른 이유로 바뀌면(통번역 다시 실행, 글자 입히기로 되돌리기) 이전 조각은 새 그림과 맞지 않으므로 무시한다.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, JpegImagePlugin

from pipeline.ai_erase_region import overlap_ratio
from pipeline.image_store import image_file

SAME_AREA_OVERLAP = 0.5


class FinalChangedError(RuntimeError):
    """그리는 동안 최종 출력이 다른 그림으로 바뀌었다."""


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _replace(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)


def _decode(raw: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(raw)) as image:
        return cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)


def _encode_like(image: np.ndarray, base_raw: bytes) -> bytes:
    """바탕과 같은 JPEG 압축값으로 저장한다. 손대지 않은 곳이 다시 저장해도 흐려지지 않게 한다."""
    buffer = io.BytesIO()
    out = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    with Image.open(io.BytesIO(base_raw)) as base:
        sampling = JpegImagePlugin.get_sampling(base) if base.format == "JPEG" else -1
        if sampling >= 0 and base.mode == "RGB":
            out.save(buffer, format="JPEG", qtables=base.quantization, subsampling=sampling)
        else:
            out.save(buffer, format="JPEG", quality=95, subsampling=0)
    return buffer.getvalue()


def load_edits(edits_dir: Path, final_path: Path) -> dict[str, Any]:
    """지금 최종 출력에 얹혀 있는 조각 목록. 저장 뒤 최종 출력이 바뀌었으면 빈 상태를 새로 돌려준다."""
    if not final_path.is_file():
        return {"base_sha": None, "patches": []}
    current = _sha(final_path.read_bytes())
    state_path = edits_dir / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    if state.get("final_sha") == current and (edits_dir / f"base-{state['base_sha'][:16]}.jpg").is_file():
        return state
    return {"base_sha": current, "final_sha": current, "patches": []}


def _base_raw(edits_dir: Path, final_path: Path, state: dict[str, Any]) -> bytes:
    kept = edits_dir / f"base-{state['base_sha'][:16]}.jpg"
    return kept.read_bytes() if kept.is_file() else final_path.read_bytes()


def _compose(edits_dir: Path, base_raw: bytes, patches: list[dict[str, Any]]) -> np.ndarray:
    image = _decode(base_raw)
    for patch in patches:
        x, y, w, h = patch["rect"]
        pixels = cv2.imread(str(image_file(edits_dir / patch["patch_png"])), cv2.IMREAD_COLOR)
        mask = cv2.imread(str(edits_dir / patch["mask_png"]), cv2.IMREAD_GRAYSCALE) > 127
        image[y:y + h, x:x + w][mask] = pixels[mask]
    return image


def _same_area(patch: dict[str, Any], rects: list[list[int]]) -> bool:
    return any(overlap_ratio(old, new) >= SAME_AREA_OVERLAP or overlap_ratio(new, old) >= SAME_AREA_OVERLAP
               for old in patch["area_rects"] for new in rects)


def open_for_redraw(edits_dir: Path, final_path: Path, rects: list[list[int]]) -> tuple[np.ndarray, str]:
    """모델에 보낼 쪽 그림과 바탕 표식. 같은 자리를 전에 다시 그렸으면 그 조각은 빼서, 다시 그린 것을 또 다시 그리지 않는다."""
    state = load_edits(edits_dir, final_path)
    kept = [patch for patch in state["patches"] if not _same_area(patch, rects)]
    return _compose(edits_dir, _base_raw(edits_dir, final_path, state), kept), state["base_sha"]


def _save(edits_dir: Path, final_path: Path, state: dict[str, Any], patches: list[dict[str, Any]]) -> None:
    base_raw = _base_raw(edits_dir, final_path, state)
    _replace(edits_dir / f"base-{state['base_sha'][:16]}.jpg", base_raw)
    raw = _encode_like(_compose(edits_dir, base_raw, patches), base_raw) if patches else base_raw
    # 상태를 먼저 쓴다. 그 사이에 멈추면 최종 출력은 이전 그림 그대로 남는다.
    state = {"base_sha": state["base_sha"], "final_sha": _sha(raw), "patches": patches}
    _replace(edits_dir / "state.json", json.dumps(state, ensure_ascii=False, indent=2).encode())
    _replace(final_path, raw)


def add_patches(edits_dir: Path, final_path: Path, base_sha: str, patches: list[dict[str, Any]]) -> None:
    """다시 그린 조각을 얹어 최종 출력을 새로 만든다. 같은 자리의 이전 조각은 교체한다."""
    state = load_edits(edits_dir, final_path)
    if state["base_sha"] != base_sha:
        raise FinalChangedError("그리는 동안 통번역 이미지가 바뀌어 적용하지 않았습니다. 새 이미지에서 다시 시도하세요.")
    rects = [rect for patch in patches for rect in patch["area_rects"]]
    _save(edits_dir, final_path, state, [patch for patch in state["patches"] if not _same_area(patch, rects)] + patches)


def remove_patches(edits_dir: Path, final_path: Path, patch_id: str) -> bool:
    """조각 하나(id) 또는 작업 하나(job_id)를 되돌린다. 해당하는 조각이 없으면 False."""
    state = load_edits(edits_dir, final_path)
    kept = [patch for patch in state["patches"] if patch_id not in (patch["id"], patch["job_id"])]
    if len(kept) == len(state["patches"]):
        return False
    _save(edits_dir, final_path, state, kept)
    return True


def area_mask(rect: list[int], crop: list[int], bubbles: np.ndarray | None) -> np.ndarray:
    """크롭 좌표계의 합성 마스크: 감싼 사각형 안쪽만 255. 살짝 걸친 말풍선은 빼고, 말풍선 안을 감쌌으면(절반 이상) 그대로 바꾼다."""
    mask = np.zeros((crop[3], crop[2]), dtype=np.uint8)
    x, y = rect[0] - crop[0], rect[1] - crop[1]
    mask[max(0, y):y + rect[3], max(0, x):x + rect[2]] = 255
    if bubbles is not None and np.count_nonzero(mask[bubbles]) < np.count_nonzero(mask) / 2:
        mask[bubbles] = 0
    return mask
