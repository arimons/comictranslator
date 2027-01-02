# 말풍선 밖 배경 글자 제거 — 문맥 영역/제거 마스크 분리, 해상도 변환, 마스크 내부 합성, LaMa 엔진
"""배경 글자 복원 모듈.

핵심 원칙
- 문맥 영역(context_rect)과 제거 마스크(mask)를 분리한다. 모델에는 문맥 영역 전체를 보여 주고,
  실제로 바꾸는 것은 마스크 픽셀뿐이다.
- 처리 해상도는 문맥 영역 종횡비를 유지한 채 긴 변 512/768/원본 중에서 고른다.
  모델 크기 제약(16의 배수)은 오른쪽·아래 패딩으로 맞추고, 역변환 때 그대로 잘라낸다.
- 이진 마스크 크기 변경은 최근접 보간만 쓴다.
- 결과는 원본 좌표로 되돌린 뒤 마스크 내부만 원본에 합성한다. 마스크 바깥 픽셀은 바이트 단위로 같다.
"""

from __future__ import annotations

import base64
import json
import math
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from pipeline.image_store import image_file, save_image

try:
    from pipeline.region_types import BOUNDARY_BASED, TEXT_BASED, region_processing_basis
except ImportError:
    from region_types import BOUNDARY_BASED, TEXT_BASED, region_processing_basis

Rect = list[int]

RESOLUTION_CHOICES = {"512": 512, "768": 768, "original": None}
MODEL_SIZE_MULTIPLE = 16
ENGINES = ("lama",)


# ── 기하 ────────────────────────────────────────────────────────────────


def clamp_rect(rect: Any, width: int, height: int) -> Rect | None:
    if not isinstance(rect, (list, tuple)) or len(rect) < 4:
        return None
    x, y, w, h = [int(round(float(v))) for v in rect[:4]]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(width, x + w), min(height, y + h)
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2 - x1, y2 - y1]


def mask_bbox(mask: np.ndarray) -> Rect | None:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    x1, y1 = int(xs.min()), int(ys.min())
    return [x1, y1, int(xs.max()) + 1 - x1, int(ys.max()) + 1 - y1]


def suggest_context_rect(mask: np.ndarray, margin: int = 96) -> Rect | None:
    """마스크 외접 사각형에 여백을 더한 제안값. 컷 경계가 아니므로 사용자가 확인·수정해야 한다."""
    bbox = mask_bbox(mask)
    if bbox is None:
        return None
    h, w = mask.shape[:2]
    x, y, bw, bh = bbox
    return clamp_rect([x - margin, y - margin, bw + margin * 2, bh + margin * 2], w, h)


# ── 마스크 ──────────────────────────────────────────────────────────────


