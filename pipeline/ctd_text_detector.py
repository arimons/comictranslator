#!/usr/bin/env python3
"""로컬 만화 텍스트 검출기 (comic-text-detector ONNX).

Cloud Vision API 없이 로컬 ONNX 추론만으로 Step 1-2 산출물(`*_text_groups.json`)과
픽셀 단위 글자 획 세그멘테이션 마스크(`*_ctd_seg.png`)를 생성한다.
최초 실행 시 모델이 없으면 공식 GitHub Release에서 내려받고 SHA-256을 검증한다.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from pipeline.bubble_text_filters import is_textless_detector_group  # noqa: E402, F401
from pipeline.manual_guidance import write_json  # noqa: E402
from pipeline.paths import CTD_MODEL_PATH  # noqa: E402

logger = logging.getLogger(__name__)

DETECTOR_TAG = "ctd_onnx"
CTD_MODEL_URL = (
    "https://github.com/zyddnys/manga-image-translator/releases/download/"
    "beta-0.3/comictextdetector.pt.onnx"
)
CTD_MODEL_SHA256 = "1a86ace74961413cbd650002e7bb4dcec4980ffa21b2f19b86933372071d718f"
DEFAULT_CONF_THRESH = 0.35
DEFAULT_NMS_IOU = 0.35
DEFAULT_DET_THRESH = 0.50

_DOWNLOAD_LOCK = threading.Lock()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_ctd_model(
    model_path: Path | None = None,
    *,
    url: str = CTD_MODEL_URL,
    expected_sha256: str = CTD_MODEL_SHA256,
    verify_existing: bool = False,
) -> Path:
    """CTD ONNX 모델이 로컬에 있으면 반환하고, 없으면 다운로드 후 SHA-256을 검증한다."""
    target = Path(model_path or os.environ.get("CTD_MODEL_PATH") or CTD_MODEL_PATH).expanduser()
    if target.is_file() and target.stat().st_size > 0:
        if not verify_existing or sha256_file(target) == expected_sha256:
            return target
        logger.warning("⚠️ CTD 모델 해시 불일치, 다시 내려받습니다: %s", target)

    with _DOWNLOAD_LOCK:
        if target.is_file() and target.stat().st_size > 0:
            if not verify_existing or sha256_file(target) == expected_sha256:
                return target
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.part")
        logger.info("⬇️ comic-text-detector ONNX 모델 다운로드 중... (%s)", url)
        h = hashlib.sha256()
        try:
            with requests.get(url, stream=True, timeout=(15, 300)) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as out:
                    for chunk in resp.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            out.write(chunk)
                            h.update(chunk)
            actual = h.hexdigest()
            if expected_sha256 and actual != expected_sha256:
                raise ValueError(
                    f"CTD 모델 SHA-256 불일치: expected={expected_sha256}, actual={actual}"
                )
            os.replace(tmp, target)
            logger.info("✅ CTD 모델 저장 및 SHA-256 검증 완료: %s", target)
            return target
        finally:
            tmp.unlink(missing_ok=True)


def _clamp_rect(x1: float, y1: float, x2: float, y2: float, w: int, h: int) -> list[int]:
    ix1 = max(0, min(w - 1, int(round(x1))))
    iy1 = max(0, min(h - 1, int(round(y1))))
    ix2 = max(ix1 + 1, min(w, int(round(x2))))
    iy2 = max(iy1 + 1, min(h, int(round(y2))))
    return [ix1, iy1, ix2 - ix1, iy2 - iy1]


def _rect_intersection(a: list[int], b: list[int]) -> int:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
    return max(0, ix2 - ix1) * max(0, iy2 - iy1)


def _unclip_polygon(pts: np.ndarray, unclip_ratio: float = 1.5) -> np.ndarray | None:
    import pyclipper
    from shapely.geometry import Polygon

    poly = Polygon(pts)
    if not poly.is_valid or poly.area <= 1.0 or poly.length <= 1.0:
        return None
    distance = poly.area * unclip_ratio / poly.length
    offset = pyclipper.PyclipperOffset()
    offset.AddPath(pts.astype(np.int32).tolist(), pyclipper.JT_ROUND, pyclipper.ET_CLOSEDPOLYGON)
    expanded = offset.Execute(distance)
    if not expanded:
        return None
    largest = max(expanded, key=lambda p: cv2.contourArea(np.array(p, dtype=np.int32)))
    return np.array(largest, dtype=np.float32)


def _extract_det_lines(
    prob_map: np.ndarray,
    scale: float,
    orig_w: int,
    orig_h: int,
    nw: int,
    nh: int,
    bin_thresh: float = 0.3,
    box_thresh: float = DEFAULT_DET_THRESH,
    unclip_ratio: float = 1.5,
) -> list[dict[str, Any]]:
    valid = prob_map[:nh, :nw]
    bitmap = (valid > bin_thresh).astype(np.uint8)
    contours, _ = cv2.findContours(bitmap, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    lines: list[dict[str, Any]] = []
    for cnt in contours:
        if len(cnt) < 3:
            continue
        x, y, bw, bh = cv2.boundingRect(cnt)
        if min(bw, bh) < 3:
            continue
        mask = np.zeros((bh, bw), dtype=np.uint8)
        shifted = cnt - np.array([[[x, y]]])
        cv2.fillPoly(mask, [shifted], 1)
        score = float(cv2.mean(valid[y : y + bh, x : x + bw], mask=mask)[0])
        if score < box_thresh:
            continue
        pts = cnt.reshape(-1, 2).astype(np.float32)
        unclipped = _unclip_polygon(pts, unclip_ratio=unclip_ratio)
        if unclipped is None or len(unclipped) < 3:
            continue
        ux1, uy1 = unclipped[:, 0].min(), unclipped[:, 1].min()
        ux2, uy2 = unclipped[:, 0].max(), unclipped[:, 1].max()
        rect = _clamp_rect(ux1 / scale, uy1 / scale, ux2 / scale, uy2 / scale, orig_w, orig_h)
        if rect[2] < 6 or rect[3] < 6:
            continue
        lines.append({"bbox": rect, "score": score})
    return lines


class CTDTextDetector:
    """comic-text-detector ONNX 추론 래퍼."""

    def __init__(
        self,
        model_path: Path | None = None,
        *,
        input_size: int = 1024,
        providers: list[str] | None = None,
    ) -> None:
        import onnxruntime as ort

        resolved = ensure_ctd_model(model_path)
        self.model_path = resolved
        self.input_size = input_size
        self.session = ort.InferenceSession(
            str(resolved),
            providers=providers or ["CPUExecutionProvider"],
        )
        self.input_name = self.session.get_inputs()[0].name

    def detect(
        self,
        image_bgr: np.ndarray,
        *,
        conf_thresh: float = DEFAULT_CONF_THRESH,
        nms_iou: float = DEFAULT_NMS_IOU,
        det_thresh: float = DEFAULT_DET_THRESH,
    ) -> dict[str, Any]:
        orig_h, orig_w = image_bgr.shape[:2]
        r = min(self.input_size / orig_h, self.input_size / orig_w)
        nw, nh = int(round(orig_w * r)), int(round(orig_h * r))
        dw, dh = self.input_size - nw, self.input_size - nh
        resized = cv2.resize(image_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        padded = cv2.copyMakeBorder(
            resized, 0, dh, 0, dw, cv2.BORDER_CONSTANT, value=(114, 114, 114)
        )
        blob = cv2.cvtColor(padded, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = np.transpose(blob, (2, 0, 1))[None, ...]

        t0 = time.perf_counter()
        blk, seg, det = self.session.run(None, {self.input_name: blob})
        elapsed = time.perf_counter() - t0

        preds = blk[0]
        cls_scores = preds[:, 5:]
        cls_ids = cls_scores.argmax(axis=1)
        scores = preds[:, 4] * cls_scores.max(axis=1)
        keep = scores >= conf_thresh
        preds = preds[keep]
        scores = scores[keep]
        cls_ids = cls_ids[keep]

        blocks: list[dict[str, Any]] = []
        if len(preds) > 0:
            x1 = (preds[:, 0] - preds[:, 2] / 2.0) / r
            y1 = (preds[:, 1] - preds[:, 3] / 2.0) / r
            x2 = (preds[:, 0] + preds[:, 2] / 2.0) / r
            y2 = (preds[:, 1] + preds[:, 3] / 2.0) / r
            xywh = [
                [float(a), float(b), float(c - a), float(d - b)]
                for a, b, c, d in zip(x1, y1, x2, y2)
            ]
            idxs = cv2.dnn.NMSBoxes(xywh, scores.tolist(), conf_thresh, nms_iou)
            idxs_list = np.array(idxs).flatten().tolist() if len(idxs) else []
            for i in idxs_list:
                rect = _clamp_rect(x1[i], y1[i], x2[i], y2[i], orig_w, orig_h)
                if rect[2] < 8 or rect[3] < 8:
                    continue
                blocks.append({
                    "bbox": rect,
                    "score": float(scores[i]),
                    "class_id": int(cls_ids[i]),
                })

        det_lines = _extract_det_lines(
            det[0, 0],
            scale=r,
            orig_w=orig_w,
            orig_h=orig_h,
            nw=nw,
            nh=nh,
            box_thresh=det_thresh,
        )

        seg_valid = seg[0, 0, :nh, :nw]
        seg_mask = cv2.resize(
            (seg_valid > 0.5).astype(np.uint8) * 255,
            (orig_w, orig_h),
            interpolation=cv2.INTER_NEAREST,
        )

        return {
            "blocks": blocks,
            "det_lines": det_lines,
            "seg_mask": seg_mask,
            "elapsed_sec": elapsed,
            "image_size": (orig_w, orig_h),
        }


def ctd_to_text_groups(detection: dict[str, Any]) -> list[dict[str, Any]]:
    """CTD 추론 결과를 표준 text_group_v2 스키마 리스트로 변환한다.

    더미 문자열을 넣지 않고 `text: ""` + `detector: "ctd_onnx"`로 기록한다.
    """
    orig_w, orig_h = detection["image_size"]
    blocks = detection.get("blocks") or []
    det_lines = detection.get("det_lines") or []
    groups: list[dict[str, Any]] = []

    for blk in blocks:
        bx, by, bw, bh = blk["bbox"]
        matched_lines: list[dict[str, Any]] = []
        for line in det_lines:
            lx, ly, lw, lh = line["bbox"]
            inter = _rect_intersection(blk["bbox"], line["bbox"])
            line_area = max(1, lw * lh)
            lcx, lcy = lx + lw / 2.0, ly + lh / 2.0
            center_inside = bx <= lcx <= bx + bw and by <= lcy <= by + bh
            if center_inside or (inter / line_area) >= 0.40:
                matched_lines.append(line)

        is_vertical = blk.get("class_id") == 1 or bh >= bw * 1.1
        orientation = "vertical" if is_vertical else "horizontal"
        if matched_lines:
            if is_vertical:
                matched_lines.sort(key=lambda item: (-item["bbox"][0], item["bbox"][1]))
            else:
                matched_lines.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
            line_rects = [item["bbox"] for item in matched_lines]
        else:
            line_rects = [list(blk["bbox"])]

        lines_output = []
        for line_idx, rect in enumerate(line_rects, start=1):
            lines_output.append({
                "text_line_id": line_idx,
                "text": "",
                "bbox": list(rect),
                "fragments": [
                    {
                        "text_fragment_id": 1,
                        "text": "",
                        "bbox": list(rect),
                    }
                ],
            })

        tight_rect = list(blk["bbox"])
        pad = max(2, min(8, int(round(min(bw, bh) * 0.04))))
        fallback_rect = _clamp_rect(
            tight_rect[0] - pad,
            tight_rect[1] - pad,
            tight_rect[0] + tight_rect[2] + pad,
            tight_rect[1] + tight_rect[3] + pad,
            orig_w,
            orig_h,
        )
        groups.append({
            "text_group_id": 0,
            "cluster_id": 0,
            "orientation": orientation,
            "text": "",
            "lines": lines_output,
            "tight_rect": tight_rect,
            "fallback_rect": fallback_rect,
            "bounding_rect": tight_rect,
            "schema": "text_group_v2",
            "detector": DETECTOR_TAG,
            "detector_score": round(float(blk.get("score", 0.0)), 4),
            "detector_class": int(blk.get("class_id", 0)),
        })

    groups.sort(key=lambda g: (-g["tight_rect"][0], g["tight_rect"][1]))
    for idx, g in enumerate(groups, start=1):
        g["text_group_id"] = idx
        g["cluster_id"] = idx
    return groups


def _write_png_atomic(path: Path, mask: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp.png")
    try:
        ok = cv2.imwrite(str(tmp), mask)
        if not ok:
            raise OSError(f"마스크 PNG 저장 실패: {path}")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def run_ctd_detection(
    image_path: str | Path,
    output_tg_json: str | Path,
    *,
    seg_mask_path: str | Path | None = None,
    model_path: Path | None = None,
    conf_thresh: float = DEFAULT_CONF_THRESH,
) -> list[dict[str, Any]]:
    """이미지 1장에 대해 CTD ONNX 추론을 수행하고 text_groups.json(+ 선택 seg mask)을 저장한다."""
    img_path = Path(image_path)
    img = cv2.imread(str(img_path))
    if img is None:
        raise FileNotFoundError(f"이미지를 읽을 수 없습니다: {img_path}")

    detector = CTDTextDetector(model_path=model_path)
    detection = detector.detect(img, conf_thresh=conf_thresh)
    groups = ctd_to_text_groups(detection)

    out_json = Path(output_tg_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    write_json(out_json, groups)

    if seg_mask_path is not None:
        _write_png_atomic(Path(seg_mask_path), detection["seg_mask"])

    logger.info(
        "CTD 검출 완료: %s → TG %d개 (%.2fs)",
        img_path.name,
        len(groups),
        detection["elapsed_sec"],
    )
    return groups


def main() -> None:
    from pipeline.logging_setup import configure_logging

    configure_logging()
    parser = argparse.ArgumentParser(description="로컬 comic-text-detector ONNX → text_groups.json 생성")
    parser.add_argument("image_path", help="입력 이미지 경로")
    parser.add_argument("output_tg_json", help="출력 text_groups.json 경로")
    parser.add_argument("--seg-mask-out", default=None, help="CTD 세그멘테이션 마스크 PNG 출력 경로")
    parser.add_argument("--model", type=Path, default=None, help="ONNX 모델 경로 (미지정 시 캐시 자동 다운로드)")
    parser.add_argument("--conf", type=float, default=DEFAULT_CONF_THRESH, help="블록 검출 신뢰도 임계값")
    args = parser.parse_args()

    groups = run_ctd_detection(
        args.image_path,
        args.output_tg_json,
        seg_mask_path=args.seg_mask_out,
        model_path=args.model,
        conf_thresh=args.conf,
    )
    print(f"✅ 로컬 텍스트 검출(CTD) 완료: {len(groups)}개 TG → {args.output_tg_json}")


if __name__ == "__main__":
    main()
