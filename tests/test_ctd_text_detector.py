"""로컬 CTD ONNX 텍스트 검출기·SHA-256 다운로드·극성 보정·파이프라인 연동 테스트."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from pipeline import ctd_text_detector as ctd
from pipeline import pipeline_runner as runner
from pipeline.bubble_text_filters import is_textless_detector_group
from pipeline.page_crop import crop_page_artifacts, split_page_artifacts
from pipeline.page_renumber import renumber_session_pages
from pipeline.text_style_metrics import compute_text_group_style


class _FakeResp:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def raise_for_status(self) -> None:
        return None

    def iter_content(self, chunk_size: int = 1024):
        for i in range(0, len(self._payload), chunk_size):
            yield self._payload[i : i + chunk_size]


def test_ensure_ctd_model_downloads_and_verifies_sha256(tmp_path, monkeypatch):
    payload = b"fake-onnx-model-bytes-1234567890"
    digest = hashlib.sha256(payload).hexdigest()
    target = tmp_path / "models" / "comictextdetector.pt.onnx"
    calls = []

    def fake_get(url, stream=True, timeout=None):
        calls.append(url)
        return _FakeResp(payload)

    monkeypatch.setattr(ctd.requests, "get", fake_get)
    resolved = ctd.ensure_ctd_model(target, url="https://example.invalid/ctd.onnx", expected_sha256=digest)

    assert resolved == target
    assert target.read_bytes() == payload
    assert len(calls) == 1

    # 이미 존재하는 파일은 재다운로드하지 않는다.
    resolved2 = ctd.ensure_ctd_model(target, url="https://example.invalid/ctd.onnx", expected_sha256=digest)
    assert resolved2 == target
    assert len(calls) == 1


def test_ensure_ctd_model_rejects_bad_sha256_and_cleans_temp(tmp_path, monkeypatch):
    payload = b"corrupted-onnx-bytes"
    target = tmp_path / "models" / "comictextdetector.pt.onnx"
    monkeypatch.setattr(ctd.requests, "get", lambda *a, **k: _FakeResp(payload))

    with pytest.raises(ValueError, match="SHA-256"):
        ctd.ensure_ctd_model(target, url="https://example.invalid/ctd.onnx", expected_sha256="0" * 64)

    assert not target.exists()
    assert list(target.parent.glob("*.part")) == []


def test_ctd_to_text_groups_produces_textless_schema():
    detection = {
        "image_size": (1000, 1500),
        "blocks": [
            {"bbox": [100, 100, 80, 220], "score": 0.91, "class_id": 1},
            {"bbox": [700, 120, 70, 200], "score": 0.95, "class_id": 1},
        ],
        "det_lines": [
            {"bbox": [740, 125, 28, 190], "score": 0.85},
            {"bbox": [704, 125, 28, 180], "score": 0.82},
        ],
    }

    groups = ctd.ctd_to_text_groups(detection)

    assert len(groups) == 2
    # 오른쪽 블록이 TG1이 된다.
    assert groups[0]["text_group_id"] == 1
    assert groups[0]["tight_rect"] == [700, 120, 70, 200]
    assert groups[0]["text"] == ""
    assert groups[0]["detector"] == "ctd_onnx"
    assert is_textless_detector_group(groups[0]) is True
    assert len(groups[0]["lines"]) == 2
    assert groups[0]["lines"][0]["bbox"][0] > groups[0]["lines"][1]["bbox"][0]
    # 매칭되는 det_line이 없는 블록은 블록 자체를 단일 라인으로 사용한다.
    assert len(groups[1]["lines"]) == 1
    assert groups[1]["lines"][0]["bbox"] == [100, 100, 80, 220]


def test_text_style_metrics_textless_font_proxy_and_dark_bg_polarity():
    # 검은 배경(15) 위 흰 세로 글씨 획(245)을 그린다.
    img = np.full((400, 300, 3), 15, dtype=np.uint8)
    for gy in range(85, 280, 32):
        cv2.rectangle(img, (124, gy), (144, gy + 18), (245, 245, 245), -1)

    group = {
        "text_group_id": 1,
        "orientation": "vertical",
        "text": "",
        "detector": "ctd_onnx",
        "tight_rect": [120, 80, 30, 210],
        "lines": [
            {
                "text_line_id": 1,
                "text": "",
                "bbox": [120, 80, 30, 210],
                "fragments": [{"text_fragment_id": 1, "text": "", "bbox": [120, 80, 30, 210]}],
            }
        ],
    }

    style = compute_text_group_style(img, group)

    # 라인 짧은 변 폭(30px)을 글자 크기로, 종횡비(210/30=7)를 글자 수로 추정한다.
    assert style["font_proxy"] == pytest.approx(30.0)
    assert style["char_count"] == 7
    assert style["kana_kanji_count"] == 7
    # 극성 보정으로 검은 배경 전체가 잉크로 잡히지 않아야 한다(이전에는 0.7 이상 폭주).
    assert 0.10 <= style["dark_density"] <= 0.55


def test_pipeline_runner_defaults_to_ctd_and_allows_cloud_vision(tmp_path, monkeypatch):
    monkeypatch.delenv("TEXT_DETECTOR", raising=False)
    assert runner.resolve_text_detector() == "ctd"
    assert runner.resolve_text_detector("cloud_vision") == "cloud_vision"

    source = tmp_path / "00001.png"
    Image.new("RGB", (120, 180), "white").save(source)
    work = tmp_path / "work"
    calls: list[list[str]] = []

    def fake_step(cmd, *args, **kwargs):
        calls.append(cmd)
        if "pipeline.ctd_text_detector" in cmd:
            out_idx = cmd.index(str(work / "json" / "00001_text_groups.json"))
            Path(cmd[out_idx]).write_text("[]", encoding="utf-8")
        elif "cloud_vision_api.py" in " ".join(cmd):
            Path(cmd[-1]).write_text("[]", encoding="utf-8")
        elif "pipeline.text_group_builder_v2" in cmd:
            Path(cmd[4]).write_text("[]", encoding="utf-8")

    monkeypatch.setattr(runner, "_run_step", fake_step)

    ok, _log = runner.run_single_image(source, work, tmp_path / "final.jpg", stop_after="text_groups")
    assert ok
    assert len(calls) == 1
    assert "pipeline.ctd_text_detector" in calls[0]
    assert "--seg-mask-out" in calls[0]

    calls.clear()
    ok_cv, _log_cv = runner.run_single_image(
        source,
        tmp_path / "work_cv",
        tmp_path / "final_cv.jpg",
        stop_after="text_groups",
        text_detector="cloud_vision",
    )
    assert ok_cv
    assert len(calls) == 2
    assert "cloud_vision_api.py" in calls[0][1]
    assert "pipeline.text_group_builder_v2" in calls[1]


def test_ctd_seg_mask_follows_page_crop_split_and_renumber(tmp_path):
    session_dir = tmp_path / "sess"
    input_dir = session_dir / "input"
    ctd_dir = session_dir / "work" / "ctd_mask"
    input_dir.mkdir(parents=True)
    ctd_dir.mkdir(parents=True)

    img_path = input_dir / "p01.png"
    Image.new("RGB", (200, 100), "white").save(img_path)
    seg = np.zeros((100, 200), dtype=np.uint8)
    seg[20:40, 30:60] = 255
    seg[20:40, 140:170] = 255
    cv2.imwrite(str(ctd_dir / "p01_ctd_seg.png"), seg)

    # 1) 분할: 우/좌 2장으로 ctd_seg도 함께 분할
    children, _orig_size = split_page_artifacts(
        session_base=session_dir,
        input_path=img_path,
        stem="p01",
        split_x=100,
        crop_rect=None,
        preserve_work=True,
        crop_cv_fn=lambda rows, rect, size: rows,
    )
    assert len(children) == 2
    first_path = Path(children[0]["path"])
    second_path = Path(children[1]["path"])
    first_id = first_path.stem
    second_id = second_path.stem
    assert (ctd_dir / f"{first_id}_ctd_seg.png").is_file()
    assert (ctd_dir / f"{second_id}_ctd_seg.png").is_file()
    assert cv2.imread(str(ctd_dir / f"{first_id}_ctd_seg.png"), cv2.IMREAD_GRAYSCALE).shape == (100, 100)

    # 2) 크롭: 단일 페이지 크롭 시 ctd_seg 크기도 함께 조정
    crop_page_artifacts(
        session_base=session_dir,
        input_path=first_path,
        stem=first_id,
        crop_rect=[10, 10, 80, 70],
        crop_cv_fn=lambda rows, rect, size: rows,
    )
    assert cv2.imread(str(ctd_dir / f"{first_id}_ctd_seg.png"), cv2.IMREAD_GRAYSCALE).shape == (70, 80)

    # 3) 순번 정리: work/ctd_mask 파일도 00001/00002로 함께 리네이밍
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
    assert (ctd_dir / "00001_ctd_seg.png").is_file()
    assert (ctd_dir / "00002_ctd_seg.png").is_file()