def is_grayscale_image(image: np.ndarray, tolerance: float = 6.0, ratio: float = 0.995) -> bool:
    """채널 차이가 거의 없으면 흑백 원고로 본다."""
    if image.ndim == 2 or image.shape[2] == 1:
        return True
    small = image if image.shape[0] * image.shape[1] <= 400_000 else cv2.resize(image, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    b, g, r = [small[..., i].astype(np.int16) for i in range(3)]
    spread = np.maximum(np.maximum(abs(b - g), abs(g - r)), abs(b - r))
    return float(np.count_nonzero(spread <= tolerance)) / spread.size >= ratio


@dataclass
class MaskParams:
    polarity: str = "auto"      # auto | dark | bright
    threshold: int | None = None  # None이면 극성별 기본값
    dilate_px: int = 4           # 외곽선·그림자·안티앨리어싱까지 덮는 확장량
    min_area: int = 10           # 이보다 작은 성분(망점 점 등)은 글자 획으로 보지 않는다
    use_fragments: bool = False  # CV 단어 bbox로 후보를 더 좁힌다. CV가 일부 글자만 잡으면 본문이 빠지므로 기본 끔
    fragment_pad: int = 3


def _seed_polarity(gray_roi: np.ndarray) -> str:
    mean = float(gray_roi.mean()) if gray_roi.size else 255.0
    dark_ratio = float(np.count_nonzero(gray_roi < 80)) / max(1, gray_roi.size)
    return "bright" if mean < 120 or dark_ratio > 0.35 else "dark"


def build_text_stroke_mask(
    image: np.ndarray,
    seeds: list[dict[str, Any]],
    params: MaskParams | None = None,
) -> np.ndarray:
    """글자 좌표(seed) 안에서 글자 획만 뽑고 외곽선 폭만큼 확장한 페이지 크기 마스크(0/255).

    seed: {"rect": [x,y,w,h], "fragments": [[x,y,w,h], ...]}
    사각형 전체를 채우지 않고, 사각형 안에서 극성에 맞는 획 성분만 고른 뒤 dilate_px만큼 넓힌다.
    use_fragments가 켜져 있으면 CV 단어 bbox 안쪽만 획 후보로 본다.
    """
    params = params or MaskParams()
    h, w = image.shape[:2]
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    core = np.zeros((h, w), dtype=np.uint8)
    for seed in seeds:
        rect = clamp_rect(seed.get("rect"), w, h)
        if rect is None:
            continue
        x, y, rw, rh = rect
        lane = np.zeros((rh, rw), dtype=np.uint8)
        fragments = [f for f in (seed.get("fragments") or []) if isinstance(f, (list, tuple)) and len(f) >= 4]
        if params.use_fragments and fragments:
            pad = params.fragment_pad
            for fx, fy, fw, fh in (map(int, f[:4]) for f in fragments):
                lx1, ly1 = max(0, fx - x - pad), max(0, fy - y - pad)
                lx2, ly2 = min(rw, fx + fw - x + pad), min(rh, fy + fh - y + pad)
                if lx2 > lx1 and ly2 > ly1:
                    lane[ly1:ly2, lx1:lx2] = 255
        else:
            lane[:, :] = 255
        roi = gray[y:y + rh, x:x + rw]
        polarity = params.polarity if params.polarity in {"dark", "bright"} else _seed_polarity(roi)
        if polarity == "bright":
            thr = params.threshold if params.threshold is not None else 175
            strokes = (roi >= thr) & (lane > 0)
        else:
            thr = params.threshold if params.threshold is not None else 120
            strokes = (roi <= thr) & (lane > 0)
        strokes = strokes.astype(np.uint8) * 255
        n, labels, stats, _ = cv2.connectedComponentsWithStats(strokes, connectivity=8)
        keep = np.zeros(n, dtype=bool)
        keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= max(1, params.min_area)
        core[y:y + rh, x:x + rw] |= np.where(keep[labels], 255, 0).astype(np.uint8)
    if params.dilate_px > 0:
        r = int(params.dilate_px)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        core = cv2.dilate(core, kernel, iterations=1)
    return core


def seeds_from_regions(regions_payload: Any, text_groups: Any) -> list[dict[str, Any]]:
    """Step 3의 텍스트 기반 영역을 글자 seed로 바꾼다. 경계 기반 영역은 제외한다."""
    regions = (regions_payload or {}).get("regions", []) if isinstance(regions_payload, dict) else []
    tg_by_id: dict[int, dict[str, Any]] = {}
    for idx, group in enumerate(text_groups if isinstance(text_groups, list) else []):
        try:
            tg_by_id[int(group.get("text_group_id", group.get("cluster_id", idx)))] = group
        except (TypeError, ValueError):
            continue
    seeds: list[dict[str, Any]] = []
    for region in regions:
        if region_processing_basis(region) != TEXT_BASED:
            continue
        rect = region.get("erase_rect") or region.get("unboxed_rect")
        if not rect:
            continue
        fragments: list[list[int]] = []
        for tid in region.get("anchor_ids", []):
            try:
                group = tg_by_id.get(int(tid))
            except (TypeError, ValueError):
                group = None
            for line in (group or {}).get("lines", []):
                for frag in line.get("fragments", []):
                    bbox = frag.get("bbox")
                    if isinstance(bbox, list) and len(bbox) >= 4:
                        fragments.append([int(v) for v in bbox[:4]])
        seeds.append({
            "rect": [int(v) for v in rect[:4]],
            "fragments": fragments,
            "region_id": region.get("region_id"),
            "source": "regions_unboxed",
        })
    return seeds


def decode_mask_png(data: str | bytes, width: int, height: int) -> np.ndarray:
    """data URL/base64 PNG를 페이지 크기 0/255 마스크로. 크기가 다르면 최근접 보간."""
    if isinstance(data, str):
        if "," in data and data.strip().startswith("data:"):
            data = data.split(",", 1)[1]
        raw = base64.b64decode(data)
    else:
        raw = data
    arr = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if arr is None:
        raise ValueError("마스크 PNG를 읽을 수 없습니다")
    if arr.ndim == 3:
        if arr.shape[2] == 4:
            # 투명 배경 캔버스: 알파가 있는 곳 중 밝은 곳을 칠한 것으로 본다
            alpha = arr[..., 3]
            luma = cv2.cvtColor(arr[..., :3], cv2.COLOR_BGR2GRAY)
            arr = np.where((alpha > 127) & (luma > 127), 255, 0).astype(np.uint8)
        else:
            arr = cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY)
    if arr.shape[:2] != (height, width):
        arr = cv2.resize(arr, (width, height), interpolation=cv2.INTER_NEAREST)
    return np.where(arr > 127, 255, 0).astype(np.uint8)


# ── 좌표 변환 ───────────────────────────────────────────────────────────


@dataclass
class CanvasTransform:
    context_rect: Rect     # 원본 좌표의 문맥 영역 [x, y, w, h]
    scaled_w: int          # 종횡비 유지 리사이즈 후 크기(패딩 전)
    scaled_h: int
    model_w: int           # 16의 배수로 패딩한 모델 입력 크기
    model_h: int
    scale_x: float
    scale_y: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def target_size(width: int, height: int, long_side: int | None) -> tuple[int, int]:
    if not long_side:
        return width, height
    scale = long_side / float(max(width, height))
    return max(1, int(round(width * scale))), max(1, int(round(height * scale)))


def _round_up(value: int, multiple: int) -> int:
    return int(math.ceil(value / multiple) * multiple)


