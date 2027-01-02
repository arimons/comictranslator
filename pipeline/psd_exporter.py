#!/usr/bin/env python3
"""비파괴 레이어 분리 PSD(Adobe Photoshop v1) + 포토샵 네이티브 텍스트 `.jsx` 내보내기.

외부 C 확장 의존성 없이 순수 Python + NumPy/Pillow로 표준 멀티레이어 PSD(RGB 8-bit,
PackBits RLE 압축, 타이트 레이어 bbox, Unicode 레이어명 `8BIMluni`, 최상위 합성 미리보기)를
생성한다. Photoshop, Clip Studio Paint, GIMP, Affinity Photo, Photopea와 호환된다.

기본 레이어 스택 (아래 → 위):
  1. Original      — 원본 이미지 (불투명)
  2. Cleaning      — Step 3 비파괴 클리닝 레이어 (말풍선 흰칠 + LaMa + 수동 보정, RGBA)
  3. AI Retouch    — 확정된 AI 글자 지우기·배경 복원 패치 (있을 때만, RGBA)
  4. Manual Eraser — 글자 입히기 수동 지우개 rect (있을 때만, RGBA)
     Original Restore — 번역하지 않은 영역·삭제한 박스·원본 유지 글자를 되살린 자리 (있을 때만, RGBA)
  5. Text          — 번역 대사 렌더링 레이어 (있을 때만, RGBA)
"""
from __future__ import annotations

import io
import json
import os
import struct
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from pipeline.background_restore import _rects_mask_in_patch, apply_restore_patches, bubble_shapes, bubbles_over_redraw, is_own_layer, lettering_over_bubbles, load_restore_state
from pipeline.image_store import image_file
from pipeline.masking_layer import (
    cleaning_layer_path_for_masked,
    composite_rgba_over_bgr,
    extract_cleaning_layer_from_diff,
    load_rgba_png,
)
from pipeline import render_text_overlay as rto


@dataclass
class PSDLayer:
    name: str
    rgba: np.ndarray  # shape (H, W, 4), uint8, full canvas size
    opacity: int = 255
    visible: bool = True


# ---------------------------------------------------------------------------
# 표준 Adobe PSD v1 바이너리 Writer (RGB 8-bit, PackBits RLE)
# ---------------------------------------------------------------------------

def _packbits_encode_row(row: bytes) -> bytes:
    """단일 스캔라인을 Apple PackBits RLE로 인코딩한다."""
    n = len(row)
    if n == 0:
        return b""
    out = bytearray()
    i = 0
    while i < n:
        # 동일 바이트 반복(run) 확인 (최소 3바이트 이상일 때만 run 압축이 이득)
        run_len = 1
        while i + run_len < n and row[i + run_len] == row[i] and run_len < 128:
            run_len += 1
        if run_len >= 3:
            out.append((257 - run_len) & 0xFF)
            out.append(row[i])
            i += run_len
            continue

        # 리터럴 구간 수집 (최대 128바이트)
        lit_start = i
        lit_len = 0
        while i < n and lit_len < 128:
            # 다음 3바이트 이상이 같은 값이면 리터럴을 끊고 run으로 넘긴다.
            if i + 2 < n and row[i] == row[i + 1] == row[i + 2]:
                break
            i += 1
            lit_len += 1
        out.append(lit_len - 1)
        out.extend(row[lit_start : lit_start + lit_len])
    return bytes(out)


def _encode_rle_plane(plane: np.ndarray) -> bytes:
    """2D uint8 채널을 PSD RLE 포맷(compression=1 + row byte-count 표 + 데이터)으로 인코딩한다."""
    h, w = plane.shape
    if h == 0 or w == 0:
        return struct.pack(">H", 0)  # empty plane -> raw
    encoded_rows = [_packbits_encode_row(plane[y].tobytes()) for y in range(h)]
    counts = b"".join(struct.pack(">H", len(r)) for r in encoded_rows)
    return struct.pack(">H", 1) + counts + b"".join(encoded_rows)


def _pascal_string_padded(name: str, pad_multiple: int = 4) -> bytes:
    ascii_bytes = name.encode("ascii", errors="replace")[:255]
    raw = bytes([len(ascii_bytes)]) + ascii_bytes
    rem = len(raw) % pad_multiple
    if rem:
        raw += b"\x00" * (pad_multiple - rem)
    return raw


