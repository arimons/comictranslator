"""분석 전에 페이지 분할 계획을 만들고 원본과 별개의 입력 파일을 생성한다."""
from __future__ import annotations

import hashlib
import os
import json
from pathlib import Path

import numpy as np
from PIL import Image


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _scan_uniform_axis(
    arr: np.ndarray,
    *,
    axis_len: int,
    from_start: bool,
    color_tol: int = 14,
    active_ratio: float = 0.04,
) -> tuple[int, bool]:
    """한쪽 가장자리가 단색 여백이면 콘텐츠가 시작/끝나는 인덱스를 반환한다.

    arr shape: (axis_len, cross_len, 3) int16.
    가장자리 3줄이 균일할 때만 스캔한다(워터마크·압축 잡음은 active_ratio 미만이면 여백으로 통과).
    """
    strip = arr[: min(3, axis_len)] if from_start else arr[max(0, axis_len - 3) :]
    bg = np.median(strip, axis=(0, 1))
    strip_diff = np.max(np.abs(strip - bg), axis=2)
    if float((strip_diff > color_tol).mean()) >= active_ratio:
        return (0 if from_start else axis_len - 1), False
    diff_ratios = (np.max(np.abs(arr - bg), axis=2) > color_tol).mean(axis=1)
    if from_start:
        active = np.flatnonzero(diff_ratios >= active_ratio)
        if not active.size:
            return axis_len, True
        return int(active[0]), True
    active = np.flatnonzero(diff_ratios >= active_ratio)
    if not active.size:
        return -1, True
    return int(active[-1]), True


def _refine_edge_fullres(
    source: Image.Image,
    approx: int,
    axis: str,
    from_start: bool,
    bg: np.ndarray,
    color_tol: int = 16,
    active_ratio: float = 0.04,
    window: int = 10,
) -> int:
    """축소 좌표에서 찾은 경계를 원본 해상도 ±window px 범위에서 픽셀 정밀 보정한다."""
    width, height = source.size
    if axis == "x":
        lo = max(0, approx - window)
        hi = min(width, approx + window + 1)
        if hi <= lo:
            return approx
        band = np.asarray(source.crop((lo, 0, hi, height)).convert("RGB"), dtype=np.int16)
        # shape: (height, band_w, 3) -> transpose to (band_w, height, 3)
        ratios = (np.max(np.abs(band.transpose(1, 0, 2) - bg), axis=2) > color_tol).mean(axis=1)
        active = np.flatnonzero(ratios >= active_ratio)
        if not active.size:
            return approx
        return int(lo + (active[0] if from_start else active[-1]))
    lo = max(0, approx - window)
    hi = min(height, approx + window + 1)
    if hi <= lo:
        return approx
    band = np.asarray(source.crop((0, lo, width, hi)).convert("RGB"), dtype=np.int16)
    ratios = (np.max(np.abs(band - bg), axis=2) > color_tol).mean(axis=1)
    active = np.flatnonzero(ratios >= active_ratio)
    if not active.size:
        return approx
    return int(lo + (active[0] if from_start else active[-1]))