def prepare_model_input(
    source: np.ndarray,
    mask: np.ndarray,
    context_rect: Rect,
    long_side: int | None,
    multiple: int = MODEL_SIZE_MULTIPLE,
) -> tuple[np.ndarray, np.ndarray, CanvasTransform]:
    """문맥 영역을 잘라 종횡비 유지 리사이즈 → 16 배수 패딩한 이미지·마스크를 만든다.

    축소할 때 최근접 보간만 쓰면 1〜2px 획이 표본점 사이로 빠져 모델이 글자를 '보존 영역'으로 보게 된다.
    그래서 축소 배율의 역수만큼 원본 해상도에서 먼저 팽창한 뒤 최근접으로 줄인다(값은 계속 0/255).
    패딩 영역은 마스크 0(보존)이고 역변환 때 잘라낸다.
    """
    x, y, cw, ch = context_rect
    crop = source[y:y + ch, x:x + cw]
    mcrop = mask[y:y + ch, x:x + cw]
    sw, sh = target_size(cw, ch, long_side)
    sx, sy = sw / cw, sh / ch
    if (sw, sh) == (cw, ch):
        img_s, mask_s = crop.copy(), mcrop.copy()
    else:
        interp = cv2.INTER_AREA if sw < cw else cv2.INTER_CUBIC
        img_s = cv2.resize(crop, (sw, sh), interpolation=interp)
        mask_src = mcrop
        shrink = max(cw / sw, ch / sh)
        if shrink > 1.0:
            r = int(math.ceil(shrink / 2.0))
            kernel = np.ones((2 * r + 1, 2 * r + 1), dtype=np.uint8)
            mask_src = cv2.dilate(mcrop, kernel, iterations=1)
        mask_s = cv2.resize(mask_src, (sw, sh), interpolation=cv2.INTER_NEAREST)
    mw, mh = _round_up(sw, multiple), _round_up(sh, multiple)
    img_in = cv2.copyMakeBorder(img_s, 0, mh - sh, 0, mw - sw, cv2.BORDER_REPLICATE)
    mask_in = cv2.copyMakeBorder(mask_s, 0, mh - sh, 0, mw - sw, cv2.BORDER_CONSTANT, value=0)
    mask_in = np.where(mask_in > 127, 255, 0).astype(np.uint8)
    return img_in, mask_in, CanvasTransform(list(context_rect), sw, sh, mw, mh, sx, sy)


def restore_from_model_output(output: np.ndarray, transform: CanvasTransform) -> np.ndarray:
    """모델 출력에서 패딩을 잘라내고 문맥 영역 원본 크기로 되돌린다."""
    if output.shape[:2] != (transform.model_h, transform.model_w):
        raise ValueError(f"모델 출력 크기 불일치: {output.shape[:2]} != {(transform.model_h, transform.model_w)}")
    cropped = output[:transform.scaled_h, :transform.scaled_w]
    _, _, cw, ch = transform.context_rect
    if (transform.scaled_w, transform.scaled_h) == (cw, ch):
        return cropped.copy()
    interp = cv2.INTER_CUBIC if transform.scaled_w < cw else cv2.INTER_AREA
    return cv2.resize(cropped, (cw, ch), interpolation=interp)


def composite_inside_mask(
    source: np.ndarray,
    restored_crop: np.ndarray,
    mask: np.ndarray,
    context_rect: Rect,
    feather_px: int = 0,
) -> np.ndarray:
    """마스크 내부만 복원 결과로 바꾼 페이지를 돌려준다. 마스크 바깥은 source와 동일.

    feather_px > 0이면 마스크 경계에서 안쪽으로 feather_px 구간만 원본과 섞는다(바깥은 건드리지 않음).
    """
    x, y, cw, ch = context_rect
    out = source.copy()
    region = out[y:y + ch, x:x + cw]
    m = mask[y:y + ch, x:x + cw] > 0
    if feather_px and feather_px > 0:
        dist = cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 3)
        alpha = np.clip(dist / float(feather_px), 0.0, 1.0)[..., None]
        blended = (restored_crop.astype(np.float32) * alpha + region.astype(np.float32) * (1.0 - alpha))
        blended = np.clip(np.rint(blended), 0, 255).astype(np.uint8)
        region[m] = blended[m]
    else:
        region[m] = restored_crop[m]
    return out


def changed_pixels_outside_mask(before: np.ndarray, after: np.ndarray, mask: np.ndarray) -> int:
    outside = mask == 0
    diff = np.any(before != after, axis=2) if before.ndim == 3 else before != after
    return int(np.count_nonzero(diff & outside))


# ── 엔진 ────────────────────────────────────────────────────────────────


class EngineError(RuntimeError):
    pass


_lama_lock = threading.Lock()
_lama_model: Any = None
_lama_load_sec: float | None = None


def _get_lama() -> tuple[Any, float, bool]:
    """SimpleLama를 한 번만 올린다. (모델, 로딩 초, 이번에 로드했는지)"""
    global _lama_model, _lama_load_sec
    with _lama_lock:
        if _lama_model is not None:
            return _lama_model, 0.0, False
        started = time.perf_counter()  # torch import까지 로딩 시간에 넣는다
        # Step 3(dialogue_extractor)와 같은 모델 인스턴스를 쓴다. 서버가 LaMa를 두 번 올리면 2〜3GB가 중복된다.
        try:
            from pipeline.dialogue_extractor import _get_lama as _shared_lama
        except ImportError:
            from dialogue_extractor import _get_lama as _shared_lama
        try:
            _lama_model = _shared_lama()
        except RuntimeError as exc:
            raise EngineError(str(exc)) from exc
        _lama_load_sec = time.perf_counter() - started
        return _lama_model, _lama_load_sec, True