def _unicode_name_block(name: str) -> bytes:
    """PSD Additional Layer Info: Unicode layer name (`8BIM` + `luni`)."""
    utf16 = name.encode("utf-16-be")
    char_count = len(utf16) // 2
    payload = struct.pack(">I", char_count) + utf16
    if len(payload) % 4:
        payload += b"\x00" * (4 - (len(payload) % 4))
    return b"8BIMluni" + struct.pack(">I", len(payload)) + payload


def _tight_bbox(rgba: np.ndarray, *, force_full: bool = False) -> tuple[int, int, int, int]:
    """레이어 알파 > 0인 최소 외접 (top, left, bottom, right)를 계산한다."""
    h, w = rgba.shape[:2]
    if force_full:
        return 0, 0, h, w
    ys, xs = np.nonzero(rgba[:, :, 3] > 0)
    if len(xs) == 0:
        return 0, 0, 0, 0
    return int(ys.min()), int(xs.min()), int(ys.max()) + 1, int(xs.max()) + 1


def write_psd(
    output_path: str | Path,
    layers: list[PSDLayer],
    composite_rgb: np.ndarray | None = None,
) -> Path:
    """RGBA 레이어 목록(아래→위 순서)을 표준 PSD v1 파일로 원자적 저장한다."""
    if not layers:
        raise ValueError("PSD에 저장할 레이어가 최소 1개 필요합니다.")
    h, w = layers[0].rgba.shape[:2]
    if h <= 0 or w <= 0 or h > 30000 or w > 30000:
        raise ValueError(f"PSD v1 지원 크기(1..30000)를 벗어났습니다: {w}x{h}")
    for layer in layers:
        if layer.rgba.shape != (h, w, 4):
            raise ValueError(f"레이어 크기가 일치하지 않습니다: {layer.name} {layer.rgba.shape} != {(h, w, 4)}")

    # 최상위 합성 미리보기 생성 (제공되지 않았을 때 가시 레이어를 아래→위로 알파 합성)
    if composite_rgb is None:
        comp = np.full((h, w, 3), 255.0, dtype=np.float32)
        for layer in layers:
            if not layer.visible or layer.opacity <= 0:
                continue
            alpha = (layer.rgba[:, :, 3].astype(np.float32) / 255.0) * (layer.opacity / 255.0)
            a3 = alpha[:, :, None]
            comp = comp * (1.0 - a3) + layer.rgba[:, :, :3].astype(np.float32) * a3
        comp_rgb = np.clip(np.round(comp), 0, 255).astype(np.uint8)
    else:
        comp_rgb = composite_rgb.astype(np.uint8)
        if comp_rgb.shape != (h, w, 3):
            raise ValueError(f"합성 이미지 크기가 일치하지 않습니다: {comp_rgb.shape} != {(h, w, 3)}")

    layer_records = bytearray()
    channel_blobs = bytearray()

    for idx, layer in enumerate(layers):
        top, left, bottom, right = _tight_bbox(layer.rgba, force_full=(idx == 0))
        sub = layer.rgba[top:bottom, left:right]
        # 채널 순서: -1(Alpha), 0(R), 1(G), 2(B)
        planes = [
            (-1, sub[:, :, 3]),
            (0, sub[:, :, 0]),
            (1, sub[:, :, 1]),
            (2, sub[:, :, 2]),
        ]
        encoded_planes = [(cid, _encode_rle_plane(plane)) for cid, plane in planes]

        # Layer record header
        layer_records.extend(struct.pack(">iiii", top, left, bottom, right))
        layer_records.extend(struct.pack(">H", len(encoded_planes)))
        for cid, blob in encoded_planes:
            layer_records.extend(struct.pack(">hI", cid, len(blob)))
            channel_blobs.extend(blob)

        # Blend mode signature + 'norm' + opacity + clipping(0) + flags + filler(0)
        flags = 0x00 if layer.visible else 0x02  # bit 1 = hidden
        opacity = max(0, min(255, int(layer.opacity)))
        layer_records.extend(b"8BIMnorm")
        layer_records.extend(struct.pack(">BBBB", opacity, 0, flags, 0))

        # Extra data: mask(0) + blending ranges(0) + pascal name + unicode name block
        extra = bytearray()
        extra.extend(struct.pack(">I", 0))  # Layer mask data length
        extra.extend(struct.pack(">I", 0))  # Blending ranges length
        extra.extend(_pascal_string_padded(layer.name, 4))
        extra.extend(_unicode_name_block(layer.name))
        layer_records.extend(struct.pack(">I", len(extra)))
        layer_records.extend(extra)

    layer_info = struct.pack(">h", len(layers)) + bytes(layer_records) + bytes(channel_blobs)
    if len(layer_info) % 2:
        layer_info += b"\x00"

    # Layer and Mask Information Section = [layer_info_len + layer_info] + [global_mask_len=0]
    layer_and_mask_body = struct.pack(">I", len(layer_info)) + layer_info + struct.pack(">I", 0)

    # Composite Image Data (compression=1, RLE planar RGB)
    comp_counts = bytearray()
    comp_data = bytearray()
    for c in range(3):
        plane = comp_rgb[:, :, c]
        for y in range(h):
            enc = _packbits_encode_row(plane[y].tobytes())
            comp_counts.extend(struct.pack(">H", len(enc)))
            comp_data.extend(enc)
    image_data_section = struct.pack(">H", 1) + bytes(comp_counts) + bytes(comp_data)

    buf = io.BytesIO()
    # 1. File Header (26 bytes): 8BPS, version 1, 6 reserved zeros, 3 channels, H, W, 8-bit, RGB(3)
    buf.write(b"8BPS")
    buf.write(struct.pack(">H6sHIIHH", 1, b"\x00" * 6, 3, h, w, 8, 3))
    # 2. Color Mode Data (empty)
    buf.write(struct.pack(">I", 0))
    # 3. Image Resources (empty)
    buf.write(struct.pack(">I", 0))
    # 4. Layer and Mask Information
    buf.write(struct.pack(">I", len(layer_and_mask_body)))
    buf.write(layer_and_mask_body)
    # 5. Merged Image Data
    buf.write(image_data_section)

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp.psd")
    try:
        tmp.write_bytes(buf.getvalue())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return target