def detect_uniform_margin_rect(path: Path, min_margin_px: int = 8) -> dict:
    """이미지 사방의 균일한 단색 여백(흰색·회색·검정 등)을 감지해 콘텐츠 영역을 제안한다.

    반환: {"width", "height", "rect": [x, y, w, h], "has_margin": bool, "margins": {"left","top","right","bottom"}, "reason": str}
    """
    with Image.open(path) as source:
        width, height = source.size
        sample = source.convert("RGB")
        sample.thumbnail((1536, 1536))
        rgb = np.asarray(sample, dtype=np.int16)
        sh, sw = rgb.shape[:2]

        cols = rgb.transpose(1, 0, 2)  # (sw, sh, 3)
        left_s, left_u = _scan_uniform_axis(cols, axis_len=sw, from_start=True)
        right_s, right_u = _scan_uniform_axis(cols, axis_len=sw, from_start=False)
        top_s, top_u = _scan_uniform_axis(rgb, axis_len=sh, from_start=True)
        bot_s, bot_u = _scan_uniform_axis(rgb, axis_len=sh, from_start=False)

        if left_s > right_s or top_s > bot_s:
            return {
                "width": width,
                "height": height,
                "rect": [0, 0, width, height],
                "has_margin": False,
                "margins": {"left": 0, "top": 0, "right": 0, "bottom": 0},
                "reason": "전체가 단색이라 여백을 자동 감지하지 않았습니다",
            }

        x1 = int(round(left_s * width / max(sw, 1))) if left_u and left_s > 0 else 0
        x2 = min(width, int(round((right_s + 1) * width / max(sw, 1)))) if right_u and right_s < sw - 1 else width
        y1 = int(round(top_s * height / max(sh, 1))) if top_u and top_s > 0 else 0
        y2 = min(height, int(round((bot_s + 1) * height / max(sh, 1)))) if bot_u and bot_s < sh - 1 else height

        if x1 >= min_margin_px:
            left_bg = np.median(cols[: min(3, sw)], axis=(0, 1))
            x1 = _refine_edge_fullres(source, x1, "x", True, left_bg)
        else:
            x1 = 0
        if width - x2 >= min_margin_px:
            right_bg = np.median(cols[max(0, sw - 3) :], axis=(0, 1))
            x2 = min(width, _refine_edge_fullres(source, max(0, x2 - 1), "x", False, right_bg) + 1)
        else:
            x2 = width
        if y1 >= min_margin_px:
            top_bg = np.median(rgb[: min(3, sh)], axis=(0, 1))
            y1 = _refine_edge_fullres(source, y1, "y", True, top_bg)
        else:
            y1 = 0
        if height - y2 >= min_margin_px:
            bot_bg = np.median(rgb[max(0, sh - 3) :], axis=(0, 1))
            y2 = min(height, _refine_edge_fullres(source, max(0, y2 - 1), "y", False, bot_bg) + 1)
        else:
            y2 = height

    if x2 - x1 < 32 or y2 - y1 < 32:
        x1, y1, x2, y2 = 0, 0, width, height
    margins = {"left": x1, "top": y1, "right": width - x2, "bottom": height - y2}
    has_margin = any(v > 0 for v in margins.values())
    parts = [f"{label} {margins[key]}px" for key, label in (("left", "좌"), ("right", "우"), ("top", "상"), ("bottom", "하")) if margins[key] > 0]
    reason = f"균일 여백 감지 ({' · '.join(parts)})" if has_margin else "뚜렷한 단색 여백이 감지되지 않았습니다"
    return {
        "width": width,
        "height": height,
        "rect": [x1, y1, x2 - x1, y2 - y1],
        "has_margin": has_margin,
        "margins": margins,
        "reason": reason,
    }


