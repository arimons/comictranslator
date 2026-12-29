"""프로젝트 중간 이미지(AI 결과 조각, 복원 작업 이미지, 복원 미리보기)의 이름과 저장 형식을 정하는 한 곳.

새 파일은 무손실 WebP로 저장하고, 읽을 때는 예전 PNG도 연다. 부르는 쪽은 확장자를 붙이지 않은 경로(`jobs/x/crop_after`)나
상태 JSON에 적힌 이름(`patches/x_patch.png`)을 넘기고, 실제 파일은 `image_file`이 찾는다. 상태 JSON의 키 이름은 `patch_png` 그대로다.

- 마스크(`*_mask.png`, `crop_mask*.png`), 입력, 분석 캐시는 여기서 다루지 않는다. 계속 PNG다.
- 저장은 항상 임시 파일을 만든 뒤 교체한다. 같은 내용의 작업 이미지와 조각은 하드 링크로 한 번만 저장하므로(`link_image`),
  파일을 제자리에서 고쳐 쓰면 다른 쪽도 바뀐다. 이 파일들에 `cv2.imwrite`를 바로 쓰지 않는다.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
from pathlib import Path

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

NEW_SUFFIX = ".webp"
SUFFIXES = (NEW_SUFFIX, ".png")  # 찾는 순서
WEBP_MAX_SIDE = 16383
# 무손실이라 화질은 같고 크기와 시간만 다르다. 미리보기는 붓질마다 다시 쓰므로 빠른 쪽을 쓴다(약 0.2초, 나머지는 약 0.7초).
FAST = {"method": 0, "quality": 50}
COMPACT = {"method": 2, "quality": 50}
_WEBP_MODES = {"1", "L", "LA", "P", "PA", "RGB", "RGBA"}


def _base(path: str | Path) -> Path:
    path = Path(path)
    return path.with_suffix("") if path.suffix.lower() in SUFFIXES else path


def _with(base: Path, suffix: str) -> Path:
    return base.with_name(base.name + suffix)


def find_image(path: str | Path) -> Path | None:
    """적힌 이름의 파일이 있으면 그것을, 없으면 같은 이름의 다른 형식(webp ↔ png)을 돌려준다."""
    path = Path(path)
    if path.suffix.lower() in SUFFIXES and path.is_file():
        return path
    return next((found for suffix in SUFFIXES if (found := _with(_base(path), suffix)).is_file()), None)


def image_file(path: str | Path) -> Path:
    """`find_image`와 같되, 없으면 새 형식의 경로를 돌려준다(없는 파일을 열 때의 오류 처리는 부르는 쪽이 한다)."""
    return find_image(path) or _with(_base(path), NEW_SUFFIX)


def _temporary(target: Path) -> Path:
    return target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")


def _drop_other_formats(target: Path) -> None:
    for suffix in SUFFIXES:
        other = _with(_base(target), suffix)
        if other != target:
            other.unlink(missing_ok=True)


def _webp_ready(image: Image.Image) -> Image.Image | None:
    """WebP에 손실 없이 담을 수 있는 모드로 바꾼다. 담을 수 없으면(16비트, 너무 큰 이미지) None."""
    if image.mode not in _WEBP_MODES or max(image.size) > WEBP_MAX_SIDE:
        return None
    if image.mode in {"RGB", "RGBA"}:
        return None if image.mode == "RGB" and "transparency" in image.info else image
    alpha = image.mode in {"LA", "PA"} or "transparency" in image.info
    return image.convert("RGBA" if alpha else "RGB")


def write_webp(image: Image.Image, path: Path, options: dict = COMPACT) -> bool:
    """무손실 WebP로 `path`에 쓴다. 투명한 곳의 RGB도 남긴다(exact). 담을 수 없는 이미지면 쓰지 않고 False."""
    ready = _webp_ready(image)
    if ready is None:
        return False
    extra = {"icc_profile": image.info["icc_profile"]} if image.info.get("icc_profile") else {}
    ready.save(path, format="WEBP", lossless=True, exact=True, **options, **extra)
    return True


def save_image(path: str | Path, image: np.ndarray | Image.Image, *, fast: bool = False) -> Path:
    """무손실로 저장하고 실제로 쓴 경로를 돌려준다. 배열은 OpenCV 순서(BGR·BGRA·회색조)다. WebP에 담을 수 없으면 PNG로 둔다."""
    if isinstance(image, np.ndarray):
        if image.ndim == 3:
            image = image[..., [2, 1, 0, 3]] if image.shape[2] == 4 else image[..., ::-1]
        image = Image.fromarray(np.ascontiguousarray(image))
    target = _with(_base(path), NEW_SUFFIX)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(target)
    try:
        if not write_webp(image, temporary, FAST if fast else COMPACT):
            target = target.with_suffix(".png")
            image.save(temporary, format="PNG")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    _drop_other_formats(target)
    return target


def link_image(source: str | Path, target: str | Path) -> Path:
    """`source`와 같은 내용을 `target`에 둔다. 하드 링크라 용량이 늘지 않고, 한쪽을 지우거나 새로 저장해도 다른 쪽은 남는다."""
    source = image_file(source)
    target = _with(_base(target), source.suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(target)
    try:
        try:
            os.link(source, temporary)
        except FileNotFoundError:
            raise
        except OSError:  # 하드 링크가 없는 저장소
            shutil.copy2(source, temporary)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)  # 이미 같은 파일이면 replace가 아무것도 하지 않아 임시 이름이 남는다
    _drop_other_formats(target)
    return target


def compact_sent_image(path: Path) -> None:
    """모델에 PNG 파일로 보낸 뒤 디스크에 남는 사본을 무손실 WebP로 바꾼다. 실패해도 PNG가 남을 뿐이라 작업을 멈추지 않는다."""
    try:
        with Image.open(path) as image:
            save_image(path, image)
    except (OSError, ValueError) as exc:
        logger.warning("보낸 이미지 사본을 줄이지 못했습니다(%s): %s", path.name, exc)


def remove_image(path: str | Path) -> None:
    for suffix in SUFFIXES:
        _with(_base(path), suffix).unlink(missing_ok=True)


def save_like(image: Image.Image, path: Path, *, target: Path | None = None) -> None:
    """`path`의 확장자가 뜻하는 형식으로 `target`(기본은 path)에 쓴다. 쪽 자르기처럼 있던 파일의 형식을 지켜야 할 때 쓴다."""
    target = target or path
    suffix = path.suffix.lower()
    if suffix == ".webp":
        if not write_webp(image, target):
            raise ValueError(f"무손실 WebP로 저장할 수 없는 이미지입니다: {path.name} ({image.mode}, {image.size})")
    elif suffix == ".png":
        if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
            image = image.convert("RGB")
        image.save(target, format="PNG")
    else:
        (image if image.mode == "RGB" else image.convert("RGB")).save(target, format="JPEG", quality=95)