# ---------------------------------------------------------------------------
# 파이프라인 페이지 산출물 → 비파괴 레이어 스택 조립
# ---------------------------------------------------------------------------

def _build_restore_patches_rgba(
    restore_state_path: Path,
    img_shape: tuple[int, int],
    allowed_rects: list[list[int]] | None = None,
    bubbles: list[list] | None = None,
) -> np.ndarray | None:
    """확정된 AI 글자 지우기·배경 복원 패치들을 투명 RGBA 레이어 하나로 조립한다."""
    h, w = img_shape
    if not restore_state_path.is_file():
        return None
    state = load_restore_state(restore_state_path)
    patches = state.get("patches") or []
    if not patches:
        return None

    layer_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    applied = 0
    base_dir = restore_state_path.parent
    for patch in patches:
        if patch.get("enabled") is False:
            continue
        rect = patch.get("rect")
        if not isinstance(rect, list) or len(rect) != 4:
            continue
        x, y, pw, ph = [int(v) for v in rect]
        if pw <= 0 or ph <= 0:
            continue
        patch_file = image_file(base_dir / str(patch.get("patch_png") or ""))
        mask_file = base_dir / str(patch.get("mask_png") or "")
        if not patch_file.is_file() or not mask_file.is_file():
            continue
        patch_bgr = cv2.imread(str(patch_file), cv2.IMREAD_COLOR)
        patch_mask = cv2.imread(str(mask_file), cv2.IMREAD_GRAYSCALE)
        if patch_bgr is None or patch_mask is None:
            continue
        if patch_bgr.shape[:2] != (ph, pw) or patch_mask.shape[:2] != (ph, pw):
            continue

        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(w, x + pw), min(h, y + ph)
        if x2 <= x1 or y2 <= y1:
            continue

        local_mask = patch_mask[y1 - y : y2 - y, x1 - x : x2 - x] > 0
        if patch.get("engine") == "ai-erase" and not is_own_layer(patch):
            # 쪽의 글자를 한 번에 지운 묶음 조각만 영역을 따른다(apply_restore_patches와 같은 규칙)
            size = (x1, y1, x2 - x1, y2 - y1)
            if patch.get("scope") == "page" or local_mask.all():
                local_mask = local_mask & ~_rects_mask_in_patch(patch.get("excluded_rects") or [], *size)
            elif allowed_rects is not None:
                local_mask = local_mask & _rects_mask_in_patch([*allowed_rects, *(patch.get("pending_sfx_rects") or [])], *size)
        over = bubbles_over_redraw(patch, bubbles, x1, y1, x2 - x1, y2 - y1, max(w, h))
        if over is not None:
            # 획 마스크는 패치 전체 크기라, 쪽 밖으로 잘리지 않은 패치에만 맞는다
            local_mask = local_mask & ~lettering_over_bubbles(patch, base_dir, over)
        if not np.any(local_mask):
            continue

        patch_rgb = cv2.cvtColor(patch_bgr[y1 - y : y2 - y, x1 - x : x2 - x], cv2.COLOR_BGR2RGB)
        roi = layer_rgba[y1:y2, x1:x2]
        roi[local_mask, :3] = patch_rgb[local_mask]
        roi[local_mask, 3] = 255
        applied += 1

    return layer_rgba if applied > 0 else None


