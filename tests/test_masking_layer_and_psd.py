"""비파괴 마스킹 레이어(RGBA) 및 멀티레이어 PSD + 포토샵 .jsx 내보내기 테스트."""
from __future__ import annotations

import json
import struct
import zipfile
from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

import app
from pipeline.masking_layer import (
    build_cleaning_layer_rgba,
    cleaning_layer_path_for_masked,
    composite_rgba_over_bgr,
    extract_cleaning_layer_from_diff,
    load_rgba_png,
    save_rgba_png_atomic,
)
from pipeline.page_crop import crop_page_artifacts, split_page_artifacts
from pipeline.page_renumber import renumber_session_pages
from pipeline.psd_exporter import (
    PSDLayer,
    build_page_psd,
    build_photoshop_jsx,
    write_psd,
)


def _unpack_packbits(data: bytes, expected_len: int) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n and len(out) < expected_len:
        header = data[i]
        i += 1
        if header <= 127:
            count = header + 1
            out.extend(data[i : i + count])
            i += count
        elif header != 128:
            count = 257 - header
            out.extend(bytes([data[i]]) * count)
            i += 1
    return bytes(out)


def _parse_psd_layer_names_and_rects(psd_bytes: bytes) -> list[dict]:
    assert psd_bytes[:4] == b"8BPS"
    version, _reserved, channels, height, width, depth, mode = struct.unpack(">H6sHIIHH", psd_bytes[4:26])
    assert (version, channels, depth, mode) == (1, 3, 8, 3)

    pos = 26
    color_len = struct.unpack(">I", psd_bytes[pos : pos + 4])[0]
    pos += 4 + color_len
    res_len = struct.unpack(">I", psd_bytes[pos : pos + 4])[0]
    pos += 4 + res_len
    lm_len = struct.unpack(">I", psd_bytes[pos : pos + 4])[0]
    pos += 4
    lm_end = pos + lm_len

    layer_info_len = struct.unpack(">I", psd_bytes[pos : pos + 4])[0]
    pos += 4
    layer_count = abs(struct.unpack(">h", psd_bytes[pos : pos + 2])[0])
    pos += 2

    parsed = []
    for _ in range(layer_count):
        top, left, bottom, right = struct.unpack(">iiii", psd_bytes[pos : pos + 4 * 4])
        pos += 16
        ch_count = struct.unpack(">H", psd_bytes[pos : pos + 2])[0]
        pos += 2
        ch_infos = []
        for _ in range(ch_count):
            cid, clen = struct.unpack(">hI", psd_bytes[pos : pos + 6])
            pos += 6
            ch_infos.append((cid, clen))
        sig = psd_bytes[pos : pos + 4]
        assert sig == b"8BIM"
        pos += 4 + 4  # sig + blend
        opacity, _clip, flags, _filler = struct.unpack(">BBBB", psd_bytes[pos : pos + 4])
        pos += 4
        extra_len = struct.unpack(">I", psd_bytes[pos : pos + 4])[0]
        pos += 4
        extra = psd_bytes[pos : pos + extra_len]
        pos += extra_len

        epos = 0
        mask_len = struct.unpack(">I", extra[epos : epos + 4])[0]
        epos += 4 + mask_len
        blend_len = struct.unpack(">I", extra[epos : epos + 4])[0]
        epos += 4 + blend_len
        name_len = extra[epos]
        ascii_name = extra[epos + 1 : epos + 1 + name_len].decode("ascii")
        pad_len = ((1 + name_len + 3) // 4) * 4
        epos += pad_len
        unicode_name = ascii_name
        if extra[epos : epos + 8] == b"8BIMluni":
            char_cnt = struct.unpack(">I", extra[epos + 12 : epos + 16])[0]
            unicode_name = extra[epos + 16 : epos + 16 + char_cnt * 2].decode("utf-16-be")

        parsed.append({
            "name": unicode_name,
            "rect": (top, left, bottom, right),
            "channels": ch_infos,
            "opacity": opacity,
            "visible": not bool(flags & 0x02),
            "canvas": (width, height),
        })

    # 채널 데이터 길이가 layer_info 끝을 넘지 않는지 확인
    total_ch_bytes = sum(clen for item in parsed for _cid, clen in item["channels"])
    assert pos + total_ch_bytes <= lm_end
    return parsed


def test_cleaning_layer_roundtrip_and_diff_fallback(tmp_path):
    orig = np.full((120, 100, 3), 40, dtype=np.uint8)
    orig[20:40, 20:40] = (10, 20, 200)
    masked = orig.copy()
    masked[50:80, 30:70] = (255, 255, 255)
    explicit = np.zeros((120, 100), dtype=np.uint8)
    explicit[50:80, 30:70] = 255

    rgba = build_cleaning_layer_rgba(orig, masked, explicit_mask=explicit)
    assert rgba.shape == (120, 100, 4)
    assert int(rgba[60, 40, 3]) == 255
    assert int(rgba[10, 10, 3]) == 0

    recomposed = composite_rgba_over_bgr(orig, rgba)
    assert np.array_equal(recomposed, masked)

    # PNG 저장/로드 원자성 및 경로 규칙 확인
    layer_path = cleaning_layer_path_for_masked(tmp_path / "00001_masked.jpg")
    assert layer_path.name == "00001_cleaning_layer.png"
    save_rgba_png_atomic(layer_path, rgba)
    loaded = load_rgba_png(layer_path)
    assert loaded is not None and np.array_equal(loaded, rgba)

    # 구버전 프로젝트 diff 폴백 복원 확인
    fallback_rgba = extract_cleaning_layer_from_diff(orig, masked)
    assert int(fallback_rgba[65, 50, 3]) == 255
    assert int(fallback_rgba[10, 10, 3]) == 0


def test_write_psd_valid_structure_and_pillow_readable(tmp_path):
    h, w = 80, 100
    orig = np.zeros((h, w, 4), dtype=np.uint8)
    orig[:, :, :3] = (220, 220, 220)
    orig[:, :, 3] = 255

    cleaning = np.zeros((h, w, 4), dtype=np.uint8)
    cleaning[15:45, 20:60] = (255, 255, 255, 255)

    text_layer = np.zeros((h, w, 4), dtype=np.uint8)
    text_layer[25:35, 30:50] = (10, 10, 10, 255)

    psd_path = write_psd(
        tmp_path / "sample.psd",
        [
            PSDLayer(name="Original", rgba=orig),
            PSDLayer(name="Cleaning", rgba=cleaning),
            PSDLayer(name="텍스트 레이어", rgba=text_layer),
        ],
    )
    raw = psd_path.read_bytes()
    layers = _parse_psd_layer_names_and_rects(raw)
    assert [layer["name"] for layer in layers] == ["Original", "Cleaning", "텍스트 레이어"]
    assert layers[0]["rect"] == (0, 0, h, w)
    assert layers[1]["rect"] == (15, 20, 45, 60)
    assert layers[2]["rect"] == (25, 30, 35, 50)

    # Pillow가 PSD 합성 이미지를 정상 로드하는지 확인
    with Image.open(psd_path) as opened:
        assert opened.size == (w, h)
        rgb = np.array(opened.convert("RGB"))
        assert tuple(int(v) for v in rgb[5, 5]) == (220, 220, 220)
        assert tuple(int(v) for v in rgb[20, 25]) == (255, 255, 255)
        assert tuple(int(v) for v in rgb[30, 40]) == (10, 10, 10)


def test_build_page_psd_with_all_layers_and_jsx(tmp_path):
    orig_path = tmp_path / "00001.png"
    orig_bgr = np.full((300, 220, 3), 235, dtype=np.uint8)
    cv2.rectangle(orig_bgr, (20, 20), (200, 280), (40, 40, 40), 2)
    cv2.imwrite(str(orig_path), orig_bgr)

    # Cleaning RGBA
    masked_bgr = orig_bgr.copy()
    masked_bgr[50:160, 40:180] = (255, 255, 255)
    cleaning_path = tmp_path / "00001_cleaning_layer.png"
    save_rgba_png_atomic(cleaning_path, build_cleaning_layer_rgba(orig_bgr, masked_bgr))

    # AI Retouch 패치 1건
    restore_dir = tmp_path / "restore" / "00001"
    restore_dir.mkdir(parents=True)
    patch_bgr = np.full((40, 50, 3), 200, dtype=np.uint8)
    patch_mask = np.full((40, 50), 255, dtype=np.uint8)
    cv2.imwrite(str(restore_dir / "p1.png"), patch_bgr)
    cv2.imwrite(str(restore_dir / "m1.png"), patch_mask)
    restore_state = restore_dir / "state.json"
    restore_state.write_text(
        json.dumps({
            "patches": [{"id": "p1", "rect": [60, 190, 50, 40], "patch_png": "p1.png", "mask_png": "m1.png", "engine": "lama"}],
        }),
        encoding="utf-8",
    )

    # Overlay guidance (수동 지우개 rect 1건)
    overlay_guidance_path = tmp_path / "00001_overlay_guidance.json"
    overlay_guidance_path.write_text(
        json.dumps({"eraser_rects": [[15, 240, 30, 20]]}),
        encoding="utf-8",
    )

    # Integrated JSON + Regions JSON (번역 대사 1건)
    regions_path = tmp_path / "00001_regions.json"
    regions_path.write_text(
        json.dumps({
            "regions": [{
                "region_id": 1,
                "type": "bubble",
                "processing_basis": "boundary_based",
                "anchor_ids": [1],
                "bubble_rect": [45, 55, 130, 100],
                "safe_rect": [50, 60, 120, 90],
            }]
        }),
        encoding="utf-8",
    )
    integrated_path = tmp_path / "00001_integrated.json"
    integrated_path.write_text(
        json.dumps({
            "clusters": [{
                "sentence_id": 1,
                "source_region_id": 1,
                "anchor_ids": [1],
                "matched_cluster": [1],
                "text": "テスト",
                "text_translated": "안녕하세요 테스트 대사입니다",
                "location": "in_bubble",
            }]
        }),
        encoding="utf-8",
    )

    psd_path, layout_summary = build_page_psd(
        original_image_path=orig_path,
        output_psd_path=tmp_path / "out.psd",
        cleaning_layer_path=cleaning_path,
        restore_state_path=restore_state,
        integrated_json_path=integrated_path,
        regions_json_path=regions_path,
        overlay_guidance_path=overlay_guidance_path,
    )

    layers = _parse_psd_layer_names_and_rects(psd_path.read_bytes())
    assert [layer["name"] for layer in layers] == [
        "Original",
        "Cleaning",
        "AI Retouch",
        "Manual Eraser",
        "Text",
    ]
    assert layout_summary
    jsx = build_photoshop_jsx("00001", layout_summary)
    assert "#target photoshop" in jsx
    assert "Editable Text" in jsx
    assert "안녕하세요" in jsx


def test_api_export_page_psd_and_session_psd_zip(tmp_path, monkeypatch):
    session_id = "psd_api_test"
    monkeypatch.setattr(app, "SESSION_ROOT", tmp_path / "sessions")
    monkeypatch.setattr(app, "CV_CACHE_DIR", tmp_path / "cv_cache")
    monkeypatch.setattr(app, "ANALYSIS_CACHE_DIR", tmp_path / "analysis_cache")
    monkeypatch.setattr(app, "export_directory", lambda: tmp_path / "exports")

    session_dir = tmp_path / "sessions" / session_id
    input_path = session_dir / "input" / "00001.png"
    masked_dir = session_dir / "work" / "masked"
    json_dir = session_dir / "work" / "json"
    input_path.parent.mkdir(parents=True)
    masked_dir.mkdir(parents=True)
    json_dir.mkdir(parents=True)

    orig = np.full((180, 140, 3), 230, dtype=np.uint8)
    cv2.imwrite(str(input_path), orig)
    masked = orig.copy()
    masked[30:110, 20:120] = (255, 255, 255)
    cv2.imwrite(str(masked_dir / "00001_masked.jpg"), masked)
    save_rgba_png_atomic(
        masked_dir / "00001_cleaning_layer.png",
        build_cleaning_layer_rgba(orig, masked),
    )
    (json_dir / "00001_regions.json").write_text(
        json.dumps({"regions": [{"region_id": 1, "type": "bubble", "anchor_ids": [1], "bubble_rect": [20, 30, 100, 80]}]}),
        encoding="utf-8",
    )
    (json_dir / "00001_integrated.json").write_text(
        json.dumps({"clusters": [{"sentence_id": 1, "source_region_id": 1, "anchor_ids": [1], "matched_cluster": [1], "text": "はい", "text_translated": "네!", "location": "in_bubble"}]}),
        encoding="utf-8",
    )

    session = app.ensure_session(session_id)
    session["project_name"] = "PSD테스트"
    session["images"] = [{
        "id": "00001",
        "name": "00001.png",
        "input_path": str(input_path),
        "image_sha256": app.file_sha256(input_path),
    }]
    app.save_session(session)

    client = TestClient(app.create_app())
    r_single = client.get(f"/api/session/{session_id}/page/00001/psd")
    assert r_single.status_code == 200
    assert r_single.content[:4] == b"8BPS"
    parsed = _parse_psd_layer_names_and_rects(r_single.content)
    assert [layer["name"] for layer in parsed] == ["Original", "Cleaning", "Text"]

    r_zip = client.get(f"/api/session/{session_id}/export-psd")
    assert r_zip.status_code == 200
    zip_file = tmp_path / "downloaded_psd.zip"
    zip_file.write_bytes(r_zip.content)
    with zipfile.ZipFile(zip_file, "r") as zf:
        names = set(zf.namelist())
        assert "README_PSD.txt" in names
        assert "psd/00001.psd" in names
        assert "scripts/00001_text_layers.jsx" in names
        assert zf.read("psd/00001.psd")[:4] == b"8BPS"


def test_cleaning_layer_png_follows_crop_split_and_renumber(tmp_path):
    session_dir = tmp_path / "sess"
    input_dir = session_dir / "input"
    masked_dir = session_dir / "work" / "masked"
    input_dir.mkdir(parents=True)
    masked_dir.mkdir(parents=True)

    img_path = input_dir / "p01.png"
    Image.new("RGB", (200, 100), "white").save(img_path)
    rgba = np.zeros((100, 200, 4), dtype=np.uint8)
    rgba[20:40, 120:160] = (255, 255, 255, 255)
    save_rgba_png_atomic(masked_dir / "p01_cleaning_layer.png", rgba)

    children, _ = split_page_artifacts(
        session_base=session_dir,
        input_path=img_path,
        stem="p01",
        split_x=100,
        crop_rect=None,
        preserve_work=True,
        crop_cv_fn=lambda rows, rect, size: rows,
    )
    first_path = Path(children[0]["path"])
    second_path = Path(children[1]["path"])
    first_id, second_id = first_path.stem, second_path.stem

    loaded_r = load_rgba_png(masked_dir / f"{first_id}_cleaning_layer.png")
    assert loaded_r is not None and loaded_r.shape == (100, 100, 4)
    assert int(loaded_r[30, 30, 3]) == 255  # x=130 -> right half local x=30

    crop_page_artifacts(
        session_base=session_dir,
        input_path=first_path,
        stem=first_id,
        crop_rect=[10, 10, 80, 70],
        crop_cv_fn=lambda rows, rect, size: rows,
    )
    cropped = load_rgba_png(masked_dir / f"{first_id}_cleaning_layer.png")
    assert cropped is not None and cropped.shape == (70, 80, 4)

    session_data = {
        "session_id": "sess",
        "images": [
            {"id": first_id, "name": first_path.name, "input_path": str(first_path)},
            {"id": second_id, "name": second_path.name, "input_path": str(second_path)},
        ],
    }
    (session_dir / "project.json").write_text(json.dumps(session_data), encoding="utf-8")
    renumber_session_pages(
        session_base=session_dir,
        session_data=session_data,
        images=session_data["images"],
        sort_fn=lambda imgs: imgs,
        save_fn=lambda d: None,
    )
    assert (masked_dir / "00001_cleaning_layer.png").is_file()
    assert (masked_dir / "00002_cleaning_layer.png").is_file()


def test_page_psd_restores_deleted_box_and_uses_project_font_size(tmp_path):
    orig = np.full((1920, 1350, 3), 235, dtype=np.uint8)
    cv2.putText(orig, "ABC", (150, 300), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 0), 8)
    masked = orig.copy()
    masked[100:500, 100:500] = 255
    masked[700:1100, 100:500] = 255
    cv2.imwrite(str(tmp_path / "p.png"), orig)
    cv2.imwrite(str(tmp_path / "p_masked.png"), masked)
    rects = {1: [100, 100, 400, 400], 2: [100, 700, 400, 400]}
    groups = [{"text_group_id": i, "orientation": "vertical", "lines": [{"bbox": [r[0] + 60, r[1] + 60, 30, 200]}, {"bbox": [r[0] + 120, r[1] + 60, 30, 200]}]} for i, r in rects.items()]
    (tmp_path / "groups.json").write_text(json.dumps(groups), encoding="utf-8")
    (tmp_path / "p_regions.json").write_text(json.dumps({"clusters": "groups.json", "regions": [
        {"region_id": i, "type": "bubble", "processing_basis": "boundary_based", "anchor_ids": [i], "bubble_rect": r, "safe_text_rect": r}
        for i, r in rects.items()]}), encoding="utf-8")
    (tmp_path / "p_integrated.json").write_text(json.dumps({"clusters": [
        {"sentence_id": i, "source_region_id": i, "matched_cluster": [i], "text": "x", "text_translated": "좋은 아침이야", "location": "in_bubble",
         "matched_cluster_details": [{"bounding_rect": r, "lines": [{"bbox": r}]}]}
        for i, r in rects.items()]}), encoding="utf-8")
    (tmp_path / "p_overlay.json").write_text(json.dumps({"regions": {"1": {"restore_original": True}}}), encoding="utf-8")

    def export(**kwargs):
        path, summary = build_page_psd(
            original_image_path=tmp_path / "p.png", output_psd_path=tmp_path / "p.psd", masked_image_path=tmp_path / "p_masked.png",
            integrated_json_path=tmp_path / "p_integrated.json", regions_json_path=tmp_path / "p_regions.json",
            overlay_guidance_path=tmp_path / "p_overlay.json", **kwargs)
        regions = summary["regions"]
        regions = list(regions.values()) if isinstance(regions, dict) else regions
        return [layer["name"] for layer in _parse_psd_layer_names_and_rects(path.read_bytes())], [r["font_size"] for r in regions]

    names, sizes = export()
    assert names == ["Original", "Cleaning", "Original Restore", "Text"]
    assert sizes == [33]  # 삭제한 박스는 글자 레이어에서 빠지고, 남은 박스는 원본 30px의 1.1배다
    assert export(body_font_pt=36)[1] == [36]
