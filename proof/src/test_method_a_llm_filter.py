#!/usr/bin/env python3
"""방법 A 검증: CTD(넓은 후보 검출) + Vision LLM(대사/나레이션/효과음/배너/잡음 분류) + 통합 HTML 리포트.

Step 3의 엉성한 Font 휴리스틱(text_style_metrics) 대신,
1) CTD ONNX(conf=0.25 + orphan det)로 후보를 넓게 수집하고,
2) 전체 페이지 문맥 이미지 + 번호표 크롭 시트를 Vision LLM에 보내
   각 후보를 dialogue / narration / sfx / banner / noise로 분류한다.
3) 기존 CV Step 3, CTD Step 3(기존 룰), 방법 A(CTD + LLM) 결과를 한눈에 비교하는 HTML을 만든다.
"""
from __future__ import annotations

import argparse
import html
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipeline.gemini_ocr_translate_v5 import _run_model_json  # noqa: E402
from test_ctd_to_tg import (  # noqa: E402
    CTDDetector,
    DEFAULT_MODEL,
    DEFAULT_OUT_DIR,
    DEFAULT_PROJECT,
    ctd_to_text_groups,
)

CATEGORY_META = {
    "dialogue":  {"label": "대사",     "bgr": (60, 195, 70),   "color": "#22c55e", "bg": "#14532d"},
    "narration": {"label": "나레이션", "bgr": (235, 175, 40),  "color": "#38bdf8", "bg": "#0c4a6e"},
    "sfx":       {"label": "효과음",   "bgr": (35, 145, 255),  "color": "#fb923c", "bg": "#7c2d12"},
    "banner":    {"label": "배너/표기", "bgr": (220, 90, 200),  "color": "#c084fc", "bg": "#581c87"},
    "noise":     {"label": "잡음",     "bgr": (150, 150, 150), "color": "#a1a1aa", "bg": "#3f3f46"},
}


def _build_context_image(image_bgr: np.ndarray, tgs: list[dict[str, Any]], max_side: int = 1024) -> np.ndarray:
    canvas = image_bgr.copy()
    for g in tgs:
        x, y, w, h = g["tight_rect"]
        tid = g["text_group_id"]
        cv2.rectangle(canvas, (x, y), (x + w, y + h), (0, 60, 255), 3)
        tag = f"#{tid}"
        (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.75, 2)
        ty = max(th + 6, y)
        cv2.rectangle(canvas, (x, ty - th - 6), (x + tw + 8, ty + 2), (0, 60, 255), -1)
        cv2.putText(canvas, tag, (x + 4, ty - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)
    h, w = canvas.shape[:2]
    scale = min(1.0, max_side / max(h, w))
    if scale < 1.0:
        canvas = cv2.resize(canvas, (int(round(w * scale)), int(round(h * scale))), interpolation=cv2.INTER_AREA)
    return canvas


def _build_crop_sheet(
    image_bgr: np.ndarray,
    tgs: list[dict[str, Any]],
    crops_dir: Path,
    stem: str,
    pad: int = 18,
) -> tuple[np.ndarray, dict[int, str]]:
    img_h, img_w = image_bgr.shape[:2]
    tiles: list[np.ndarray] = []
    crop_rel_paths: dict[int, str] = {}
    header_h = 34
    gap = 12

    for g in tgs:
        tid = g["text_group_id"]
        x, y, w, h = g["tight_rect"]
        x1 = max(0, x - pad)
        y1 = max(0, y - pad)
        x2 = min(img_w, x + w + pad)
        y2 = min(img_h, y + h + pad)
        crop = image_bgr[y1:y2, x1:x2].copy()

        # 개별 썸네일 저장 (HTML 표용)
        crop_name = f"{stem}_tg{tid}.jpg"
        cv2.imwrite(str(crops_dir / crop_name), crop, [cv2.IMWRITE_JPEG_QUALITY, 88])
        crop_rel_paths[tid] = f"method_a/crops/{crop_name}"

        # 시트용 타일: 너무 크면 높이 420px 이내로 축소, 너무 좁으면 최소 폭 90px
        ch, cw = crop.shape[:2]
        if ch > 420 or cw > 420:
            s = min(420 / ch, 420 / cw)
            crop = cv2.resize(crop, (max(1, int(round(cw * s))), max(1, int(round(ch * s)))), interpolation=cv2.INTER_AREA)
            ch, cw = crop.shape[:2]
        tile_w = max(cw, 96)
        tile = np.full((header_h + ch + 4, tile_w + 4, 3), 245, dtype=np.uint8)
        cv2.rectangle(tile, (0, 0), (tile_w + 3, header_h - 1), (30, 41, 59), -1)
        cv2.putText(tile, f"#{tid}", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255), 2)
        tile[header_h + 2 : header_h + 2 + ch, 2 : 2 + cw] = crop
        cv2.rectangle(tile, (0, 0), (tile.shape[1] - 1, tile.shape[0] - 1), (140, 140, 140), 1)
        tiles.append(tile)

    if not tiles:
        return np.full((80, 240, 3), 245, dtype=np.uint8), crop_rel_paths

    max_h = max(t.shape[0] for t in tiles)
    total_w = sum(t.shape[1] for t in tiles) + gap * (len(tiles) - 1) + 20
    sheet = np.full((max_h + 20, total_w, 3), 225, dtype=np.uint8)
    cx = 10
    for tile in tiles:
        th, tw = tile.shape[:2]
        sheet[10 : 10 + th, cx : cx + tw] = tile
        cx += tw + gap
    return sheet, crop_rel_paths