def _build_manual_eraser_rgba(
    overlay_guidance: dict[str, Any] | None,
    img_shape: tuple[int, int],
) -> np.ndarray | None:
    rects = rto.overlay_eraser_rects(overlay_guidance)
    if not rects:
        return None
    h, w = img_shape
    layer_rgba = np.zeros((h, w, 4), dtype=np.uint8)
    for rect in rects:
        x, y, rw, rh = [int(v) for v in rect[:4]]
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(w, x + rw), min(h, y + rh)
        if x2 > x1 and y2 > y1:
            layer_rgba[y1:y2, x1:x2] = (255, 255, 255, 255)
    return layer_rgba if np.any(layer_rgba[:, :, 3] > 0) else None


def _render_text_layer_rgba(*args, **kwargs) -> tuple[np.ndarray | None, dict[str, Any], np.ndarray]:
    """PNG 렌더(apply_text_overlay)와 같은 해상도 배율·잠금 아래에서 텍스트 레이어를 그린다."""
    base_cleaned_bgr = args[0] if args else kwargs["base_cleaned_bgr"]
    font_set = kwargs.pop("font_set", None)
    with rto._RENDER_LOCK:
        try:
            rto.set_page_scale(base_cleaned_bgr.shape[0])
            rto.set_active_font_set(font_set)
            return _render_text_layer_rgba_unlocked(*args, **kwargs)
        finally:
            rto.set_page_scale(None)
            rto.set_stroke_tracking(0)
            rto.set_active_font_set(None)