def run_lama(img_in: np.ndarray, mask_in: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    from PIL import Image

    lama, load_sec, loaded_now = _get_lama()
    started = time.perf_counter()
    out = lama(Image.fromarray(cv2.cvtColor(img_in, cv2.COLOR_BGR2RGB)), Image.fromarray(mask_in))
    infer_sec = time.perf_counter() - started
    out_bgr = cv2.cvtColor(np.array(out), cv2.COLOR_RGB2BGR)
    # SimpleLama는 내부에서 8의 배수로 패딩한 결과를 돌려줄 수 있다. 입력 크기로 자른다.
    h, w = img_in.shape[:2]
    if out_bgr.shape[0] < h or out_bgr.shape[1] < w:
        raise EngineError(f"LaMa 출력이 입력보다 작습니다: {out_bgr.shape[:2]} < {(h, w)}")
    return out_bgr[:h, :w].copy(), {"load_sec": round(load_sec, 3), "model_loaded_now": loaded_now, "infer_sec": round(infer_sec, 3)}


# ── 한 번의 복원 실행 ────────────────────────────────────────────────────


@dataclass
class RestoreParams:
    engine: str = "lama"
    resolution: str = "original"  # 512 | 768 | original
    feather_px: int = 0


def run_restore(
    source: np.ndarray,
    mask: np.ndarray,
    context_rect: Rect,
    params: RestoreParams,
    work_dir: Path,
) -> dict[str, Any]:
    """source(BGR 페이지)·mask(0/255 페이지)·context_rect로 복원하고 산출물을 work_dir에 남긴다."""
    if params.engine not in ENGINES:
        raise EngineError(f"지원하지 않는 엔진: {params.engine}")
    if params.resolution not in RESOLUTION_CHOICES:
        raise EngineError(f"지원하지 않는 처리 해상도: {params.resolution}")
    h, w = source.shape[:2]
    if mask.shape[:2] != (h, w):
        raise EngineError("마스크와 원본 크기가 다릅니다")
    rect = clamp_rect(context_rect, w, h)
    if rect is None:
        raise EngineError("문맥 영역이 비어 있습니다")
    total_mask = int(np.count_nonzero(mask))
    if total_mask == 0:
        raise EngineError("제거 마스크가 비어 있습니다")
    x, y, cw, ch = rect
    inside = np.zeros_like(mask)
    inside[y:y + ch, x:x + cw] = mask[y:y + ch, x:x + cw]
    dropped = total_mask - int(np.count_nonzero(inside))
    if int(np.count_nonzero(inside)) == 0:
        raise EngineError("제거 마스크가 문맥 영역 밖에만 있습니다")

    work_dir.mkdir(parents=True, exist_ok=True)
    img_in, mask_in, transform = prepare_model_input(source, inside, rect, RESOLUTION_CHOICES[params.resolution])
    save_image(work_dir / "model_input", img_in)
    cv2.imwrite(str(work_dir / "model_mask.png"), mask_in)

    started = time.perf_counter()
    output, timing = run_lama(img_in, mask_in)
    save_image(work_dir / "model_output", output)
    total_sec = time.perf_counter() - started

    restored_crop = restore_from_model_output(output, transform)
    page = composite_inside_mask(source, restored_crop, inside, rect, params.feather_px)
    outside_changed = changed_pixels_outside_mask(source, page, inside)
    if outside_changed:
        raise EngineError(f"마스크 바깥 픽셀 {outside_changed}개가 바뀌었습니다. 결과를 버립니다.")

    crop_mask = inside[y:y + ch, x:x + cw]
    save_image(work_dir / "crop_before", source[y:y + ch, x:x + cw])
    save_image(work_dir / "crop_after", page[y:y + ch, x:x + cw])
    cv2.imwrite(str(work_dir / "crop_mask.png"), crop_mask)
    save_image(work_dir / "crop_model_raw", restored_crop)
    meta = {
        "engine": params.engine,
        "params": asdict(params),
        "context_rect": rect,
        "transform": transform.to_dict(),
        "mask_pixels": int(np.count_nonzero(inside)),
        "mask_pixels_dropped_outside_context": dropped,
        "outside_mask_changed_pixels": outside_changed,
        "timing": {**timing, "total_sec": round(total_sec, 3)},
    }
    (work_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"page": page, "meta": meta}


# ── 확정 패치 저장/적용 ─────────────────────────────────────────────────


def load_restore_state(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _rects_mask_in_patch(
    rects: list[list[int]],
    px: int,
    py: int,
    pw: int,
    ph: int,
) -> np.ndarray:
    """페이지 좌표 사각형 목록을 패치 로컬 좌표계(ph, pw) 불리언 마스크로 바꾼다."""
    mask = np.zeros((ph, pw), dtype=bool)
    for raw in rects:
        if not isinstance(raw, (list, tuple)) or len(raw) < 4:
            continue
        rx, ry, rw, rh = (int(round(float(v))) for v in raw[:4])
        if rw <= 0 or rh <= 0:
            continue
        x1 = max(0, rx - px)
        y1 = max(0, ry - py)
        x2 = min(pw, rx + rw - px)
        y2 = min(ph, ry + rh - py)
        if x2 > x1 and y2 > y1:
            mask[y1:y2, x1:x2] = True
    return mask


# 다시 그린 효과음 위에 말풍선을 남길 때 말풍선 외곽선까지 지키는 폭(긴 변 대비)
BUBBLE_KEEP_PAD_RATIO = 0.004


def bubble_shapes(regions_payload: Any) -> list[list]:
    """영역 데이터에서 말풍선(경계 기반) 다각형만 뽑는다. 다시 그린 효과음은 배경 층이라 이 모양 아래에 놓인다."""
    regions = regions_payload.get("regions", []) if isinstance(regions_payload, dict) else []
    shapes = []
    for region in regions:
        if not isinstance(region, dict) or region_processing_basis(region) != BOUNDARY_BASED:
            continue
        polygon = region.get("polygon") or region.get("contour")
        if isinstance(polygon, list) and len(polygon) >= 3:
            shapes.append(polygon)
    return shapes


# 대사 영역이 아니라 쪽의 정해진 자리에 얹는 패치(머리글 제목, 사이트 워터마크 지우기)의 작업 이름 끝
PAGE_FIXTURE_TAGS = ("_ai-erase_title", "_ai-erase_sitemark")


def is_page_fixture(patch: dict[str, Any]) -> bool:
    """영역을 다시 분석하거나 나눠도 남겨야 하는 패치인가. 대사 영역과 짝이 없으므로 영역 유무로 정리하지 않는다."""
    return patch.get("fixed") is True or str(patch.get("job_id") or "").endswith(PAGE_FIXTURE_TAGS)


def is_own_layer(patch: dict[str, Any]) -> bool:
    """영역 분석에서 파란 박스로 하나씩 고르는 그림인가. 영역과 따로 놀아, 영역을 지워도 남고 이 그림을 지워야 원본이 나온다.

    쪽의 글자를 한 번에 지운 묶음 조각(`region_rect`도 `scope`도 없음)은 앱이 지운 바탕과 같아서 지금 있는 영역만 따른다.
    """
    return bool(patch.get("region_rect") or patch.get("redraw_text") or patch.get("scope") == "area" or is_page_fixture(patch))


def bubbles_over_redraw(patch: dict[str, Any], bubbles: list[list] | None, x: int, y: int, pw: int, ph: int, page_long: int) -> np.ndarray | None:
    """다시 그린 그림 위에 남길 말풍선 마스크(패치 좌표계). 살아 있는 영역 자리는 앱의 바탕과 글자가 맡는다. 다른 패치면 None."""
    lettering = patch.get("redraw_text") and not is_page_fixture(patch)
    if patch.get("mode") != "redraw" or not (patch.get("scope") == "area" or lettering) or not bubbles:
        return None
    mask = np.zeros((ph, pw), dtype=np.uint8)
    for polygon in bubbles:
        points = np.array([[int(p[0]) - x, int(p[1]) - y] for p in polygon], dtype=np.int32)
        cv2.fillPoly(mask, [points], 255)
    pad = max(2, round(page_long * BUBBLE_KEEP_PAD_RATIO))
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (pad * 2 + 1, pad * 2 + 1))) > 0


