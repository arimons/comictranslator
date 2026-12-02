#!/usr/bin/env python3
"""comic-text-detector ONNX → text_groups.json → Step 3(dialogue_extractor) 검증 스크립트.

Cloud Vision 없이 로컬 ONNX 검출기만으로 TG를 생성하고 기존 Step 3 파이프라인에
바로 태웠을 때의 결과를 기존 Cloud Vision 기반 프로젝트 결과와 1:1 비교한다.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import onnxruntime as ort
import pyclipper
from shapely.geometry import Polygon

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = Path.home() / "ComicTranslator/cache/models/ctd/comictextdetector.pt.onnx"
DEFAULT_PROJECT = Path.home() / "ComicTranslator/projects/20261130_212055"
DEFAULT_OUT_DIR = REPO_ROOT / "proof/ctd_test"
PLACEHOLDER_TEXT = "仮文"


def _clamp_rect(x1: float, y1: float, x2: float, y2: float, w: int, h: int) -> list[int]:
    ix1 = max(0, min(w - 1, int(round(x1))))
    iy1 = max(0, min(h - 1, int(round(y1))))
    ix2 = max(ix1 + 1, min(w, int(round(x2))))
    iy2 = max(iy1 + 1, min(h, int(round(y2))))
    return [ix1, iy1, ix2 - ix1, iy2 - iy1]


def _rect_iou(a: list[int], b: list[int]) -> float:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ax2, ay2 = ax1 + aw, ay1 + ah
    bx2, by2 = bx1 + bw, by1 + bh
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / max(1, union)


def _rect_intersection(a: list[int], b: list[int]) -> int:
    ax1, ay1, aw, ah = a
    bx1, by1, bw, bh = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax1 + aw, bx1 + bw), min(ay1 + ah, by1 + bh)
    return max(0, ix2 - ix1) * max(0, iy2 - iy1)


def _unclip_polygon(pts: np.ndarray, unclip_ratio: float = 1.5) -> np.ndarray | None:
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
    box_thresh: float = 0.5,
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


class CTDDetector:
    def __init__(self, model_path: Path, input_size: int = 1024, provider: str = "cpu") -> None:
        self.input_size = input_size
        providers = (
            ["CoreMLExecutionProvider", "CPUExecutionProvider"]
            if provider == "coreml"
            else ["CPUExecutionProvider"]
        )
        self.session = ort.InferenceSession(str(model_path), providers=providers)
        self.input_name = self.session.get_inputs()[0].name

    def detect(
        self,
        image_bgr: np.ndarray,
        conf_thresh: float = 0.35,
        nms_iou: float = 0.35,
        det_thresh: float = 0.5,
    ) -> dict[str, Any]:
        orig_h, orig_w = image_bgr.shape[:2]
        r = min(self.input_size / orig_h, self.input_size / orig_w)
        nw, nh = int(round(orig_w * r)), int(round(orig_h * r))
        dw, dh = self.input_size - nw, self.input_size - nh
        resized = cv2.resize(image_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        padded = cv2.copyMakeBorder(resized, 0, dh, 0, dw, cv2.BORDER_CONSTANT, value=(114, 114, 114))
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
            xywh = [[float(a), float(b), float(c - a), float(d - b)] for a, b, c, d in zip(x1, y1, x2, y2)]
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
        seg_mask = cv2.resize((seg_valid > 0.5).astype(np.uint8) * 255, (orig_w, orig_h), interpolation=cv2.INTER_NEAREST)

        return {
            "blocks": blocks,
            "det_lines": det_lines,
            "seg_mask": seg_mask,
            "elapsed_sec": elapsed,
            "image_size": (orig_w, orig_h),
        }


def ctd_to_text_groups(
    detection: dict[str, Any],
    include_orphan_det: bool = False,
    orphan_min_score: float = 0.70,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """CTD 추론 결과를 표준 text_group_v2 스키마 리스트로 변환한다."""
    orig_w, orig_h = detection["image_size"]
    blocks = detection["blocks"]
    det_lines = detection["det_lines"]
    assigned_line_indices: set[int] = set()
    groups: list[dict[str, Any]] = []

    for blk in blocks:
        bx, by, bw, bh = blk["bbox"]
        matched_lines: list[dict[str, Any]] = []
        for idx, line in enumerate(det_lines):
            lx, ly, lw, lh = line["bbox"]
            inter = _rect_intersection(blk["bbox"], line["bbox"])
            line_area = max(1, lw * lh)
            lcx, lcy = lx + lw / 2.0, ly + lh / 2.0
            center_inside = bx <= lcx <= bx + bw and by <= lcy <= by + bh
            if center_inside or (inter / line_area) >= 0.40:
                matched_lines.append(line)
                assigned_line_indices.add(idx)

        is_vertical = blk["class_id"] == 1 or bh >= bw * 1.1
        orientation = "vertical" if is_vertical else "horizontal"
        if matched_lines:
            if is_vertical:
                matched_lines.sort(key=lambda item: (-item["bbox"][0], item["bbox"][1]))
            else:
                matched_lines.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
            line_rects = [item["bbox"] for item in matched_lines]
        else:
            line_rects = [blk["bbox"]]

        lines_output = []
        for line_idx, rect in enumerate(line_rects, start=1):
            lw, lh = rect[2], rect[3]
            est_chars = max(2, int(round(max(lw, lh) / max(8.0, min(lw, lh)))))
            line_text = "仮" * est_chars
            lines_output.append({
                "text_line_id": line_idx,
                "text": line_text,
                "bbox": rect,
                "fragments": [
                    {
                        "text_fragment_id": 1,
                        "text": line_text,
                        "bbox": rect,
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
            "text": "".join(item["text"] for item in lines_output),
            "lines": lines_output,
            "tight_rect": tight_rect,
            "fallback_rect": fallback_rect,
            "bounding_rect": tight_rect,
            "schema": "text_group_v2",
            "detector": "ctd_onnx",
            "detector_score": round(blk["score"], 4),
            "detector_class": blk["class_id"],
        })

    orphans = [
        line for idx, line in enumerate(det_lines)
        if idx not in assigned_line_indices and line["score"] >= orphan_min_score
    ]
    if include_orphan_det:
        for line in orphans:
            rect = line["bbox"]
            orientation = "vertical" if rect[3] >= rect[2] * 1.1 else "horizontal"
            groups.append({
                "text_group_id": 0,
                "cluster_id": 0,
                "orientation": orientation,
                "text": PLACEHOLDER_TEXT,
                "lines": [{
                    "text_line_id": 1,
                    "text": PLACEHOLDER_TEXT,
                    "bbox": rect,
                    "fragments": [{"text_fragment_id": 1, "text": PLACEHOLDER_TEXT, "bbox": rect}],
                }],
                "tight_rect": list(rect),
                "fallback_rect": list(rect),
                "bounding_rect": list(rect),
                "schema": "text_group_v2",
                "detector": "ctd_onnx_orphan_det",
                "detector_score": round(line["score"], 4),
            })

    groups.sort(key=lambda g: (-g["tight_rect"][0], g["tight_rect"][1]))
    for idx, g in enumerate(groups, start=1):
        g["text_group_id"] = idx
        g["cluster_id"] = idx
    return groups, orphans


def _draw_tgs(image_bgr: np.ndarray, tgs: list[dict[str, Any]], title: str) -> np.ndarray:
    canvas = image_bgr.copy()
    for g in tgs:
        x, y, w, h = g["tight_rect"]
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (255, 80, 0), 2)
        for line in g.get("lines", []):
            lx, ly, lw, lh = line["bbox"]
            cv2.rectangle(canvas, (lx, ly), (lx + lw, ly + lh), (0, 180, 255), 1)
        label = f"TG{g['text_group_id']}"
        cv2.putText(canvas, label, (x, max(18, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 40, 0), 2)
    header = np.full((44, canvas.shape[1], 3), 245, dtype=np.uint8)
    cv2.putText(header, title, (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (20, 20, 20), 2)
    return np.vstack([header, canvas])


def _side_by_side(left: np.ndarray, right: np.ndarray) -> np.ndarray:
    h = max(left.shape[0], right.shape[0])
    if left.shape[0] != h:
        left = cv2.copyMakeBorder(left, 0, h - left.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(240, 240, 240))
    if right.shape[0] != h:
        right = cv2.copyMakeBorder(right, 0, h - right.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(240, 240, 240))
    divider = np.full((h, 6, 3), 80, dtype=np.uint8)
    return np.hstack([left, divider, right])


def _match_rects(ref_rects: list[list[int]], cand_rects: list[list[int]], iou_thresh: float = 0.25) -> dict[str, Any]:
    matched_ref: set[int] = set()
    matched_cand: set[int] = set()
    ious: list[float] = []
    for ri, r in enumerate(ref_rects):
        best_iou = 0.0
        best_ci = -1
        for ci, c in enumerate(cand_rects):
            if ci in matched_cand:
                continue
            val = _rect_iou(r, c)
            if val > best_iou:
                best_iou = val
                best_ci = ci
        if best_ci >= 0 and best_iou >= iou_thresh:
            matched_ref.add(ri)
            matched_cand.add(best_ci)
            ious.append(best_iou)
    return {
        "matched": len(matched_ref),
        "ref_only": [i + 1 for i in range(len(ref_rects)) if i not in matched_ref],
        "cand_only": [i + 1 for i in range(len(cand_rects)) if i not in matched_cand],
        "mean_iou": round(float(np.mean(ious)), 3) if ious else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="CTD ONNX → TG → Step 3 비교 검증")
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--pages", nargs="*", default=None, help="특정 stem만 실행 (예: 00002 00004)")
    parser.add_argument("--conf", type=float, default=0.35)
    parser.add_argument("--provider", choices=["cpu", "coreml"], default="cpu")
    parser.add_argument("--include-orphan-det", action="store_true")
    parser.add_argument("--skip-step3", action="store_true")
    args = parser.parse_args()

    input_dir = args.project / "input"
    cv_work_dir = args.project / "work"
    json_dir = args.out_dir / "json"
    masked_dir = args.out_dir / "masked"
    sheets_dir = args.out_dir / "sheets"
    vis_dir = args.out_dir / "vis"
    compare_dir = args.out_dir / "compare"
    for d in (json_dir, masked_dir, sheets_dir, vis_dir, compare_dir):
        d.mkdir(parents=True, exist_ok=True)

    images = sorted(
        p for p in input_dir.iterdir()
        if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    )
    if args.pages:
        wanted = set(args.pages)
        images = [p for p in images if p.stem in wanted]

    detector = CTDDetector(args.model, provider=args.provider)
    summary_rows: list[dict[str, Any]] = []

    for img_path in images:
        stem = img_path.stem
        img = cv2.imread(str(img_path))
        if img is None:
            continue

        det = detector.detect(img, conf_thresh=args.conf)
        ctd_tgs, orphans = ctd_to_text_groups(det, include_orphan_det=args.include_orphan_det)
        ctd_tg_path = json_dir / f"{stem}_text_groups.json"
        ctd_tg_path.write_text(json.dumps(ctd_tgs, ensure_ascii=False, indent=2), encoding="utf-8")

        ctd_regions_path = json_dir / f"{stem}_regions.json"
        ctd_masked_path = masked_dir / f"{stem}_masked.jpg"
        ctd_sheet_path = sheets_dir / f"{stem}_indexed_sheet.jpg"
        ctd_vis_path = vis_dir / f"{stem}_bubble_vis.jpg"

        step3_sec = 0.0
        step3_ok = False
        ctd_regions: list[dict[str, Any]] = []
        if not args.skip_step3:
            t_s3 = time.perf_counter()
            proc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "pipeline/dialogue_extractor.py"),
                    str(img_path),
                    str(ctd_tg_path),
                    str(ctd_masked_path),
                    str(ctd_regions_path),
                    str(ctd_sheet_path),
                    "--output-vis-path",
                    str(ctd_vis_path),
                ],
                capture_output=True,
                text=True,
            )
            step3_sec = time.perf_counter() - t_s3
            step3_ok = proc.returncode == 0
            if not step3_ok:
                print(f"[ERROR] {stem} Step 3 failed:\n{proc.stderr[-400:]}")
            elif ctd_regions_path.is_file():
                ctd_regions = json.loads(ctd_regions_path.read_text(encoding="utf-8")).get("regions", [])

        cv_tg_path = cv_work_dir / "json" / f"{stem}_text_groups.json"
        cv_regions_path = cv_work_dir / "json" / f"{stem}_regions.json"
        cv_tgs = json.loads(cv_tg_path.read_text(encoding="utf-8")) if cv_tg_path.is_file() else []
        cv_regions = (
            json.loads(cv_regions_path.read_text(encoding="utf-8")).get("regions", [])
            if cv_regions_path.is_file()
            else []
        )

        tg_match = _match_rects([g["tight_rect"] for g in cv_tgs], [g["tight_rect"] for g in ctd_tgs])
        cv_region_rects = [
            r.get("bubble_rect") or r.get("unboxed_rect") or [0, 0, 0, 0]
            for r in cv_regions
        ]
        ctd_region_rects = [
            r.get("bubble_rect") or r.get("unboxed_rect") or [0, 0, 0, 0]
            for r in ctd_regions
        ]
        r_match = _match_rects(cv_region_rects, ctd_region_rects) if ctd_regions else {}

        # TG 비교 이미지 저장
        left_tg = _draw_tgs(img, cv_tgs, f"{stem} CV TGs ({len(cv_tgs)})")
        right_tg = _draw_tgs(img, ctd_tgs, f"{stem} CTD TGs ({len(ctd_tgs)}, {det['elapsed_sec']:.2f}s)")
        cv2.imwrite(str(compare_dir / f"{stem}_tg_compare.jpg"), _side_by_side(left_tg, right_tg), [cv2.IMWRITE_JPEG_QUALITY, 88])

        # Step 3 bubble_vis 비교 이미지 저장
        cv_vis_path = cv_work_dir / "vis" / f"{stem}_bubble_vis.jpg"
        if cv_vis_path.is_file() and ctd_vis_path.is_file():
            v_left = cv2.imread(str(cv_vis_path))
            v_right = cv2.imread(str(ctd_vis_path))
            if v_left is not None and v_right is not None:
                h_l = np.full((44, v_left.shape[1], 3), 245, dtype=np.uint8)
                h_r = np.full((44, v_right.shape[1], 3), 245, dtype=np.uint8)
                cv2.putText(h_l, f"{stem} CV Step3 (R={len(cv_regions)})", (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (20, 20, 20), 2)
                cv2.putText(h_r, f"{stem} CTD Step3 (R={len(ctd_regions)})", (12, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (20, 20, 20), 2)
                cv2.imwrite(
                    str(compare_dir / f"{stem}_bubble_compare.jpg"),
                    _side_by_side(np.vstack([h_l, v_left]), np.vstack([h_r, v_right])),
                    [cv2.IMWRITE_JPEG_QUALITY, 88],
                )

        row = {
            "page": stem,
            "ctd_sec": round(det["elapsed_sec"], 2),
            "step3_sec": round(step3_sec, 2),
            "step3_ok": step3_ok,
            "cv_tg": len(cv_tgs),
            "ctd_tg": len(ctd_tgs),
            "orphan_det": len(orphans),
            "tg_matched": tg_match["matched"],
            "tg_mean_iou": tg_match["mean_iou"],
            "tg_cv_only": tg_match["ref_only"],
            "tg_ctd_only": tg_match["cand_only"],
            "cv_regions": len(cv_regions),
            "ctd_regions": len(ctd_regions),
            "r_matched": r_match.get("matched", 0),
            "r_mean_iou": r_match.get("mean_iou", 0.0),
        }
        summary_rows.append(row)
        print(
            f"{stem}: CTD {det['elapsed_sec']:.2f}s | Step3 {step3_sec:.2f}s | "
            f"TG CV={len(cv_tgs)} CTD={len(ctd_tgs)} (match={tg_match['matched']}, IoU={tg_match['mean_iou']:.2f}, orphan={len(orphans)}) | "
            f"R CV={len(cv_regions)} CTD={len(ctd_regions)} (match={r_match.get('matched', 0)})"
        )

    report_path = args.out_dir / "json" / "summary.json"
    report_path.write_text(json.dumps(summary_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n요약 저장: {report_path}")
    print(f"비교 이미지: {compare_dir}")


if __name__ == "__main__":
    main()