def _render_text_layer_rgba_unlocked(
    base_cleaned_bgr: np.ndarray,
    integrated_json: Path,
    regions_json: Path | None,
    overlay_guidance: dict[str, Any] | None,
    manual_guidance: dict[str, Any] | None,
    font_path: Path,
    source_font_scale: float | None = rto.SOURCE_FONT_SCALE,
    body_font_pt: int | None = None,
    original_bgr: np.ndarray | None = None,
    restore_state_path: Path | None = None,
) -> tuple[np.ndarray | None, dict[str, Any], np.ndarray]:
    """Step 5와 동일한 레이아웃·폰트·스타일로 투명 RGBA 텍스트 레이어를 렌더링한다.

    세 번째 값은 글자를 뺀 배경이다. 최종 이미지처럼 번역하지 않은 영역·삭제한 박스·원본 유지 글자를 원본으로 되돌린 상태다.
    """
    h, w = base_cleaned_bgr.shape[:2]
    background = base_cleaned_bgr.copy()
    if not integrated_json.is_file():
        return None, {}, background
    clusters = rto.load_clusters(integrated_json)
    if not clusters:
        return None, {}, background

    ref_context = (
        rto.build_ref_context(clusters, regions_json, overlay_guidance, manual_guidance=manual_guidance)
        if regions_json is not None and regions_json.is_file()
        else None
    )
    if ref_context is not None:
        clusters = ref_context["clusters"]
        overlay_guidance = ref_context["overlay_guidance"]

    flood_info = rto.build_flood_info_from_regions_json(regions_json) if regions_json and regions_json.is_file() else {}
    shared_groups = rto.build_shared_flood_groups_from_regions_json(regions_json) if regions_json and regions_json.is_file() else {}
    region_info_by_id = rto.build_region_info_by_id_from_regions_json(regions_json) if regions_json and regions_json.is_file() else {}

    rto.attach_source_font_sizes(flood_info, regions_json, source_font_scale, clusters, body_font_pt)
    rto.attach_text_group_lines(clusters, shared_groups, flood_info, rto._load_raw_text_groups(regions_json), overlay_guidance)

    # 최종 이미지와 같은 순서: 번역하지 않은 영역을 되살리고, 수동 지우개를 다시 덮은 뒤, 삭제한 박스를 되돌린다.
    untranslated_base = None if original_bgr is None else original_bgr.copy()
    if untranslated_base is not None:
        apply_restore_patches(untranslated_base, restore_state_path, baseline_only=True)
    rto.restore_untranslated_regions(
        background,
        untranslated_base,
        regions_json,
        clusters,
        rto.overlay_suppressed_region_ids(overlay_guidance),
        suppressed_refs=ref_context["suppressed_refs"] if ref_context is not None else None,
        manual_guidance=manual_guidance,
        manual_text_keys=rto.overlay_manual_text_keys(overlay_guidance),
    )
    rto.apply_overlay_eraser_rects(background, rto.overlay_eraser_rects(overlay_guidance))
    rto.restore_deleted_overlay_boxes(
        background,
        rto.deleted_box_base(original_bgr, restore_state_path),
        clusters,
        flood_info,
        overlay_guidance,
        ref_context["region_info_by_ref"] if ref_context is not None else None,
    )

    prepared = rto.prepare_page_layouts(
        background,
        clusters,
        shared_groups=shared_groups,
        flood_info_by_anchor=flood_info,
        split_region_by_anchor={},
        region_info_by_id=region_info_by_id,
        font_path=font_path,
        overlay_guidance=overlay_guidance,
        region_info_by_ref=ref_context["region_info_by_ref"] if ref_context is not None else None,
        body_font_pt=body_font_pt,
    )
    if not prepared:
        return None, {}, background

    overlay_overrides = rto.overlay_region_overrides(overlay_guidance or {})
    text_pil = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw_records: dict[int, dict[str, Any]] = {}
    drawn = []
    text_background = background.copy()
    for item in prepared:
        cluster, text, bbox, _bbox_source, layout, _src_lc, cluster_font_path, _is_split, _split_order, *_ = item
        override = rto.overlay_override_for_cluster(cluster, flood_info, overlay_overrides)
        if rto.overlay_override_restores_original(override):
            continue
        if (
            rto._should_preserve_original_cluster(cluster)
            and not rto.overlay_override_disables_automatic_fallback(override)
        ):
            # 원본 글자를 그대로 두는 효과음: 지운 자리를 원본으로 되돌린다.
            restore_rect = rto.restore_rect_for_preserved_cluster(cluster, bbox)
            if original_bgr is not None and len(restore_rect) == 4:
                background = rto.restore_original_pixels(background, original_bgr, restore_rect)
            continue
        is_unboxed = cluster.get("location") == "unboxed"
        stroke_w = rto.apply_draw_stroke(override, cluster, text_background, layout, bbox, cluster_font_path, is_unboxed)
        text_fill = rto.overlay_override_font_color(override, (0, 0, 0))
        stroke_fill = rto.overlay_override_stroke_color(override, (255, 255, 255))
        rotation_deg = rto.overlay_override_rotation_deg(override)
        font_weight = rto.overlay_override_font_weight(override)
        text_align = rto.overlay_override_text_align(override)
        _, faux_bold = rto.resolve_overlay_font(override, font_path, cluster)
        text_pil, _layout = rto.draw_text_block_pil(
            text_pil,
            text,
            bbox,
            cluster_font_path,
            layout=layout,
            is_unboxed=is_unboxed,
            text_fill=text_fill,
            text_stroke_width=stroke_w,
            text_stroke_fill=stroke_fill,
            rotation_deg=rotation_deg,
            font_weight=font_weight,
            text_align=text_align,
            draw_record=draw_records.setdefault(id(cluster), {}),
            text_tremble=rto.overlay_override_text_tremble(override),
            char_size_jitter=rto.overlay_override_char_size_jitter(override),
            faux_bold=faux_bold,
            font_italic=rto.overlay_override_font_italic(override),
            rich_lines=rto.overlay_rich_lines(override, layout, font_path, cluster, text_fill),
        )
        drawn.append(item)
    rto.set_stroke_tracking(0)

    if not drawn:
        return None, {}, background
    layout_summary = rto.overlay_layout_summary(drawn, flood_info, draw_records)
    return np.array(text_pil, dtype=np.uint8), layout_summary, background