def lettering_over_bubbles(patch: dict[str, Any], base: Path, over: np.ndarray) -> np.ndarray:
    """말풍선 경계선 위에 걸친 글씨는 말풍선에 가려지면 안 된다. 그려진 획 자리(`ink_png`)를 뺀 말풍선 마스크를 돌려준다."""
    if not patch.get("ink_png"):
        return over
    ink = cv2.imread(str(base / patch["ink_png"]), cv2.IMREAD_GRAYSCALE)
    return over & ~(ink > 127) if ink is not None and ink.shape == over.shape else over


def apply_restore_patches(
    image: np.ndarray,
    state_path: Path | None,
    *,
    allowed_rects: list[list[int]] | None = None,
    excluded_rects: list[list[int]] | None = None,
    bubbles: list[list] | None = None,
    baseline_only: bool = False,
    own_layers_only: bool = False,
) -> int:
    """확정된 복원 패치를 마스크 내부에만 덮어쓴다(in-place). 적용 개수 반환.

    패치는 무손실(WebP, 예전 것은 PNG)로 저장되어 있어 페이지 JPEG를 다시 저장하지 않고 렌더 시점에 합성된다.
    - 층 순서는 원본 → 앱이 지운 바탕 → AI 그림 → 앱 글자다. 파란 박스로 고르는 그림(`is_own_layer`)은 영역과 무관해서
      영역을 지워도 그대로 남는다. 다만 살아 있는 말풍선(`bubbles`) 자리에는 얹지 않는다.
    - `allowed_rects`가 주어지면 쪽의 글자를 한 번에 지운 묶음 `ai-erase` 패치는
      현재 살아 있는 영역(`allowed_rects` + 패치의 `pending_sfx_rects`) 안쪽에만 합성한다.
      삭제된 영역은 원본/masked 픽셀이 그대로 남아 비파괴적으로 복원된다.
    - 쪽 전체 `ai-erase` 패치(`scope == "page"` 또는 마스크 전체가 255)는 영역 밖 글자도
      지우는 모드이므로 `allowed_rects`로 자르지 않고, 대신 삭제 기록(`excluded_rects`) 자리만 뺀다.
    - `own_layers_only`면 파란 박스로 고르는 그림만 합성한다. 글상자를 지운 자리에 원본 대신 보여 줄 그림이다.
    - 말풍선 경계선 위에 쓴 글씨의 획(`ink_png`)은 말풍선 위에 올린다.
    - `baseline_only`면 바닥 그림에 속하는 것(AI가 그린 글씨, 고정 보정, 머리글·워터마크)만 합성하고 자리를 비키지 않는다.
      번역이 없는 영역을 되돌릴 때 원본 대신 쓸 그림이다.
    """
    if state_path is None or not Path(state_path).exists():
        return 0
    state = load_restore_state(Path(state_path))
    base = Path(state_path).parent
    h, w = image.shape[:2]
    applied = 0
    for patch in state.get("patches", []):
        if patch.get("enabled") is False or (own_layers_only and not is_own_layer(patch)):
            continue
        if baseline_only and not (patch.get("fixed") is True or patch.get("redraw_text") or is_page_fixture(patch)):
            continue
        rect = clamp_rect(patch.get("rect"), w, h)
        if rect is None or list(rect) != [int(v) for v in patch["rect"][:4]]:
            continue
        pixels = cv2.imread(str(image_file(base / patch["patch_png"])), cv2.IMREAD_COLOR)
        pmask = cv2.imread(str(base / patch["mask_png"]), cv2.IMREAD_GRAYSCALE)
        x, y, pw, ph = rect
        if pixels is None or pmask is None or pixels.shape[:2] != (ph, pw) or pmask.shape[:2] != (ph, pw):
            continue
        m = pmask > 127
        if patch.get("engine") == "ai-erase":
            is_full_page = (
                patch.get("scope") == "page"
                or (patch.get("scope") is None and not patch.get("region_rect") and bool(m.size) and bool(m.all()))
            )
            if is_full_page:
                drop_rects = [
                    *(patch.get("excluded_rects") or []),
                    *(excluded_rects or []),
                ]
                if drop_rects:
                    m = m & ~_rects_mask_in_patch(drop_rects, x, y, pw, ph)
            elif is_own_layer(patch):
                over = bubbles_over_redraw(patch, bubbles, x, y, pw, ph, max(w, h))
                if over is not None:
                    m = m & ~lettering_over_bubbles(patch, base, over)
            elif allowed_rects is not None:
                keep_rects = [
                    *allowed_rects,
                    *(patch.get("pending_sfx_rects") or []),
                ]
                if keep_rects:
                    m = m & _rects_mask_in_patch(keep_rects, x, y, pw, ph)
                else:
                    m = np.zeros_like(m)
            if patch.get("yield_rects") and not baseline_only:  # 사람이 나중에 잡은 영역에는 고정 보정이 자리를 내준다
                for key, given_rect in patch["yield_rects"].items():
                    given = _rects_mask_in_patch([given_rect], x, y, pw, ph)
                    # 말풍선을 클릭만 한 경우(seed)는 경계선에 걸친 AI 글씨의 획을 남긴다. 직접 그린 상자 안은 모두 앱이 맡는다
                    m = m & ~(lettering_over_bubbles(patch, base, given) if key.startswith("seed:") else given)
        if not np.any(m):
            continue
        region = image[y:y + ph, x:x + pw]
        region[m] = pixels[m]
        applied += 1
    return applied


