"""편집기 내 단일 페이지 자르기(여백 제거·수동 크롭).

원본 외부 파일(source_ref 심볼릭 링크)은 절대 수정하지 않고 프로젝트 소유 파생 PNG로 저장한다.
이미 분석·번역·AI 지우기·최종 렌더가 있는 페이지도 좌표와 파생 이미지를 함께 잘라 작업 내용을 보존한다.
"""
from __future__ import annotations

import copy
import os
import shutil
import threading
from pathlib import Path
from typing import Any

from PIL import Image

from pipeline.manual_guidance import load_json, write_json

Rect = list[int]


def _clamp_rect_to_crop(rect: Any, cx: int, cy: int, cw: int, ch: int, *, drop_outside: bool = False) -> Rect | None:
    if not isinstance(rect, (list, tuple)) or len(rect) < 4:
        return None
    x, y, w, h = [float(v) for v in rect[:4]]
    x1 = max(0.0, x - cx)
    y1 = max(0.0, y - cy)
    x2 = min(float(cw), x + w - cx)
    y2 = min(float(ch), y + h - cy)
    if x2 <= x1 or y2 <= y1:
        if drop_outside:
            return None
        return [max(0, min(cw - 1, int(round(x - cx)))), max(0, min(ch - 1, int(round(y - cy)))), 1, 1]
    return [int(round(x1)), int(round(y1)), max(1, int(round(x2 - x1))), max(1, int(round(y2 - y1)))]