def build_page_psd(
    *,
    original_image_path: str | Path,
    output_psd_path: str | Path,
    masked_image_path: str | Path | None = None,
    cleaning_layer_path: str | Path | None = None,
    restore_state_path: str | Path | None = None,
    integrated_json_path: str | Path | None = None,
    regions_json_path: str | Path | None = None,
    overlay_guidance_path: str | Path | None = None,
    manual_guidance_path: str | Path | None = None,
    final_image_path: str | Path | None = None,
    ai_redraw_generated: bool = False,
    processing_excluded: bool = False,
    font_path: str | Path | None = None,
    source_font_scale: float | None = rto.SOURCE_FONT_SCALE,
    body_font_pt: int | None = None,
    font_set: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """페이지 1장의 비파괴 멀티레이어 PSD를 생성하고 (psd_path, layout_summary)를 반환한다.

    source_font_scale·body_font_pt는 최종 이미지를 그릴 때와 같은 프로젝트 글자 크기 설정이다."""
    orig_path = Path(original_image_path)
    orig_bgr = cv2.imread(str(orig_path), cv2.IMREAD_COLOR)
    if orig_bgr is None:
        raise FileNotFoundError(f"원본 이미지를 읽을 수 없습니다: {orig_path}")
    h, w = orig_bgr.shape[:2]

    orig_rgb = cv2.cvtColor(orig_bgr, cv2.COLOR_BGR2RGB)
    orig_rgba = np.dstack([orig_rgb, np.full((h, w), 255, dtype=np.uint8)])
    layers: list[PSDLayer] = [PSDLayer(name="Original", rgba=orig_rgba)]

    if processing_excluded:
        return write_psd(output_psd_path, layers, composite_rgb=orig_rgb), {}

    # AI 통번역으로 재생성된 페이지는 Original 위에 AI Redraw 레이어를 얹어 비파괴 보존한다.
    if ai_redraw_generated and final_image_path and Path(final_image_path).is_file():
        redraw_bgr = cv2.imread(str(final_image_path), cv2.IMREAD_COLOR)
        if redraw_bgr is not None:
            if redraw_bgr.shape[:2] != (h, w):
                redraw_bgr = cv2.resize(redraw_bgr, (w, h), interpolation=cv2.INTER_LINEAR)
            redraw_rgb = cv2.cvtColor(redraw_bgr, cv2.COLOR_BGR2RGB)
            redraw_rgba = np.dstack([redraw_rgb, np.full((h, w), 255, dtype=np.uint8)])
            layers.append(PSDLayer(name="AI Redraw", rgba=redraw_rgba))
            return write_psd(output_psd_path, layers, composite_rgb=redraw_rgb), {}

    # 2. Cleaning 레이어 (저장된 RGBA PNG 우선, 없으면 원본↔masked.jpg 차이로 복원)
    cleaning_rgba: np.ndarray | None = None
    c_path = Path(cleaning_layer_path) if cleaning_layer_path else (
        cleaning_layer_path_for_masked(masked_image_path) if masked_image_path else None
    )
    if c_path is not None and c_path.is_file():
        loaded = load_rgba_png(c_path)
        if loaded is not None and loaded.shape[:2] == (h, w):
            cleaning_rgba = loaded
    if cleaning_rgba is None and masked_image_path and Path(masked_image_path).is_file():
        masked_bgr = cv2.imread(str(masked_image_path), cv2.IMREAD_COLOR)
        if masked_bgr is not None:
            cleaning_rgba = extract_cleaning_layer_from_diff(orig_bgr, masked_bgr)

    base_for_text = orig_bgr.copy()
    if cleaning_rgba is not None and np.any(cleaning_rgba[:, :, 3] > 0):
        layers.append(PSDLayer(name="Cleaning", rgba=cleaning_rgba))
        base_for_text = composite_rgba_over_bgr(base_for_text, cleaning_rgba)

    # 3. AI Retouch (확정된 배경 복원 / AI 글자 지우기 패치)
    manual_guidance = rto._load_json_optional(Path(manual_guidance_path)) if manual_guidance_path else None
    overlay_guidance = rto.load_overlay_guidance(Path(overlay_guidance_path)) if overlay_guidance_path else {}
    regions_p = Path(regions_json_path) if regions_json_path else None
    allowed_ai_rects: list[list[int]] | None = None
    bubbles: list[list] = []
    if regions_p is not None and regions_p.is_file():
        bubbles = bubble_shapes(rto._load_json_optional(regions_p))
        allowed_ai_rects = rto.collect_ai_erase_allowed_rects(
            rto._load_json_optional(regions_p),
            manual_guidance=manual_guidance,
            ai_draw_payload=rto._load_json_optional(rto._ai_draw_path_for(regions_p)),
        )
    if restore_state_path:
        retouch_rgba = _build_restore_patches_rgba(Path(restore_state_path), (h, w), allowed_rects=allowed_ai_rects, bubbles=bubbles)
        if retouch_rgba is not None:
            layers.append(PSDLayer(name="AI Retouch", rgba=retouch_rgba))
            base_for_text = composite_rgba_over_bgr(base_for_text, retouch_rgba)

    # 4. Manual Eraser (글자 입히기 수동 지우개 rect)
    eraser_rgba = _build_manual_eraser_rgba(overlay_guidance, (h, w))
    if eraser_rgba is not None:
        layers.append(PSDLayer(name="Manual Eraser", rgba=eraser_rgba))
        base_for_text = composite_rgba_over_bgr(base_for_text, eraser_rgba)

    # 5. Text 레이어 (투명 RGBA 위에 번역 대사 렌더링)
    layout_summary: dict[str, Any] = {}
    if integrated_json_path and Path(integrated_json_path).is_file():
        resolved_font = Path(font_path) if font_path else rto.FONT_PATH
        text_rgba, layout_summary, restored_bgr = _render_text_layer_rgba(
            base_for_text,
            Path(integrated_json_path),
            regions_p,
            overlay_guidance,
            manual_guidance,
            resolved_font,
            source_font_scale=source_font_scale,
            body_font_pt=body_font_pt,
            original_bgr=orig_bgr,
            restore_state_path=Path(restore_state_path) if restore_state_path else None,
            font_set=font_set,
        )
        restored = np.any(restored_bgr != base_for_text, axis=2)
        if restored.any():
            restored_rgba = np.dstack([cv2.cvtColor(restored_bgr, cv2.COLOR_BGR2RGB), restored.astype(np.uint8) * 255])
            layers.append(PSDLayer(name="Original Restore", rgba=restored_rgba))
        if text_rgba is not None and np.any(text_rgba[:, :, 3] > 0):
            layers.append(PSDLayer(name="Text", rgba=text_rgba))

    written = write_psd(output_psd_path, layers)
    return written, layout_summary


# ---------------------------------------------------------------------------
# 포토샵 ExtendScript (`.jsx`) 네이티브 텍스트 레이어 생성기
# ---------------------------------------------------------------------------

def _hex_to_rgb_list(color_value: Any) -> list[int]:
    if isinstance(color_value, (list, tuple)) and len(color_value) >= 3:
        return [max(0, min(255, int(v))) for v in color_value[:3]]
    if isinstance(color_value, str):
        s = color_value.strip().lstrip("#")
        if len(s) == 6:
            try:
                return [int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)]
            except ValueError:
                pass
    return [0, 0, 0]