# ── 주변 도트로 채우기(배경 복원 패치 "dot-fill") ─────────────────────────

DOT_TILE = 12       # 한 번에 채우는 타일 한 변
DOT_RING = 6        # 타일 둘레에서 일치도를 보는 폭
DOT_SEARCH_DY = 24  # 같은 행 부근으로 보는 세로 허용 범위
DOT_SEARCH_DX = 60  # 칠한 곳 좌우로 조각을 찾는 가로 범위
DOT_MIN_KNOWN = 30  # 둘레에서 이미 알려진 픽셀이 이보다 적으면 비교할 근거가 없어 그대로 둔다


def fill_dots_from_surroundings(image: np.ndarray, mask: np.ndarray) -> int:
    """이미 지워진 결과 이미지에서, 칠한 곳(mask)을 같은 행 부근의 칠하지 않은 조각으로 다시 채운다(in-place). 채운 타일 수를 돌려준다.

    래스터 순서 타일마다, 알려진 둘레(칠하지 않은 곳과 먼저 채운 타일)와 가장 비슷한 조각을
    cv2.matchTemplate(TM_SQDIFF, 마스크 지원)로 찾아 복사한다. 근거가 없는 타일은 그대로 둔다.
    """
    img_h, img_w = mask.shape
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    outside = (cv2.dilate((mask > 0).astype(np.uint8), np.ones((3, 3), np.uint8)) == 0)
    known = outside.astype(np.float32)   # 둘레 비교에 쓸 수 있는 곳. 채운 타일은 아래에서 더한다.
    source_ok = outside.astype(np.float32)
    work = gray.copy()
    source = image.copy()                # 조각은 후보정 전 결과에서 가져온다
    T, R = DOT_TILE, DOT_RING
    th = tw = T + 2 * R
    filled = 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats((mask > 0).astype(np.uint8), connectivity=8)
    for label in range(1, count):
        bx, by, bw, bh = (int(v) for v in stats[label][:4])
        sx0, sx1 = max(0, bx - R - DOT_SEARCH_DX), min(img_w, bx + bw + R + DOT_SEARCH_DX)
        for ty in range(by, by + bh, T):
            for tx in range(bx, bx + bw, T):
                tile = labels[ty:ty + T, tx:tx + T] == label
                if not tile.any():
                    continue
                y0, x0 = ty - R, tx - R
                if y0 < 0 or x0 < 0 or y0 + th > img_h or x0 + tw > img_w:
                    continue
                tmpl = work[y0:y0 + th, x0:x0 + tw].copy()
                tmask = known[y0:y0 + th, x0:x0 + tw].copy()
                tmask[R:R + T, R:R + T] = 0
                total = float(tmask.sum())
                if total < DOT_MIN_KNOWN:
                    continue
                sy0, sy1 = max(0, y0 - DOT_SEARCH_DY), min(img_h, y0 + th + DOT_SEARCH_DY)
                if sy1 - sy0 < th or sx1 - sx0 < tw:
                    continue
                score = cv2.matchTemplate(work[sy0:sy1, sx0:sx1], tmpl, cv2.TM_SQDIFF, mask=tmask) / total
                # 조각 전체가 칠하지 않은 원래 픽셀인 위치만 쓴다.
                window = cv2.boxFilter(source_ok[sy0:sy1, sx0:sx1], -1, (tw, th), anchor=(0, 0), normalize=False,
                                       borderType=cv2.BORDER_CONSTANT)[:score.shape[0], :score.shape[1]]
                score[window < th * tw - 0.5] = np.inf
                if not np.isfinite(score).any():
                    continue
                iy, ix = np.unravel_index(int(np.argmin(score)), score.shape)
                src_y, src_x = sy0 + iy + R, sx0 + ix + R
                dst = image[ty:ty + T, tx:tx + T]
                h, w = dst.shape[:2]
                tile = tile[:h, :w]
                dst[tile] = source[src_y:src_y + h, src_x:src_x + w][tile]
                work[ty:ty + h, tx:tx + w][tile] = gray[src_y:src_y + h, src_x:src_x + w][tile]
                known[ty:ty + h, tx:tx + w][tile] = 1.0
                filled += 1
    return filled