def _make_classify_prompt(tgs: list[dict[str, Any]], img_size: tuple[int, int]) -> str:
    w, h = img_size
    lines = []
    for g in tgs:
        x, y, bw, bh = g["tight_rect"]
        lines.append(
            f"- #{g['text_group_id']}: bbox=[x={x}, y={y}, w={bw}, h={bh}] "
            f"(페이지 대비 위치 x={x/w*100:.0f}%, y={y/h*100:.0f}%, source={g.get('detector')})"
        )
    candidates_text = "\n".join(lines)
    return f"""당신은 일본어 만화 식질(번역·편집) 전처리 검수자입니다.
첨부된 이미지 2장은 같은 만화 페이지입니다:
1) 첫 번째 이미지: 전체 페이지 위에 후보 박스(#1..#{len(tgs)})를 표시한 문맥 이미지
2) 두 번째 이미지: 각 후보(#1..#{len(tgs)})의 확대 크롭 시트

아래 각 후보가 번역·식질 대상(대사/나레이션)인지, 제외할 대상(효과음/배너/잡음)인지 판정하세요.

후보 목록:
{candidates_text}

분류 기준 (category):
- "dialogue": 말풍선 안 대사, 캐릭터의 말·속마음·손글씨 대사 (keep=true)
- "narration": 나레이션 박스, 배경 위 독백·상황 설명 문구 (keep=true)
- "sfx": 의성어·의태어 효과음 (예: ドン, スーン, ゴゴゴ, モグ 등) (keep=false)
- "banner": 잡지 상단/하단 홍보 문구, 작품/화수 표기, 다음 호 안내, 쪽번호 등 본편 대사가 아닌 편집 표기 (keep=false)
- "noise": 글자가 아닌 그림 패턴·선·점톤 오검출 (keep=false)

주의:
- 캐릭터가 말풍선 밖에서 작게 중얼거리는 대사나 속마음은 "dialogue" 또는 "narration" (keep=true)입니다.
- 말풍선 안에 들어있는 큰 외침·강조 대사는 글자가 크고 굵더라도 "dialogue" (keep=true)입니다.
- 반드시 후보 번호 1..{len(tgs)} 전부를 빠짐없이 반환하세요.

응답 JSON 스키마:
{{
  "items": [
    {{
      "id": 1,
      "category": "dialogue",
      "keep": true,
      "text": "읽은 일본어 원문 (잡음이면 빈 문자열)",
      "reason": "한국어 15자 이내 판정 근거"
    }}
  ]
}}"""