def build_photoshop_jsx(page_stem: str, layout_summary: dict[str, Any]) -> str:
    """overlay_layout 요약에서 포토샵 네이티브 텍스트 레이어 생성용 `.jsx` 스크립트를 만든다."""
    raw_regions = layout_summary.get("regions") if isinstance(layout_summary, dict) and isinstance(layout_summary.get("regions"), dict) else layout_summary
    items: list[dict[str, Any]] = []
    for key, entry in (raw_regions or {}).items():
        if not isinstance(entry, dict):
            continue
        draw = entry.get("draw") if isinstance(entry.get("draw"), dict) else {}
        lines = entry.get("lines") or []
        if lines and isinstance(lines[0], dict):
            text = "\r".join(str(line.get("text", "")) for line in lines if str(line.get("text", "")))
        elif lines and isinstance(lines[0], str):
            text = "\r".join(str(line) for line in lines if str(line))
        else:
            text = str(entry.get("text_layout") or entry.get("text_source") or entry.get("text") or "").replace("\n", "\r")
        if not text.strip():
            continue
        rect = draw.get("inner_rect") or entry.get("inner_rect") or entry.get("bbox") or [0, 0, 100, 100]
        if not isinstance(rect, list) or len(rect) != 4:
            continue
        x, y, w, h = [float(v) for v in rect]
        font_size = max(8, int(round(float(draw.get("font_size") or entry.get("font_size") or 20))))
        line_height = max(10, int(round(float(draw.get("line_height") or entry.get("line_height") or round(font_size * 1.25)))))
        items.append({
            "name": f"R{entry.get('region_id', key)}",
            "text": text,
            "x": round(x, 1),
            "y": round(y, 1),
            "w": max(20.0, round(w, 1)),
            "h": max(20.0, round(h, 1)),
            "fontSize": font_size,
            "lineHeight": line_height,
            "align": str(draw.get("text_align") or entry.get("text_align") or "center"),
            "rotation": round(float(draw.get("rotation_deg") or entry.get("rotation_deg") or 0.0), 2),
            "color": _hex_to_rgb_list(entry.get("font_color")),
        })

    payload_json = json.dumps(items, ensure_ascii=False, indent=2)
    return f"""// Comic Translator — Photoshop 네이티브 텍스트 레이어 생성 스크립트 ({page_stem})
// 사용법: Photoshop에서 {page_stem}.psd를 연 뒤 [파일 > 스크립트 > 찾아보기]로 이 파일을 실행하세요.
#target photoshop

(function () {{
  if (!app.documents.length) {{
    alert("먼저 {page_stem}.psd 문서를 여세요.");
    return;
  }}
  var doc = app.activeDocument;
  var prevUnits = app.preferences.rulerUnits;
  app.preferences.rulerUnits = Units.PIXELS;

  var items = {payload_json};

  try {{
    // 기존 래스터 Text 레이어가 있으면 참고용으로 숨김 처리
    for (var i = 0; i < doc.artLayers.length; i++) {{
      if (doc.artLayers[i].name === "Text") {{
        doc.artLayers[i].visible = false;
      }}
    }}

    var group = doc.layerSets.add();
    group.name = "Editable Text";

    for (var idx = 0; idx < items.length; idx++) {{
      var it = items[idx];
      var layer = group.artLayers.add();
      layer.kind = LayerKind.TEXT;
      layer.name = it.name;

      var ti = layer.textItem;
      ti.kind = TextType.PARAGRAPHTEXT;
      ti.width = new UnitValue(it.w, "px");
      ti.height = new UnitValue(it.h, "px");
      ti.position = [new UnitValue(it.x, "px"), new UnitValue(it.y, "px")];
      ti.contents = it.text;
      ti.size = new UnitValue(it.fontSize, "px");
      ti.useAutoLeading = false;
      ti.leading = new UnitValue(it.lineHeight, "px");

      if (it.align === "left") ti.justification = Justification.LEFT;
      else if (it.align === "right") ti.justification = Justification.RIGHT;
      else ti.justification = Justification.CENTER;

      var c = new SolidColor();
      c.rgb.red = it.color[0];
      c.rgb.green = it.color[1];
      c.rgb.blue = it.color[2];
      ti.color = c;

      if (Math.abs(it.rotation) > 0.1) {{
        layer.rotate(it.rotation, AnchorPosition.MIDDLECENTER);
      }}
    }}
    alert("Editable Text 레이어 " + items.length + "개를 생성했습니다.");
  }} finally {{
    app.preferences.rulerUnits = prevUnits;
  }}
}})();
"""