def _shift_point(pt: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if isinstance(pt, (list, tuple)) and len(pt) >= 2 and all(isinstance(v, (int, float)) for v in pt[:2]):
        x = max(0.0, min(float(cw), float(pt[0]) - cx))
        y = max(0.0, min(float(ch), float(pt[1]) - cy))
        if isinstance(pt[0], int) and isinstance(pt[1], int):
            return [int(round(x)), int(round(y)), *pt[2:]]
        return [round(x, 2), round(y, 2), *pt[2:]]
    if isinstance(pt, dict) and "x" in pt and "y" in pt:
        out = dict(pt)
        out["x"] = round(max(0.0, min(float(cw), float(pt["x"]) - cx)), 2)
        out["y"] = round(max(0.0, min(float(ch), float(pt["y"]) - cy)), 2)
        return out
    return pt


def _shift_rect_keys(obj: dict[str, Any], keys: tuple[str, ...], cx: int, cy: int, cw: int, ch: int) -> None:
    for key in keys:
        if key in obj and isinstance(obj[key], (list, tuple)) and len(obj[key]) >= 4:
            shifted = _clamp_rect_to_crop(obj[key], cx, cy, cw, ch)
            if shifted is not None:
                obj[key] = shifted


def _shift_text_groups(groups: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(groups, list):
        return groups
    out = []
    for group in groups:
        if not isinstance(group, dict):
            out.append(group)
            continue
        g = copy.deepcopy(group)
        rect = g.get("tight_rect") or g.get("bounding_rect") or g.get("bbox")
        if rect and _clamp_rect_to_crop(rect, cx, cy, cw, ch, drop_outside=True) is None:
            continue
        _shift_rect_keys(g, ("tight_rect", "fallback_rect", "bounding_rect", "bbox"), cx, cy, cw, ch)
        if isinstance(g.get("lines"), list):
            new_lines = []
            for line in g["lines"]:
                if not isinstance(line, dict):
                    new_lines.append(line)
                    continue
                ln = copy.deepcopy(line)
                _shift_rect_keys(ln, ("bbox", "rect", "line_rect"), cx, cy, cw, ch)
                if isinstance(ln.get("fragments"), list):
                    for frag in ln["fragments"]:
                        if isinstance(frag, dict):
                            _shift_rect_keys(frag, ("bbox", "rect"), cx, cy, cw, ch)
                new_lines.append(ln)
            g["lines"] = new_lines
        out.append(g)
    return out


def _shift_regions_payload(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    if "image_width" in data:
        data["image_width"] = cw
    if "image_height" in data:
        data["image_height"] = ch
    rect_keys = ("unboxed_rect", "bubble_rect", "safe_text_rect", "source_rect", "erase_rect", "text_rect", "bbox", "rect")
    for region in data.get("regions", []) if isinstance(data.get("regions"), list) else []:
        if not isinstance(region, dict):
            continue
        _shift_rect_keys(region, rect_keys, cx, cy, cw, ch)
        if isinstance(region.get("mask_centroid"), (list, tuple)) and len(region["mask_centroid"]) >= 2:
            region["mask_centroid"] = _shift_point(region["mask_centroid"], cx, cy, cw, ch)
        if isinstance(region.get("consolidated_text_group"), dict):
            shifted_ctg = _shift_text_groups([region["consolidated_text_group"]], cx, cy, cw, ch)
            if shifted_ctg:
                region["consolidated_text_group"] = shifted_ctg[0]
    for cluster in data.get("clusters", []) if isinstance(data.get("clusters"), list) else []:
        if isinstance(cluster, dict):
            _shift_rect_keys(cluster, rect_keys, cx, cy, cw, ch)
    return data


def _shift_integrated_payload(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    rect_keys = ("bbox", "rect", "safe_text_rect", "bubble_rect", "unboxed_rect", "source_rect", "erase_rect")
    for key in ("clusters", "unmatched_clusters"):
        items = data.get(key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    _shift_rect_keys(item, rect_keys, cx, cy, cw, ch)
    return data


def _shift_manual_guidance(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    for item in data.get("manual_regions", []) if isinstance(data.get("manual_regions"), list) else []:
        if isinstance(item, dict):
            _shift_rect_keys(item, ("unboxed_rect", "bubble_rect", "rect", "safe_text_rect"), cx, cy, cw, ch)
    for wall in data.get("virtual_walls", []) if isinstance(data.get("virtual_walls"), list) else []:
        if isinstance(wall, dict):
            _shift_rect_keys(wall, ("rect", "bbox"), cx, cy, cw, ch)
            for pkey in ("p1", "p2", "start", "end"):
                if pkey in wall:
                    wall[pkey] = _shift_point(wall[pkey], cx, cy, cw, ch)
            if isinstance(wall.get("points"), list):
                wall["points"] = [_shift_point(p, cx, cy, cw, ch) for p in wall["points"]]
    for key in ("tg_splits", "split_guides"):
        for guide in data.get(key, []) if isinstance(data.get(key), list) else []:
            if isinstance(guide, dict):
                for pkey in ("p1", "p2", "start", "end"):
                    if pkey in guide:
                        guide[pkey] = _shift_point(guide[pkey], cx, cy, cw, ch)
                if isinstance(guide.get("points"), list):
                    guide["points"] = [_shift_point(p, cx, cy, cw, ch) for p in guide["points"]]
                if isinstance(guide.get("line"), list):
                    guide["line"] = [_shift_point(p, cx, cy, cw, ch) for p in guide["line"]]
    if isinstance(data.get("manual_seed_points"), list):
        shifted_seeds = []
        for seed in data["manual_seed_points"]:
            if isinstance(seed, dict):
                s = copy.deepcopy(seed)
                if "point" in s:
                    s["point"] = _shift_point(s["point"], cx, cy, cw, ch)
                if "x" in s and "y" in s:
                    s = _shift_point(s, cx, cy, cw, ch)
                shifted_seeds.append(s)
            else:
                shifted_seeds.append(_shift_point(seed, cx, cy, cw, ch))
        data["manual_seed_points"] = shifted_seeds
    for mask in data.get("custom_masks", []) if isinstance(data.get("custom_masks"), list) else []:
        if isinstance(mask, dict):
            _shift_rect_keys(mask, ("rect", "bbox"), cx, cy, cw, ch)
            if isinstance(mask.get("points"), list):
                mask["points"] = [_shift_point(p, cx, cy, cw, ch) for p in mask["points"]]
            if isinstance(mask.get("point"), (list, tuple, dict)):
                mask["point"] = _shift_point(mask["point"], cx, cy, cw, ch)
            if "x" in mask and "y" in mask:
                mask["x"] = round(max(0.0, min(float(cw), float(mask["x"]) - cx)), 2)
                mask["y"] = round(max(0.0, min(float(ch), float(mask["y"]) - cy)), 2)
    return data


def _shift_overlay_guidance(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    for map_key in ("regions", "regions_by_ref", "unmatched_regions"):
        mapping = data.get(map_key)
        if isinstance(mapping, dict):
            for entry in mapping.values():
                if isinstance(entry, dict):
                    _shift_rect_keys(entry, ("safe_text_rect", "rect", "bbox"), cx, cy, cw, ch)
    if isinstance(data.get("eraser_rects"), list):
        new_erasers = []
        for item in data["eraser_rects"]:
            if isinstance(item, dict):
                e = copy.deepcopy(item)
                if "rect" in e:
                    shifted = _clamp_rect_to_crop(e["rect"], cx, cy, cw, ch, drop_outside=True)
                    if shifted is None:
                        continue
                    e["rect"] = shifted
                new_erasers.append(e)
            elif isinstance(item, (list, tuple)) and len(item) >= 4:
                shifted = _clamp_rect_to_crop(item, cx, cy, cw, ch, drop_outside=True)
                if shifted is not None:
                    new_erasers.append(shifted)
        data["eraser_rects"] = new_erasers
    return data


def _shift_overlay_layout(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    regions = data.get("regions")
    if isinstance(regions, dict):
        for entry in regions.values():
            if not isinstance(entry, dict):
                continue
            _shift_rect_keys(entry, ("bbox", "inner_rect", "safe_text_rect", "bubble_rect", "unboxed_rect", "source_rect"), cx, cy, cw, ch)
            draw = entry.get("draw")
            if isinstance(draw, dict):
                _shift_rect_keys(draw, ("inner_rect", "bbox", "rect"), cx, cy, cw, ch)
                if isinstance(draw.get("block_y"), (int, float)):
                    draw["block_y"] = round(float(draw["block_y"]) - cy, 2)
                if isinstance(draw.get("block_x"), (int, float)):
                    draw["block_x"] = round(float(draw["block_x"]) - cx, 2)
                if isinstance(draw.get("lines"), list):
                    for line in draw["lines"]:
                        if isinstance(line, dict):
                            if isinstance(line.get("x"), (int, float)):
                                line["x"] = round(float(line["x"]) - cx, 2)
                            if isinstance(line.get("y"), (int, float)):
                                line["y"] = round(float(line["y"]) - cy, 2)
    return data


def _shift_ai_draw(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    data = copy.deepcopy(payload)
    if isinstance(data.get("draws"), list):
        new_draws = []
        for draw in data["draws"]:
            if isinstance(draw, dict) and "rect" in draw:
                shifted = _clamp_rect_to_crop(draw["rect"], cx, cy, cw, ch, drop_outside=True)
                if shifted is None:
                    continue
                d = copy.deepcopy(draw)
                d["rect"] = shifted
                new_draws.append(d)
        data["draws"] = new_draws
    if isinstance(data.get("keep_rects"), list):
        new_keeps = []
        for rect in data["keep_rects"]:
            shifted = _clamp_rect_to_crop(rect, cx, cy, cw, ch, drop_outside=True)
            if shifted is not None:
                new_keeps.append(shifted)
        data["keep_rects"] = new_keeps
    return data


def _save_cropped_image(path: Path, box: tuple[int, int, int, int], expected_size: tuple[int, int]) -> bool:
    """파생 이미지가 기존 원본 크기와 같을 때만 자르고 원자적으로 교체한다."""
    if not path.is_file():
        return False
    with Image.open(path) as img:
        if img.size != expected_size:
            return False
        cropped = img.crop(box)
        fmt = "PNG" if path.suffix.lower() == ".png" else "JPEG"
        if fmt == "JPEG" and cropped.mode != "RGB":
            cropped = cropped.convert("RGB")
        elif fmt == "PNG" and cropped.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
            cropped = cropped.convert("RGB")
        tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            save_kwargs = {"quality": 95} if fmt == "JPEG" else {}
            cropped.save(tmp, format=fmt, **save_kwargs)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    return True


def _crop_restore_dir(restore_dir: Path, cx: int, cy: int, cw: int, ch: int, expected_size: tuple[int, int]) -> None:
    if not restore_dir.is_dir():
        return
    box = (cx, cy, cx + cw, cy + ch)
    _save_cropped_image(restore_dir / "preview.png", box, expected_size)
    _save_cropped_image(restore_dir / "mask.png", box, expected_size)
    state_path = restore_dir / "state.json"
    state = load_json(state_path, default=None)
    if not isinstance(state, dict) or not isinstance(state.get("patches"), list):
        return
    new_patches = []
    for patch in state["patches"]:
        if not isinstance(patch, dict) or not isinstance(patch.get("rect"), (list, tuple)) or len(patch["rect"]) < 4:
            continue
        px, py, pw, ph = [int(round(float(v))) for v in patch["rect"][:4]]
        ix1 = max(px, cx)
        iy1 = max(py, cy)
        ix2 = min(px + pw, cx + cw)
        iy2 = min(py + ph, cy + ch)
        if ix2 <= ix1 or iy2 <= iy1:
            continue
        sub_box = (ix1 - px, iy1 - py, ix2 - px, iy2 - py)
        updated = copy.deepcopy(patch)
        updated["rect"] = [ix1 - cx, iy1 - cy, ix2 - ix1, iy2 - iy1]
        if sub_box != (0, 0, pw, ph):
            for file_key in ("patch_png", "mask_png"):
                rel = updated.get(file_key)
                if not rel:
                    continue
                target = restore_dir / rel
                if target.is_file():
                    with Image.open(target) as img:
                        if img.size == (pw, ph):
                            sub = img.crop(sub_box)
                            tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                            try:
                                sub.save(tmp, format="PNG")
                                os.replace(tmp, target)
                            finally:
                                tmp.unlink(missing_ok=True)
        new_patches.append(updated)
    state["patches"] = new_patches
    write_json(state_path, state)


def crop_page_artifacts(
    *,
    session_base: Path,
    input_path: Path,
    stem: str,
    crop_rect: Rect,
    crop_cv_fn,
) -> tuple[Path, tuple[int, int], tuple[int, int]]:
    """단일 페이지 이미지와 기존 작업 산출물을 crop_rect([x, y, w, h]) 기준으로 안전하게 자른다.

    외부 원본 파일(심볼릭 링크 대상)은 절대 건드리지 않는다.
    반환: (새 input_path, (orig_w, orig_h), (cw, ch))
    """
    if not input_path.exists():
        raise FileNotFoundError(f"입력 이미지를 찾을 수 없습니다: {input_path}")
    with Image.open(input_path) as source:
        orig_w, orig_h = source.size
        cx, cy, cw, ch = [int(round(float(v))) for v in crop_rect[:4]]
        cx = max(0, min(orig_w - 32, cx))
        cy = max(0, min(orig_h - 32, cy))
        cw = max(32, min(orig_w - cx, cw))
        ch = max(32, min(orig_h - cy, ch))
        if (cx, cy, cw, ch) == (0, 0, orig_w, orig_h):
            raise ValueError("자르기 영역이 현재 이미지 전체와 같습니다.")
        cropped = source.crop((cx, cy, cx + cw, cy + ch))
        if cropped.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
            cropped = cropped.convert("RGB")

        input_dir = session_base / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        # 프로젝트 소유 원본(업로드 등 심볼릭 링크가 아닌 파일)은 첫 자르기 때 백업을 남긴다.
        if not input_path.is_symlink():
            backup_dir = session_base / "work" / "crop_backup"
            backup_path = backup_dir / input_path.name
            if not backup_path.exists():
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(input_path, backup_path)

        # stem(=id)을 유지하면서 무손실 PNG 파생 파일로 저장한다.
        target_path = input_dir / f"{stem}.png"
        tmp = target_path.with_name(f".{target_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            cropped.save(tmp, format="PNG")
            os.replace(tmp, target_path)
        finally:
            tmp.unlink(missing_ok=True)

        # 기존 파일명이 다른 확장자(.jpg 등)였고 심볼릭 링크 또는 구 파일이면 제거(외부 원본은 무손상).
        if input_path != target_path and input_path.parent.resolve() == input_dir.resolve():
            input_path.unlink(missing_ok=True)

    box = (cx, cy, cx + cw, cy + ch)
    expected = (orig_w, orig_h)
    work = session_base / "work"
    json_dir = work / "json"
    _save_cropped_image(work / "masked" / f"{stem}_masked.jpg", box, expected)
    _save_cropped_image(work / "masked" / f"{stem}_cleaning_layer.png", box, expected)
    _save_cropped_image(work / "vis" / f"{stem}_bubble_vis.jpg", box, expected)
    _save_cropped_image(work / "ctd_mask" / f"{stem}_ctd_seg.png", box, expected)
    _save_cropped_image(session_base / "output" / "final" / f"{stem}_final.jpg", box, expected)
    _crop_restore_dir(work / "restore" / stem, cx, cy, cw, ch, expected)

    cv_path = json_dir / f"{stem}_cv.json"
    if cv_path.is_file():
        rows = load_json(cv_path, default=None)
        if isinstance(rows, list):
            write_json(cv_path, crop_cv_fn(rows, [cx, cy, cw, ch], size=expected))

    for suffix, shifter in (
        ("_text_groups.json", _shift_text_groups),
        ("_text_groups_effective.json", _shift_text_groups),
        ("_regions.json", _shift_regions_payload),
        ("_integrated.json", _shift_integrated_payload),
        ("_manual_guidance.json", _shift_manual_guidance),
        ("_overlay_guidance.json", _shift_overlay_guidance),
        ("_overlay_layout.json", _shift_overlay_layout),
        ("_ai_draw.json", _shift_ai_draw),
    ):
        p = json_dir / f"{stem}{suffix}"
        if p.is_file():
            payload = load_json(p, default=None)
            if payload is not None:
                write_json(p, shifter(payload, cx, cy, cw, ch))

    return target_path, (orig_w, orig_h), (cw, ch)


def _rect_center_in_crop(rect: Any, cx: int, cy: int, cw: int, ch: int) -> bool:
    if not isinstance(rect, (list, tuple)) or len(rect) < 4:
        return False
    x, y, w, h = [float(v) for v in rect[:4]]
    mx = x + w / 2.0
    my = y + h / 2.0
    return cx <= mx <= cx + cw and cy <= my <= cy + ch


def _copy_cropped_image(src: Path, dst: Path, box: tuple[int, int, int, int], expected_size: tuple[int, int]) -> bool:
    if not src.is_file():
        return False
    with Image.open(src) as img:
        if img.size != expected_size:
            return False
        cropped = img.crop(box)
        fmt = "PNG" if dst.suffix.lower() == ".png" else "JPEG"
        if fmt == "JPEG" and cropped.mode != "RGB":
            cropped = cropped.convert("RGB")
        elif fmt == "PNG" and cropped.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
            cropped = cropped.convert("RGB")
        dst.parent.mkdir(parents=True, exist_ok=True)
        save_kwargs = {"quality": 95} if fmt == "JPEG" else {}
        cropped.save(dst, format=fmt, **save_kwargs)
    return True


def _copy_cropped_restore_dir(
    src_dir: Path, dst_dir: Path, cx: int, cy: int, cw: int, ch: int, expected_size: tuple[int, int]
) -> None:
    if not src_dir.is_dir():
        return
    box = (cx, cy, cx + cw, cy + ch)
    state = load_json(src_dir / "state.json", default=None)
    new_patches = []
    if isinstance(state, dict) and isinstance(state.get("patches"), list):
        for patch in state["patches"]:
            if not isinstance(patch, dict) or not isinstance(patch.get("rect"), (list, tuple)) or len(patch["rect"]) < 4:
                continue
            px, py, pw, ph = [int(round(float(v))) for v in patch["rect"][:4]]
            ix1, iy1 = max(px, cx), max(py, cy)
            ix2, iy2 = min(px + pw, cx + cw), min(py + ph, cy + ch)
            if ix2 <= ix1 or iy2 <= iy1:
                continue
            sub_box = (ix1 - px, iy1 - py, ix2 - px, iy2 - py)
            updated = copy.deepcopy(patch)
            updated["rect"] = [ix1 - cx, iy1 - cy, ix2 - ix1, iy2 - iy1]
            for file_key in ("patch_png", "mask_png"):
                rel = updated.get(file_key)
                if not rel:
                    continue
                src_file = src_dir / rel
                dst_file = dst_dir / rel
                if src_file.is_file():
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    with Image.open(src_file) as img:
                        out = img.crop(sub_box) if (sub_box != (0, 0, pw, ph) and img.size == (pw, ph)) else img
                        out.save(dst_file, format="PNG")
            new_patches.append(updated)
    if new_patches:
        dst_dir.mkdir(parents=True, exist_ok=True)
        _copy_cropped_image(src_dir / "preview.png", dst_dir / "preview.png", box, expected_size)
        _copy_cropped_image(src_dir / "mask.png", dst_dir / "mask.png", box, expected_size)
        write_json(dst_dir / "state.json", {**(state or {}), "patches": new_patches})


def _slice_regions_for_half(payload: Any, cx: int, cy: int, cw: int, ch: int) -> tuple[Any, set[int], set[str]]:
    """분할된 반쪽 안에 중심이 속하는 region만 추려 좌표를 보정한다."""
    if not isinstance(payload, dict):
        return payload, set(), set()
    kept_regions = []
    kept_ids: set[int] = set()
    kept_refs: set[str] = set()
    for region in payload.get("regions", []) if isinstance(payload.get("regions"), list) else []:
        if not isinstance(region, dict):
            continue
        anchor = region.get("bubble_rect") or region.get("unboxed_rect") or region.get("safe_text_rect") or region.get("source_rect") or region.get("bbox")
        if anchor and not _rect_center_in_crop(anchor, cx, cy, cw, ch):
            continue
        kept_regions.append(region)
        if region.get("region_id") is not None:
            try:
                kept_ids.add(int(region["region_id"]))
            except (TypeError, ValueError):
                pass
        if region.get("region_ref"):
            kept_refs.add(str(region["region_ref"]))
    filtered = copy.deepcopy(payload)
    filtered["regions"] = kept_regions
    if "ocr_region_count" in filtered:
        filtered["ocr_region_count"] = len(kept_regions)
    shifted = _shift_regions_payload(filtered, cx, cy, cw, ch)
    return shifted, kept_ids, kept_refs


def _slice_integrated_for_half(payload: Any, cx: int, cy: int, cw: int, ch: int, kept_ids: set[int], kept_refs: set[str]) -> Any:
    if not isinstance(payload, dict):
        return payload
    filtered = copy.deepcopy(payload)
    for key in ("clusters", "unmatched_clusters"):
        items = filtered.get(key)
        if not isinstance(items, list):
            continue
        kept = []
        for item in items:
            if not isinstance(item, dict):
                continue
            sid = item.get("source_region_id")
            sref = item.get("source_region_ref")
            if kept_ids or kept_refs:
                if (sref and str(sref) in kept_refs) or (sid is not None and int(sid) in kept_ids):
                    kept.append(item)
            else:
                rect = item.get("bbox") or item.get("rect") or item.get("unboxed_rect") or item.get("bubble_rect")
                if not rect or _rect_center_in_crop(rect, cx, cy, cw, ch):
                    kept.append(item)
        filtered[key] = kept
    return _shift_integrated_payload(filtered, cx, cy, cw, ch)


def _slice_manual_guidance_for_half(payload: Any, cx: int, cy: int, cw: int, ch: int) -> Any:
    if not isinstance(payload, dict):
        return payload
    filtered = copy.deepcopy(payload)
    if isinstance(filtered.get("manual_regions"), list):
        filtered["manual_regions"] = [
            item for item in filtered["manual_regions"]
            if isinstance(item, dict) and _rect_center_in_crop(
                item.get("unboxed_rect") or item.get("bubble_rect") or item.get("rect"), cx, cy, cw, ch
            )
        ]
    return _shift_manual_guidance(filtered, cx, cy, cw, ch)


def _slice_overlay_layout_for_half(payload: Any, cx: int, cy: int, cw: int, ch: int, kept_ids: set[int], kept_refs: set[str]) -> Any:
    if not isinstance(payload, dict):
        return payload
    filtered = copy.deepcopy(payload)
    regions = filtered.get("regions")
    if isinstance(regions, dict):
        kept = {}
        for k, entry in regions.items():
            if not isinstance(entry, dict):
                continue
            rid = entry.get("region_id")
            rref = entry.get("region_ref")
            rect = entry.get("bbox") or entry.get("inner_rect")
            if kept_ids or kept_refs:
                if (rref and str(rref) in kept_refs) or (rid is not None and int(rid) in kept_ids):
                    kept[k] = entry
            elif not rect or _rect_center_in_crop(rect, cx, cy, cw, ch):
                kept[k] = entry
        filtered["regions"] = kept
    return _shift_overlay_layout(filtered, cx, cy, cw, ch)


def split_page_artifacts(
    *,
    session_base: Path,
    input_path: Path,
    stem: str,
    split_x: int,
    crop_rect: Rect | None,
    preserve_work: bool,
    crop_cv_fn,
) -> tuple[list[dict[str, Any]], tuple[int, int]]:
    """단일 페이지를 지정한 X 좌표에서 오른쪽 → 왼쪽 두 쪽 PNG로 나눈다.

    - 외부 원본(심볼릭 링크 대상)은 건드리지 않는다.
    - 기존 CV JSON이 있으면 양쪽으로 잘라 Cloud Vision 재호출을 막는다.
    - preserve_work=True이면 기존 마스크·복원 패치·최종 이미지·영역/번역 JSON도 각 반쪽으로 나눠 복사한다.
    """
    if not input_path.exists():
        raise FileNotFoundError(f"입력 이미지를 찾을 수 없습니다: {input_path}")
    with Image.open(input_path) as source:
        orig_w, orig_h = source.size
        if crop_rect and len(crop_rect) == 4:
            cx, cy, cw, ch = [int(round(float(v))) for v in crop_rect]
            cx = max(0, min(orig_w - 64, cx))
            cy = max(0, min(orig_h - 32, cy))
            cw = max(64, min(orig_w - cx, cw))
            ch = max(32, min(orig_h - cy, ch))
        else:
            cx, cy, cw, ch = 0, 0, orig_w, orig_h

        sx = int(round(float(split_x)))
        if sx <= cx + 32 or sx >= cx + cw - 32:
            raise ValueError(f"분할 위치는 {cx + 32}px ~ {cx + cw - 32}px 사이여야 합니다.")

        halves = [
            ("right", f"{stem}_p01_R", [sx, cy, (cx + cw) - sx, ch]),
            ("left", f"{stem}_p02_L", [cx, cy, sx - cx, ch]),
        ]
        input_dir = session_base / "input"
        input_dir.mkdir(parents=True, exist_ok=True)
        for _side, child_stem, _rect in halves:
            target = input_dir / f"{child_stem}.png"
            if target.exists() or target.is_symlink():
                raise FileExistsError(target)

        # 프로젝트 소유 원본은 백업을 남긴다.
        if not input_path.is_symlink():
            backup_dir = session_base / "work" / "crop_backup"
            backup_path = backup_dir / input_path.name
            if not backup_path.exists():
                backup_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(input_path, backup_path)

        created_paths: list[Path] = []
        results: list[dict[str, Any]] = []
        work = session_base / "work"
        json_dir = work / "json"
        expected = (orig_w, orig_h)
        cv_rows = load_json(json_dir / f"{stem}_cv.json", default=None)

        try:
            for side, child_stem, rect in halves:
                hx, hy, hw, hh = rect
                box = (hx, hy, hx + hw, hy + hh)
                target = input_dir / f"{child_stem}.png"
                crop = source.crop(box)
                if crop.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
                    crop = crop.convert("RGB")
                crop.save(target, format="PNG")
                created_paths.append(target)

                # CV는 항상 잘라 이어받아 재분석 시 Cloud Vision 비용을 아낀다.
                if isinstance(cv_rows, list):
                    write_json(json_dir / f"{child_stem}_cv.json", crop_cv_fn(cv_rows, rect, size=expected))

                if preserve_work:
                    _copy_cropped_image(work / "masked" / f"{stem}_masked.jpg", work / "masked" / f"{child_stem}_masked.jpg", box, expected)
                    _copy_cropped_image(work / "masked" / f"{stem}_cleaning_layer.png", work / "masked" / f"{child_stem}_cleaning_layer.png", box, expected)
                    _copy_cropped_image(work / "vis" / f"{stem}_bubble_vis.jpg", work / "vis" / f"{child_stem}_bubble_vis.jpg", box, expected)
                    _copy_cropped_image(work / "ctd_mask" / f"{stem}_ctd_seg.png", work / "ctd_mask" / f"{child_stem}_ctd_seg.png", box, expected)
                    child_final = session_base / "output" / "final" / f"{child_stem}_final.jpg"
                    has_final = _copy_cropped_image(session_base / "output" / "final" / f"{stem}_final.jpg", child_final, box, expected)
                    _copy_cropped_restore_dir(work / "restore" / stem, work / "restore" / child_stem, hx, hy, hw, hh, expected)

                    for tg_suffix in ("_text_groups.json", "_text_groups_effective.json"):
                        src_p = json_dir / f"{stem}{tg_suffix}"
                        if src_p.is_file():
                            payload = load_json(src_p, default=None)
                            if payload is not None:
                                write_json(json_dir / f"{child_stem}{tg_suffix}", _shift_text_groups(payload, hx, hy, hw, hh))

                    kept_ids: set[int] = set()
                    kept_refs: set[str] = set()
                    reg_src = json_dir / f"{stem}_regions.json"
                    if reg_src.is_file():
                        reg_payload = load_json(reg_src, default=None)
                        if reg_payload is not None:
                            sliced_reg, kept_ids, kept_refs = _slice_regions_for_half(reg_payload, hx, hy, hw, hh)
                            write_json(json_dir / f"{child_stem}_regions.json", sliced_reg)

                    int_src = json_dir / f"{stem}_integrated.json"
                    if int_src.is_file():
                        int_payload = load_json(int_src, default=None)
                        if int_payload is not None:
                            write_json(json_dir / f"{child_stem}_integrated.json", _slice_integrated_for_half(int_payload, hx, hy, hw, hh, kept_ids, kept_refs))

                    mg_src = json_dir / f"{stem}_manual_guidance.json"
                    if mg_src.is_file():
                        mg_payload = load_json(mg_src, default=None)
                        if mg_payload is not None:
                            write_json(json_dir / f"{child_stem}_manual_guidance.json", _slice_manual_guidance_for_half(mg_payload, hx, hy, hw, hh))

                    og_src = json_dir / f"{stem}_overlay_guidance.json"
                    if og_src.is_file():
                        og_payload = load_json(og_src, default=None)
                        if og_payload is not None:
                            write_json(json_dir / f"{child_stem}_overlay_guidance.json", _shift_overlay_guidance(og_payload, hx, hy, hw, hh))

                    ol_src = json_dir / f"{stem}_overlay_layout.json"
                    if ol_src.is_file():
                        ol_payload = load_json(ol_src, default=None)
                        if ol_payload is not None:
                            write_json(json_dir / f"{child_stem}_overlay_layout.json", _slice_overlay_layout_for_half(ol_payload, hx, hy, hw, hh, kept_ids, kept_refs))

                    ad_src = json_dir / f"{stem}_ai_draw.json"
                    if ad_src.is_file():
                        ad_payload = load_json(ad_src, default=None)
                        if ad_payload is not None:
                            write_json(json_dir / f"{child_stem}_ai_draw.json", _shift_ai_draw(ad_payload, hx, hy, hw, hh))

                    if has_final:
                        for meta_suffix in ("_ocr_status.json", "_export_recovery.json"):
                            m_src = json_dir / f"{stem}{meta_suffix}"
                            if m_src.is_file():
                                m_payload = load_json(m_src, default=None)
                                if isinstance(m_payload, dict):
                                    copied = copy.deepcopy(m_payload)
                                    if "final_path" in copied:
                                        copied["final_path"] = str(child_final)
                                    write_json(json_dir / f"{child_stem}{meta_suffix}", copied)

                results.append({
                    "path": target,
                    "side": side,
                    "crop_rect": rect,
                    "width": hw,
                    "height": hh,
                })
        except Exception:
            for p in created_paths:
                p.unlink(missing_ok=True)
            raise

    return results, (orig_w, orig_h)