def clone_from_offset(image: np.ndarray, mask: np.ndarray, offset: tuple[int, int]) -> int:
    """도장(클론 스탬프): 칠한 곳(mask)을 offset(dx, dy)만큼 떨어진 자리의 픽셀로 채운다(in-place). 채운 픽셀 수를 돌려준다.

    원본 자리는 칠하기 전 이미지에서 읽는다. 원본이 이미지 밖으로 나가는 픽셀은 그대로 둔다.
    """
    dx, dy = int(round(offset[0])), int(round(offset[1]))
    img_h, img_w = mask.shape[:2]
    ys, xs = np.nonzero(mask > 0)
    sy, sx = ys + dy, xs + dx
    ok = (sy >= 0) & (sy < img_h) & (sx >= 0) & (sx < img_w)
    if not ok.any():
        return 0
    source = image.copy()
    image[ys[ok], xs[ok]] = source[sy[ok], sx[ok]]
    return int(ok.sum())



# 톤 채우기: 둘레가 규칙적인 망점(스크린톤)이면 그 주기(격자 벡터)를 재서, 칠한 곳 픽셀마다 격자 간격만큼 건너뛰어
# 칠하지 않은 둘레 픽셀을 가져온다. 망점 위상이 맞아 이음매가 생기지 않고, 큰 사각형도 안쪽까지 채운다.
TONE_MAX_PERIOD = 24      # 찾는 망점 주기 최대(px)
TONE_RING = 36            # 주기를 재는 둘레 띠 폭(px)
TONE_MAX_REL_ERROR = 0.35  # 격자만큼 밀었을 때 차이(제곱평균)가 둘레 분산의 이 비율보다 작아야 규칙적인 톤으로 본다
TONE_MIN_RING_PX = 400
TONE_MIN_LOCAL_STD = 6.0         # 7x7 이웃 표준편차가 이보다 크면 망점 질감이 있는 픽셀
TONE_MIN_TEXTURED_RATIO = 0.85   # 둘레에서 질감 있는 픽셀 비율 최소
TONE_MIN_AGREE_RATIO = 0.7       # 격자만큼 밀었을 때 값이 맞는 둘레 픽셀 비율 최소
TONE_MIN_MEDIAN_REL_ERROR = 0.8  # 격자가 아닌 이동들의 차이 중앙값이 둘레 분산의 이 비율 이상이어야 망점으로 본다


def _tone_lattice(gray: np.ndarray, known: np.ndarray, ring: np.ndarray) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """둘레 띠에서 망점 격자 벡터 두 개(가로 쪽, 세로 쪽)를 찾는다. 규칙적이지 않으면 None.

    gray는 밝기 흐름을 뺀 고주파 성분(detail)이다.
    """
    ys, xs = np.nonzero(ring)
    if ys.size < TONE_MIN_RING_PX:
        return None
    if ys.size > 6000:  # 비교 픽셀은 고르게 줄여 속도를 맞춘다
        pick = np.linspace(0, ys.size - 1, 6000).astype(int)
        ys, xs = ys[pick], xs[pick]
    values = gray[ys, xs]
    variance = float(values.var())
    if variance < 25.0:  # 거의 단색이면 격자가 필요 없다(자동 조각 채우기로 충분)
        return None
    img_h, img_w = gray.shape
    scores: dict[tuple[int, int], float] = {}
    P = TONE_MAX_PERIOD
    for dy in range(-P, P + 1):
        for dx in range(-P, P + 1):
            if (dy < 0) or (dy == 0 and dx <= 0) or dx * dx + dy * dy < 4 or dx * dx + dy * dy > P * P:
                continue
            ty, tx = ys + dy, xs + dx
            ok = (ty >= 0) & (ty < img_h) & (tx >= 0) & (tx < img_w)
            ok[ok] &= known[ty[ok], tx[ok]]
            if ok.sum() < TONE_MIN_RING_PX // 2:
                continue
            diff = values[ok] - gray[ty[ok], tx[ok]]
            scores[(dx, dy)] = float(np.mean(diff * diff)) / variance
    if not scores:
        return None
    # 단색 면(+가장자리 선)은 어느 방향으로 밀어도 차이가 작아 격자처럼 보인다. 망점이면 격자가 아닌 거리로 밀었을 때
    # 크게 어긋나야 하므로, 전체 이동의 중앙값 차이가 충분히 커야 규칙적인 톤으로 인정한다.
    if float(np.median(list(scores.values()))) < TONE_MIN_MEDIAN_REL_ERROR:
        return None

    def best(candidates: list[tuple[int, int]]) -> tuple[int, int] | None:
        good = [v for v in candidates if scores[v] <= TONE_MAX_REL_ERROR]
        if not good:
            return None
        low = min(scores[v] for v in good)
        # 주기의 배수도 점수가 같으니, 가장 좋은 점수에 가까운 것 중 가장 짧은 벡터(기본 주기)를 고른다.
        near = [v for v in good if scores[v] <= low * 1.5 + 0.02]
        return min(near, key=lambda v: (v[0] * v[0] + v[1] * v[1], scores[v]))

    horizontal = best([v for v in scores if abs(v[0]) >= abs(v[1])])
    vertical = best([v for v in scores if abs(v[1]) > abs(v[0])])
    if horizontal is None or vertical is None:
        return None
    # 둘레 거의 전부가 망점 질감이어야 한다. 글자·머리카락·단색 면이 섞여 있으면 격자로 이어 붙일 때 번져 보인다.
    mean = cv2.boxFilter(gray, -1, (7, 7))
    local_std = np.sqrt(np.maximum(cv2.boxFilter(gray * gray, -1, (7, 7)) - mean * mean, 0.0))
    if float((local_std[ys, xs] > TONE_MIN_LOCAL_STD).mean()) < TONE_MIN_TEXTURED_RATIO:
        return None
    limit = 0.8 * float(np.sqrt(variance))
    for dx, dy in (horizontal, vertical):
        ty, tx = ys + dy, xs + dx
        ok = (ty >= 0) & (ty < img_h) & (tx >= 0) & (tx < img_w)
        ok[ok] &= known[ty[ok], tx[ok]]
        if float((np.abs(values[ok] - gray[ty[ok], tx[ok]]) < limit).mean()) < TONE_MIN_AGREE_RATIO:
            return None
    if horizontal[0] < 0:
        horizontal = (-horizontal[0], -horizontal[1])
    return horizontal, vertical