PSD_EXPORT_README = """Comic Translator — PSD 레이어 내보내기 안내

1. 폴더 구성
   - psd/     : 페이지별 비파괴 멀티레이어 PSD (Photoshop · Clip Studio Paint · GIMP 호환)
   - scripts/ : Photoshop에서 편집 가능한 네이티브 텍스트 레이어를 생성하는 ExtendScript(.jsx)

2. PSD 레이어 구성 (아래 → 위)
   - Original      : 원본 이미지 (무손상)
   - Cleaning      : 자동 말풍선 흰칠 + 텍스트 지우기 (투명 배경)
   - AI Retouch    : 확정한 AI 글자 지우기·배경 복원 패치 (해당 페이지)
   - Manual Eraser : 글자 입히기 수동 지우개 (해당 페이지)
   - Original Restore : 원본 글자를 그대로 둔 자리 (해당 페이지)
   - Text          : 렌더링된 번역 대사 (투명 배경)

3. Photoshop에서 대사를 텍스트 레이어로 직접 수정하고 싶을 때
   - psd/{페이지}.psd 파일을 Photoshop에서 엽니다.
   - [파일 > 스크립트 > 찾아보기]에서 scripts/{페이지}_text_layers.jsx를 선택해 실행합니다.
   - 기존 래스터 Text 레이어가 자동으로 숨겨지고 편집 가능한 Editable Text 레이어 그룹이 생성됩니다.
"""