def page_plan(path: Path, override: dict | None = None) -> dict:
    """사용자가 확인한 중앙 표지/좌우 펼침 규칙. 원본 픽셀 좌표로 crop을 기록한다.

    override는 페이지별 사용자 지정이다. {"mode": "keep"}은 원본 그대로, {"mode": "split", "split_x": x}는 x에서 나눈다.
    """
    with Image.open(path) as source:
        # 현재 분석 엔진과 같은 저장 픽셀 좌표를 사용한다. EXIF 회전 좌표를 섞지 않는다.
        width, height = source.size
        sample = source.convert("L")
        sample.thumbnail((1536, 1536))
        pixels = np.asarray(sample)
    mode = "keep"
    rects = [[0, 0, width, height]]
    sides = ["single"]
    reason = "세로·단일 페이지는 원본 유지"
    if width / max(height, 1) >= 1.25:
        # 낮은 빈도의 옅은 워터마크·압축 잡음을 페이지 경계로 삼지 않는다.
        active = np.flatnonzero((pixels < 235).mean(axis=0) >= .04)
        if active.size:
            left = int(active[0] * width / sample.width)
            right = min(width, int(np.ceil((active[-1] + 1) * width / sample.width)))
        else:
            left, right = 0, width
        if left >= width * .15 and width - right >= width * .15 and .25 * width <= right - left <= 1.05 * height:
            padding = max(2, round(width * .002))
            left, right = max(0, left - padding), min(width, right + padding)
            mode, rects, sides = "center_crop", [[left, 0, right - left, height]], ["center"]
            reason = "좌우 넓은 여백 사이의 세로 콘텐츠를 한 장으로 보존"
        elif not active.size:
            reason = "뚜렷한 내용이 없는 가로 이미지는 확인을 위해 원본 유지"
        else:
            # 흰 여백 외에 회색·검정 같은 균일 필러박스 여백 사이의 중앙 표지도 감지한다.
            uniform = detect_uniform_margin_rect(path)
            ux, _uy, uw, _uh = uniform["rect"]
            u_right = ux + uw
            if (
                uniform["has_margin"]
                and ux >= width * .15
                and width - u_right >= width * .15
                and .25 * width <= uw <= 1.05 * height
            ):
                mode, rects, sides = "center_crop", [[ux, 0, uw, height]], ["center"]
                reason = "좌우 균일 여백 사이의 세로 콘텐츠를 한 장으로 보존"
            else:
                middle = width // 2
                mode = "split"
                rects = [[middle, 0, width - middle, height], [0, 0, middle, height]]
                sides = ["right", "left"]
                reason = "가로 펼침을 중앙에서 오른쪽 → 왼쪽 순서로 분할"
    auto_mode = mode
    if override and override.get("mode") == "keep":
        mode, rects, sides = "keep", [[0, 0, width, height]], ["single"]
        reason = "사용자 지정: 가로 이미지를 나누지 않고 그대로 사용"
    elif override and override.get("mode") == "split" and width > 1:
        # 양쪽 모두 최소 1px이 남도록 분할선을 이미지 안으로 제한한다
        split_x = min(width - 1, max(1, int(override.get("split_x") or width // 2)))
        mode, rects, sides = "split", [[split_x, 0, width - split_x, height], [0, 0, split_x, height]], ["right", "left"]
        reason = f"사용자 지정: x={split_x}에서 오른쪽 → 왼쪽 순서로 분할"
    return {"mode": mode, "auto_mode": auto_mode, "override": override or None, "width": width, "height": height, "rects": rects, "sides": sides, "reason": reason}


def build_plan(images: list[dict], numbered: bool = True) -> dict:
    pages = []
    for index, image in enumerate(images):
        path = Path(image["input_path"])
        plan = page_plan(path, image.get("split_override"))
        outputs = []
        for number, (rect, side) in enumerate(zip(plan["rects"], plan["sides"]), 1):
            # 접두 번호가 원본의 자연 정렬과 페이지 순서를 모두 보존한다.
            suffix = {"right": "R", "left": "L", "center": "C", "single": "S"}[side]
            if numbered:
                name = f"{index + 1:05d}_{path.stem}_p{number:02d}_{suffix}.png" if plan["mode"] != "keep" else f"{index + 1:05d}_{path.name}"
            else:
                # 같은 프로젝트 안에서 나눌 때는 원본 이름을 그대로 앞에 둬, 자연 정렬이 원래 페이지 순서와 오른쪽→왼쪽 순서를 유지한다.
                name = f"{path.stem}_p{number:02d}_{suffix}.png" if plan["mode"] != "keep" else path.name
            outputs.append({"name": name, "crop_rect": rect, "side": side})
        pages.append({"image_id": image["id"], "source_name": image.get("name") or path.name, "source_path": str(path), "source_sha256": file_digest(path), "source_ref":image.get("source_ref"), "source_fallback_path":image.get("source_fallback_path"), **plan, "outputs": outputs})
    content = {"schema_version": 1, "reading_order": "rtl", "pages": pages}
    revision = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {**content, "revision": revision, "source_count": len(pages), "output_count": sum(len(page["outputs"]) for page in pages), "changed_count": sum(page["mode"] != "keep" for page in pages)}


def materialize_plan(plan: dict, output_dir: Path) -> list[dict]:
    """새 프로젝트 전용. 기존 원본·분석 결과는 쓰지 않는다."""
    import shutil

    output_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for page in plan["pages"]:
        source = Path(page["source_path"])
        if file_digest(source) != page["source_sha256"]:
            raise ValueError("원본이 변경되었습니다. 분할 미리보기를 다시 열어주세요.")
        for output in page["outputs"]:
            target = output_dir / output["name"]
            if target.exists():
                raise FileExistsError(target)
            if page["mode"] == "keep":
                if page.get("source_ref"):
                    target.symlink_to(os.path.relpath(source.resolve(),target.parent.resolve()))
                else:
                    # 원본 미연결인 이전 페이지와 업로드는 프로젝트 소유 상태를 보존한다.
                    shutil.copyfile(source, target)
            else:
                x, y, width, height = output["crop_rect"]
                with Image.open(source) as image:
                    crop = image.crop((x, y, x + width, y + height))
                    if crop.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
                        crop = crop.convert("RGB")
                    crop.save(target, format="PNG")
            storage = {"input_storage":"derived"} if page["mode"]!="keep" else ({"input_storage":"source","source_ref":page["source_ref"]} if page.get("source_ref") else {"input_storage":"upload"})
            if page["mode"]=="keep" and page.get("source_fallback_path"):
                storage["source_fallback_path"]=page["source_fallback_path"]
            results.append({**storage,"path": target, "parent_id": page["image_id"], "parent_name": page["source_name"], "parent_input_path": page["source_path"], "source_image_sha256": page["source_sha256"], "crop_rect": output["crop_rect"], "page_side": output["side"], "reading_order": "rtl", "split_policy": page["mode"]})
    return results


def is_split_page(image: dict) -> bool:
    """이미 나눈(또는 잘라낸) 페이지는 다시 나누지 않는다."""
    return bool(image.get("parent_id")) or image.get("input_storage") == "derived"


def split_in_place(images: list[dict], output_dir: Path) -> list[dict]:
    """같은 프로젝트 안에서 가로 펼침을 나눈다. 나눌 페이지의 조각만 PNG로 저장하고 원본 파일은 건드리지 않는다.

    반환 항목은 새 페이지 기록의 추가 필드(원본 id·좌표·읽기 방향)와 저장한 경로(path)다.
    중간에 실패하면 이미 저장한 조각을 지운다.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    plan = build_plan([image for image in images if not is_split_page(image)], numbered=False)
    created: list[Path] = []
    results: list[dict] = []
    try:
        for page in plan["pages"]:
            if page["mode"] == "keep":
                continue
            source = Path(page["source_path"])
            if file_digest(source) != page["source_sha256"]:
                raise ValueError("원본이 변경되었습니다. 다시 시도하세요.")
            for output in page["outputs"]:
                target = output_dir / output["name"]
                if target.exists() or target.is_symlink():
                    raise FileExistsError(target)
                x, y, width, height = output["crop_rect"]
                with Image.open(source) as image:
                    crop = image.crop((x, y, x + width, y + height))
                    if crop.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
                        crop = crop.convert("RGB")
                    crop.save(target, format="PNG")
                created.append(target)
                results.append({
                    "input_storage": "derived", "path": target, "parent_id": page["image_id"], "parent_name": page["source_name"],
                    "parent_input_path": page["source_path"], "source_image_sha256": page["source_sha256"],
                    "crop_rect": output["crop_rect"], "page_side": output["side"], "reading_order": "rtl", "split_policy": page["mode"],
                })
    except Exception:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return results