def tone_fill(image: np.ndarray, mask: np.ndarray) -> int:
    """칠한 곳을 둘레 망점의 격자 간격으로 이어 채운다(in-place). 채운 픽셀 수, 둘레가 규칙적인 톤이 아니면 0."""
    img_h, img_w = mask.shape[:2]
    painted = mask > 0
    if not painted.any():
        return 0
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    grown = cv2.dilate(painted.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    known = ~grown
    band = cv2.dilate(grown.astype(np.uint8), np.ones((TONE_RING * 2 + 1, TONE_RING * 2 + 1), np.uint8)) > 0
    # 주기는 밝기 흐름(그러데이션)을 뺀 고주파 성분으로 잰다. 그러데이션이 분산을 차지하면 어느 방향으로 밀어도
    # 차이가 작아 단색 면처럼 보인다(줄무늬로 지운 자리 스크린샷 사례).
    size = TONE_MAX_PERIOD * 2 + 1
    detail = gray - cv2.blur(gray, (size, size))
    lattice = _tone_lattice(detail, known, band & known)
    if lattice is None:
        return 0
    (hx, hy), (vx, vy) = lattice
    # 망점 주기는 정수 px가 아니어서 격자 벡터를 n번 건너뛰면 오차가 쌓여 위상이 어긋난다(섞으면 흐려짐).
    # 건너뛰는 횟수마다 n·v 근처(±2px)에서 둘레가 가장 잘 맞는 거리를 다시 고른다.
    ring_ys, ring_xs = np.nonzero(band & known)
    if ring_ys.size > 4000:
        pick = np.linspace(0, ring_ys.size - 1, 4000).astype(int)
        ring_ys, ring_xs = ring_ys[pick], ring_xs[pick]
    ring_values = detail[ring_ys, ring_xs]
    refined: dict[tuple[int, int], tuple[int, int]] = {}

    def aligned(dx: int, dy: int) -> tuple[int, int]:
        key = (dx, dy)
        if key in refined:
            return refined[key]
        best, best_score = key, np.inf
        for ey in range(-2, 3):
            for ex in range(-2, 3):
                ty, tx = ring_ys + dy + ey, ring_xs + dx + ex
                ok = (ty >= 0) & (ty < img_h) & (tx >= 0) & (tx < img_w)
                ok[ok] &= known[ty[ok], tx[ok]]
                if ok.sum() < 50:
                    continue
                diff = ring_values[ok] - detail[ty[ok], tx[ok]]
                score = float(np.mean(diff * diff))
                if score < best_score:
                    best, best_score = (dx + ex, dy + ey), score
        refined[key] = best
        return best

    source = image.astype(np.float32)
    ys, xs = np.nonzero(grown)
    # 네 방향(격자 벡터 ±)으로 처음 만나는 둘레 픽셀과 그 거리. 같은 격자 위상이라 섞어도 망점 모양이 유지되고,
    # 거리 가중 평균이라 그러데이션 톤도 방향이 바뀌는 자리에 경계가 생기지 않는다.
    total = np.zeros((ys.size, source.shape[2]), dtype=np.float32)
    weight = np.zeros(ys.size, dtype=np.float32)
    max_steps = int(max(img_h, img_w) / max(1.0, min(np.hypot(hx, hy), np.hypot(vx, vy)))) + 1
    for dx, dy in [(hx, hy), (-hx, -hy), (vx, vy), (-vx, -vy)]:
        length = float(np.hypot(dx, dy))
        todo = np.ones(ys.size, dtype=bool)
        for step in range(1, max_steps + 1):
            idx = np.nonzero(todo)[0]
            if idx.size == 0:
                break
            sx, sy = aligned(dx * step, dy * step) if step > 1 else (dx, dy)
            ty, tx = ys[idx] + sy, xs[idx] + sx
            inside = (ty >= 0) & (ty < img_h) & (tx >= 0) & (tx < img_w)
            # 이미지 밖으로 나간 픽셀은 이 방향에서 가져올 곳이 없다.
            todo[idx[~inside]] = False
            ok = inside.copy()
            ok[inside] &= known[ty[inside], tx[inside]]
            if not ok.any():
                continue
            hit = idx[ok]
            w = 1.0 / (step * length) ** 2
            total[hit] += w * source[ty[ok], tx[ok]]
            weight[hit] += w
            todo[hit] = False
    filled = weight > 0
    if not filled.any():
        return 0
    image[ys[filled], xs[filled]] = np.clip(total[filled] / weight[filled, None] + 0.5, 0, 255).astype(image.dtype)
    return int(filled.sum())
