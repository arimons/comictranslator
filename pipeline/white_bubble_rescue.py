"""텍스트 기반으로 넘어가기 직전, 글자 획만 걷어 내고 흰 바탕이 테두리로 막혀 있는지 다시 확인한다.

맞붙은 말풍선은 테두리가 얇거나 살짝 끊겨 flood가 밖으로 새고, 그러면 그림 위의 글로 처리돼 테두리까지 지워진다.
여기서는 글자를 지운 흰 바탕에서 틈을 조금씩 메워 가며 글자가 놓인 덩어리를 찾고,
모양(볼록함)과 안쪽의 깨끗함으로 진짜 말풍선인지 판정한다. 모델은 쓰지 않는다.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import cv2
import numpy as np

from pipeline.flood_split import split_mask_by_shape

WHITE_LEVEL = 232          # 이보다 밝으면 흰 바탕
INK_LEVEL = 205            # 이보다 어두우면 획
GAP_RATIOS = (0.0, 0.08, 0.16, 0.26, 0.38)  # 글자 크기 대비 메워 볼 테두리 틈
MIN_TEXT_COVER = 0.97      # 글자 줄이 덩어리 안에 들어온 비율
MIN_SOLIDITY = 0.90        # 나눈 조각 하나하나의 볼록함
MIN_SOLIDITY_WHOLE = 0.92  # 나뉘지 않은 덩어리는 그림 사이의 빈 곳일 수 있어 더 엄격하게 본다
MIN_AREA_TO_TEXT = 1.25    # 이보다 작으면 말풍선이 아니라 글자를 두른 흰 테두리다
MAX_AREA_TO_TEXT = 9.0     # 덩어리 넓이 / 글자 줄 넓이
MAX_ROUGH = 0.06           # 글자 둘레에서 희지 않은 바탕의 비율
MAX_FOREIGN_INK = 0.012    # 글자가 아닌 획이 안쪽에서 차지하는 비율


def _line_rects(groups: List[Dict[str, Any]]) -> List[List[int]]:
    rects = []
    for group in groups:
        for line in group.get("lines") or []:
            bbox = line.get("bbox") if isinstance(line, dict) else None
            if bbox and len(bbox) >= 4 and min(bbox[2], bbox[3]) > 0:
                rects.append([int(v) for v in bbox[:4]])
    return rects


def _solidity(mask: np.ndarray) -> float:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return 0.0
    contour = max(contours, key=cv2.contourArea)
    return float(cv2.contourArea(contour) / max(1.0, cv2.contourArea(cv2.convexHull(contour))))


def _filled(mask: np.ndarray) -> np.ndarray:
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    out = np.zeros_like(mask)
    cv2.drawContours(out, contours, -1, 255, -1)
    return out


def find_white_bubble(gray: np.ndarray, groups: List[Dict[str, Any]]) -> Dict[str, Any]:
    """{"mask": 쪽 크기 마스크 또는 None, "reason": 이유, "pieces": 모양으로 나눈 조각 수}."""
    lines = _line_rects(groups)
    if not lines:
        return {"mask": None, "reason": "no_lines"}
    height, width = gray.shape[:2]
    char = float(np.median([min(r[2], r[3]) for r in lines]))
    x0, y0 = min(r[0] for r in lines), min(r[1] for r in lines)
    x1, y1 = max(r[0] + r[2] for r in lines), max(r[1] + r[3] for r in lines)
    pad = int(max(char * 5, 0.5 * max(x1 - x0, y1 - y0)))
    left, top, right, bottom = max(0, x0 - pad), max(0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad)
    crop = gray[top:bottom, left:right]
    text = np.zeros(crop.shape, np.uint8)   # 줄 그대로
    zone = np.zeros(crop.shape, np.uint8)   # 후리가나와 삐져나온 획까지
    side, ends = int(char * 0.65) + 2, int(char * 0.35) + 2
    for x, y, w, h in lines:
        cv2.rectangle(text, (x - left, y - top), (x - left + w - 1, y - top + h - 1), 255, -1)
        vertical = h >= w
        a, b = (ends, side) if vertical else (side, ends)
        cv2.rectangle(zone, (x - left - (ends if vertical else a), y - top - (b if not vertical else ends)),
                      (x - left + w + (side if vertical else a), y - top + h + ends), 255, -1)
    ink = (crop < INK_LEVEL).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    in_zone = np.bincount(labels[zone > 0], minlength=count)
    glyph_labels = np.zeros(count, bool)
    for index in range(1, count):
        w, h, area = stats[index, cv2.CC_STAT_WIDTH], stats[index, cv2.CC_STAT_HEIGHT], stats[index, cv2.CC_STAT_AREA]
        if in_zone[index] >= 0.8 * area and min(w, h) <= char * 2.2 and max(w, h) <= char * 9:
            glyph_labels[index] = True
    glyph = cv2.dilate(glyph_labels[labels].astype(np.uint8), np.ones((5, 5), np.uint8))
    white = ((crop >= WHITE_LEVEL) | (glyph > 0)).astype(np.uint8)
    text_area = max(1, int(np.count_nonzero(text)))
    reason = "leak"
    for ratio in GAP_RATIOS:
        gap = int(round(char * ratio))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * gap + 1, 2 * gap + 1))
        core = cv2.erode(white, kernel, borderValue=1) if gap else white
        _n, parts = cv2.connectedComponents(core, connectivity=4)
        hits = np.bincount(parts[(text > 0) & (core > 0)], minlength=2)
        hits[0] = 0
        best = int(np.argmax(hits))
        if not hits[best]:
            reason = "no_white"
            continue
        body = (parts == best).astype(np.uint8) * 255
        ys, xs = np.nonzero(body)
        # 확인 범위 끝에 닿으면 샌 것이다. 쪽 가장자리에 걸린 말풍선은 받아들인다.
        if (xs.min() == 0 and left > 0) or (ys.min() == 0 and top > 0) or (xs.max() == body.shape[1] - 1 and right < width) or (ys.max() == body.shape[0] - 1 and bottom < height):
            reason = "leak"
            continue
        if gap:
            body = cv2.dilate(body, kernel) & (white * 255)
        bare = body
        body = _filled(body)
        area = int(np.count_nonzero(body))
        if np.count_nonzero(text[body > 0]) < MIN_TEXT_COVER * text_area:
            reason = "text_outside"
            continue
        if area < MIN_AREA_TO_TEXT * text_area:
            reason = "halo"
            continue
        if area > MAX_AREA_TO_TEXT * text_area:
            reason = "too_large"
            continue
        inner = cv2.erode(body, np.ones((5, 5), np.uint8))
        foreign = np.count_nonzero((ink > 0) & (glyph == 0) & (inner > 0)) / max(1, area)
        if foreign > MAX_FOREIGN_INK:
            reason = f"foreign_ink={foreign:.3f}"
            continue
        # 톤·줄무늬 바탕이 군데군데 흰 것뿐이면 획만 지워서는 자국이 남는다. 텍스트 기반으로 두어 배경까지 복원하게 한다.
        near = (cv2.dilate(zone, np.ones((9, 9), np.uint8)) > 0) & (body > 0) & (glyph == 0)
        rough = 1.0 - np.count_nonzero(bare[near]) / max(1, np.count_nonzero(near))
        if rough > MAX_ROUGH:
            reason = f"texture={rough:.2f}"
            continue
        smooth = cv2.morphologyEx(body, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(char) | 1, int(char) | 1)))
        local = [[r[0] - left, r[1] - top, r[2], r[3]] for r in lines]
        pieces = split_mask_by_shape(smooth, local) or [{"sub_mask": smooth}]
        solid = min(_solidity(piece["sub_mask"]) for piece in pieces)
        if solid < (MIN_SOLIDITY if len(pieces) > 1 else MIN_SOLIDITY_WHOLE):
            reason = f"shape={solid:.2f}"
            continue
        mask = np.zeros((height, width), np.uint8)
        mask[top:bottom, left:right] = body
        return {"mask": mask, "reason": "ok", "pieces": len(pieces), "gap": gap, "solidity": round(solid, 3), "foreign": round(foreign, 4), "rough": round(float(rough), 3), "cover": round(area / text_area, 2)}
    return {"mask": None, "reason": reason}