def _draw_method_a_vis(
    image_bgr: np.ndarray,
    tgs: list[dict[str, Any]],
    judgements: dict[int, dict[str, Any]],
) -> np.ndarray:
    canvas = image_bgr.copy()
    overlay = image_bgr.copy()
    for g in tgs:
        tid = g["text_group_id"]
        x, y, w, h = g["tight_rect"]
        j = judgements.get(tid, {"category": "noise", "keep": False})
        cat = str(j.get("category", "noise"))
        keep = bool(j.get("keep", False))
        meta = CATEGORY_META.get(cat, CATEGORY_META["noise"])
        bgr = meta["bgr"]

        if keep:
            cv2.rectangle(overlay, (x, y), (x + w, y + h), bgr, -1)
            cv2.rectangle(canvas, (x, y), (x + w, y + h), bgr, 3)
        else:
            # 제외 항목은 대각선 X + 얇은 테두리로 표시
            cv2.rectangle(canvas, (x, y), (x + w, y + h), bgr, 2)
            cv2.line(canvas, (x, y), (x + w, y + h), bgr, 1)
            cv2.line(canvas, (x + w, y), (x, y + h), bgr, 1)

        tag = f"#{tid} {cat[:3].upper()}" + ("" if keep else " X")
        (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        ty = max(th + 6, y)
        cv2.rectangle(canvas, (x, ty - th - 5), (x + tw + 6, ty + 2), bgr, -1)
        cv2.putText(canvas, tag, (x + 3, ty - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)

    return cv2.addWeighted(overlay, 0.18, canvas, 0.82, 0)


def _classify_page(
    stem: str,
    img_path: Path,
    tgs: list[dict[str, Any]],
    img_size: tuple[int, int],
    ctx_path: Path,
    sheet_path: Path,
    model_name: str,
) -> dict[str, Any]:
    if not tgs:
        return {"page": stem, "elapsed_sec": 0.0, "items": []}
    prompt = _make_classify_prompt(tgs, img_size)
    result, elapsed = _run_model_json(
        [str(ctx_path), str(sheet_path)],
        prompt,
        temperature=0.1,
        model_name=model_name,
    )
    items = result.get("items") or []
    return {"page": stem, "elapsed_sec": round(elapsed, 2), "items": items}


def _render_unified_html(
    out_dir: Path,
    pages_data: list[dict[str, Any]],
    model_name: str,
    conf_thresh: float,
) -> Path:
    total_cv_r = sum(p["cv_regions"] for p in pages_data)
    total_ctd_r = sum(p["ctd_step3_regions"] for p in pages_data)
    total_a_cand = sum(p["method_a_total"] for p in pages_data)
    total_a_keep = sum(p["method_a_keep"] for p in pages_data)
    total_a_drop = total_a_cand - total_a_keep

    cat_counts = {k: 0 for k in CATEGORY_META}
    for p in pages_data:
        for item in p["items"]:
            c = item.get("category", "noise")
            cat_counts[c] = cat_counts.get(c, 0) + 1

    avg_ctd_sec = float(np.mean([p["ctd_sec"] for p in pages_data])) if pages_data else 0.0
    avg_llm_sec = float(np.mean([p["llm_sec"] for p in pages_data])) if pages_data else 0.0

    cat_pills = " ".join(
        f'<span class="pill" style="background:{m["bg"]};color:{m["color"]};border:1px solid {m["color"]}44">'
        f'{m["label"]} <b>{cat_counts.get(k, 0)}</b></span>'
        for k, m in CATEGORY_META.items()
    )

    sections = []
    for p in pages_data:
        stem = p["page"]
        has_diff = (p["cv_regions"] != p["method_a_keep"]) or (p["method_a_drop"] > 0)
        rows_html = []
        for item in p["items"]:
            cat = item.get("category", "noise")
            meta = CATEGORY_META.get(cat, CATEGORY_META["noise"])
            keep = bool(item.get("keep", False))
            keep_badge = (
                '<span class="badge keep">채택</span>'
                if keep
                else '<span class="badge drop">제외</span>'
            )
            src_tag = "orphan" if "orphan" in str(item.get("detector", "")) else "blk"
            rows_html.append(
                f'<tr class="{"row-keep" if keep else "row-drop"}" data-keep="{str(keep).lower()}" data-cat="{html.escape(cat)}">'
                f'<td class="mono">#{item["id"]}</td>'
                f'<td><img class="thumb" src="{html.escape(item["crop_rel"])}" onclick="openModal(this.src)" loading="lazy"></td>'
                f'<td class="mono">{item["score"]:.2f}<br><span class="muted">{src_tag}</span></td>'
                f'<td><span class="pill" style="background:{meta["bg"]};color:{meta["color"]}">{meta["label"]}</span></td>'
                f'<td>{keep_badge}</td>'
                f'<td class="ocr">{html.escape(str(item.get("text", "")))}</td>'
                f'<td class="reason">{html.escape(str(item.get("reason", "")))}</td>'
                f'</tr>'
            )

        cv_only_html = ""
        if p.get("cv_only_texts"):
            cv_only_html = (
                '<div class="cv-note"><b>CV Step 3에는 있었으나 방법 A 채택(keep)에 없는 항목:</b> '
                + html.escape(", ".join(p["cv_only_texts"]))
                + "</div>"
            )

        sections.append(f"""
        <section class="page-card {'has-drop' if p['method_a_drop'] > 0 else ''} {'has-diff' if has_diff else ''}" id="page-{stem}">
          <div class="card-head">
            <div>
              <h2>{stem}</h2>
              <div class="metrics">
                <span>CV Step 3: <b>{p['cv_regions']}</b>R</span>
                <span>CTD+기존룰 Step 3: <b>{p['ctd_step3_regions']}</b>R</span>
                <span>방법 A 후보: <b>{p['method_a_total']}</b> → <b class="green">채택 {p['method_a_keep']}</b> / <b class="orange">제외 {p['method_a_drop']}</b></span>
                <span class="muted">CTD {p['ctd_sec']:.2f}s · LLM {p['llm_sec']:.2f}s</span>
              </div>
            </div>
            <a class="top-link" href="#top">↑ 맨 위</a>
          </div>
          {cv_only_html}
          <div class="grid-3">
            <figure>
              <figcaption>1. 기존 CV Step 3 (R={p['cv_regions']})</figcaption>
              <img src="method_a/cv_vis/{stem}_bubble_vis.jpg" onclick="openModal(this.src)" loading="lazy">
            </figure>
            <figure>
              <figcaption>2. CTD + 기존 Font 룰 Step 3 (R={p['ctd_step3_regions']})</figcaption>
              <img src="vis/{stem}_bubble_vis.jpg" onclick="openModal(this.src)" loading="lazy">
            </figure>
            <figure>
              <figcaption>3. 방법 A: CTD(conf={conf_thresh}) + LLM 분류 (채택 {p['method_a_keep']} / 제외 {p['method_a_drop']})</figcaption>
              <img src="method_a/vis/{stem}_method_a.jpg" onclick="openModal(this.src)" loading="lazy">
            </figure>
          </div>
          <table class="judge-table">
            <thead>
              <tr><th>ID</th><th>크롭</th><th>CTD 점수</th><th>분류</th><th>판정</th><th>LLM 원문 인식</th><th>판정 근거</th></tr>
            </thead>
            <tbody>{''.join(rows_html)}</tbody>
          </table>
          <details class="extra">
            <summary>참고: TG 박스 비교(CV vs CTD) 및 LLM 입력 크롭 시트 보기</summary>
            <div class="extra-imgs">
              <figure><figcaption>CV vs CTD TG 비교</figcaption><img src="compare/{stem}_tg_compare.jpg" onclick="openModal(this.src)" loading="lazy"></figure>
              <figure><figcaption>LLM 입력 크롭 시트</figcaption><img src="method_a/sheets/{stem}_sheet.jpg" onclick="openModal(this.src)" loading="lazy"></figure>
            </div>
          </details>
        </section>
        """)

    nav_links = " ".join(
        f'<a class="nav-chip" href="#page-{p["page"]}">{p["page"]} ({p["method_a_keep"]}/{p["method_a_total"]})</a>'
        for p in pages_data
    )

    page_html = f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>CTD + 방법 A(LLM 분류) 11장 통합 비교 리포트</title>
<style>
  :root {{ --bg:#0f1115; --card:#181b22; --line:#2a2f3a; --text:#f3f4f6; --muted:#9ca3af; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", sans-serif; background: var(--bg); color: var(--text); }}
  .wrap {{ max-width: 1500px; margin: 0 auto; }}
  header {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 18px 20px; margin-bottom: 18px; }}
  h1 {{ margin: 0 0 8px; font-size: 20px; }}
  .sub {{ color: var(--muted); font-size: 13px; margin-bottom: 14px; }}
  .summary-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px; margin-bottom: 14px; }}
  .kpi {{ background: #11141a; border: 1px solid var(--line); border-radius: 8px; padding: 10px 12px; }}
  .kpi .k {{ font-size: 12px; color: var(--muted); }}
  .kpi .v {{ font-size: 20px; font-weight: 700; margin-top: 4px; }}
  .pills {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }}
  .pill {{ display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
  .toolbar {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding-top: 10px; border-top: 1px solid var(--line); }}
  button.flt {{ background: #232834; color: var(--text); border: 1px solid var(--line); padding: 6px 12px; border-radius: 8px; cursor: pointer; font-size: 13px; }}
  button.flt.active {{ background: #2563eb; border-color: #3b82f6; }}
  .nav-bar {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }}
  .nav-chip {{ color: #cbd5e1; background: #1f2430; text-decoration: none; font-size: 12px; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--line); }}
  .nav-chip:hover {{ background: #2c3445; }}
  .page-card {{ background: var(--card); border: 1px solid var(--line); border-radius: 12px; padding: 16px; margin-bottom: 22px; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; margin-bottom: 12px; }}
  .card-head h2 {{ margin: 0 0 6px; font-size: 18px; }}
  .metrics {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 13px; color: #d1d5db; }}
  .green {{ color: #4ade80; }} .orange {{ color: #fb923c; }} .muted {{ color: var(--muted); }}
  .top-link {{ color: var(--muted); font-size: 12px; text-decoration: none; white-space: nowrap; }}
  .cv-note {{ background: #2b2116; border: 1px solid #92400e; color: #fde68a; padding: 8px 12px; border-radius: 8px; font-size: 13px; margin-bottom: 12px; }}
  .grid-3 {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; margin-bottom: 14px; }}
  @media (max-width: 960px) {{ .grid-3 {{ grid-template-columns: 1fr; }} }}
  figure {{ margin: 0; background: #11141a; border: 1px solid var(--line); border-radius: 8px; padding: 8px; }}
  figcaption {{ font-size: 12px; color: #cbd5e1; margin-bottom: 6px; }}
  figure img {{ width: 100%; height: auto; border-radius: 4px; cursor: zoom-in; display: block; }}
  .judge-table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  .judge-table th, .judge-table td {{ border-bottom: 1px solid var(--line); padding: 7px 8px; text-align: left; vertical-align: middle; }}
  .judge-table th {{ color: var(--muted); font-weight: 600; background: #13161d; }}
  .row-drop {{ background: #1f1715; }}
  .thumb {{ max-height: 64px; max-width: 140px; border-radius: 4px; cursor: zoom-in; background: #fff; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }}
  .ocr {{ font-size: 13px; max-width: 280px; word-break: break-all; }}
  .reason {{ font-size: 12px; color: #d1d5db; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 12px; font-weight: 700; }}
  .badge.keep {{ background: #14532d; color: #86efac; }}
  .badge.drop {{ background: #7f1d1d; color: #fca5a5; }}
  details.extra {{ margin-top: 10px; }}
  details.extra summary {{ cursor: pointer; color: #93c5fd; font-size: 13px; }}
  .extra-imgs {{ display: grid; grid-template-columns: 1fr; gap: 10px; margin-top: 8px; }}
  #modal {{ display:none; position:fixed; inset:0; background:rgba(0,0,0,.88); z-index:999; align-items:center; justify-content:center; padding:20px; }}
  #modal img {{ max-width: 96vw; max-height: 94vh; border-radius: 6px; }}
</style>
</head>
<body id="top">
<div class="wrap">
  <header>
    <h1>로컬 CTD + 방법 A (Vision LLM 카테고리 판정) 통합 비교 리포트</h1>
    <div class="sub">대상: 20261130_212055 (11장) · 검출기: comic-text-detector ONNX (conf={conf_thresh} + orphan det) · 분류 모델: {html.escape(model_name)} · 이미지 클릭 시 확대</div>
    <div class="summary-grid">
      <div class="kpi"><div class="k">기존 CV Step 3 합계</div><div class="v">{total_cv_r} R</div></div>
      <div class="kpi"><div class="k">CTD + 기존 Font 룰 합계</div><div class="v">{total_ctd_r} R</div></div>
      <div class="kpi"><div class="k">방법 A 후보 → 채택 / 제외</div><div class="v">{total_a_cand} → <span class="green">{total_a_keep}</span> / <span class="orange">{total_a_drop}</span></div></div>
      <div class="kpi"><div class="k">평균 소요 시간 (장당)</div><div class="v">CTD {avg_ctd_sec:.2f}s · LLM {avg_llm_sec:.2f}s</div></div>
    </div>
    <div class="pills">{cat_pills}</div>
    <div class="toolbar">
      <button class="flt active" onclick="setFilter('all', this)">전체 보기</button>
      <button class="flt" onclick="setFilter('drop-rows', this)">제외(SFX·배너·잡음) 항목만 강조</button>
      <button class="flt" onclick="setFilter('diff-pages', this)">CV와 개수 다른 페이지만</button>
    </div>
    <div class="nav-bar">{nav_links}</div>
  </header>
  {''.join(sections)}
</div>
<div id="modal" onclick="this.style.display='none'"><img id="modal-img" src=""></div>
<script>
function openModal(src) {{
  document.getElementById('modal-img').src = src;
  document.getElementById('modal').style.display = 'flex';
}}
document.addEventListener('keydown', e => {{ if (e.key === 'Escape') document.getElementById('modal').style.display = 'none'; }});
function setFilter(mode, btn) {{
  document.querySelectorAll('button.flt').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.page-card').forEach(card => {{
    card.style.display = (mode === 'diff-pages' && !card.classList.contains('has-diff')) ? 'none' : '';
  }});
  document.querySelectorAll('.judge-table tbody tr').forEach(tr => {{
    if (mode === 'drop-rows') {{
      tr.style.display = tr.dataset.keep === 'false' ? '' : 'none';
    }} else {{
      tr.style.display = '';
    }}
  }});
}}
</script>
</body>
</html>"""
    index_path = out_dir / "index.html"
    index_path.write_text(page_html, encoding="utf-8")
    return index_path


def main() -> None:
    parser = argparse.ArgumentParser(description="방법 A: CTD + Vision LLM 판정 비교 실험")
    parser.add_argument("--project", type=Path, default=DEFAULT_PROJECT)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--llm-model", default="gpt-6.1-terra")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    input_dir = args.project / "input"
    cv_work_dir = args.project / "work"
    ma_dir = args.out_dir / "method_a"
    ctx_dir = ma_dir / "context"
    sheets_dir = ma_dir / "sheets"
    crops_dir = ma_dir / "crops"
    vis_dir = ma_dir / "vis"
    cv_vis_copy_dir = ma_dir / "cv_vis"
    json_dir = ma_dir / "json"
    for d in (ctx_dir, sheets_dir, crops_dir, vis_dir, cv_vis_copy_dir, json_dir):
        d.mkdir(parents=True, exist_ok=True)

    images = sorted(
        p for p in input_dir.iterdir()
        if p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    )

    detector = CTDDetector(args.model, provider="cpu")
    prepared: dict[str, dict[str, Any]] = {}

    for img_path in images:
        stem = img_path.stem
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        det = detector.detect(img, conf_thresh=args.conf)
        tgs, _ = ctd_to_text_groups(det, include_orphan_det=True, orphan_min_score=0.65)
        ctx_img = _build_context_image(img, tgs)
        ctx_path = ctx_dir / f"{stem}_ctx.jpg"
        cv2.imwrite(str(ctx_path), ctx_img, [cv2.IMWRITE_JPEG_QUALITY, 86])

        sheet_img, crop_rels = _build_crop_sheet(img, tgs, crops_dir, stem)
        sheet_path = sheets_dir / f"{stem}_sheet.jpg"
        cv2.imwrite(str(sheet_path), sheet_img, [cv2.IMWRITE_JPEG_QUALITY, 90])

        # 기존 CV bubble_vis 복사 (정적 HTML 서빙용)
        src_cv_vis = cv_work_dir / "vis" / f"{stem}_bubble_vis.jpg"
        if src_cv_vis.is_file():
            dst_cv_vis = cv_vis_copy_dir / f"{stem}_bubble_vis.jpg"
            dst_cv_vis.write_bytes(src_cv_vis.read_bytes())

        prepared[stem] = {
            "img_path": img_path,
            "img": img,
            "img_size": det["image_size"],
            "ctd_sec": det["elapsed_sec"],
            "tgs": tgs,
            "ctx_path": ctx_path,
            "sheet_path": sheet_path,
            "crop_rels": crop_rels,
        }
        print(f"[CTD] {stem}: {len(tgs)} candidates ({det['elapsed_sec']:.2f}s)")

    llm_results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futs = {
            pool.submit(
                _classify_page,
                stem,
                info["img_path"],
                info["tgs"],
                info["img_size"],
                info["ctx_path"],
                info["sheet_path"],
                args.llm_model,
            ): stem
            for stem, info in prepared.items()
        }
        for fut in as_completed(futs):
            stem = futs[fut]
            res = fut.result()
            llm_results[stem] = res
            (json_dir / f"{stem}_method_a.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            keeps = sum(1 for it in res["items"] if it.get("keep"))
            drops = len(res["items"]) - keeps
            print(f"[LLM] {stem}: {res['elapsed_sec']:.2f}s | keep={keeps} drop={drops}")

    def _iou(a: list[int], b: list[int]) -> float:
        ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
        ix2, iy2 = min(a[0] + a[2], b[0] + b[2]), min(a[1] + a[3], b[1] + b[3])
        inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
        if inter <= 0:
            return 0.0
        return inter / max(1, a[2] * a[3] + b[2] * b[3] - inter)

    pages_data: list[dict[str, Any]] = []
    for stem in sorted(prepared.keys()):
        info = prepared[stem]
        tgs = info["tgs"]
        llm = llm_results[stem]
        judgements = {int(it["id"]): it for it in llm["items"] if "id" in it}

        vis_img = _draw_method_a_vis(info["img"], tgs, judgements)
        cv2.imwrite(str(vis_dir / f"{stem}_method_a.jpg"), vis_img, [cv2.IMWRITE_JPEG_QUALITY, 88])

        cv_reg_path = cv_work_dir / "json" / f"{stem}_regions.json"
        cv_tg_path = cv_work_dir / "json" / f"{stem}_text_groups.json"
        ctd_reg_path = args.out_dir / "json" / f"{stem}_regions.json"
        cv_regions = json.loads(cv_reg_path.read_text()).get("regions", []) if cv_reg_path.is_file() else []
        cv_tg_map = (
            {g["text_group_id"]: g.get("text", "") for g in json.loads(cv_tg_path.read_text())}
            if cv_tg_path.is_file()
            else {}
        )
        ctd_step3_regions = json.loads(ctd_reg_path.read_text()).get("regions", []) if ctd_reg_path.is_file() else []

        merged_items: list[dict[str, Any]] = []
        keep_rects: list[list[int]] = []
        for g in tgs:
            tid = g["text_group_id"]
            j = judgements.get(tid, {"category": "noise", "keep": False, "text": "", "reason": "응답 누락"})
            keep = bool(j.get("keep", False))
            if keep:
                keep_rects.append(g["tight_rect"])
            merged_items.append({
                "id": tid,
                "rect": g["tight_rect"],
                "score": float(g.get("detector_score", 0.0)),
                "detector": g.get("detector", "ctd_onnx"),
                "crop_rel": info["crop_rels"].get(tid, ""),
                "category": str(j.get("category", "noise")),
                "keep": keep,
                "text": str(j.get("text", "")),
                "reason": str(j.get("reason", "")),
            })

        # CV Step 3 R 중 방법 A keep에 매칭 안 된 항목 요약
        cv_only_texts: list[str] = []
        for r in cv_regions:
            r_rect = r.get("bubble_rect") or r.get("unboxed_rect") or [0, 0, 0, 0]
            if not any(_iou(r_rect, kr) >= 0.20 for kr in keep_rects):
                txts = "".join(cv_tg_map.get(aid, "") for aid in r.get("anchor_ids", []))
                cv_only_texts.append(f"R{r['region_id']}({txts[:16]})")

        keeps = sum(1 for it in merged_items if it["keep"])
        pages_data.append({
            "page": stem,
            "ctd_sec": round(info["ctd_sec"], 2),
            "llm_sec": llm["elapsed_sec"],
            "cv_regions": len(cv_regions),
            "ctd_step3_regions": len(ctd_step3_regions),
            "method_a_total": len(merged_items),
            "method_a_keep": keeps,
            "method_a_drop": len(merged_items) - keeps,
            "cv_only_texts": cv_only_texts,
            "items": merged_items,
        })

    (json_dir / "method_a_summary.json").write_text(
        json.dumps(pages_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    index_path = _render_unified_html(args.out_dir, pages_data, args.llm_model, args.conf)
    print(f"\n✅ 통합 HTML 생성 완료: {index_path}")


if __name__ == "__main__":
    main()
