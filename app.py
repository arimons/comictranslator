#!/usr/bin/env python3
"""Comic Translator review UI.

This is a local-only web app for reviewing TG anchors and Step 3 regions before
OpenAI OCR. It intentionally lives beside the Gradio wrapper instead of
replacing it.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import filecmp
import hashlib
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

from pipeline.project_paths import manifest_files, manifest_path, project_base
from pipeline.manual_guidance import build_effective_text_groups, load_json, write_json
from pipeline.region_refs import (
    SCHEME as REGION_REF_SCHEME,
    annotate_regions,
    dual_write_guidance,
    legacy_key_map,
    segment_index_by_ref,
    normalize_overlay_guidance,
    project_page,
    piece_texts_by_ref,
    reconcile_overlay_guidance,
    reconcile_speakers,
    tg_digest,
)
from pipeline.region_types import region_binding_key, regions_with_processing_basis
from pipeline.source_library import SourceLibrary, atomic_link, digest as source_digest
from pipeline.image_store import find_image, image_file, link_image, remove_image, save_image
from pipeline.page_preparation import build_plan, detect_uniform_margin_rect, is_split_page, split_in_place
from pipeline.page_crop import crop_page_artifacts, split_page_artifacts
from pipeline.page_rebase import rebase_on_final, restore_before_rebase
from pipeline.page_renumber import renumber_session_pages
from pipeline.project_finish import finish_project, plan_finish
from pipeline.image_generation_bridge import ImageGenerationStore  # noqa: F401 (routers가 app_module로 쓴다)
from pipeline.openai_image_redraw import redraw_image_with_openai
from pipeline.openai_tasks import IMAGE_MODEL
from pipeline.pipeline_runner import DEFAULT_FONT, run_single_image, stream_subprocess
from pipeline.render_text_overlay import apply_text_overlay
from pipeline.running_pages import OutputBackup, RunningPages
from pipeline.work_glossary import (GlossaryStore, cv_page_text, glossary_snapshot, match_works, series_for_folder,
                                    page_region_contexts, page_speakers, region_context_prompt, speaker_prompt)
from pipeline.work_glossary import NARRATION, REGION_CONTEXT_LIMIT, character_map  # noqa: F401 (routers가 app_module로 쓴다)
from routers import analysis as analysis_routes, final as final_routes, glossary as glossary_routes
from routers import restore as restore_routes, sessions as sessions_routes, system as system_routes

load_dotenv()

from pipeline.paths import (REPO_ROOT as ROOT, WEB_DIR as UI_DIR, PROJECTS_DIR as SESSION_ROOT,
                            INPUT_CACHE_DIR, CV_CACHE_DIR, ANALYSIS_CACHE_DIR, GLOSSARY_DIR, DATA_HOME, export_directory)
# 2026-12-02: Step 1-2 기본 텍스트 검출기를 로컬 CTD ONNX로 전환하고 text_style_metrics 극성 보정을 적용해
# 분석 결과가 달라지므로 해시 캐시 버전을 올린다. 기존 프로젝트의 저장된 work/ 파일은 그대로 유지된다.
ANALYSIS_CACHE_VERSION = "2026-12-02-ctd-local-v1"
ANALYSIS_CACHE_COMPATIBLE_VERSIONS = {
    ANALYSIS_CACHE_VERSION,
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
logger = logging.getLogger(__name__)
PYTHON = sys.executable
DEFAULT_ANALYZE_WORKERS = 4
LOAD_CACHE_SYNC_LIMIT = 10
IMPORT_CACHE_SYNC_LIMIT = 0
OCR_SKIP_REASON_ANALYSIS_NOT_RUN = "analysis_not_run"
OCR_SKIP_REASON_NO_REGIONS = "no_ocr_regions"
OCR_SKIP_REASON_MISSING_SHEET = "missing_ocr_sheet"
_LOAD_HYDRATE_LOCK = threading.Lock()
_LOAD_HYDRATE_RUNNING: set[tuple[str, str]] = set()
_GLOSSARY_STORES: dict[str, GlossaryStore] = {}
_GLOSSARY_STORE_LOCK = threading.Lock()
# 이미지 경로를 연달아 바꾸면 요청이 겹쳐 먼저 저장한 작업이 사라진다. 읽고 다시 쓰는 동안 하나씩 처리한다.
_IMAGE_ROUTES_LOCK = threading.Lock()
# 전체 다시 그리기를 하고 있는 프로젝트. 홈과 편집기에서 같은 프로젝트를 겹쳐 그리지 않게 한다.
_OVERLAY_REDRAW_SESSIONS: set[str] = set()


def glossary_store() -> GlossaryStore:
    root = GLOSSARY_DIR
    with _GLOSSARY_STORE_LOCK:
        key = str(root)
        if key not in _GLOSSARY_STORES:
            _GLOSSARY_STORES[key] = GlossaryStore(root)
        return _GLOSSARY_STORES[key]


def glossary_binding_path(session_id: str) -> Path:
    return session_dir(session_id) / "work" / "glossary_binding.json"


def glossary_payload(session_id: str) -> dict:
    # 조회가 빈 프로젝트를 만들지 않도록 ensure_session을 쓰지 않는다.
    if not session_file(session_id).is_file():
        raise ValueError("프로젝트를 찾을 수 없습니다.")
    glossary = session_glossary(session_id)  # 원본 폴더 기준 자동 연결도 여기서 일어난다
    binding = load_json(glossary_binding_path(session_id), default={})
    # 저장된 CV만으로 후보를 계산한다(연결 후에도 '변경'에서 보여 준다). 연결은 편집기가 POST로 한다.
    session = load_json(session_file(session_id), default={})
    return {"glossary": glossary, "works": glossary_store().list_works(),
            "binding": {key: binding.get(key) for key in ("matched_by", "hits")} if binding else None,
            "match": match_works(cv_page_text(session, session_dir(session_id) / "work"), glossary_store().all_memos())}


def speakers_path(session_id: str, image_id: str) -> Path:
    if not re.fullmatch(r"[\w.-]+", image_id):
        raise ValueError("잘못된 페이지 ID입니다.")
    return session_dir(session_id) / "work" / "speakers" / f"{image_id}.json"


def page_speaker_map(session_id: str, image_id: str) -> dict[str, str]:
    return load_json(speakers_path(session_id, image_id), default={}).get("by_tg", {})


def _annotated_page_regions(record_or_regions_json: Any, guidance: dict | None = None) -> list[dict[str, Any]]:
    """regions.json의 영역에 region_ref 등을 붙여 돌려준다(읽기 전용)."""
    payload = load_json(Path(record_or_regions_json), default={})
    raw = payload.get("regions") if isinstance(payload, dict) else None
    return annotate_regions(raw if isinstance(raw, list) else [], guidance)


def reconciled_speaker_store(record: dict[str, Any], stored: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """화자·번역 메모 저장소를 현재 영역 기준으로 맞춘 사본과 보고, 영역 참조가 붙은 현재 영역을 돌려준다. 파일은 쓰지 않는다."""
    guidance = load_json(Path(record["guidance_json"]), default={}) if record.get("guidance_json") else {}
    regions = _annotated_page_regions(record["regions_json"], guidance if isinstance(guidance, dict) else None)
    if stored is None:
        stored = load_json(speakers_path(record["session_id"], record["id"]), default={}) if record.get("session_id") else {}
    store, report = reconcile_speakers(stored, regions)
    return store, report, regions


def _speaker_stash(stored: dict[str, Any], store: dict[str, Any]) -> dict[str, Any]:
    """합침 때 보관된 서로 다른 번역 메모. 저장 경로가 `{**stored}`로 쓰므로 reconcile 결과의 보관분을 함께 실어 준다."""
    merged = {**(stored.get("unmatched_context_by_region_ref") or {}), **(store.get("unmatched_context_by_region_ref") or {})}
    return {"unmatched_context_by_region_ref": merged} if merged else {}


def session_glossary(session_id: str) -> dict | None:
    # 번역·통번역 재생성이 편집기를 열지 않은 프로젝트에서도 같은 메모를 쓰도록 여기서도 연결을 시도한다
    try:
        auto_bind_glossary(session_id)
    except (OSError, ValueError):
        pass
    binding = load_json(glossary_binding_path(session_id), default={})
    return glossary_store().read(binding["work_id"]) if binding.get("work_id") else None


def project_source_folder(data: dict[str, Any]) -> str | None:
    """프로젝트 원본 폴더(원본 라이브러리에 등록된 경로). 원본 참조가 없으면(브라우저 업로드) None."""
    roots = source_library().roots()
    for item in data.get("images", []):
        root = roots.get((item.get("source_ref") or {}).get("root_id") or "")
        if root and root.get("path"):
            return root["path"]
    return None


def auto_bind_glossary(session_id: str, *, create: bool = True) -> dict | None:
    """원본 폴더 기준으로 작품 메모를 서버에서 연결한다. 이미 연결했거나 '작품 없음'을 골랐으면 건드리지 않는다.

    권 폴더(v01, 3권 등)에서 가져왔으면 상위 폴더가 작품이다. 그 이름이 기록된 메모가 있으면 연결하고,
    없으면(create=True일 때, 권 폴더만) 그 이름으로 빈 메모를 만들어 연결한다. 기본 검출기(CTD)는 글자를 읽지 않아
    CV 글자 대조로는 연결할 수 없어서 이 방법을 쓴다.
    """
    path = glossary_binding_path(session_id)
    if load_json(path, default={}):
        return None
    data = load_json(session_file(session_id), default={})
    found = series_for_folder(project_source_folder(data))
    if not found:
        return None
    series, volume_folder = found
    store = glossary_store()
    wid = store.find_by_series(series)
    if not wid:
        if not (create and volume_folder):
            return None
        wid = store.create(series)  # 같은 제목 메모가 있으면 그 메모를 쓴다
        store.add_series(wid, series)
    binding = {"work_id": wid, "matched_by": "folder", "hits": [series[:40]]}
    write_json(path, binding)
    return binding


def remember_project_series(session_id: str, wid: str) -> None:
    """직접 연결한 메모에 이 프로젝트의 원본 폴더 기준 작품 이름을 남긴다. 다음 권부터 자동으로 연결된다."""
    data = load_json(session_file(session_id), default={})
    found = series_for_folder(project_source_folder(data))
    if found:
        glossary_store().add_series(wid, found[0])


def session_glossary_snapshot(session_id: str) -> dict:
    data = session_glossary(session_id)
    return glossary_snapshot(data)


ANALYSIS_CACHE_ARTIFACTS = {
    "cv_json": "cv.json",
    "text_groups_json": "text_groups.json",
    "regions_json": "regions.json",
    "indexed_sheet_jpg": "indexed_sheet.jpg",
    "masked_jpg": "masked.jpg",
    "cleaning_layer_png": "cleaning_layer.png",
    "bubble_vis_jpg": "bubble_vis.jpg",
    "ctd_seg_png": "ctd_seg.png",
}
ANALYSIS_CACHE_LINK_ARTIFACTS = {
    "indexed_sheet_jpg",
    "masked_jpg",
    "cleaning_layer_png",
    "bubble_vis_jpg",
    "ctd_seg_png",
}
ANALYSIS_CACHE_REQUIRED = (
    "text_groups_json",
    "regions_json",
    "indexed_sheet_jpg",
    "masked_jpg",
    "bubble_vis_jpg",
)
GUIDANCE_OUTPUT_ARTIFACTS = {
    "effective_text_groups_json": "text_groups_effective.json",
    "guidance_report_json": "manual_guidance_report.json",
    "regions_json": "regions.json",
    "indexed_sheet_jpg": "indexed_sheet.jpg",
    "masked_jpg": "masked.jpg",
    "cleaning_layer_png": "cleaning_layer.png",
    "bubble_vis_jpg": "bubble_vis.jpg",
}
GUIDANCE_OUTPUT_REQUIRED = (
    "effective_text_groups_json",
    "guidance_report_json",
    "regions_json",
    "indexed_sheet_jpg",
    "masked_jpg",
    "bubble_vis_jpg",
)


class PagePreparationRequest(BaseModel):
    session_id: str
    revision: str | None = None


class PageSplitOverrideRequest(BaseModel):
    session_id: str
    image_id: str
    # auto: 자동 판정, keep: 가로 그대로, split: split_x에서 직접 나누기
    mode: str
    split_x: int | None = None


class PageSplitRequest(BaseModel):
    session_id: str
    # 분석·편집·번역 흔적이 있는 가로 페이지도 나눈다. 나누면 그 흔적은 원래 페이지에 남고 새 페이지에는 이어지지 않는다.
    include_worked: bool = False


def page_has_work(session_id: str, item: dict[str, Any]) -> bool:
    """가이드 편집·번역 결과가 있거나 처리 제외한 페이지. 나누면 그 작업이 새 페이지로 이어지지 않는다.

    자동 분석 결과만 있는 페이지는 작업 흔적으로 보지 않는다. 조각은 원본 CV를 잘라 다시 분석하므로 잃는 것이 없다.
    """
    record = image_record(session_id, Path(item["input_path"]), item.get("image_sha256"))
    return page_processing_excluded(session_id, item["id"]) or any(Path(record[key]).exists() for key in ("guidance_json", "integrated_json"))


def split_wide_pages_in_session(session_id: str, include_worked: bool = False) -> dict[str, Any]:
    """같은 프로젝트 안에서 가로 펼침을 오른쪽 → 왼쪽 두 쪽으로 나눈다(표지처럼 가운데 한 장은 가운데만 남긴다).

    원본 파일은 그대로 두고 프로젝트에 나눈 PNG를 저장한다. 작업 흔적이 있는 페이지는 기본으로 건너뛴다.
    """
    data = load_session(session_id)
    candidates = [item for item in sorted_image_records(data.get("images", [])) if not is_split_page(item)]
    plan = build_plan(candidates, numbered=False)
    by_id = {item["id"]: item for item in candidates}
    to_split: list[dict[str, Any]] = []
    skipped_worked: list[str] = []
    center_kept = 0
    for page in plan["pages"]:
        if page["mode"] == "keep":
            continue
        item = by_id[page["image_id"]]
        if not include_worked and page_has_work(session_id, item):
            skipped_worked.append(item.get("name") or item["id"])
            continue
        to_split.append(item)
        center_kept += page["mode"] == "center_crop"
    created: list[dict[str, Any]] = []
    if to_split:
        records = split_in_place(to_split, session_dir(session_id) / "input")
        try:
            split_ids = {item["id"] for item in to_split}
            created = [
                image_manifest_item(record["path"], file_sha256(record["path"]), {key: value for key, value in record.items() if key != "path"})
                for record in records
            ]
            data["images"] = [item for item in data.get("images", []) if item["id"] not in split_ids] + created
            data["page_preparation"] = {"reading_order": "rtl", "split_source_count": len(to_split), "output_count": len(created)}
            save_session(data)
        except Exception:
            for record in records:
                record["path"].unlink(missing_ok=True)
            raise
        hydrate_load_cache_for_records(session_id, created, sync_limit=IMPORT_CACHE_SYNC_LIMIT)
    return {
        "ok": True,
        "split_pages": len(to_split),
        "created": len(created),
        "center_kept": center_kept,
        "skipped_worked": skipped_worked,
        "images": session_image_summaries(session_id),
    }


def suggest_page_crop_in_session(session_id: str, image_id: str) -> dict[str, Any]:
    item = get_image(session_id, image_id)
    path = Path(item["input_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="페이지 이미지를 찾을 수 없습니다.")
    info = detect_uniform_margin_rect(path)
    return {
        "ok": True,
        "image_id": image_id,
        "name": item.get("name") or path.name,
        "input_url": file_url(path),
        **info,
    }


def crop_page_in_session(session_id: str, image_id: str, rect: list[int]) -> dict[str, Any]:
    """단일 페이지의 여백을 잘라 프로젝트 소유 PNG로 바꾸고, 기존 작업 좌표·산출물도 함께 맞춘다."""
    if not isinstance(rect, list) or len(rect) != 4:
        raise HTTPException(status_code=400, detail="자르기 영역은 [x, y, w, h] 4개 숫자여야 합니다.")
    data = load_session(session_id)
    item = next((img for img in data.get("images", []) if img.get("id") == image_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail=f"페이지를 찾을 수 없습니다: {image_id}")
    old_input_path = Path(item["input_path"])
    cx, cy, cw, ch = [int(round(float(v))) for v in rect]
    try:
        new_path, (orig_w, orig_h), (new_w, new_h) = crop_page_artifacts(
            session_base=session_dir(session_id),
            input_path=old_input_path,
            stem=image_id,
            crop_rect=[cx, cy, cw, ch],
            crop_cv_fn=crop_parent_cv_rows,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    applied_rect = [max(0, min(orig_w - 32, cx)), max(0, min(orig_h - 32, cy)), new_w, new_h]
    item.setdefault("parent_input_path", str(old_input_path.resolve() if old_input_path.is_symlink() else old_input_path))
    item["input_path"] = str(new_path)
    item["name"] = new_path.name
    item["image_sha256"] = file_sha256(new_path)
    item["input_storage"] = "derived"
    item.pop("source_ref", None)
    item.pop("source_status", None)
    item.pop("source_fallback_path", None)
    item["crop_rect"] = applied_rect
    item.update(spread_candidate_from_dimensions(new_w, new_h, new_path))
    save_session(data)
    return {
        "ok": True,
        "old_size": [orig_w, orig_h],
        "new_size": [new_w, new_h],
        "crop_rect": applied_rect,
        "image": page_record(session_id, image_id),
        "images": session_image_summaries(session_id),
    }


def rebase_page_on_translated_final(session_id: str, image_id: str) -> dict[str, Any]:
    """AI 통번역 이미지를 새 바탕으로 놓는다. 분석·번역은 비워지고, 호출한 쪽이 이어서 다시 돌린다."""
    refuse_while_running(session_id, "이 페이지의 바탕을 바꿀", image_id)
    data = load_session(session_id)
    item = next((img for img in data.get("images", []) if img.get("id") == image_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail=f"페이지를 찾을 수 없습니다: {image_id}")
    record = image_record(session_id, Path(item["input_path"]), item.get("image_sha256"), item, probe_image=False, include_detail=False)
    if not is_ai_translated_final(record):
        raise HTTPException(status_code=409, detail="AI 통번역이 적용된 페이지가 아닙니다.")
    old_input = Path(item["input_path"])
    try:
        new_input = rebase_on_final(
            base=session_dir(session_id), stem=image_id, stems=[img["id"] for img in data["images"]],
            input_path=old_input, final_path=Path(record["final_jpg"]), item=dict(item),
        )
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"바탕을 바꾸지 못했습니다: {exc}") from exc
    item["parent_input_path"] = item.get("parent_input_path") or item["input_path"]
    for key in ("source_ref", "source_status", "source_fallback_path"):
        item.pop(key, None)
    item.update({
        "input_path": str(new_input), "name": new_input.name, "image_sha256": file_sha256(new_input),
        "input_storage": "derived", "rebased_from_translation": True,
    })
    width, height = image_dimensions(new_input)
    item.update(spread_candidate_from_dimensions(width, height, new_input))
    save_session(data)
    return {"ok": True, "image": page_record(session_id, image_id)}


def undo_page_rebase(session_id: str, image_id: str) -> dict[str, Any]:
    """통번역 이미지를 바탕으로 삼기 전(통번역이 최종 출력이던 때)으로 되돌린다. 그 뒤에 한 편집은 보관함에 남는다."""
    refuse_while_running(session_id, "이 페이지를 되돌릴", image_id)
    data = load_session(session_id)
    index = next((i for i, img in enumerate(data.get("images", [])) if img.get("id") == image_id), None)
    if index is None:
        raise HTTPException(status_code=404, detail=f"페이지를 찾을 수 없습니다: {image_id}")
    try:
        restored = restore_before_rebase(
            base=session_dir(session_id), stem=image_id, stems=[img["id"] for img in data["images"]],
            input_path=Path(data["images"][index]["input_path"]),
        )
    except (OSError, KeyError) as exc:
        raise HTTPException(status_code=409, detail=f"되돌리지 못했습니다: {exc}") from exc
    data["images"][index] = restored
    save_session(data)
    return {"ok": True, "image": page_record(session_id, image_id)}


# 통번역 이미지를 바탕으로 삼은 페이지는 글이 이미 한국어다. 다시 번역하면 멀쩡한 문장이 바뀌므로 그대로 받아 적게 한다.
REBASED_PAGE_PROMPT = (
    "이 페이지의 글은 이미 한국어로 번역되어 있습니다. 다시 번역하거나 다듬지 말고, 보이는 한국어를 띄어쓰기와 문장부호까지 그대로 "
    "원문과 번역문에 똑같이 적으세요. 한국어로 바뀌지 않고 남은 일본어만 번역하세요."
)


class PageCropSuggestRequest(BaseModel):
    session_id: str
    image_id: str


class PageCropRequest(BaseModel):
    session_id: str
    image_id: str
    rect: list[int]


class PageSingleSplitRequest(BaseModel):
    session_id: str
    image_id: str
    split_x: int
    crop_rect: list[int] | None = None
    preserve_work: bool = True


def split_single_page_in_session(
    session_id: str,
    image_id: str,
    split_x: int,
    crop_rect: list[int] | None = None,
    preserve_work: bool = True,
) -> dict[str, Any]:
    """편집기에서 현재 페이지 한 장을 지정한 X 좌표에서 오른쪽 → 왼쪽 두 쪽으로 분할한다."""
    data = load_session(session_id)
    item = next((img for img in data.get("images", []) if img.get("id") == image_id), None)
    if item is None:
        raise HTTPException(status_code=404, detail=f"페이지를 찾을 수 없습니다: {image_id}")
    old_input_path = Path(item["input_path"])
    source_sha = item.get("source_image_sha256") or item.get("image_sha256")
    parent_origin = item.get("parent_input_path") or str(old_input_path.resolve() if old_input_path.is_symlink() else old_input_path)
    try:
        children, (orig_w, orig_h) = split_page_artifacts(
            session_base=session_dir(session_id),
            input_path=old_input_path,
            stem=image_id,
            split_x=split_x,
            crop_rect=crop_rect,
            preserve_work=preserve_work,
            crop_cv_fn=crop_parent_cv_rows,
        )
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=f"같은 이름의 분할 파일이 이미 있습니다: {Path(str(exc)).name}") from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    created_items: list[dict[str, Any]] = []
    for child in children:
        path = child["path"]
        created_items.append(
            image_manifest_item(
                path,
                file_sha256(path),
                {
                    "input_storage": "derived",
                    "parent_id": image_id,
                    "parent_name": item.get("name") or old_input_path.name,
                    "parent_input_path": parent_origin,
                    "source_image_sha256": source_sha,
                    "crop_rect": child["crop_rect"],
                    "page_side": child["side"],
                    "reading_order": "rtl",
                    "split_policy": "split",
                },
            )
        )
    data["images"] = [img for img in data.get("images", []) if img.get("id") != image_id] + created_items
    save_session(data)
    # 프로젝트 input 폴더 안의 기존 부모 링크/파생 파일만 정리한다(외부 원본은 건드리지 않음).
    input_dir = (session_dir(session_id) / "input").resolve()
    if old_input_path.parent.resolve() == input_dir:
        old_input_path.unlink(missing_ok=True)
    if not preserve_work:
        hydrate_load_cache_for_records(session_id, created_items, sync_limit=IMPORT_CACHE_SYNC_LIMIT)

    first_id = created_items[0]["id"]
    return {
        "ok": True,
        "old_size": [orig_w, orig_h],
        "created_ids": [c["id"] for c in created_items],
        "selected_id": first_id,
        "image": page_record(session_id, first_id),
        "images": session_image_summaries(session_id),
    }


class SessionRenumberRequest(BaseModel):
    session_id: str
    digits: int = 5


def refuse_while_running(session_id: str, action: str, image_id: str | None = None) -> None:
    """처리 중인 페이지의 파일을 옮기거나 지우면 결과가 엉뚱한 이름으로 저장된다. 끝날 때까지 막는다."""
    active = RUNNING_PAGES.active(session_id)
    if image_id is not None:
        active = {key: value for key, value in active.items() if key == image_id}
    if active:
        raise HTTPException(status_code=409, detail=f"번역·이미지 생성이 진행 중인 페이지가 {len(active)}장 있어 {action} 수 없습니다. 끝난 뒤 다시 시도하세요.")


def renumber_session_in_place(session_id: str, digits: int = 5) -> dict[str, Any]:
    """프로젝트의 모든 페이지와 연관 작업 파일을 현재 정렬 순서대로 5자리 순번(00001…)으로 통일한다."""
    refuse_while_running(session_id, "순번을 정리할")
    data = load_session(session_id)
    summary = renumber_session_pages(
        session_base=session_dir(session_id),
        images=data.get("images", []),
        sort_fn=sorted_image_records,
        save_fn=save_session,
        session_data=data,
        digits=max(3, min(8, int(digits))),
    )
    return {
        "ok": True,
        **summary,
        "images": session_image_summaries(session_id),
    }


def refuse_finish_while_busy(session_id: str) -> None:
    refuse_while_running(session_id, "작업 완료를 할")
    if active_restore_jobs(session_id):
        raise HTTPException(status_code=409, detail="AI 지우기·다시 그리기가 진행 중이라 작업 완료를 할 수 없습니다. 끝난 뒤 다시 시도하세요.")
    # 프로젝트를 연 직후에는 저장된 편집을 뒤에서 다시 적용하며 미리보기를 새로 쓴다.
    if load_hydration_pending(session_id):
        raise HTTPException(status_code=409, detail="프로젝트를 불러오며 저장된 편집을 적용하는 중이라 작업 완료를 할 수 없습니다. 잠시 뒤 다시 시도하세요.")


def session_finish_plan(session_id: str) -> dict[str, Any]:
    """'작업 완료'로 지울 파일 수와 줄어들 용량(지우지 않는다)."""
    load_session(session_id)
    with _RESTORE_STATE_LOCK:
        return plan_finish(session_dir(session_id)).summary()


def finish_session(session_id: str) -> dict[str, Any]:
    """비교·요청 이미지와 미리보기를 지운다. 확정 패치를 저장하는 쪽과 겹치지 않게 같은 잠금을 쓴다."""
    load_session(session_id)
    with _RESTORE_STATE_LOCK:
        refuse_finish_while_busy(session_id)
        return finish_project(session_dir(session_id))


class ImportPathRequest(BaseModel):
    path: str
    session_id: str | None = None
    recursive: bool = True


class SessionMetaRequest(BaseModel):
    session_id: str
    project_name: str = ""


class SessionLastPageRequest(BaseModel):
    session_id: str
    image_id: str


class SessionFontScaleRequest(BaseModel):
    session_id: str
    preset: str = ""  # 비우면 프리셋은 그대로 둔다
    body_font_pt: int | None = None  # 대표 글자 크기. None이면 그대로 두고, 0이면 끈다
    font_set: str | None = None  # 프로젝트 폰트 세트 id. None/빈 값이면 그대로 둔다
    source_fonts: dict[str, str] | None = None  # 원본 서체 종류 → 글자 스타일. None이면 그대로 둔다
    source_sizes: bool | None = None  # 글자 크기를 원본 크기 비율에 맞출지. None이면 그대로 둔다
    redraw: bool = False  # 바꿀 설정이 없어도 지금 설정으로 모두 다시 그린다(홈의 전체 다시 그리기)
    font_path: str | None = None


class SessionOcrModelRequest(BaseModel):
    session_id: str
    ocr_model: str = ""  # 빈 값이면 서버 기본 모델


class SessionImageRoutesRequest(BaseModel):
    session_id: str
    routes: dict[str, str]  # 바꿀 작업만 {작업: 경로}. 빈 경로는 기본값으로 되돌린다(pipeline/image_routes.py)


class ImageRouteCheckRequest(BaseModel):
    route: str


class GlossaryBindRequest(BaseModel):
    session_id: str
    work_id: str | None = None
    title: str = ""
    matched_by: str = "user"
    hits: list[str] = []


class GlossarySaveRequest(BaseModel):
    session_id: str
    work_id: str
    title: str | None = None
    characters: list[dict] = []
    terms: list[dict] = []
    notes: str = ""


class GlossaryDraftRequest(BaseModel):
    session_id: str
    work_id: str
    url: str
    text: str = ""


class SpeakerRequest(BaseModel):
    session_id: str
    image_id: str
    tg_ids: list[int] = []
    region_id: int | None = None
    region_key: str | None = None
    region_ref: str | None = None
    character_id: str | None = None


class RegionContextRequest(BaseModel):
    session_id: str
    image_id: str
    region_id: int | None = None
    region_key: str | None = None
    region_ref: str | None = None
    text: str = ""


class PageRefRequest(BaseModel):
    session_id: str
    image_id: str


class SessionDeleteRequest(BaseModel):
    session_id: str


class AnalyzeRequest(BaseModel):
    session_id: str
    image_id: str = "all"
    force: bool = False
    max_workers: int = DEFAULT_ANALYZE_WORKERS
    # "text_groups"면 Step 1-2(CV·글자 묶음)까지만 한다. Step 3(LaMa 지우기)는 /api/guidance가 영역 확정 뒤에 돌린다.
    stop_after: str = "pre_ocr"


class GuidanceRequest(BaseModel):
    session_id: str
    image_id: str
    guidance: dict[str, Any]


class ClearGuidanceRequest(BaseModel):
    session_id: str
    image_id: str


class RemoveImageRequest(BaseModel):
    session_id: str
    image_id: str


class RunFinalRequest(BaseModel):
    session_id: str
    image_id: str
    extra_prompt: str = ""
    font_path: str | None = None
    tracking_offset: int | None = None
    overlay_guidance: dict[str, Any] | None = None
    max_workers: int = 1
    force: bool = False
    ocr_model: str | None = None
    # True면 overlay_guidance를 기존 파일과 병합하지 않고 그대로 저장한다(OverlayRequest.replace와 같은 의미).
    replace: bool = False
    # image_id가 "batch"일 때 처리할 페이지 목록. 확인한 페이지를 모아 백그라운드로 번역할 때 쓴다.
    image_ids: list[str] = []


class OverlayRequest(BaseModel):
    session_id: str
    image_id: str
    overlay_guidance: dict[str, Any]
    font_path: str | None = None
    tracking_offset: int | None = None
    # True면 기존 파일과 병합하지 않고 그대로 저장한다. 편집기가 전체 상태를 보낼 때 쓰며,
    # 실행 취소·수동값 초기화로 지운 키가 병합 때문에 되살아나지 않게 한다.
    replace: bool = False


class RestoreAutoMaskRequest(BaseModel):
    session_id: str
    image_id: str
    dilate_px: int = 4
    polarity: str = "auto"
    threshold: int | None = None
    min_area: int = 10
    use_region_seeds: bool = True
    extra_seed_rects: list[list[int]] = []
    save: bool = True  # False면 저장하지 않고 PNG만 돌려준다(편집 중인 마스크에 합칠 때)


class RestoreMaskRequest(BaseModel):
    session_id: str
    image_id: str
    mask_png: str


class RestoreRunRequest(BaseModel):
    session_id: str
    image_id: str
    engine: str = "lama"
    context_rect: list[int]
    mask_png: str | None = None
    resolution: str = "original"
    feather_px: int = 0
    source: str = "masked"


class RestoreAcceptRequest(BaseModel):
    session_id: str
    image_id: str
    job_id: str


class SfxAreaItem(BaseModel):
    """다시 그릴 효과음 하나: 쪽 위에 그린 사각형과 그 자리에 그릴 한국어."""
    rect: list[float]  # [x, y, w, h], 원본 좌표
    korean: str = ""  # 그릴 한국어. 비우면 모델이 옮긴다
    original: str = ""  # 일본어 읽기(선택)
    layout: str = ""  # 배치 지시(선택)


class AiEraseRequest(BaseModel):
    session_id: str
    image_id: str
    quality: str | None = None  # 비우면 모델별 기본값: gpt-image medium, Gemini low(1K가 반투명 말풍선을 주변 색에 더 잘 맞춤)
    ocr_model: str | None = None  # 세션의 OCR·번역 모델. gemini-*이면 Gemini 이미지 모델로 지운다
    region_id: int | None = None  # 주면 그 영역(R 번호)의 크롭만 보내 그 영역만 지운다. 비우면 쪽 전체
    extra_region_ids: list[int] = []  # 영역 모드에서 함께 지울 영역들. 영역들을 모두 감싸는 크롭 하나로 한 번에 보낸다
    scope: str = "page"  # 쪽 전체 모드의 범위: page=쪽 전체 글자, regions=영역(R) 안의 글자 획만(영역 밖 효과음 등은 원본 유지)
    include_sfx: bool = False  # scope=regions일 때 효과음 위치도 함께 찾아(요청 1회 추가) 그 박스까지 지우고, 박스를 영역 후보로 돌려준다
    mode: str = "erase"  # erase=글자 지우기, redraw=영역 모드에서 효과음을 한국어로 다시 그리기
    redraw_text: str | None = None  # redraw에서 그릴 한국어. 비우면 영역의 번역문, 그것도 없으면 모델이 옮긴다
    redraw_layout: str | None = None  # redraw에서 글자 배치 지시(예: 받침 ㅇ을 아래로 떨어뜨려). 프롬프트에 덧붙인다
    # redraw에서 다시 그릴 효과음들. 하나하나가 서로 다른 효과음이고, 한 번에 보내되 패치는 효과음마다 따로 남긴다(scope=area).
    # 효과음은 영역(R)으로 잘 잡히지 않아 영역 대신 이것을 쓴다. 주면 region_id는 무시한다.
    areas: list[SfxAreaItem] = []
    # areas를 그릴 바탕. original=원본에서 그려 배경 복원 패치로, final=AI 통번역 이미지에서 그려 최종 출력에 바로 얹는다(좌표도 그 이미지 기준)
    target: Literal["original", "final"] = "original"
    engine: str | None = None  # 이번 한 번만 쓸 경로(openai / vertex / gemini / codex). 비우면 프로젝트 설정(image_routes), 그것도 없으면 기본 경로


class SfxSuggestRequest(BaseModel):
    session_id: str
    image_id: str
    region_id: int | None = None
    rects: list[list[float]] = []  # 직접 그린 효과음 사각형. 주면 영역 대신 이것을 본다
    target: Literal["original", "final"] = "original"  # rects의 좌표 기준. 장면은 일본어가 남아 있는 원본에서 본다
    original: str | None = None  # 알고 있는 일본어 읽기(효과음 찾기 결과 등)
    extra_region_ids: list[int] = []  # 한 효과음이 여러 영역으로 나뉘어 잡혔을 때 함께 보낸다(「ギ」와 「ン」처럼)
    ocr_model: str | None = None  # 비우면 프로젝트의 OCR·번역 모델로 묻는다


class SfxLocateRequest(BaseModel):
    session_id: str
    image_id: str
    ocr_model: str | None = None  # 비우면 프로젝트의 OCR·번역 경로 모델로 찾는다


class RestoreDotFillRequest(BaseModel):
    session_id: str
    image_id: str
    strokes: list[dict[str, Any]] = []
    rects: list[list[float]] = []
    polygons: list[list[list[float]]] = []
    # 도장 모드: 칠한 곳을 이만큼(dx, dy) 떨어진 자리에서 그대로 복사한다. 없으면 주변에서 비슷한 도트를 찾는다.
    clone_offset: list[float] | None = None


class RestorePatchRemoveRequest(BaseModel):
    session_id: str
    image_id: str
    patch_id: str


class GenerateMissingFinalRequest(BaseModel):
    session_id: str
    image_ids: list[str] = []
    model: str = ""  # 비우면 프로젝트 설정의 통번역 경로(image_routes.translate)
    prompt_guide: str = ""
    analyze_first: bool = True
    text_model: str = "gpt-6.1-terra"
    quality: str = "medium"
    size: str = "match_input"
    output_format: str = "jpeg"
    output_compression: int | None = 92
    max_workers: int = DEFAULT_ANALYZE_WORKERS
    force: bool = False


class SourceFolderRequest(BaseModel):
    session_id: str
    folder: str
    revision: str | None = None


def now_id() -> str:
    return dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def session_dir(session_id: str) -> Path:
    safe = "".join(ch for ch in session_id if ch.isalnum() or ch in {"_", "-"})
    if not safe:
        raise HTTPException(status_code=400, detail="Invalid session id")
    return SESSION_ROOT / safe


def source_library():
    return SourceLibrary(SESSION_ROOT.parent)


def session_file(session_id: str) -> Path:
    return manifest_path(session_dir(session_id))


def ensure_session(session_id: str | None = None) -> dict[str, Any]:
    """프로젝트를 읽고, 없으면 만든다. 새 프로젝트를 만드는 경로(새로 만들기·올리기·가져오기)만 쓴다.

    조회·수정은 load_session을 쓴다. 지워졌거나 다른 기기에 있는 프로젝트를 조회만 해도 빈 프로젝트가 생기지 않게 하려는 것이다.
    """
    sid = session_id or now_id()
    base = session_dir(sid)
    base.mkdir(parents=True, exist_ok=True)
    for child in ("input", "work", "output", "output/final"):
        (base / child).mkdir(parents=True, exist_ok=True)
    path = session_file(sid)
    if path.exists():
        data = load_json(path, default={})
    else:
        data = {"session_id": sid, "created_at": dt.datetime.now().isoformat(timespec="seconds"), "images": []}
        write_json(path, data)
    return source_library().refresh(data, base)


def load_session(session_id: str) -> dict[str, Any]:
    """있는 프로젝트만 읽는다. 없으면 아무것도 만들지 않고 404를 낸다(구 session.json도 있는 것으로 본다)."""
    if not session_id or not session_file(session_id).is_file():
        raise HTTPException(status_code=404, detail="프로젝트를 찾을 수 없습니다.")
    return ensure_session(session_id)


def save_session(data: dict[str, Any]) -> None:
    data["images"] = sorted_image_records(data.get("images", []))
    portable = {**data, "images": [{k:v for k,v in p.items() if k != "source_status"} for p in data["images"]]}
    write_json(session_dir(data["session_id"]) / "project.json", portable)


def last_page_path(session_id: str) -> Path:
    """프로젝트별 마지막으로 보던 페이지 기록. 여러 기기·브라우저에서 서버에 접속해도 같은 쪽에서 이어 가게 한다.

    project.json은 여러 작업이 읽고 다시 쓰므로 페이지를 넘길 때마다 쓰지 않고 작은 파일에 따로 둔다."""
    return session_dir(session_id) / "work" / "last_page.json"


def load_last_page(session_id: str) -> dict[str, Any]:
    data = load_json(last_page_path(session_id), default={})
    return data if isinstance(data, dict) else {}


def save_last_page(session_id: str, image_id: str) -> dict[str, Any]:
    images = load_session(session_id).get("images", [])
    ids = [item.get("id") for item in sorted_image_records(images)]
    if image_id not in ids:
        raise HTTPException(status_code=404, detail=f"페이지를 찾을 수 없습니다: {image_id}")
    record = {"image_id": image_id, "page_number": ids.index(image_id) + 1, "updated_at": dt.datetime.now().isoformat(timespec="seconds")}
    path = last_page_path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json(path, record)
    return record


def delete_session(session_id: str) -> None:
    base = session_dir(session_id)
    if base.exists():
        shutil.rmtree(base)


def session_home_progress(base: Path, images: list[dict[str, Any]], updated_ts: float) -> dict[str, Any]:
    """홈 요약은 파일 존재·시각만 읽는다. 결과 생성과 수동 검토 완료를 혼동하지 않는다."""
    analysis_count = final_count = 0
    for image in images:
        stem = Path(image.get("input_path") or image.get("name") or image["id"]).stem
        json_dir = base / "work" / "json"
        tracked = {
            "analysis": json_dir / f"{stem}_regions.json",
            "final": base / "output" / "final" / f"{stem}_final.jpg",
            "integrated": json_dir / f"{stem}_integrated.json",
            "guidance": json_dir / f"{stem}_manual_guidance.json",
            "overlay": json_dir / f"{stem}_overlay_guidance.json",
            "restore": base / "work" / "restore" / stem / "state.json",
        }
        for kind, path in tracked.items():
            try:
                stat = path.stat()
                if not path.is_file():
                    continue
            except OSError:
                continue
            updated_ts = max(updated_ts, stat.st_mtime)
            if kind == "analysis":
                analysis_count += 1
            elif kind == "final":
                final_count += 1
    manual_reviewed_count = 0
    review_path = base / "work" / "review_state.json"
    try:
        if review_path.is_file():
            updated_ts = max(updated_ts, review_path.stat().st_mtime)
            review_data = load_json(review_path, default={})
            reviewed_map = review_data.get("manual_reviewed") if isinstance(review_data, dict) else None
            if isinstance(reviewed_map, dict):
                valid_ids = {str(img.get("id")) for img in images if img.get("id")}
                manual_reviewed_count = sum(1 for img_id, done in reviewed_map.items() if done is True and img_id in valid_ids)
    except OSError:
        pass
    return {
        "analysis_count": analysis_count,
        "final_count": final_count,
        "manual_reviewed_count": manual_reviewed_count,
        "_updated_ts": updated_ts,
    }


def list_recent_sessions(limit: int | None = 10, offset: int = 0) -> list[dict[str, Any]]:
    return recent_sessions_page(limit, offset)[0]


def project_ocr_model(session_id: str) -> str | None:
    """프로젝트에 저장된 OCR·번역 모델. 요청에 모델이 없으면 이것을 쓴다(기기마다 경로가 달라지지 않게)."""
    try:
        value = load_json(session_file(session_id), default={}).get("ocr_model")
    except Exception:  # noqa: BLE001 - 읽기 실패는 기본 모델로
        return None
    return value if isinstance(value, str) and value else None


def project_image_route(session_id: str, job: str) -> str | None:
    """프로젝트 설정에서 직접 고른 이미지 경로 id. 고르지 않았으면 None(기본 경로)."""
    from pipeline.image_routes import clean_routes

    try:
        return clean_routes(load_json(session_file(session_id), default={}).get("image_routes")).get(job)
    except Exception:  # noqa: BLE001 - 읽기 실패는 기본 경로로
        return None


def with_translate_model(req: GenerateMissingFinalRequest) -> GenerateMissingFinalRequest:
    """요청에 이미지 모델이 없으면 프로젝트 설정의 통번역 경로로 채운다(기록에도 실제 모델이 남게)."""
    from pipeline.image_routes import model_for

    if req.model:
        return req
    return req.model_copy(update={"model": model_for("translate", project_image_route(req.session_id, "translate"))})


def _last_page_summary(base: Path, images: list[dict[str, Any]]) -> dict[str, Any]:
    data = load_json(base / "work" / "last_page.json", default={})
    image_id = data.get("image_id") if isinstance(data, dict) else None
    ids = [item.get("id") for item in sorted_image_records(images)]
    if not image_id or image_id not in ids:
        return {}
    return {"last_image_id": image_id, "last_page_number": ids.index(image_id) + 1, "last_page_at": data.get("updated_at", "")}


def recent_sessions_page(limit: int | None, offset: int = 0, sort: str = "recent") -> tuple[list[dict[str, Any]], int]:
    """(해당 구간의 프로젝트 목록, 합쳐진 뒤 전체 프로젝트 수). limit=None이면 offset부터 끝까지.

    sort="recent"는 최근 작업순, "name"은 프로젝트 이름(없으면 원본 폴더명) 자연순이다.
    """
    from pipeline.font_sets import effective_font_set
    from pipeline.source_font_size import effective_font_scale_preset

    raw_sessions: list[dict[str, Any]] = []
    for session_json in manifest_files(SESSION_ROOT):
        data = load_json(session_json, default={})
        images = sorted_image_records(data.get("images", []))
        if not images:
            continue
        progress = session_home_progress(session_json.parent, images, session_json.stat().st_mtime)
        mtime = progress["_updated_ts"]
        image_hashes = [item.get("image_sha256") for item in images if item.get("image_sha256")]
        image_hash_set = set(image_hashes)
        first_input = Path(images[0].get("input_path", ""))
        raw_sessions.append({
            "session_id": data.get("session_id") or session_json.parent.name,
            "project_name": data.get("project_name", ""),
            "ocr_model": data.get("ocr_model", ""),
            "font_set": effective_font_set(data),
            "font_scale_preset": effective_font_scale_preset(data),
            "source_folder_name": data.get("source_folder_name", ""),
            "created_at": data.get("created_at", ""),
            "updated_at": dt.datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
            "image_count": len(images),
            "first_image": images[0].get("name", ""),
            "thumbnail_url": file_url(first_input),
            # 마지막으로 보던 페이지(어느 기기에서든). 홈 카드와 '이어서 작업'이 쓴다.
            **_last_page_summary(session_json.parent, images),
            "_updated_ts": mtime,
            "_image_hashes": image_hash_set,
            **progress,
        })
    raw_sessions.sort(key=lambda item: item.get("_updated_ts", 0), reverse=True)

    grouped: list[dict[str, Any]] = []
    for session in raw_sessions:
        hashes = session.get("_image_hashes") or set()
        if not hashes:
            grouped.append(session)
            continue
        should_add = True
        for existing in list(grouped):
            existing_hashes = existing.get("_image_hashes") or set()
            if not existing_hashes:
                continue
            if hashes == existing_hashes or hashes < existing_hashes:
                should_add = False
                break
            if hashes > existing_hashes:
                grouped.remove(existing)
        if should_add:
            grouped.append(session)

    grouped.sort(key=lambda item: item.get("_updated_ts", 0), reverse=True)
    if sort == "name":
        grouped.sort(key=lambda item: natural_name_key(item.get("project_name") or item.get("source_folder_name") or item["session_id"]))
    sessions: list[dict[str, Any]] = []
    end = None if limit is None else offset + limit
    for item in grouped[offset:end]:
        item = dict(item)
        item.pop("_updated_ts", None)
        item.pop("_image_hashes", None)
        sessions.append(item)
    return sessions, len(grouped)


def natural_name_key(value: str) -> tuple[Any, ...]:
    parts = re.split(r"(\d+)", Path(value).name.casefold())
    return tuple(int(part) if part.isdigit() else part for part in parts)


def sorted_image_records(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda item: natural_name_key(item.get("name") or item.get("input_path") or item.get("id") or ""))


def image_dimensions(path: Path) -> tuple[int | None, int | None]:
    try:
        with Image.open(path) as image:
            return int(image.width), int(image.height)
    except Exception:
        return None, None


def estimate_horizontal_margins(path: Path) -> dict[str, Any]:
    try:
        with Image.open(path) as image:
            gray = image.convert("L")
            gray.thumbnail((512, 512))
            threshold = gray.point(lambda pixel: 255 if pixel < 245 else 0)
            bbox = threshold.getbbox()
            if not bbox:
                return {"left_margin_ratio": 0.0, "right_margin_ratio": 0.0, "spread_layout": "blank"}
            width = gray.width
            left_ratio = bbox[0] / max(1, width)
            right_ratio = (width - bbox[2]) / max(1, width)
            if left_ratio >= 0.18 and right_ratio >= 0.18:
                layout = "center_content"
            elif left_ratio >= 0.38 or right_ratio >= 0.38:
                layout = "half_blank"
            elif left_ratio <= 0.08 and right_ratio <= 0.08:
                layout = "double_page"
            else:
                layout = "wide_page"
            return {
                "left_margin_ratio": round(left_ratio, 4),
                "right_margin_ratio": round(right_ratio, 4),
                "spread_layout": layout,
            }
    except Exception:
        return {"left_margin_ratio": None, "right_margin_ratio": None, "spread_layout": "unknown"}


def spread_candidate_from_dimensions(width: int | None, height: int | None, path: Path | None = None) -> dict[str, Any]:
    if not width or not height:
        return {"wide_spread_candidate": False}
    ratio = width / max(1, height)
    margins = estimate_horizontal_margins(path) if path else {}
    return {
        "width": width,
        "height": height,
        "aspect_ratio": round(ratio, 4),
        "wide_spread_candidate": ratio >= 1.25,
        **margins,
    }


def spread_candidate_from_manifest(item: dict[str, Any]) -> dict[str, Any] | None:
    width = item.get("width")
    height = item.get("height")
    if not width or not height:
        return None
    ratio = width / max(1, height)
    return {
        "width": width,
        "height": height,
        "aspect_ratio": item.get("aspect_ratio", round(ratio, 4)),
        "wide_spread_candidate": item.get("wide_spread_candidate", ratio >= 1.25),
        **{
            key: item[key]
            for key in ("left_margin_ratio", "right_margin_ratio", "spread_layout")
            if key in item
        },
    }


def image_manifest_item(path: Path, image_hash: str | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    width, height = image_dimensions(path)
    item = {
        "id": path.stem,
        "name": path.name,
        "input_path": str(path),
        "image_sha256": image_hash,
        **spread_candidate_from_dimensions(width, height, path),
    }
    if extra:
        item.update(extra)
    return item


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_record_hash(item: dict[str, Any]) -> str:
    if item.get("source_status") == "missing":raise HTTPException(status_code=409,detail="원본 폴더를 다시 연결하세요")
    image_hash = item.get("image_sha256")
    if image_hash:
        return image_hash
    image_hash = file_sha256(Path(item["input_path"]))
    item["image_sha256"] = image_hash
    return image_hash


def input_cache_path(image_hash: str, suffix: str) -> Path:
    clean_suffix = suffix.lower() if suffix else ".img"
    return INPUT_CACHE_DIR / image_hash[:2] / f"{image_hash}{clean_suffix}"


def cache_input_file(src: Path, image_hash: str | None = None) -> tuple[str, Path]:
    image_hash = image_hash or file_sha256(src)
    cache_path = input_cache_path(image_hash, src.suffix)
    if not cache_path.exists():
        _copy_file(src, cache_path)
    return image_hash, cache_path


def link_cached_input(src: Path, dest: Path, image_hash: str | None = None) -> tuple[str, Path]:
    image_hash, cache_path = cache_input_file(src, image_hash)
    _link_or_copy_file(cache_path, dest)
    return image_hash, cache_path


def cv_cache_path(image_hash: str) -> Path:
    return CV_CACHE_DIR / image_hash[:2] / f"{image_hash}_cv.json"


def analysis_cache_dir(image_hash: str) -> Path:
    return ANALYSIS_CACHE_DIR / image_hash[:2] / image_hash


def _copy_file(src: Path, dest: Path) -> None:
    # 임시 작업 폴더에서 완성한 JSON도 프로젝트 저장 경계에서 상대 경로로 바꾼다.
    # byte 복사만 하면 임시 출력 단계의 절대 경로가 프로젝트에 다시 유입된다.
    if src.suffix == ".json" and (project_base(src) is not None or project_base(dest) is not None):
        sentinel = object()
        payload = load_json(src, sentinel)
        if payload is not sentinel:
            write_json(dest, payload)
            return
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dest.exists() and src.samefile(dest):
            return
    except OSError:
        pass
    tmp = dest.with_name(f".{dest.name}.{threading.get_ident()}.tmp")
    try:
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink()
        shutil.copy2(src, tmp)
        tmp.replace(dest)
    finally:
        if tmp.exists() or tmp.is_symlink():
            try:
                tmp.unlink()
            except OSError:
                pass


def _link_or_copy_file(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        if dest.exists() and src.samefile(dest):
            return
    except OSError:
        pass
    try:
        if dest.exists() or dest.is_symlink():
            dest.unlink()
        dest.symlink_to(os.path.relpath(src.resolve(), dest.parent.resolve()))
    except OSError:
        try:
            if dest.exists() and src.samefile(dest):
                return
        except OSError:
            pass
        _copy_file(src, dest)


def _unlink_if_symlink(path: Path) -> None:
    if path.is_symlink():
        try:
            path.unlink()
        except FileNotFoundError:
            pass


def _unlink_symlinked_analysis_outputs(record: dict[str, Any]) -> None:
    for key in ANALYSIS_CACHE_ARTIFACTS:
        _unlink_if_symlink(Path(record[key]))
    mask_dir = Path(record["work_dir"]) / "masks"
    if mask_dir.exists():
        # masks/는 세션 전체 페이지가 같이 쓴다. 이 페이지 mask만 지워야 다른 페이지 mask_ref가 깨지지 않는다.
        for mask_path in mask_dir.glob(f"{Path(record['input_path']).stem}_R*_mask.png"):
            _unlink_if_symlink(mask_path)


def _normalize_empty_region_visual(record: dict[str, Any]) -> bool:
    """OCR region이 없는 분석 결과는 오래된 박스 시각화를 원본으로 되돌린다."""
    regions_path = Path(record["regions_json"])
    input_path = Path(record["input_path"])
    bubble_vis_path = Path(record["bubble_vis_jpg"])
    if not regions_path.exists() or not input_path.exists():
        return False
    data = load_json(regions_path, default={})
    regions = data.get("regions") if isinstance(data, dict) else None
    if not isinstance(regions, list) or regions:
        return False
    try:
        # 복사본은 samefile이 아니므로 내용(stat 서명)까지 비교해야 GET마다 다시 복사하지 않는다.
        if bubble_vis_path.exists() and (
            input_path.samefile(bubble_vis_path) or filecmp.cmp(input_path, bubble_vis_path, shallow=True)
        ):
            return False
    except OSError:
        pass
    _copy_file(input_path, bubble_vis_path)
    return True


def analysis_outputs_are_cache_links(record: dict[str, Any]) -> bool:
    return any(Path(record[key]).is_symlink() for key in ANALYSIS_CACHE_LINK_ARTIFACTS)


def guidance_clear_marker(record: dict[str, Any]) -> Path:
    return Path(record["guidance_clear_json"])


def mark_guidance_cleared(record: dict[str, Any]) -> None:
    write_json(guidance_clear_marker(record), {"cleared_at": dt.datetime.now().isoformat(timespec="seconds")})


def clear_guidance_cleared_marker(record: dict[str, Any]) -> None:
    marker = guidance_clear_marker(record)
    if marker.exists():
        marker.unlink()


def _cache_artifact_path(image_hash: str, key: str) -> Path:
    return analysis_cache_dir(image_hash) / ANALYSIS_CACHE_ARTIFACTS[key]


def guidance_cache_path(image_hash: str) -> Path:
    return analysis_cache_dir(image_hash) / "manual_guidance.json"


def guidance_cache_tombstone_path(image_hash: str) -> Path:
    return analysis_cache_dir(image_hash) / "manual_guidance_cleared.json"


def guidance_digest(guidance: dict[str, Any]) -> str:
    payload = json.dumps(guidance or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def guidance_output_cache_dir(image_hash: str, guidance: dict[str, Any]) -> Path:
    return analysis_cache_dir(image_hash) / "guidance_outputs" / guidance_digest(guidance)


def _rewrite_region_mask_refs(regions_path: Path, cache_dir: Path, target_masks_dir: Path) -> None:
    data = load_json(regions_path, default=None)
    if not isinstance(data, dict):
        return
    changed = False
    for region in data.get("regions", []):
        mask_ref = region.get("mask_ref") if isinstance(region, dict) else None
        if not mask_ref:
            continue
        mask_name = Path(mask_ref).name
        cached_mask = cache_dir / "masks" / mask_name
        if not cached_mask.exists():
            continue
        target = target_masks_dir / mask_name
        _link_or_copy_file(cached_mask, target)
        # 이미 같은 경로를 가리키면 다시 쓰지 않는다(GET 반복 시 쓰기 0회).
        if region.get("mask_ref") != str(target):
            region["mask_ref"] = str(target)
            changed = True
    if changed:
        write_json(regions_path, data)


def _same_file(left: Path, right: Path) -> bool:
    try:
        return left.exists() and right.exists() and left.samefile(right)
    except OSError:
        return False


def _visual_matches_input(record: dict[str, Any]) -> bool:
    """_normalize_empty_region_visual이 이미 원본으로 맞춰 둔 상태인지."""
    input_path = Path(record["input_path"])
    bubble_vis_path = Path(record["bubble_vis_jpg"])
    try:
        return bubble_vis_path.exists() and (
            input_path.samefile(bubble_vis_path) or filecmp.cmp(input_path, bubble_vis_path, shallow=True)
        )
    except OSError:
        return False


def _guidance_outputs_in_place(record: dict[str, Any], cache_dir: Path) -> bool:
    """guidance 산출물 캐시가 이미 세션에 그대로 연결돼 있으면 True. 이때 hydrate는 아무것도 쓰지 않는다."""
    expected_regions = load_json(cache_dir / GUIDANCE_OUTPUT_ARTIFACTS["regions_json"], default=None)
    if not isinstance(expected_regions, dict):
        return False
    target_masks_dir = Path(record["work_dir"]) / "masks"
    for region in expected_regions.get("regions", []):
        mask_ref = region.get("mask_ref") if isinstance(region, dict) else None
        if not mask_ref:
            continue
        mask_name = Path(mask_ref).name
        cached_mask = cache_dir / "masks" / mask_name
        if not cached_mask.exists():
            continue
        target = target_masks_dir / mask_name
        if not _same_file(cached_mask, target):
            return False
        region["mask_ref"] = str(target)
    if load_json(record["regions_json"], default=None) != expected_regions:
        return False
    regions_empty = expected_regions.get("regions") == []
    for key, name in GUIDANCE_OUTPUT_ARTIFACTS.items():
        if key == "regions_json":
            continue
        src = cache_dir / name
        if not src.exists():
            continue
        dest = Path(record[key])
        if key in ANALYSIS_CACHE_LINK_ARTIFACTS:
            if key == "bubble_vis_jpg" and regions_empty and not dest.is_symlink() and _visual_matches_input(record):
                continue
            if not dest.is_symlink() or not _same_file(src, dest):
                return False
        else:
            try:
                if dest.is_symlink():
                    return False
                if src.suffix == ".json":
                    # 저장 표현(상대/절대)과 들여쓰기는 달라도 실행 내용이 같으면 재복사하지 않는다.
                    if load_json(src) != load_json(dest):
                        return False
                elif not filecmp.cmp(src, dest, shallow=False):
                    return False
            except OSError:
                return False
    return True


def backfill_analysis_cache_from_sessions(image_hash: str) -> bool:
    if not SESSION_ROOT.exists():
        return False
    for session_json in manifest_files(SESSION_ROOT):
        data = load_json(session_json, default={})
        session_id = data.get("session_id") or session_json.parent.name
        for item in data.get("images", []):
            if item.get("image_sha256") != image_hash:
                continue
            input_path = item.get("input_path")
            if not input_path:
                continue
            record = image_record(session_id, Path(input_path), image_hash)
            if store_analysis_cache(record, image_hash):
                return True
    return False


def hydrate_analysis_cache(record: dict[str, Any], image_hash: str, force: bool, log_callback, allow_backfill: bool = False) -> bool:
    # 명시적으로 고른 경로(기존 방식·표지)는 이미지 해시 공유 캐시를 읽거나 쓰지 않는다.
    if record.get("analysis_route") in {"standard", "cover"}:
        return False
    if force:
        return False
    if guidance_clear_marker(record).exists():
        return False
    cache_dir = analysis_cache_dir(image_hash)
    if not all(_cache_artifact_path(image_hash, key).exists() for key in ANALYSIS_CACHE_REQUIRED):
        if not allow_backfill or not backfill_analysis_cache_from_sessions(image_hash):
            return False
    meta = load_json(cache_dir / "meta.json", default={})
    if meta.get("analysis_cache_version") not in ANALYSIS_CACHE_COMPATIBLE_VERSIONS:
        return False
    if all(Path(record[key]).exists() for key in ANALYSIS_CACHE_REQUIRED):
        return False

    for key in ANALYSIS_CACHE_ARTIFACTS:
        src = _cache_artifact_path(image_hash, key)
        if src.exists():
            if key in ANALYSIS_CACHE_LINK_ARTIFACTS:
                _link_or_copy_file(src, Path(record[key]))
            else:
                _copy_file(src, Path(record[key]))
    _rewrite_region_mask_refs(
        Path(record["regions_json"]),
        cache_dir,
        Path(record["work_dir"]) / "masks",
    )
    _normalize_empty_region_visual(record)
    log_callback("  ♻️ OCR 전단계 분석 캐시 사용")
    return True


def store_analysis_cache(record: dict[str, Any], image_hash: str) -> bool:
    # 명시적으로 고른 경로(기존 방식·표지)는 이미지 해시 공유 캐시를 읽거나 쓰지 않는다.
    if record.get("analysis_route") in {"standard", "cover"}:
        return False
    if not all(Path(record[key]).exists() for key in ANALYSIS_CACHE_REQUIRED):
        return False
    _normalize_empty_region_visual(record)
    cache_dir = analysis_cache_dir(image_hash)
    changed = False
    for key in ANALYSIS_CACHE_ARTIFACTS:
        src = Path(record[key])
        if not src.exists():
            continue
        dest = cache_dir / ANALYSIS_CACHE_ARTIFACTS[key]
        if not dest.exists() or src.stat().st_mtime > dest.stat().st_mtime:
            _copy_file(src, dest)
            changed = True

    regions = load_json(record["regions_json"], default={})
    for region in regions.get("regions", []) if isinstance(regions, dict) else []:
        mask_ref = region.get("mask_ref") if isinstance(region, dict) else None
        if mask_ref and Path(mask_ref).exists():
            _copy_file(Path(mask_ref), cache_dir / "masks" / Path(mask_ref).name)
            changed = True
    write_json(cache_dir / "meta.json", {"analysis_cache_version": ANALYSIS_CACHE_VERSION})
    return changed


def backfill_guidance_cache_from_sessions(image_hash: str) -> bool:
    if not SESSION_ROOT.exists():
        return False
    tombstone = guidance_cache_tombstone_path(image_hash)
    tombstone_mtime = tombstone.stat().st_mtime_ns if tombstone.exists() else 0
    candidates: list[Path] = []
    for session_json in manifest_files(SESSION_ROOT):
        data = load_json(session_json, default={})
        session_id = data.get("session_id") or session_json.parent.name
        for item in data.get("images", []):
            if item.get("image_sha256") != image_hash:
                continue
            input_path = item.get("input_path")
            if not input_path:
                continue
            record = image_record(session_id, Path(input_path), image_hash)
            guidance_path = Path(record["guidance_json"])
            if guidance_path.exists() and guidance_has_edits(load_json(guidance_path, default={})):
                if guidance_path.stat().st_mtime_ns <= tombstone_mtime:
                    continue
                candidates.append(guidance_path)
    if not candidates:
        return False
    latest = max(candidates, key=lambda path: path.stat().st_mtime_ns)
    _copy_file(latest, guidance_cache_path(image_hash))
    return True


def store_guidance_cache(record: dict[str, Any], image_hash: str) -> bool:
    # 명시적으로 고른 경로(기존 방식·표지)는 이미지 해시 공유 캐시를 읽거나 쓰지 않는다.
    if record.get("analysis_route") in {"standard", "cover"}:
        return False
    guidance_path = Path(record["guidance_json"])
    if not guidance_path.exists():
        return False
    guidance = load_json(guidance_path, default={})
    if not guidance_has_edits(guidance):
        return False
    tombstone = guidance_cache_tombstone_path(image_hash)
    if tombstone.exists():
        tombstone.unlink()
    _copy_file(guidance_path, guidance_cache_path(image_hash))
    return True


def store_guidance_output_cache(record: dict[str, Any], image_hash: str, guidance: dict[str, Any]) -> bool:
    # 명시적으로 고른 경로(기존 방식·표지)는 이미지 해시 공유 캐시를 읽거나 쓰지 않는다.
    if record.get("analysis_route") in {"standard", "cover"}:
        return False
    if not guidance_has_edits(guidance):
        return False
    if not all(Path(record[key]).exists() for key in GUIDANCE_OUTPUT_REQUIRED):
        return False
    cache_dir = guidance_output_cache_dir(image_hash, guidance)
    changed = False
    for key, name in GUIDANCE_OUTPUT_ARTIFACTS.items():
        src = Path(record[key])
        if not src.exists():
            continue
        dest = cache_dir / name
        if not dest.exists() or src.stat().st_mtime > dest.stat().st_mtime:
            _copy_file(src, dest)
            changed = True

    regions = load_json(record["regions_json"], default={})
    for region in regions.get("regions", []) if isinstance(regions, dict) else []:
        mask_ref = region.get("mask_ref") if isinstance(region, dict) else None
        if mask_ref and Path(mask_ref).exists():
            _copy_file(Path(mask_ref), cache_dir / "masks" / Path(mask_ref).name)
            changed = True
    write_json(
        cache_dir / "meta.json",
        {
            "analysis_cache_version": ANALYSIS_CACHE_VERSION,
            "guidance_digest": guidance_digest(guidance),
            "region_suppression_version": regions.get("region_suppression_version", 0) if isinstance(regions, dict) else 0,
        },
    )
    return changed


def hydrate_guidance_output_cache(record: dict[str, Any], image_hash: str, guidance: dict[str, Any], log_callback) -> bool:
    # 명시적으로 고른 경로(기존 방식·표지)는 이미지 해시 공유 캐시를 읽거나 쓰지 않는다.
    if record.get("analysis_route") in {"standard", "cover"}:
        return False
    if not guidance_has_edits(guidance):
        return False
    cache_dir = guidance_output_cache_dir(image_hash, guidance)
    meta = load_json(cache_dir / "meta.json", default={})
    if meta.get("analysis_cache_version") not in ANALYSIS_CACHE_COMPATIBLE_VERSIONS:
        return False
    if meta.get("guidance_digest") != guidance_digest(guidance):
        return False
    if guidance.get("suppressed_regions") and meta.get("region_suppression_version") != 1:
        return False
    if not all((cache_dir / GUIDANCE_OUTPUT_ARTIFACTS[key]).exists() for key in GUIDANCE_OUTPUT_REQUIRED):
        return False
    if _guidance_outputs_in_place(record, cache_dir):
        log_callback("  ✍️ guidance 산출물 캐시 사용")
        return True

    _unlink_symlinked_analysis_outputs(record)
    for key, name in GUIDANCE_OUTPUT_ARTIFACTS.items():
        src = cache_dir / name
        if not src.exists():
            continue
        if key in ANALYSIS_CACHE_LINK_ARTIFACTS:
            _link_or_copy_file(src, Path(record[key]))
        else:
            _copy_file(src, Path(record[key]))
    _rewrite_region_mask_refs(
        Path(record["regions_json"]),
        cache_dir,
        Path(record["work_dir"]) / "masks",
    )
    _normalize_empty_region_visual(record)
    log_callback("  ✍️ guidance 산출물 캐시 사용")
    return True


def hydrate_guidance_cache(record: dict[str, Any], image_hash: str, log_callback, allow_backfill: bool = False) -> bool:
    target = Path(record["guidance_json"])
    if target.exists():
        return False
    cache = guidance_cache_path(image_hash)
    if not cache.exists() and (not allow_backfill or not backfill_guidance_cache_from_sessions(image_hash)):
        return False
    if not cache.exists():
        return False
    _copy_file(cache, target)
    log_callback("  ✍️ guidance 캐시 사용")
    return True


def clear_guidance_cache(image_hash: str) -> None:
    cache = guidance_cache_path(image_hash)
    if cache.exists():
        cache.unlink()
    write_json(guidance_cache_tombstone_path(image_hash), {"cleared_at": dt.datetime.now().isoformat(timespec="seconds")})


def crop_parent_cv_rows(rows: list[dict[str, Any]], crop_rect: list[int], size: tuple[int, int] | None = None) -> list[dict[str, Any]]:
    """원본(분할 전) CV 결과를 조각 좌표로 옮긴다. box_2d는 [ymin, xmin, ymax, xmax] 픽셀이다.

    글자 상자의 중심이 조각 안에 있으면 그 조각 것으로 보고, 조각 경계에서 자른다.
    조각 이미지가 원본 crop과 다른 크기로 저장됐으면 비율대로 맞춘다."""
    x0, y0, cw, ch = (int(v) for v in crop_rect)
    sx = size[0] / cw if size and cw else 1.0
    sy = size[1] / ch if size and ch else 1.0
    out = []
    for row in rows:
        box = row.get("box_2d") if isinstance(row, dict) else None
        if not isinstance(box, list) or len(box) != 4:
            continue
        ymin, xmin, ymax, xmax = (float(v) for v in box)
        cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
        if not (x0 <= cx < x0 + cw and y0 <= cy < y0 + ch):
            continue
        nx1, ny1 = max(0.0, xmin - x0), max(0.0, ymin - y0)
        nx2, ny2 = min(float(cw), xmax - x0), min(float(ch), ymax - y0)
        if nx2 <= nx1 or ny2 <= ny1:
            continue
        out.append({**row, "box_2d": [round(ny1 * sy), round(nx1 * sx), round(ny2 * sy), round(nx2 * sx)]})
    return out


def hydrate_cv_cache(record: dict[str, Any], image_hash: str, force: bool, log_callback, item: dict[str, Any] | None = None) -> bool:
    cache = cv_cache_path(image_hash)
    cv_json = Path(record["cv_json"])
    if force:
        # 다시 분석이어도 분할 조각은 원본 CV를 잘라 쓴다(같은 글자를 다시 사는 셈이라). 조각 자신의 캐시만 건너뛴다.
        if cv_json.exists() or cv_json.is_symlink():
            cv_json.unlink()
    elif cv_json.exists():
        return False
    if not force and cache.exists():
        cv_json.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(cache, cv_json)
        log_callback("  ♻️ CV 전역 캐시 사용")
        return True
    # 가로 이미지를 나눈 조각: 분할 전 원본의 CV가 있으면 잘라 쓴다(새 Cloud Vision 요청 없음).
    # 일반 분석에서는 TG가 아직 없는 페이지에만 넣는다. 이미 만든 TG가 있으면 Step 2가 그것을 재사용하므로
    # CV만 바꾸면 결과가 어긋난다. 그런 페이지는 '처음부터 다시 분석'(force)이 Step 2-3까지 다시 만든다.
    if not force and Path(record["text_groups_json"]).exists():
        return False
    meta = item or record
    parent_hash, crop_rect = meta.get("source_image_sha256"), meta.get("crop_rect")
    if not parent_hash or parent_hash == image_hash or not isinstance(crop_rect, list) or len(crop_rect) != 4:
        return False
    parent_cache = cv_cache_path(str(parent_hash))
    rows = load_json(parent_cache, default=None) if parent_cache.exists() else None
    if not isinstance(rows, list):
        return False
    size = (int(meta["width"]), int(meta["height"])) if meta.get("width") and meta.get("height") else None
    cropped = crop_parent_cv_rows(rows, crop_rect, size)
    write_json(cv_json, cropped)
    log_callback(f"  ♻️ 분할 전 원본 CV 재사용 (글자 {len(cropped)}/{len(rows)}개)")
    return True


def store_cv_cache(record: dict[str, Any], image_hash: str) -> bool:
    cv_json = Path(record["cv_json"])
    if not cv_json.exists():
        return False
    cache = cv_cache_path(image_hash)
    cache.parent.mkdir(parents=True, exist_ok=True)
    if not cache.exists() or cv_json.stat().st_mtime > cache.stat().st_mtime:
        shutil.copy2(cv_json, cache)
        return True
    return False


def hydrate_load_cache_for_item(session_id: str, item: dict[str, Any], allow_backfill: bool) -> None:
    if page_processing_excluded(session_id, item["id"]):
        return
    image_hash = item.get("image_sha256") or ensure_record_hash(item)
    record = image_record(session_id, Path(item["input_path"]), image_hash)
    if hydrate_analysis_cache(record, image_hash, False, lambda _message: None, allow_backfill=allow_backfill):
        record = image_record(session_id, Path(item["input_path"]), image_hash)
    if hydrate_guidance_cache(record, image_hash, lambda _message: None, allow_backfill=allow_backfill):
        record = image_record(session_id, Path(item["input_path"]), image_hash)
    if guidance_has_edits(record.get("guidance", {})):
        if hydrate_guidance_output_cache(record, image_hash, record["guidance"], lambda _message: None):
            return
        if analysis_outputs_are_cache_links(record):
            reapply_guidance_if_present(session_id, record, lambda _message: None)


def hydrate_load_cache_for_records(
    session_id: str,
    records: list[dict[str, Any]],
    sync_limit: int | None = None,
) -> None:
    if not records:
        return
    sync_limit = LOAD_CACHE_SYNC_LIMIT if sync_limit is None else sync_limit
    for item in records[:sync_limit]:
        hydrate_load_cache_for_item(session_id, item, allow_backfill=True)
    remaining = records[sync_limit:]
    if remaining:
        start_background_load_cache_hydration(session_id, remaining)


def start_background_load_cache_hydration(session_id: str, records: list[dict[str, Any]]) -> None:
    items = [dict(item) for item in records if item.get("id") and item.get("input_path")]
    if not items:
        return
    key = (session_id, ",".join(item["id"] for item in items))
    with _LOAD_HYDRATE_LOCK:
        if key in _LOAD_HYDRATE_RUNNING:
            return
        _LOAD_HYDRATE_RUNNING.add(key)

    def run() -> None:
        try:
            data = load_session(session_id)
            by_id = {item.get("id"): item for item in data.get("images", [])}
            changed = False
            for item in items:
                current = by_id.get(item["id"], item)
                hydrate_load_cache_for_item(session_id, current, allow_backfill=True)
                if item.get("image_sha256") and not current.get("image_sha256"):
                    current["image_sha256"] = item["image_sha256"]
                    changed = True
            if changed:
                save_session(data)
        finally:
            with _LOAD_HYDRATE_LOCK:
                _LOAD_HYDRATE_RUNNING.discard(key)

    threading.Thread(target=run, daemon=True, name=f"load-cache-hydrate-{session_id}").start()


def safe_filename(name: str) -> str:
    stem = Path(name).stem
    suffix = Path(name).suffix.lower()
    clean = "".join(ch if ch.isalnum() or ch in {"_", "-", "."} else "_" for ch in stem)
    return f"{clean[:80] or 'image'}{suffix}"


def allocate_input_path(input_dir: Path, base_name: str, index: int, taken_ids: set[str]) -> Path:
    """세션 input 폴더에서 이미지 id(stem)와 파일이 모두 겹치지 않는 경로를 고른다.

    input 파일은 전역 input cache를 가리키는 symlink라서, 기존 경로에 덮어쓰면
    다른 이미지(다른 세션 포함)의 원본이 바뀐다. 고른 stem은 taken_ids에 추가한다.
    """
    stem_names = [base_name, f"{index:03d}_{base_name}"]
    attempt = 2
    while True:
        for name in stem_names:
            candidate = input_dir / name
            if candidate.stem not in taken_ids and not candidate.exists() and not candidate.is_symlink():
                taken_ids.add(candidate.stem)
                return candidate
        stem_names = [f"{index:03d}_{attempt}_{base_name}"]
        attempt += 1


def export_zip_filename(project_name: str, session_id: str) -> str:
    raw_name = (project_name or "").strip() or session_id
    clean = "".join(ch if ch.isalnum() or ch in {" ", "_", "-", "."} else "_" for ch in raw_name)
    clean = re.sub(r"\s+", " ", clean).strip(" ._")[:100] or session_id
    if clean.lower().endswith(".zip"):
        return clean
    return f"{clean}.zip"


def page_processing_excluded(session_id: str, image_id: str) -> bool:
    if not image_id or any(ch in image_id for ch in ("/", chr(92), chr(0))) or image_id in {".", ".."}:
        raise HTTPException(status_code=400, detail="Invalid image id")
    policy = load_json(session_dir(session_id) / "work/page_policy" / f"{image_id}.json", default={})
    return policy.get("excluded") is True


def page_analysis_route(session_id: str, image_id: str) -> str:
    # 페이지 제외와 같은 프로젝트 로컬 정책. 기존 JSON에는 키가 없어도 된다.
    page_processing_excluded(session_id, image_id)
    policy = load_json(session_dir(session_id) / "work/page_policy" / f"{image_id}.json", default={})
    route = policy.get("analysis_route")
    return route if route in {"standard", "cover"} else "auto"


class PageAnalysisRouteRequest(BaseModel):
    session_id: str
    image_id: str
    route: Literal["standard", "auto", "cover"]


class PageProcessingRequest(BaseModel):
    session_id: str
    image_id: str
    excluded: bool


class ReviewStateUpdateRequest(BaseModel):
    session_id: str
    manual_reviewed: dict[str, bool] | None = None
    dialogue_review: dict[str, dict[str, Any] | None] | None = None


def review_state_path(session_id: str) -> Path:
    return session_dir(session_id) / "work" / "review_state.json"


def load_review_state(session_id: str) -> dict[str, Any]:
    raw = load_json(review_state_path(session_id), default={})
    if not isinstance(raw, dict):
        raw = {}
    manual = raw.get("manual_reviewed")
    dialogue = raw.get("dialogue_review")
    return {
        "manual_reviewed": {str(k): True for k, v in manual.items() if v is True} if isinstance(manual, dict) else {},
        "dialogue_review": {str(k): v for k, v in dialogue.items() if isinstance(v, dict)} if isinstance(dialogue, dict) else {},
    }


def image_record(
    session_id: str,
    path: Path,
    image_hash: str | None = None,
    manifest_item: dict[str, Any] | None = None,
    probe_image: bool = True,
    include_detail: bool = True,
) -> dict[str, Any]:
    """페이지 레코드를 만든다.

    include_detail=False면 text_groups/regions/integrated 같은 큰 JSON을 읽지 않는 가벼운 레코드다.
    목록(세션 요약)에는 가벼운 레코드를, 선택한 페이지에는 전체 레코드를 쓴다.
    """
    stem = path.stem
    excluded = page_processing_excluded(session_id, stem)
    spread_metadata = spread_candidate_from_manifest(manifest_item or {})
    if spread_metadata is None:
        if probe_image:
            width, height = image_dimensions(path)
            spread_metadata = spread_candidate_from_dimensions(width, height, path)
        else:
            spread_metadata = {"wide_spread_candidate": False}
    base = session_dir(session_id)
    work = base / "work"
    output = base / "output"
    json_dir = work / "json"
    vis_dir = work / "vis"
    sheets_dir = work / "sheets"
    masked_dir = work / "masked"
    restore_dir = work / "restore" / stem
    restore_patch_count = len(load_json(restore_dir / "state.json", default={}).get("patches", []))
    final_path = output / "final" / f"{stem}_final.jpg"
    export_recovery_path = json_dir / f"{stem}_export_recovery.json"
    export_recovery = load_json(export_recovery_path, default={})
    has_image_generation_fallback = isinstance(export_recovery, dict) and export_recovery.get("status") == "generated"
    ocr_status = load_json(json_dir / f"{stem}_ocr_status.json", default={})
    # 영역 분석 전에 번역을 돌려 남은 '건너뜀' 표시는 번역 결과가 아니다. 미번역으로 읽어야 분석을 마친 뒤 번역 대상이 된다.
    not_run_skip = is_analysis_not_run_skip(ocr_status)
    if not_run_skip:
        ocr_status = {}
    record = {
        "id": stem,
        "processing_excluded": excluded,
        "analysis_route": page_analysis_route(session_id, stem),
        "name": path.name,
        "image_sha256": image_hash,
        "input_path": str(path),
        "input_url": file_url(path),
        **spread_metadata,
        "work_dir": str(work),
        "output_dir": str(output),
        "cv_json": str(json_dir / f"{stem}_cv.json"),
        "text_groups_json": str(json_dir / f"{stem}_text_groups.json"),
        "effective_text_groups_json": str(json_dir / f"{stem}_text_groups_effective.json"),
        "guidance_json": str(json_dir / f"{stem}_manual_guidance.json"),
        "guidance_clear_json": str(json_dir / f"{stem}_manual_guidance_cleared.json"),
        "guidance_report_json": str(json_dir / f"{stem}_manual_guidance_report.json"),
        "overlay_guidance_json": str(json_dir / f"{stem}_overlay_guidance.json"),
        "overlay_layout_json": str(json_dir / f"{stem}_overlay_layout.json"),
        "regions_json": str(json_dir / f"{stem}_regions.json"),
        "integrated_json": str(json_dir / f"{stem}_integrated.json"),
        "ocr_status_json": str(json_dir / f"{stem}_ocr_status.json"),
        "export_recovery_json": str(export_recovery_path),
        "indexed_sheet_jpg": str(sheets_dir / f"{stem}_indexed_sheet.jpg"),
        "masked_jpg": str(masked_dir / f"{stem}_masked.jpg"),
        "cleaning_layer_png": str(masked_dir / f"{stem}_cleaning_layer.png"),
        "bubble_vis_jpg": str(vis_dir / f"{stem}_bubble_vis.jpg"),
        "ctd_seg_png": str(work / "ctd_mask" / f"{stem}_ctd_seg.png"),
        "final_jpg": str(final_path),
        "bubble_vis_url": file_url(vis_dir / f"{stem}_bubble_vis.jpg"),
        "indexed_sheet_url": file_url(sheets_dir / f"{stem}_indexed_sheet.jpg"),
        "masked_url": file_url(masked_dir / f"{stem}_masked.jpg"),
        "cleaning_layer_url": file_url(masked_dir / f"{stem}_cleaning_layer.png"),
        "final_url": file_url(path if excluded else final_path),
        "restore_dir": str(restore_dir),
        "restore_state_json": str(restore_dir / "state.json"),
        "restore_mask_png": str(restore_dir / "mask.png"),
        "restore_mask_url": file_url(restore_dir / "mask.png"),
        "restore_patch_count": restore_patch_count,
        # 확정 패치를 얹은 현재 지우기 결과. 분석 탭 "마스크" 미리보기가 masked.jpg 대신 이것을 보여 준다.
        "restore_preview_url": restore_preview_url(session_id, stem, restore_dir, masked_dir / f"{stem}_masked.jpg", restore_patch_count > 0),
        "has_effective_text_groups": (json_dir / f"{stem}_text_groups_effective.json").exists(),
        "has_integrated_json": not excluded and not not_run_skip and (json_dir / f"{stem}_integrated.json").exists(),
        "ocr_status": ocr_status,
        "image_generation_recommendation": load_json(work / "image_generation" / stem / "recommendation.json", default={}),
        "export_recovery": export_recovery,
        "has_image_generation_fallback": has_image_generation_fallback,
        "detail_rev": page_detail_rev(json_dir, stem),
        "detail_loaded": include_detail,
    }
    if include_detail:
        regions = regions_with_processing_basis(load_json(json_dir / f"{stem}_regions.json", default={}))
        integrated = load_json(json_dir / f"{stem}_integrated.json", default=[])
        effective_text_groups = load_json(json_dir / f"{stem}_text_groups_effective.json", default=[])
        raw_text_groups = load_json(json_dir / f"{stem}_text_groups.json", default=[])
        manual_guidance = load_json(json_dir / f"{stem}_manual_guidance.json", default={})
        overlay_guidance = load_json(json_dir / f"{stem}_overlay_guidance.json", default={})
        # 영역 참조: 저장 파일은 그대로 두고 읽을 때 메모리로만 region_ref 등을 붙인다.
        projection = project_page(
            regions, integrated, overlay_guidance, manual_guidance, raw_text_groups,
            _overlay_is_newer_than_integrated(json_dir / f"{stem}_overlay_guidance.json", json_dir / f"{stem}_integrated.json"),
            _overlay_is_newer_than_integrated(json_dir / f"{stem}_overlay_guidance.json", json_dir / f"{stem}_regions.json") and (json_dir / f"{stem}_regions.json").exists(),
        )
        regions, integrated = projection["regions"], projection["integrated"]
        record.update({
            "text_groups": load_json(json_dir / f"{stem}_text_groups.json", default=[]),
            "effective_text_groups": effective_text_groups,
            "regions": regions,
            "guidance": manual_guidance,
            "guidance_report": load_json(json_dir / f"{stem}_manual_guidance_report.json", default={}),
            "overlay_guidance": overlay_guidance,
            "overlay_guidance_v1": projection["overlay_guidance_v1"],
            "region_ref_report": projection["report"],
            "overlay_layout": load_json(json_dir / f"{stem}_overlay_layout.json", default={}),
            "integrated": integrated,
        })
        record.update(_regions_flags(regions))
        record.update(_integrated_flags(integrated))
    else:
        record.update(_cached_json_flags(json_dir / f"{stem}_regions.json", _regions_flags, default={}))
        record.update(_cached_json_flags(json_dir / f"{stem}_integrated.json", _integrated_flags, default=[]))
    if not_run_skip:
        record.update({"integrated_skipped": False, "integrated_message": ""})
    # 번역 뒤 영역이 바뀌었는지. 번역 시점 서명이 없는 예전 결과는 판정하지 않는다.
    translated_sig = (record.get("ocr_status") or {}).get("regions_signature")
    record["ocr_stale"] = bool(
        record["has_integrated_json"] and translated_sig and record.get("regions_signature")
        and translated_sig != record["regions_signature"]
    )
    return record


# 세션 요약 목록에 들어가는 키. 전체 레코드도 같은 키를 같은 의미로 가진다(프론트에서 병합).
IMAGE_SUMMARY_KEYS = (
    "input_storage",
    "source_ref",
    "source_status",
    "processing_excluded",
    "analysis_route",
    "analysis_skip_reason",
    "id",
    "name",
    "image_sha256",
    "input_path",
    "input_url",
    "width",
    "height",
    "aspect_ratio",
    "wide_spread_candidate",
    "left_margin_ratio",
    "right_margin_ratio",
    "spread_layout",
    "parent_id",
    "parent_name",
    "parent_input_path",
    "rebased_from_translation",
    "source_image_sha256",
    "crop_rect",
    "page_side",
    "reading_order",
    "split_policy",
    "split_x_ratio",
    "split_override",
    "integrated_json",
    "overlay_guidance_json",
    "bubble_vis_url",
    "indexed_sheet_url",
    "masked_url",
    "final_url",
    "restore_mask_url",
    "restore_patch_count",
    "restore_preview_url",
    "has_effective_text_groups",
    "has_integrated_json",
    "has_analysis",
    "ocr_region_count",
    "regions_signature",
    "ocr_stale",
    "integrated_skipped",
    "integrated_message",
    "ocr_status",
    "export_recovery",
    "has_image_generation_fallback",
    "image_generation_recommendation",
    "detail_rev",
)
PAGE_DETAIL_FILES = (
    "text_groups",
    "text_groups_effective",
    "regions",
    "manual_guidance",
    "manual_guidance_report",
    "overlay_guidance",
    "overlay_layout",
    "integrated",
)
_JSON_FLAGS_CACHE: dict[tuple[str, str], tuple[tuple[int, int], dict[str, Any]]] = {}
_JSON_FLAGS_LOCK = threading.Lock()


def page_detail_rev(json_dir: Path, stem: str) -> str:
    """페이지 상세 JSON들의 (mtime, size) 서명. 바뀌면 프론트가 상세를 다시 받는다."""
    parts = []
    for name in PAGE_DETAIL_FILES:
        try:
            st = (json_dir / f"{stem}_{name}.json").stat()
            parts.append(f"{st.st_mtime_ns:x}.{st.st_size:x}")
        except OSError:
            parts.append("-")
    return hashlib.sha1("|".join(parts).encode("ascii")).hexdigest()[:16]


def regions_signature(data: Any) -> str | None:
    """번역이 만들어진 시점의 영역 구성을 식별한다. 영역이 바뀌면 기존 번역이 현재 영역과 어긋난다."""
    regions = data.get("regions") if isinstance(data, dict) else None
    if not isinstance(regions, list):
        return None
    keys = sorted(region_binding_key(r) for r in regions if isinstance(r, dict))
    return hashlib.sha1("\n".join(keys).encode("utf-8")).hexdigest()[:16]


def _regions_flags(data: Any) -> dict[str, Any]:
    regions = data.get("regions") if isinstance(data, dict) else None
    has_analysis = isinstance(regions, list)
    return {"has_analysis": has_analysis, "ocr_region_count": len(regions) if has_analysis else None,
            "regions_signature": regions_signature(data),
            "analysis_skip_reason": data.get("skip_reason") if isinstance(data, dict) else None}


def _integrated_flags(data: Any) -> dict[str, Any]:
    skipped = bool(isinstance(data, dict) and data.get("skipped"))
    return {
        "integrated_skipped": skipped,
        "integrated_message": (data.get("message") or "") if skipped else "",
    }


def _cached_json_flags(path: Path, flags_fn, default: Any) -> dict[str, Any]:
    """큰 JSON에서 뽑는 요약 플래그를 (mtime, size) 기준으로 캐시한다. 요약 목록이 매번 전체 JSON을 파싱하지 않게."""
    try:
        st = path.stat()
        signature = (st.st_mtime_ns, st.st_size)
    except OSError:
        return flags_fn(default)
    key = (str(path), flags_fn.__name__)
    with _JSON_FLAGS_LOCK:
        cached = _JSON_FLAGS_CACHE.get(key)
    if cached and cached[0] == signature:
        return dict(cached[1])
    flags = flags_fn(load_json(path, default=default))
    with _JSON_FLAGS_LOCK:
        if len(_JSON_FLAGS_CACHE) > 20000:
            _JSON_FLAGS_CACHE.clear()
        _JSON_FLAGS_CACHE[key] = (signature, flags)
    return dict(flags)


def image_summary(record: dict[str, Any]) -> dict[str, Any]:
    summary = {key: record[key] for key in IMAGE_SUMMARY_KEYS if key in record}
    summary["detail_loaded"] = False
    return summary


def write_export_recovery_generated(record: dict[str, Any], req: GenerateMissingFinalRequest) -> None:
    existing = load_json(record["export_recovery_json"], default={})
    if not isinstance(existing, dict):
        existing = {}
    try:
        attempts = int(existing.get("attempts", 0)) + 1
    except (TypeError, ValueError):
        attempts = 1
    write_json(record["export_recovery_json"], {
        "status": "generated",
        "source": "image_generation_fallback",
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "attempts": attempts,
        "model": req.model or IMAGE_MODEL,
        "text_model": req.text_model or "gpt-6.1-terra",
        "analyze_first": bool(req.analyze_first),
        "quality": req.quality or "medium",
        "size": req.size or "match_input",
        "output_format": req.output_format or "jpeg",
        "output_compression": req.output_compression,
        "prompt_guide": req.prompt_guide or "",
        "final_path": record["final_jpg"],
    })


def clear_export_recovery_metadata(record: dict[str, Any]) -> None:
    raw_path = record.get("export_recovery_json")
    if not raw_path:
        return
    path = Path(raw_path)
    if path.exists() or path.is_symlink():
        path.unlink()


def merge_manifest_metadata(record: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    passthrough_keys = (
        "input_storage", "source_ref", "source_status",
        "parent_id",
        "parent_name",
        "parent_input_path",
        "rebased_from_translation",
        "source_image_sha256",
        "crop_rect",
        "page_side",
        "reading_order",
        "split_policy",
        "split_x_ratio",
        "split_override",
        "wide_spread_candidate",
        "left_margin_ratio",
        "right_margin_ratio",
        "spread_layout",
        "aspect_ratio",
        "width",
        "height",
    )
    for key in passthrough_keys:
        if key in item:
            record[key] = item[key]
    return record


def analysis_state_from_record(record: dict[str, Any]) -> dict[str, Any]:
    regions_path = Path(record["regions_json"])
    if not regions_path.exists():
        return {
            "analysis_status": "not_run",
            "ocr_region_count": None,
            "reason": OCR_SKIP_REASON_ANALYSIS_NOT_RUN,
            "missing_inputs": ["regions_json"],
        }

    data = load_json(regions_path, default={})
    regions = data.get("regions") if isinstance(data, dict) else []
    if not isinstance(regions, list):
        return {
            "analysis_status": "invalid",
            "ocr_region_count": None,
            "reason": OCR_SKIP_REASON_MISSING_SHEET,
            "missing_inputs": ["regions_json"],
        }
    if len(regions) == 0:
        return {
            "analysis_status": data.get("analysis_status") or "complete",
            "ocr_region_count": 0,
            "reason": OCR_SKIP_REASON_NO_REGIONS,
            "missing_inputs": [],
        }
    if not Path(record["indexed_sheet_jpg"]).exists():
        return {
            "analysis_status": data.get("analysis_status") or "complete",
            "ocr_region_count": len(regions),
            "reason": OCR_SKIP_REASON_MISSING_SHEET,
            "missing_inputs": ["indexed_sheet_jpg"],
        }
    return {
        "analysis_status": data.get("analysis_status") or "complete",
        "ocr_region_count": len(regions),
        "reason": None,
        "missing_inputs": [],
    }


def ocr_skip_message(reason: str) -> str:
    if reason == OCR_SKIP_REASON_ANALYSIS_NOT_RUN:
        return "말풍선 분석 산출물이 없어 OCR/번역을 건너뜁니다."
    if reason == OCR_SKIP_REASON_NO_REGIONS:
        return "말풍선 분석은 완료됐지만 OCR 대상 region이 없어 OCR/번역을 건너뜁니다."
    return "OCR sheet 산출물이 불완전해 OpenAI OCR/번역을 건너뜁니다."


def ocr_skip_payload(reason: str, missing: list[str] | None = None, analysis_state: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": "skipped",
        "skipped": True,
        "stage": "ocr_translation",
        "reason": reason,
        "message": ocr_skip_message(reason),
        "missing_inputs": missing or [],
        "analysis_status": (analysis_state or {}).get("analysis_status"),
        "ocr_region_count": (analysis_state or {}).get("ocr_region_count"),
        "clusters": [],
        "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
    }


def integrated_skip_detail(integrated: Any) -> str | None:
    if isinstance(integrated, dict) and integrated.get("skipped"):
        return integrated.get("message") or integrated.get("reason") or "OCR/번역 스킵"
    return None


def mark_ocr_status(record: dict[str, Any], status: str, detail: str = "", message: str = "") -> None:
    signature = None
    if status == "done":
        signature = regions_signature(load_json(Path(record["regions_json"]), default={}))
    elif status == "failed" and Path(record["integrated_json"]).exists():
        # 다시 번역하다 실패해 이전 번역을 되살린 페이지다. 그 번역이 어느 영역 기준인지는 잃지 않는다.
        previous = load_json(Path(record["ocr_status_json"]), default={})
        signature = previous.get("regions_signature") if isinstance(previous, dict) else None
    write_json(
        Path(record["ocr_status_json"]),
        {
            "status": status,
            "detail": detail,
            "message": message or detail,
            "has_integrated_json": Path(record["integrated_json"]).exists(),
            "has_final": Path(record["final_jpg"]).exists(),
            "regions_signature": signature,
            "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
        },
    )


def is_analysis_not_run_skip(status: Any) -> bool:
    return isinstance(status, dict) and status.get("status") == "skipped" and status.get("message") == OCR_SKIP_REASON_ANALYSIS_NOT_RUN


def ocr_completed_for_record(record: dict[str, Any]) -> bool:
    status = load_json(Path(record["ocr_status_json"]), default={})
    if is_analysis_not_run_skip(status):
        return False
    if isinstance(status, dict) and status.get("status") in {"done", "skipped"}:
        return True
    if isinstance(status, dict) and status.get("status") == "failed":
        # 다시 번역하다 실패하면 이전 번역이 남아 있다. 그래도 재시도 대상이다.
        return False
    integrated_path = Path(record["integrated_json"])
    if not integrated_path.exists():
        return False
    integrated = load_json(integrated_path, default=None)
    return not (isinstance(integrated, dict) and integrated.get("skipped"))


def mark_ocr_skipped(record: dict[str, Any], reason: str, missing: list[str], analysis_state: dict[str, Any]) -> None:
    write_json(Path(record["integrated_json"]), ocr_skip_payload(reason, missing, analysis_state))
    # AI 통번역으로 만든 최종 출력은 번역을 건너뛰었다고 지우지 않는다(다시 만들려면 비용이 든다).
    stale_outputs = ("overlay_layout_json",) if record.get("has_image_generation_fallback") else ("final_jpg", "overlay_layout_json")
    for key in stale_outputs:
        path = Path(record[key])
        if path.exists() or path.is_symlink():
            path.unlink()
    mark_ocr_status(record, "skipped", ocr_skip_message(reason), reason)


def file_url(path: str | Path) -> str | None:
    path = Path(path)
    if not path.exists():
        return None
    return f"/api/file?path={quote(path.absolute().as_posix())}&v={path.stat().st_mtime_ns}"


def copy_images_into_session(paths: list[Path], session_id: str) -> list[dict[str, Any]]:
    data = ensure_session(session_id)
    input_dir = session_dir(session_id) / "input"
    existing_ids = {item["id"] for item in data.get("images", [])}
    records: list[dict[str, Any]] = []
    root = Path(os.path.commonpath([str(p.resolve().parent) for p in paths])) if paths else None
    root_id = source_library().register(root) if root else None
    for index, src in enumerate(sorted(paths, key=lambda path: natural_name_key(path.name)), start=1):
        if src.suffix.lower() not in IMAGE_EXTS or not src.exists():
            continue
        candidate = allocate_input_path(input_dir, safe_filename(src.name), index, existing_ids)
        image_hash = source_digest(src)
        atomic_link(src, candidate)
        record = image_manifest_item(candidate, image_hash, {"input_storage":"source",
            "source_ref":{"root_id":root_id,"relative_path":str(src.resolve().relative_to(root))}})
        data.setdefault("images", []).append(record)
        records.append(record)
    save_session(data)
    hydrate_load_cache_for_records(session_id, records, sync_limit=IMPORT_CACHE_SYNC_LIMIT)
    return records


def scan_images(path: Path, recursive: bool) -> list[Path]:
    if path.is_file():
        return [path] if path.suffix.lower() in IMAGE_EXTS else []
    if not path.is_dir():
        return []
    iterator = path.rglob("*") if recursive else path.glob("*")
    return sorted(
        (p for p in iterator if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
        key=lambda item: natural_name_key(item.name),
    )


# 서버 폴더 열람(/api/fs/list)과 경로 가져오기(/api/import-path)가 열 수 있는 최상위 폴더.
# 서버에 인증이 없어 같은 네트워크의 누구나 부를 수 있으므로 홈, 외장 디스크(/Volumes), 데이터 홈 아래로 제한한다.
# 다른 위치를 더하려면 환경변수 COMIC_TRANSLATOR_BROWSE_ROOTS에 경로를 os.pathsep(맥은 ":")으로 이어 적는다. 기본 목록에 더해진다.
SERVER_VOLUMES_DIR = Path("/Volumes")
BROWSE_ROOTS_ENV = "COMIC_TRANSLATOR_BROWSE_ROOTS"
BROWSE_FORBIDDEN_DETAIL = "허용된 폴더(홈, 외장 디스크, 데이터 폴더) 밖은 열 수 없습니다"


def server_browse_roots() -> list[Path]:
    candidates = [Path.home(), SERVER_VOLUMES_DIR, DATA_HOME]
    candidates += [Path(item).expanduser() for item in os.environ.get(BROWSE_ROOTS_ENV, "").split(os.pathsep) if item.strip()]
    roots: list[Path] = []
    for candidate in candidates:
        try:
            root = candidate.resolve()
        except OSError:
            continue
        if root not in roots:
            roots.append(root)
    return roots


def server_path_allowed(path: Path) -> bool:
    """심볼릭 링크를 풀어 실제 위치로 판단한다. 홈 안의 링크가 바깥을 가리켜도 막힌다."""
    try:
        resolved = Path(path).expanduser().resolve()
    except OSError:
        return False
    return any(resolved.is_relative_to(root) for root in server_browse_roots())


def server_folder_listing(path: str = "") -> dict[str, Any]:
    """서버(이 앱이 도는 컴퓨터)의 폴더를 고르는 창용 목록. 하위 폴더 이름과 이 폴더의 이미지 수만 돌려준다."""
    home = Path.home()
    current = Path(path).expanduser() if path.strip() else home
    try:
        current = current.resolve()
    except OSError:
        current = home
    if not server_path_allowed(current):
        raise HTTPException(status_code=403, detail=BROWSE_FORBIDDEN_DETAIL)
    if not current.is_dir():
        raise HTTPException(status_code=404, detail="폴더를 찾을 수 없습니다")
    dirs: list[dict[str, str]] = []
    images = 0
    try:
        for entry in os.scandir(current):
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    dirs.append({"name": entry.name, "path": str(Path(entry.path))})
                elif entry.is_file() and Path(entry.name).suffix.lower() in IMAGE_EXTS:
                    images += 1
            except OSError:
                continue
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail="이 폴더를 읽을 권한이 없습니다") from exc
    dirs.sort(key=lambda item: natural_name_key(item["name"]))
    # 외장 디스크는 macOS에서 /Volumes 아래에 붙는다
    roots = [{"name": "홈", "path": str(home)}]
    volumes = Path("/Volumes")
    if volumes.is_dir():
        for entry in sorted(volumes.iterdir(), key=lambda item: item.name):
            # 시동 디스크 바로가기(심볼릭 링크)와 복구 볼륨은 사진 폴더가 아니므로 뺀다
            if not entry.name.startswith(".") and entry.name != "Recovery" and not entry.is_symlink() and entry.is_dir():
                roots.append({"name": entry.name, "path": str(entry)})
    # 허용 범위의 맨 위에서는 상위 폴더 버튼을 끈다(빈 값이면 창이 버튼을 비활성화한다)
    parent = str(current.parent) if current.parent != current and server_path_allowed(current.parent) else ""
    return {"path": str(current), "parent": parent, "dirs": dirs, "image_count": images, "roots": roots}


def session_images(session_id: str, include_detail: bool = True) -> list[dict[str, Any]]:
    """세션 페이지 목록을 만든다. include_detail=False면 목록용 요약만 돌려준다.

    캐시 연결(hydrate)은 멱등이라 이미 연결된 정상 상태에서는 아무것도 쓰지 않는다.
    guidance 재적용(Step 3 재실행)이 필요한 페이지는 여기서 돌리지 않고 백그라운드 hydration으로 넘긴다.
    """
    data = load_session(session_id)
    changed = False
    images = []
    pending_reapply: list[dict[str, Any]] = []

    def noop(_message: str) -> None:
        return None

    for item in sorted_image_records(data.get("images", [])):
        if not item.get("image_sha256"):
            ensure_record_hash(item)
            changed = True
        image_hash = item.get("image_sha256")
        input_path = Path(item["input_path"])
        # hydrate 함수들은 경로만 쓰므로 큰 JSON을 읽지 않는 가벼운 레코드로 충분하다.
        record = image_record(session_id, input_path, image_hash, item, probe_image=False, include_detail=False)
        if image_hash and input_path.exists() and not record["processing_excluded"]:
            hydrate_analysis_cache(record, image_hash, False, noop, allow_backfill=False)
            hydrate_guidance_cache(record, image_hash, noop, allow_backfill=False)
        guidance = load_json(record["guidance_json"], default={})
        if input_path.exists() and guidance_has_edits(guidance) and not record["processing_excluded"]:
            output_ready = bool(image_hash) and hydrate_guidance_output_cache(record, image_hash, guidance, noop)
            if not output_ready and analysis_outputs_are_cache_links(record) and _claim_guidance_reapply(session_id, record):
                pending_reapply.append(item)
        if not record["processing_excluded"]:
            _normalize_empty_region_visual(record)
        record = merge_manifest_metadata(
            image_record(session_id, input_path, image_hash, item, probe_image=False, include_detail=include_detail),
            item,
        )
        images.append(record if include_detail else image_summary(record))
    if changed:
        save_session(data)
    if pending_reapply:
        start_background_load_cache_hydration(session_id, pending_reapply)
    return images


def session_image_summaries(session_id: str) -> list[dict[str, Any]]:
    return session_images(session_id, include_detail=False)


_GUIDANCE_REAPPLY_CLAIMED: set[tuple[str, str, int]] = set()


def _claim_guidance_reapply(session_id: str, record: dict[str, Any]) -> bool:
    """같은 guidance 파일 상태로는 프로세스당 한 번만 백그라운드 재적용을 건다(목록 폴링 때 반복 실행 방지)."""
    try:
        guidance_mtime = Path(record["guidance_json"]).stat().st_mtime_ns
    except OSError:
        guidance_mtime = 0
    key = (session_id, record["id"], guidance_mtime)
    with _LOAD_HYDRATE_LOCK:
        if key in _GUIDANCE_REAPPLY_CLAIMED:
            return False
        _GUIDANCE_REAPPLY_CLAIMED.add(key)
    return True


def load_hydration_pending(session_id: str) -> bool:
    with _LOAD_HYDRATE_LOCK:
        return any(key[0] == session_id for key in _LOAD_HYDRATE_RUNNING)


def _overlay_is_newer_than_integrated(overlay_path: Path, integrated_path: Path) -> bool:
    """수동값이 현재 integrated 번호 기준으로 저장됐는지(그 integrated보다 나중에 저장됐는지)."""
    try:
        return overlay_path.stat().st_mtime >= integrated_path.stat().st_mtime
    except OSError:
        return True


def page_record(session_id: str, image_id: str) -> dict[str, Any]:
    """선택한 페이지 하나의 전체 레코드. 읽기 전용."""
    item = get_image(session_id, image_id)
    return merge_manifest_metadata(
        image_record(session_id, Path(item["input_path"]), item.get("image_sha256"), item, probe_image=False),
        item,
    )


def analyze_one_image(session_id: str, item: dict[str, Any], index: int, total: int, force: bool, emit) -> bool:
    if item.get("source_status") == "missing":
        emit({"type":"image_status","image_id":item["id"],"status":"failed","detail":"원본 폴더를 다시 연결하세요"})
        return False
    if page_processing_excluded(session_id, item["id"]):
        emit({"type":"image_status", "image_id":item["id"], "status":"skipped", "detail":"페이지 처리 제외 · 원본 출력"})
        return True
    image_hash = ensure_record_hash(item)
    record = image_record(session_id, Path(item["input_path"]), image_hash)

    def image_emit(status: str, detail: str = "") -> None:
        emit({"type": "image_status", "image_id": record["id"], "name": record["name"], "status": status, "detail": detail})

    def log_emit(message: str) -> None:
        emit({"type": "log", "image_id": record["id"], "message": f"[{record['name']}] {message}"})

    image_emit("running", "분석 시작")
    emit({"type": "log", "image_id": record["id"], "message": f"[{index}/{total}] {record['name']} 분석 시작"})
    if hydrate_analysis_cache(record, image_hash, force, log_emit, allow_backfill=True):
        refreshed = reapply_guidance_if_present(session_id, record, log_emit) or image_record(session_id, Path(item["input_path"]), image_hash)
        emit({
            "type": "image_status",
            "image_id": record["id"],
            "name": record["name"],
            "status": "done",
            "detail": "Guidance 재적용" if guidance_has_edits(refreshed.get("guidance", {})) else "분석 캐시 복원",
            "image": refreshed,
        })
        return True
    cv_ready = hydrate_cv_cache(record, image_hash, force, log_emit, item)
    _unlink_symlinked_analysis_outputs(record)
    ok, log = run_single_image(
        record["input_path"],
        record["work_dir"],
        record["final_jpg"],
        force=force,
        _skip_step1=cv_ready,
        stop_after="pre_ocr",
        log_callback=log_emit,
    )
    if ok:
        if store_cv_cache(record, image_hash):
            log_emit("  ♻️ CV 전역 캐시 저장")
        if store_analysis_cache(record, image_hash):
            log_emit("  ♻️ OCR 전단계 분석 캐시 저장")
        clear_guidance_cleared_marker(record)
        refreshed = reapply_guidance_if_present(session_id, record, log_emit) or image_record(session_id, Path(item["input_path"]), image_hash)
        emit({
            "type": "image_status",
            "image_id": record["id"],
            "name": record["name"],
            "status": "done",
            "detail": "Guidance 재적용" if guidance_has_edits(refreshed.get("guidance", {})) else "OCR 전단계 완료",
            "image": refreshed,
        })
        return True
    image_emit("failed", "실패")
    emit({"type": "error", "image_id": record["id"], "message": log})
    return False


def stream_analyze(req: AnalyzeRequest):
    event_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def emit(payload: dict[str, Any]) -> None:
        event_queue.put(payload)

    def run() -> None:
        try:
            data = load_session(req.session_id)
            if req.image_id == "all":
                targets = sorted_image_records(data.get("images", []))
            elif req.image_id == "failed":
                targets = [
                    item for item in sorted_image_records(data.get("images", []))
                    if (image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256")).get("ocr_status") or {}).get("status") == "failed"
                ]
            else:
                targets = [get_image(req.session_id, req.image_id)]
            total = len(targets)
            if total == 0:
                emit({"type": "log", "message": "분석할 이미지가 없습니다."})
                emit({"type": "complete", "ok": True, "images": []})
                return
            workers = max(1, min(req.max_workers, total))
            emit({"type": "log", "message": f"Analyze worker {workers}개로 실행"})
            for item in targets:
                ensure_record_hash(item)
                emit({"type": "image_status", "image_id": item["id"], "name": item["name"], "status": "queued", "detail": "대기"})
            save_session(data)
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(analyze_one_image, req.session_id, item, index, total, req.force, emit): item
                    for index, item in enumerate(targets, start=1)
                }
                # 한 장이 실패해도 나머지는 계속 처리되므로, 끝까지 기다린 뒤 complete로 결과를 알린다.
                ok = True
                for future in as_completed(futures):
                    if not future.result():
                        ok = False
            emit({"type": "complete", "ok": ok, "images": session_image_summaries(req.session_id)})
        except Exception as exc:
            emit({"type": "error", "message": str(exc)})
        finally:
            event_queue.put(None)

    threading.Thread(target=run, daemon=True).start()

    while True:
        event = event_queue.get()
        if event is None:
            break
        yield json.dumps(event, ensure_ascii=False) + "\n"


def get_image(session_id: str, image_id: str) -> dict[str, Any]:
    data = load_session(session_id)
    for item in data.get("images", []):
        if item.get("id") == image_id:
            return item
    raise HTTPException(status_code=404, detail="Image not found")


def remove_session_image(session_id: str, image_id: str) -> list[dict[str, Any]]:
    refuse_while_running(session_id, "이 페이지를 지울", image_id)
    data = load_session(session_id)
    images = data.get("images", [])
    target = next((item for item in images if item.get("id") == image_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Image not found")
    data["images"] = [item for item in images if item.get("id") != image_id]
    save_session(data)
    input_path = Path(target.get("input_path", ""))
    session_input = (session_dir(session_id) / "input").resolve()
    try:
        resolved_parent = input_path.resolve().parent
    except OSError:
        resolved_parent = input_path.parent
    if input_path.exists() and (input_path.parent.resolve() == session_input or resolved_parent == session_input):
        input_path.unlink()
    return session_image_summaries(session_id)


def current_clusters_path(record: dict[str, Any], image_id: str) -> Path:
    effective = Path(record["effective_text_groups_json"])
    if effective.exists():
        return effective
    return Path(record["text_groups_json"])


def guidance_has_edits(guidance: dict[str, Any]) -> bool:
    if not isinstance(guidance, dict):
        return False
    keys = (
        "disabled_tg_ids",
        "tg_splits",
        "virtual_walls",
        "split_guides",
        "manual_regions",
        "manual_seed_points",
        "suppressed_regions",
        "inpaint_engine_overrides",
        "custom_masks",
        "split_merges",
    )
    return any(bool(guidance.get(key)) for key in keys)


def _canonical_guidance_items(items: Any) -> set[str]:
    if not isinstance(items, list):
        return set()
    return {json.dumps(item, sort_keys=True, ensure_ascii=False) for item in items}


def guidance_allows_unboxed_mask_reuse(previous: dict[str, Any], current: dict[str, Any]) -> bool:
    if not guidance_has_edits(previous):
        return False
    # 지우기 엔진 고정이나 지우기 보정이 바뀌면 이전 지우기 결과를 재사용하지 않고 해당 영역을 다시 지운다
    stable_keys = ("disabled_tg_ids", "tg_splits", "suppressed_regions", "inpaint_engine_overrides", "custom_masks")
    for key in stable_keys:
        if previous.get(key, []) != current.get(key, []):
            return False
    # 분할 합치기(split_merges)는 말풍선 흰칠 범위만 넓히고 텍스트 기반 지우기에는 영향이 없어 덧붙임으로 본다.
    additive_keys = ("manual_regions", "manual_seed_points", "virtual_walls", "split_guides", "split_merges")
    for key in additive_keys:
        old_items = _canonical_guidance_items(previous.get(key, []))
        new_items = _canonical_guidance_items(current.get(key, []))
        if not old_items.issubset(new_items):
            return False
        # 기존 영역의 크기를 바꾼 가이드는 덧붙임이 아니다. 줄인 경우 이전에 지운 자리가 남지 않게 다시 지운다
        if any('"resize_source_key"' in item for item in new_items - old_items):
            return False
    return True


def swap_hidden_text_for_yielded(record: dict[str, Any], patches: list[dict], before: dict[str, Any], regions: list[dict]) -> None:
    """AI 글씨를 끄면 그 자리에서 숨겨 둔 앱 글자를 다시 보이고, AI 글씨가 돌아오면 다시 숨긴다."""
    from pipeline.ai_erase_region import overlap_ratio, region_erase_rect

    path = Path(record["overlay_guidance_json"])
    guidance = load_json(path, default={}) if path.exists() else {}
    refs = guidance.get("regions_by_ref") if isinstance(guidance, dict) else None
    if not isinstance(refs, dict):
        return
    for patch in patches:
        was, now = before.get(str(patch.get("id"))), patch.get("yielded_to")
        if now and not was:
            target = patch.get("region_rect") or (patch.get("area_rects") or [None])[0]
            shown = []
            for region in regions:
                ref = region.get("region_ref")
                rect = region_erase_rect(region)
                if ref in refs and refs[ref].get("text_override") == "" and rect and target and overlap_ratio(rect, target) >= 0.5:
                    refs[ref].pop("text_override")
                    shown.append(ref)
            patch["shown_refs"] = shown
        elif was and not now:
            for ref in patch.pop("shown_refs", []):
                refs.setdefault(ref, {})["text_override"] = ""
    stat = path.stat()
    write_json(path, guidance)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # 글자 편집이 최신인지는 수정 시각으로 정하므로 바꾸지 않는다


def run_step3_with_effective_text_groups(session_id: str, image_id: str, guidance: dict[str, Any]) -> dict[str, Any]:
    if page_processing_excluded(session_id, image_id):
        raise HTTPException(status_code=409, detail="처리 제외 페이지입니다. 처리 대상으로 복원한 뒤 편집하세요.")
    try:
        from pipeline.dialogue_extractor import build_dialogue_sheet
    except ModuleNotFoundError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Step 3 dependency is missing: {exc}. Install requirements.txt in .venv.",
        ) from exc

    record = image_record(session_id, Path(get_image(session_id, image_id)["input_path"]))
    clear_guidance_cleared_marker(record)
    guidance_path = Path(record["guidance_json"])
    previous_guidance = load_json(guidance_path, default={})
    from pipeline.ai_erase_region import fold_tool_boxes, region_erase_rect, yield_fixed_fills, yield_to_new_regions

    prev_regions_raw = (load_json(record["regions_json"], default={}) or {}).get("regions", []) if Path(record["regions_json"]).exists() else []
    prev_region_rects = [rect for rect in (region_erase_rect(r) for r in prev_regions_raw if isinstance(r, dict)) if rect]
    can_reuse_unboxed_mask = (
        Path(record["masked_jpg"]).exists()
        and Path(record["regions_json"]).exists()
        and guidance_allows_unboxed_mask_reuse(previous_guidance, guidance)
    )
    write_json(guidance_path, guidance)

    report = build_effective_text_groups(
        record["text_groups_json"],
        guidance_path,
        record["effective_text_groups_json"],
        record["guidance_report_json"],
    )

    _unlink_symlinked_analysis_outputs(record)
    sheet_result = build_dialogue_sheet(
        image_path=record["input_path"],
        clusters_json=record["effective_text_groups_json"],
        output_masked_path=record["masked_jpg"],
        output_json_path=record["regions_json"],
        indexed_output_sheet_path=record["indexed_sheet_jpg"],
        output_vis_path=record["bubble_vis_jpg"],
        manual_regions=guidance.get("manual_regions", []),
        manual_seed_points=guidance.get("manual_seed_points", []),
        manual_virtual_walls=guidance.get("virtual_walls", []),
        manual_split_guides=guidance.get("split_guides", []),
        suppressed_regions=guidance.get("suppressed_regions", []),
        split_merges=guidance.get("split_merges", []),
        inpaint_engine_overrides=guidance.get("inpaint_engine_overrides", []),
        custom_masks=guidance.get("custom_masks", []),
        base_masked_path=record["masked_jpg"] if can_reuse_unboxed_mask else None,
        reuse_existing_unboxed_inpaint=can_reuse_unboxed_mask,
        force_standard=record.get("analysis_route") == "standard",
        force_cover=record.get("analysis_route") == "cover",
    )
    if sheet_result.get("reused_unboxed_inpaint"):
        report["fast_path"] = {
            "reused_unboxed_inpaint": True,
            "reason": "additive_guidance_only",
        }
    if isinstance(sheet_result, dict) and isinstance(sheet_result.get("manual_guidance_report"), dict):
        report["manual_guidance"] = sheet_result["manual_guidance_report"]
        write_json(record["guidance_report_json"], report)
    with _RESTORE_STATE_LOCK:
        state = _restore_state(record)
        patches = state.get("patches", [])
        hidden_before = {str(p.get("id")): p.get("yielded_to") for p in patches}
        edits = [[*(g.get("manual_regions") or []), *(g.get("virtual_walls") or [])] for g in (previous_guidance, guidance)]
        if yield_to_new_regions(patches, *edits):
            swap_hidden_text_for_yielded(record, patches, hidden_before, prev_regions_raw)
            write_json(record["restore_state_json"], state)
        new_regions = (load_json(record["regions_json"], default={}) or {}).get("regions", [])
        if yield_fixed_fills(patches, previous_guidance, guidance, new_regions):
            write_json(record["restore_state_json"], state)
        overlay_path = Path(record["overlay_guidance_json"])
        overlay = load_json(overlay_path, default={}) if overlay_path.exists() else {}
        boxes = overlay.get("regions_by_ref") if isinstance(overlay, dict) else None
        if isinstance(boxes, dict) and fold_tool_boxes(state, boxes, previous_guidance, guidance, new_regions):
            stat = overlay_path.stat()
            write_json(record["restore_state_json"], state)
            write_json(overlay_path, overlay)
            os.utime(overlay_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    sync_page_patches_with_regions(record, prev_rects=prev_region_rects)
    sync_overlay_guidance_for_record(record)
    refreshed = image_record(session_id, Path(record["input_path"]))
    refreshed["guidance_report"] = report
    return refreshed


def _detach_regions(record: dict[str, Any], targets: list[dict]) -> None:
    """분석을 다시 돌리지 않고 영역만 떼어 낸다. 지웠던 바탕은 원본으로 되돌린다.

    다시 분석하면 손대지 않은 영역의 글자 자리까지 조금씩 바뀌므로, 사람이 맞춰 둔 쪽에서는 이렇게 한다.
    """
    import cv2
    import numpy as np

    from pipeline.masking_layer import cleaning_layer_path_for_masked, load_rgba_png, save_rgba_png_atomic

    payload = load_json(record["regions_json"], default={})
    gone = {region["region_ref"] for region in targets}
    # 나눈 말풍선의 본체를 지워도 남은 조각이 같은 참조(`tg:5/s0`)를 지켜야 번역과 글 수정이 따라온다
    parents = {tuple(r["split_parent_rect"]): r["anchor_ids"] for r in payload["regions"] if r.get("split_parent_rect") and r.get("anchor_ids")}
    left = []
    for region in payload["regions"]:
        if region.get("region_ref") in gone:
            continue
        parent = parents.get(tuple(region.get("split_parent_rect") or ()))
        if parent and not region.get("anchor_ids") and not region.get("split_parent_anchor_ids"):
            region = {**region, "split_parent_anchor_ids": parent}
        left.append(region)
    masked, original = _read_bgr(record["masked_jpg"]), _read_bgr(record["input_path"])

    def area(regions: list[dict], grow: int) -> "np.ndarray":
        mask = np.zeros(masked.shape[:2], np.uint8)
        for region in regions:
            if region.get("polygon"):
                cv2.fillPoly(mask, [np.array(region["polygon"], np.int32)], 255)
            for key in ("erase_rect", "unboxed_rect") if not region.get("polygon") else ():
                if region.get(key):
                    x, y, w, h = (int(v) for v in region[key][:4])
                    mask[max(0, y):y + h, max(0, x):x + w] = 255
        return cv2.dilate(mask, np.ones((grow * 2 + 1, grow * 2 + 1), np.uint8)) if grow else mask

    back = (area(targets, max(4, round(max(masked.shape[:2]) / 200))) > 0) & (area(left, 2) == 0)
    masked[back] = original[back]
    layer_path = cleaning_layer_path_for_masked(record["masked_jpg"])
    layer = load_rgba_png(layer_path) if layer_path.exists() else None
    # 공유 분석 캐시로 가는 링크면 끊고 쓴다. 그대로 쓰면 같은 그림을 쓰는 다른 작품까지 바뀐다
    for path in (record["masked_jpg"], layer_path, record["regions_json"]):
        _unlink_if_symlink(Path(path))
    cv2.imwrite(str(record["masked_jpg"]), masked, [cv2.IMWRITE_JPEG_QUALITY, 98])
    if layer is not None and layer.shape[:2] == masked.shape[:2]:
        layer[back] = 0
        save_rgba_png_atomic(layer_path, layer)
    write_json(record["regions_json"], {**payload, "regions": left})


def give_regions_to_drawing(session_id: str, image_id: str, refs: set[str]) -> dict[str, Any] | None:
    """AI가 한글까지 그린 자리의 영역을 지운다. 같은 글을 앱과 그림이 나눠 맡지 않게 한다. 지울 영역이 없으면 None.

    편집기에서 영역을 지운 것과 같은 기록(`suppressed_regions`)을 남기므로, 편집 기록에서 되살리면 앱 글자로 돌아온다.
    """
    from pipeline.region_types import region_binding_key

    source = get_image(session_id, image_id)
    record = image_record(session_id, Path(source["input_path"]))
    targets = [r for r in (load_json(record["regions_json"], default={}) or {}).get("regions", []) if r.get("region_ref") in refs]
    if not targets:
        return None
    guidance = load_json(record["guidance_json"], default={}) if Path(record["guidance_json"]).exists() else {}
    guidance = {**guidance, "suppressed_regions": [*(guidance.get("suppressed_regions") or []), *({
        "id": f"suppress_drawn_{region['region_ref']}", "target_key": region_binding_key(region), "instance_ref": region.get("region_instance_ref"),
        "type": "region_suppress", "source_region_id": region.get("region_id"), "display_region_id": region.get("region_id"),
        "source_method": region.get("source_method") or "", "source_region_type": region.get("source_region_type") or region.get("type") or "",
        "anchor_ids": region.get("anchor_ids") or [], "rect": region.get("bubble_rect") or region.get("unboxed_rect") or region.get("erase_rect"),
    } for region in targets)]}
    # 비워 둔 글은 지운다. 영역을 되살렸을 때 번역문이 그대로 나와야 한다. 편집 시각은 그대로 둔다
    path = Path(record["overlay_guidance_json"])
    if path.exists():
        overlay, stat = load_json(path, default={}), path.stat()
        for name, keys in (("regions_by_ref", refs), ("regions", {str(r.get("region_id")) for r in targets})):
            for key in keys:
                box = (overlay.get(name) or {}).get(key)
                if isinstance(box, dict) and box.get("text_override") == "":
                    box.pop("text_override")
        if "legacy_digest" in overlay:
            from pipeline.region_refs import legacy_digest

            overlay["legacy_digest"] = legacy_digest(overlay.get("regions") or {})
        write_json(path, overlay)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    write_json(record["guidance_json"], guidance)
    signature = regions_signature(load_json(record["regions_json"], default={}))
    _detach_regions(record, targets)
    # 남은 영역의 번역은 그대로 맞다. 다시 번역하라는 알림이 이 일 때문에 새로 뜨지 않게 한다
    status = load_json(Path(record["ocr_status_json"]), default={}) or {}
    if status.get("regions_signature") and status["regions_signature"] == signature:
        write_json(Path(record["ocr_status_json"]), {**status, "regions_signature": regions_signature(load_json(record["regions_json"], default={}))})
    refreshed = image_record(session_id, Path(record["input_path"]))
    image_hash = source.get("image_sha256") or ensure_record_hash(source)
    store_guidance_cache(refreshed, image_hash)
    store_guidance_output_cache(refreshed, image_hash, guidance)
    return refreshed


def reapply_guidance_if_present(session_id: str, record: dict[str, Any], log_callback) -> dict[str, Any] | None:
    if page_processing_excluded(session_id, record["id"]):
        return None
    guidance = load_json(record["guidance_json"], default={})
    if not guidance_has_edits(guidance):
        return None
    if not Path(record["text_groups_json"]).exists():
        return None
    image_hash = record.get("image_sha256")
    if image_hash and hydrate_guidance_output_cache(record, image_hash, guidance, log_callback):
        return image_record(session_id, Path(record["input_path"]), image_hash)
    log_callback("  ✍️ 기존 guidance 재적용")
    refreshed = run_step3_with_effective_text_groups(session_id, record["id"], guidance)
    if image_hash:
        store_guidance_output_cache(refreshed, image_hash, guidance)
    return refreshed


def wordless_page_has_output(record: dict[str, Any], integrated: Any) -> bool:
    """대사가 없어 번역을 건너뛴 쪽이라도 그림 패치(효과음 등)가 있으면 완성본을 만든다.

    패치를 모두 되돌린 뒤에도 이미 만든 완성본은 다시 그려야 되돌린 모습이 된다.
    """
    if not isinstance(integrated, dict) or integrated.get("reason") != "no_ocr_regions":
        return False
    return bool(_restore_state(record).get("patches")) or Path(record["final_jpg"]).exists()


def write_integrated_keeping_time(path: str | Path, integrated: dict[str, Any]) -> None:
    """번역 내용이 아닌 표시(서체 종류·자동 스타일)만 바꿔 저장한다.

    글자 편집이 최신인지는 이 파일과의 수정 시각 비교로 정한다. 새 시각으로 저장하면 사용자의 편집이 옛것으로 밀리므로
    원래 시각에서 1마이크로초만 옮긴다(화면이 바뀐 것을 알아볼 만큼만).
    """
    stat = Path(path).stat()
    write_json(path, integrated)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1000))


def apply_source_fonts(record: dict[str, Any], new_page: bool) -> None:
    """원본 서체 판정에 맞춰 자동 스타일을 정한다. 새로 번역한 쪽과, 대응표를 적용한 프로젝트의 쪽에만 쓴다."""
    from pipeline import source_font_match as matcher

    try:
        session = load_session(Path(record["integrated_json"]).parents[2].name)
        saved = session.get("overlay_source_fonts")
        if not (new_page or saved) or not matcher.reference_fonts():
            return
        integrated = load_json(record["integrated_json"], default={})
        clusters = integrated.get("clusters") if isinstance(integrated, dict) else None
        if not clusters:
            return
        matched = False
        if matcher.needs_match(integrated):
            fonts = matcher.match_page(record["input_path"], load_json(record["text_groups_json"], default=[]), clusters)
            for cluster, font in zip(clusters, fonts):
                cluster["source_font"] = font
                matched = True
        styled = matcher.apply_styles(integrated, matcher.styles_for(saved))
        body_pt = session.get("overlay_source_body_pt")
        if body_pt is None and new_page:
            body_pt = source_body_pt(record, clusters)
        sized = body_pt is not None and matcher.apply_sizes(integrated, body_pt)
        if styled or sized or matched:
            write_integrated_keeping_time(record["integrated_json"], integrated)
    except Exception:  # 서체 판정이 실패해도 글자는 기존 자동 스타일로 그린다
        logger.warning("원본 서체 판정 실패: %s", record.get("id"), exc_info=True)


_SOURCE_SIZE_CACHE: dict[str, tuple[int, list[float]]] = {}


def _page_source_sizes(path: Path) -> list[float]:
    """번역 파일 하나에서 잰 원본 글자 크기(세로 1920px 기준 pt). 파일이 그대로면 다시 읽지 않는다."""
    from pipeline.source_font_match import page_sizes_pt

    try:
        stamp = path.stat().st_mtime_ns
        hit = _SOURCE_SIZE_CACHE.get(str(path))
        if hit is None or hit[0] != stamp:
            hit = _SOURCE_SIZE_CACHE[str(path)] = (stamp, page_sizes_pt(load_json(path, default={})))
        return hit[1]
    except (OSError, ValueError):
        return []


def source_body_pt(record: dict[str, Any], clusters: list[dict[str, Any]] | None = None) -> float | None:
    """책에서 가장 많이 쓰인 원본 글자 크기(pt). clusters는 아직 저장하지 않은 이 쪽의 글이다."""
    from pipeline.source_font_match import page_sizes_pt
    from pipeline.source_font_size import body_glyph_pt

    own = Path(record["integrated_json"])
    sizes = page_sizes_pt({"clusters": clusters}) if clusters else []
    for path in own.parent.glob("*_integrated.json"):
        if not clusters or path != own:
            sizes = sizes + _page_source_sizes(path)
    return body_glyph_pt(sizes)


def render_overlay_for_record(record: dict[str, Any], font_path: str | None, tracking_offset: int | None = None, log_callback=None, new_page: bool = False) -> None:
    if record.get("processing_excluded"):
        return
    if not Path(record["integrated_json"]).exists():
        raise HTTPException(status_code=400, detail="아직 번역하지 않은 페이지라 글자 편집을 저장할 수 없습니다. 먼저 이 페이지를 번역하세요.")
    integrated = load_json(record["integrated_json"], default={})
    skip_detail = integrated_skip_detail(integrated)
    if skip_detail and not wordless_page_has_output(record, integrated):
        raise HTTPException(status_code=400, detail=skip_detail)
    if not Path(record["masked_jpg"]).exists():
        raise HTTPException(status_code=400, detail="Masked image is missing. Apply analysis first.")
    font = font_path or DEFAULT_FONT
    apply_source_fonts(record, new_page)
    if log_callback is not None:
        log_callback("  ✍️ overlay 직접 렌더")
    count = apply_text_overlay(
        Path(record["masked_jpg"]),
        Path(record["integrated_json"]),
        Path(record["final_jpg"]),
        regions_json=Path(record["regions_json"]) if Path(record["regions_json"]).exists() else None,
        font_path=Path(font),
        original_image_path=Path(record["input_path"]) if Path(record["input_path"]).exists() else None,
        tracking_offset=tracking_offset,
        overlay_guidance_path=Path(record["overlay_guidance_json"]) if Path(record["overlay_guidance_json"]).exists() else None,
        overlay_layout_output=Path(record["overlay_layout_json"]),
        restore_state_path=Path(record["restore_state_json"]) if Path(record["restore_state_json"]).exists() else None,
        source_font_scale=project_font_scale_for_record(record),
        body_font_pt=project_body_font_pt_for_record(record),
        font_set=project_font_set_for_record(record),
    )
    if log_callback is not None:
        log_callback(f"  ✅ overlay 렌더 완료: {count}개")
    clear_export_recovery_metadata(record)


def project_font_set_for_record(record: dict[str, Any]) -> str:
    """페이지가 속한 프로젝트의 폰트 세트 id. 프로젝트를 못 찾으면 기본 폰트 세트."""
    from pipeline.font_sets import DEFAULT_FONT_SET, effective_font_set

    try:
        session_id = Path(record["integrated_json"]).parents[2].name
        return effective_font_set(load_session(session_id))
    except (KeyError, IndexError, OSError, ValueError, HTTPException):
        return DEFAULT_FONT_SET


def project_font_scale_for_record(record: dict[str, Any]) -> float | None:
    """페이지가 속한 프로젝트의 글자 크기 프리셋 배수. 프로젝트를 못 찾으면 기본 프리셋.

    프리셋을 고른 적 없는 프리셋 도입 전 프로젝트는 예전 방식(말풍선 채우기)을 쓴다."""
    from pipeline.source_font_size import effective_font_scale_preset, font_scale_for_preset

    try:
        # 산출물 경로는 projects/{id}/work/json/... 이다.
        session_id = Path(record["integrated_json"]).parents[2].name
        preset = effective_font_scale_preset(load_session(session_id))
    except (KeyError, IndexError, OSError, ValueError, HTTPException):
        preset = None
    return font_scale_for_preset(preset)


def project_body_font_pt_for_record(record: dict[str, Any]) -> int | None:
    """페이지가 속한 프로젝트의 대표 글자 크기(pt). 정하지 않았으면 None."""
    from pipeline.source_font_size import body_font_pt

    try:
        return body_font_pt(load_session(Path(record["integrated_json"]).parents[2].name))
    except (KeyError, IndexError, OSError, ValueError, HTTPException):
        return None


def stream_overlay_font_scale(req: "SessionFontScaleRequest"):
    """프로젝트 글자 크기·폰트 세트 설정을 저장하고, 이미 그린 페이지를 모두 다시 그린다(유료 호출 없음).

    AI 통번역으로 바꾼 최종 출력과 처리 제외 페이지는 건드리지 않는다.
    """
    from pipeline.font_sets import FONT_SETS, is_builtin_set_normal_font
    from pipeline.source_font_size import BODY_FONT_PT_LIMITS, FONT_SCALE_PRESETS

    low, high = BODY_FONT_PT_LIMITS
    if req.body_font_pt and not low <= req.body_font_pt <= high:
        raise HTTPException(status_code=400, detail=f"대표 글자 크기는 {low}-{high}pt로 정해 주세요.")
    font_set = (req.font_set or "").strip()
    if font_set and font_set not in FONT_SETS:
        raise HTTPException(status_code=400, detail=f"알 수 없는 폰트 세트입니다: {font_set}")
    nothing_to_do = req.body_font_pt is None and not font_set and not req.redraw and req.source_fonts is None and req.source_sizes is None
    if (req.preset or nothing_to_do) and req.preset not in FONT_SCALE_PRESETS:
        raise HTTPException(status_code=400, detail=f"알 수 없는 글자 크기 프리셋입니다: {req.preset}")
    if req.session_id in _OVERLAY_REDRAW_SESSIONS:
        raise HTTPException(status_code=409, detail="이 프로젝트는 이미 전체를 다시 그리고 있습니다. 끝난 뒤 다시 시도하세요.")
    data = load_session(req.session_id)
    if req.preset:
        data["overlay_font_scale_preset"] = req.preset
    if req.body_font_pt is not None:
        data["overlay_body_font_pt"] = req.body_font_pt
    if font_set:
        data["overlay_font_set"] = font_set
    if req.source_fonts is not None:
        from pipeline.source_font_match import styles_for

        data["overlay_source_fonts"] = styles_for(req.source_fonts)
    if req.source_sizes is not None:
        # 0은 "원본 크기에 맞추지 않음"이다. 저장값이 없는 프로젝트는 새로 번역한 쪽만 맞춘다.
        integrated = session_dir(req.session_id) / "work" / "json" / "_integrated.json"
        data["overlay_source_body_pt"] = (source_body_pt({"integrated_json": str(integrated)}) or 0) if req.source_sizes else 0
    save_session(data)
    items = load_session(req.session_id).get("images", [])
    effective_req_font = None if (font_set and is_builtin_set_normal_font(req.font_path)) else req.font_path

    def redraw_events():
        targets = []
        skipped_ai = skipped_missing = 0
        for item in items:
            record = image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"))
            recovery = load_json(record["export_recovery_json"], default={})
            if record.get("processing_excluded"):
                continue
            if isinstance(recovery, dict) and recovery.get("status") == "generated":
                skipped_ai += 1
                continue
            if not Path(record["final_jpg"]).exists():
                continue
            if not Path(record["integrated_json"]).exists() or not Path(record["masked_jpg"]).exists():
                skipped_missing += 1
            elif not integrated_skip_detail(load_json(Path(record["integrated_json"]), default={})):  # 글자가 없는 쪽은 그릴 것이 없다
                targets.append((item, record))
        yield json.dumps({"type": "start", "preset": req.preset, "font_set": font_set, "total": len(targets)}, ensure_ascii=False) + "\n"
        failed = 0
        for index, (item, record) in enumerate(targets, start=1):
            try:
                render_overlay_for_record(record, effective_req_font)
                status = "done"
            except HTTPException as exc:
                failed += 1
                status = f"failed: {exc.detail}"
            except Exception as exc:  # 한 쪽의 파일이 깨져도 나머지 쪽은 끝까지 그린다
                failed += 1
                status = f"failed: {exc}"
            yield json.dumps({"type": "progress", "image_id": item["id"], "done": index, "total": len(targets), "status": status}, ensure_ascii=False) + "\n"
        yield json.dumps({"type": "complete", "rendered": len(targets) - failed, "failed": failed, "skipped_ai": skipped_ai, "skipped_missing": skipped_missing}, ensure_ascii=False) + "\n"

    def events():
        # 시작하지 않은 스트림이 표시를 남기지 않도록 실제로 그리기 시작할 때 올린다. 연결이 끊기면 finally에서 내린다.
        _OVERLAY_REDRAW_SESSIONS.add(req.session_id)
        try:
            yield from redraw_events()
        finally:
            _OVERLAY_REDRAW_SESSIONS.discard(req.session_id)

    return events()


def stream_source_font_match(session_id: str):
    """프로젝트에서 번역한 글의 원본 서체를 판정하고, 종류별 개수와 원본 예시를 돌려준다. 화면의 스타일은 아직 바꾸지 않는다."""
    from pipeline import source_font_match as matcher
    from pipeline.source_font_size import body_glyph_pt

    if not matcher.reference_fonts():
        raise HTTPException(status_code=409, detail="비교할 일본어 글꼴이 없습니다. 서버에서 scripts/fetch_candidate_fonts.py를 실행하세요. macOS에서만 쓸 수 있습니다.")
    session = load_session(session_id)

    def events():
        records = {}
        for item in session.get("images", []):
            record = image_record(session_id, Path(item["input_path"]), item.get("image_sha256"))
            if not record.get("processing_excluded") and all(Path(record[key]).exists() for key in ("integrated_json", "text_groups_json", "input_path")):
                records[item["id"]] = record
        jobs = [
            {"id": key, "image": str(record["input_path"]), "groups": str(record["text_groups_json"]), "integrated": str(record["integrated_json"])}
            for key, record in records.items() if matcher.needs_match(load_json(record["integrated_json"], default={}))
        ]
        yield json.dumps({"type": "start", "total": len(jobs)}) + "\n"
        failed = 0
        if jobs:
            process = subprocess.Popen([PYTHON, "-m", "pipeline.source_font_match"], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
            try:
                process.stdin.write(json.dumps(jobs, ensure_ascii=False))
                process.stdin.close()
                for done, line in enumerate(process.stdout, start=1):
                    result = json.loads(line)
                    path = records[result["id"]]["integrated_json"]
                    integrated = load_json(path, default={})
                    clusters = integrated.get("clusters") or []
                    # 판정하는 사이에 다시 번역한 쪽은 건너뛴다.
                    if result.get("fonts") and [c.get("text") for c in clusters] == result["texts"]:
                        for cluster, font in zip(clusters, result["fonts"]):
                            cluster["source_font"] = font
                        write_integrated_keeping_time(path, integrated)
                    elif result.get("error") or clusters:
                        failed += 1
                        logger.warning("원본 서체 판정 실패: %s %s", result["id"], result.get("error"))
                    yield json.dumps({"type": "progress", "done": done, "total": len(jobs)}) + "\n"
            finally:
                if process.poll() is None:
                    process.terminate()
                process.wait()
        yield json.dumps({"type": "complete", "failed": failed, "styles": matcher.styles_for(session.get("overlay_source_fonts")),
                          "applied": bool(session.get("overlay_source_fonts")), "sizes": session.get("overlay_source_body_pt") != 0,
                          "body_pt": body_glyph_pt([size for record in records.values() for size in _page_source_sizes(Path(record["integrated_json"]))]),
                          "groups": source_font_groups(records)}, ensure_ascii=False) + "\n"

    return events()


def source_font_groups(records: dict[str, dict[str, Any]], samples: int = 5) -> list[dict[str, Any]]:
    """서체 종류별 글 수와 원본에서 잘라 낸 예시."""
    import cv2

    from pipeline.source_font_match import KINDS

    found: dict[str, list[tuple[str, dict[str, Any]]]] = {kind: [] for kind in KINDS}
    for image_id, record in records.items():
        for cluster in load_json(record["integrated_json"], default={}).get("clusters") or []:
            kind = (cluster.get("source_font") or {}).get("kind")
            if kind in found:
                found[kind].append((image_id, cluster))
    groups = []
    for kind, items in found.items():
        # 긴 글이 서체를 알아보기 쉽다. 한 장면에 몰리지 않게 권 전체에서 고르게 뽑는다.
        shown = [item for item in items if len(item[1].get("text") or "") >= 5 and item[1].get("bounding_rect")] or [item for item in items if item[1].get("bounding_rect")]
        tiles = []
        for image_id, cluster in shown[:: max(1, len(shown) // samples)][:samples]:
            x, y, w, h = [int(value) for value in cluster["bounding_rect"]]
            image = _read_bgr(records[image_id]["input_path"])[max(0, y):y + h, max(0, x):x + w]
            if image.size == 0:
                continue
            scale = min(1.0, 260 / max(image.shape[:2]))
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                tiles.append({"image_id": image_id, "image": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")})
        groups.append({"kind": kind, "count": len(items), "samples": tiles})
    return groups


def rerender_final_after_analysis(session_id: str, image_id: str, source: dict[str, Any]) -> dict[str, Any] | None:
    """영역 분석을 다시 적용하면 masked만 바뀌고 이미 만들어 둔 final은 옛 마스크 기준으로 남는다.

    final이 있던 페이지는 새 masked 위에 글자를 다시 입혀 Overlay 탭이 옛 원문 잔여물을 보이지 않게 한다. API 호출은 없다.
    OCR 결과가 없거나 렌더에 실패하면 조용히 넘어간다(분석 적용 자체는 성공으로 둔다).
    AI 통번역으로 바꾼 최종 출력은 렌더하면 지워지므로 건드리지 않는다.
    """
    try:
        record = image_record(session_id, Path(source["input_path"]), source.get("image_sha256"), source, probe_image=False, include_detail=False)
        if record.get("has_image_generation_fallback"):
            return None
        if not Path(record["final_jpg"]).exists() or not Path(record["integrated_json"]).exists():
            return None
        render_overlay_for_record(record, None)
        return page_record(session_id, image_id)
    except Exception:
        return None


def merge_overlay_guidance(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = {**(existing or {}), **(incoming or {})}
    existing_regions = existing.get("regions", {}) if isinstance(existing, dict) else {}
    incoming_regions = incoming.get("regions", {}) if isinstance(incoming, dict) else {}
    regions: dict[str, Any] = {}
    if isinstance(existing_regions, dict):
        regions.update(existing_regions)
    if isinstance(incoming_regions, dict):
        for key, value in incoming_regions.items():
            previous = regions.get(key, {})
            if isinstance(previous, dict) and isinstance(value, dict):
                regions[key] = {**previous, **value}
            else:
                regions[key] = value
    merged["regions"] = regions
    return merged


def _overlay_page_inputs(record: dict[str, Any]) -> tuple[Any, list[dict[str, Any]]]:
    """overlay 수동값을 영역 참조로 해석하는 데 쓰는 현재 integrated와 영역(region_ref 부착)."""
    integrated = load_json(Path(record["integrated_json"]), default={})
    payload = load_json(Path(record["regions_json"]), default={})
    raw_regions = payload.get("regions") if isinstance(payload, dict) else None
    manual = load_json(Path(record["guidance_json"]), default={}) if record.get("guidance_json") else {}
    return integrated, annotate_regions(raw_regions if isinstance(raw_regions, list) else [], manual if isinstance(manual, dict) else None)


def _current_tg_digest(record: dict[str, Any]) -> str | None:
    """원본 TG(text_groups.json, CV/Step 2 산출)의 해시. TG 끄기·분할로는 변하지 않고 TG가 새로 매겨졌을 때만 변한다(설계 A7).

    원본 파일이 없으면(예: 일부 페이지) None이라 이 보호는 꺼진다."""
    path = record.get("text_groups_json")
    groups = load_json(Path(path), default=None) if path and Path(path).exists() else None
    return tg_digest(groups) if isinstance(groups, list) and groups else None


def _file_is_newer(path: Path, other: Path) -> bool:
    """path가 other보다 나중에 저장됐는지. 비교할 수 없으면 False(증거 없음)."""
    try:
        return path.stat().st_mtime >= other.stat().st_mtime
    except OSError:
        return False


def store_overlay_guidance(record: dict[str, Any], incoming: dict[str, Any] | None, replace: bool) -> dict[str, Any]:
    """편집기가 보낸 overlay 수동값을 저장한다. 영역 참조(regions_by_ref)와 구형 번호 키(regions)를 함께 쓴다.

    구버전 번들이 번호 키만 보내도 현재 integrated 번호 기준으로 영역 참조로 바꿔 받는다(replace여도 참조 값을 지우지 않는다).
    보관함(unmatched_regions)은 incoming이 따로 주지 않으면 그대로 둔다.
    """
    path = Path(record["overlay_guidance_json"])
    integrated, regions = _overlay_page_inputs(record)
    stored = load_json(path, default={}) if path.exists() else {}
    incoming_keys = list(((incoming or {}).get("regions") or {}).keys()) if isinstance(incoming, dict) else []
    # 새 번들은 key_scheme을 달아 보낸다. 빈 regions로 replace해도 구 번들과 구별된다.
    incoming_has_refs = bool(isinstance(incoming, dict) and (incoming.get("regions_by_ref") or incoming.get("key_scheme") == REGION_REF_SCHEME)) or any(
        str(key).startswith(("tg:", "guide:", "geo:", "free:")) for key in incoming_keys
    )
    if not (isinstance(integrated, dict) and integrated.get("clusters")) and not incoming_has_refs and incoming_keys:
        # 번역이 아직 없으면 번호 키가 어느 영역을 가리키는지 알 수 없다. 이 경우만 예전처럼 번호 키 그대로 저장한다.
        legacy = incoming if replace else merge_overlay_guidance(stored if isinstance(stored, dict) else {}, incoming or {})
        write_json(path, legacy)
        return legacy
    stored_newer = True
    if path.exists() and Path(record["integrated_json"]).exists():
        stored_newer = path.stat().st_mtime >= Path(record["integrated_json"]).stat().st_mtime
    stored_newer_regions = _file_is_newer(path, Path(record["regions_json"]))
    existing_v1, _ = normalize_overlay_guidance(stored if isinstance(stored, dict) else {}, integrated, regions, stored_newer, stored_newer_regions)
    incoming_v1, _ = normalize_overlay_guidance(incoming if isinstance(incoming, dict) else {}, integrated, regions, True, True)
    if replace:
        result = incoming_v1
        if not incoming_has_refs:
            # 구 번들은 번호 키만 안다. 구형으로 표현되지 않던 참조 전용 값(번역 없는 영역의 직접 입력 등)은 지우지 않는다.
            expressible = legacy_key_map(existing_v1, integrated, regions)
            for key, value in (existing_v1.get("regions_by_ref") or {}).items():
                if key not in expressible and key not in result["regions_by_ref"]:
                    result["regions_by_ref"][key] = value
        incoming_stash = (incoming or {}).get("unmatched_regions") if isinstance(incoming, dict) else None
        if not isinstance(incoming_stash, dict) or not incoming_stash:
            result["unmatched_regions"] = existing_v1.get("unmatched_regions") or {}
    else:
        result = {**existing_v1, **{k: v for k, v in incoming_v1.items() if k not in {"regions_by_ref", "unmatched_regions"}}}
        merged_refs: dict[str, Any] = dict(existing_v1.get("regions_by_ref") or {})
        for key, value in (incoming_v1.get("regions_by_ref") or {}).items():
            previous = merged_refs.get(key)
            merged_refs[key] = {**previous, **value} if isinstance(previous, dict) and isinstance(value, dict) else value
        result["regions_by_ref"] = merged_refs
        result["unmatched_regions"] = {**(existing_v1.get("unmatched_regions") or {}), **(incoming_v1.get("unmatched_regions") or {})}
    digest = _current_tg_digest(record)
    result, _report = reconcile_overlay_guidance(
        result, regions, digest, segments=segment_index_by_ref(integrated, regions, digest), piece_texts=piece_texts_by_ref(integrated, regions),
    )
    saved = dual_write_guidance(result, integrated, regions)
    write_json(path, saved)
    return saved


def sync_overlay_guidance_for_record(record: dict[str, Any], log_callback=None) -> dict[str, Any]:
    """저장된 overlay 수동값을 현재 영역·integrated 기준으로 맞춰 다시 쓴다.

    OCR/번역 직전에 불러 번호가 바뀌기 전에 영역 참조로 고정하고, Step 3·OCR 직후에도 불러
    합쳐지거나 갈라지거나 사라진 영역의 수동값을 옮기거나 보관한다. 번호는 보지 않는다.
    번역(integrated)도 없고 영역 참조 기록도 없으면 판단할 근거가 없어 건드리지 않는다.
    """
    path = Path(record["overlay_guidance_json"])
    if not path.exists():
        return {}
    stored = load_json(path, default={})
    if not isinstance(stored, dict):
        return {}
    integrated, regions = _overlay_page_inputs(record)
    has_refs = stored.get("key_scheme") == REGION_REF_SCHEME and isinstance(stored.get("regions_by_ref"), dict)
    clusters = integrated.get("clusters") if isinstance(integrated, dict) else None
    if not regions or (not has_refs and not clusters):
        return {}
    stored_newer = True
    if Path(record["integrated_json"]).exists():
        stored_newer = path.stat().st_mtime >= Path(record["integrated_json"]).stat().st_mtime
    v1, normalize_report = normalize_overlay_guidance(stored, integrated, regions, stored_newer, _file_is_newer(path, Path(record["regions_json"])))
    digest = _current_tg_digest(record)
    v1, report = reconcile_overlay_guidance(
        v1, regions, digest, segments=segment_index_by_ref(integrated, regions, digest), piece_texts=piece_texts_by_ref(integrated, regions),
    )
    saved = dual_write_guidance(v1, integrated, regions)
    if saved != stored:
        write_json(path, saved)
        stashed = {**normalize_report.get("stashed", {}), **report.get("stashed", {})}
        message = f"글자 입히기 수동값 영역 참조 맞춤: 이동 {report['moved'] or '-'}"
        if stashed:
            message += f", 짝 없음(보관) {sorted(stashed)}"
        logger.info(f"[overlay] {record['id']} {message}")
        if log_callback is not None:
            log_callback(message)
    report["stashed"] = {**normalize_report.get("stashed", {}), **report.get("stashed", {})}
    return report


# 번역이 다시 쓰는 파일. 실패하면 이 파일들을 시작 전 상태로 되돌린다.
RETRANSLATE_OUTPUT_KEYS = (
    "integrated_json", "final_jpg", "overlay_layout_json", "ocr_status_json", "export_recovery_json", "overlay_guidance_json",
)
RUNNING_PAGES = RunningPages()


def retranslate_backup(record: dict[str, Any]) -> OutputBackup:
    folder = Path(record["work_dir"]) / "retranslate_backup" / record["id"]
    return OutputBackup(folder, [Path(record[key]) for key in RETRANSLATE_OUTPUT_KEYS])


def recover_interrupted_retranslations() -> int:
    """번역 중에 서버가 꺼진 페이지의 이전 결과를 되살린다. 서버를 시작할 때 한 번 부른다."""
    recovered = 0
    for listing in SESSION_ROOT.glob("*/work/retranslate_backup/*/targets.txt"):
        session_id, image_id = listing.parents[3].name, listing.parent.name
        try:
            item = get_image(session_id, image_id)
            record = image_record(session_id, Path(item["input_path"]), item.get("image_sha256"), item, probe_image=False, include_detail=False)
            recovered += bool(retranslate_backup(record).restore())
        except (HTTPException, OSError, ValueError, KeyError) as exc:
            logger.warning(f"[ocr] {session_id}/{image_id} 이전 번역을 되살리지 못했습니다: {exc}")
    return recovered


def run_final_for_item(
    session_id: str,
    item: dict[str, Any],
    extra_prompt: str,
    font_path: str | None,
    tracking_offset: int | None = None,
    overlay_guidance: dict[str, Any] | None = None,
    force: bool = False,
    log_callback=None,
    ocr_model: str | None = None,
    replace_overlay: bool = False,
    glossary_context: dict | None = None,
) -> dict[str, Any]:
    if page_processing_excluded(session_id, item["id"]):
        return page_record(session_id, item["id"])
    ocr_model = ocr_model or project_ocr_model(session_id)
    context = glossary_context if glossary_context is not None else session_glossary_snapshot(session_id)
    record = image_record(session_id, Path(item["input_path"]), item.get("image_sha256"))
    stored_speakers = load_json(speakers_path(session_id, record["id"]), default={})
    speaker_store, _speaker_report, page_regions = reconciled_speaker_store({**record, "session_id": session_id}, stored_speakers)
    if speaker_store != stored_speakers and (speaker_store.get("by_region_ref") or speaker_store.get("context_by_region_ref")):
        write_json(speakers_path(session_id, record["id"]), speaker_store)
    speakers = page_speakers(page_regions, page_speaker_map(session_id, record["id"]), context, speaker_store.get("by_region", {}), speaker_store.get("by_region_ref", {}))
    # 작품 메모 → 화자 → 영역별 번역 가이드 → 추가 프롬프트 순서로 붙인다.
    region_contexts = page_region_contexts(page_regions, speaker_store.get("context_by_region", {}), speaker_store.get("context_by_region_ref", {}))
    translation_prompt = "\n\n".join(part for part in (context.get("prompt", ""), speaker_prompt(speakers), region_context_prompt(region_contexts), REBASED_PAGE_PROMPT if item.get("rebased_from_translation") else "", extra_prompt) if part)
    clusters = current_clusters_path(record, record["id"])
    font = font_path or DEFAULT_FONT
    if overlay_guidance is not None:
        store_overlay_guidance(record, overlay_guidance, replace_overlay)
    else:
        # OCR이 번역 번호를 새로 매기기 전에, 지금 영역 기준으로 수동값을 영역 참조로 고정해 둔다(force가 integrated를 지우기 전).
        sync_overlay_guidance_for_record(record)
    # 모델 호출이 실패해도 지금 번역과 최종 이미지를 잃지 않게 보관해 둔다.
    backup = retranslate_backup(record)
    backup.save()
    if force:
        for key in ("integrated_json", "final_jpg", "overlay_layout_json", "ocr_status_json", "export_recovery_json"):
            path = Path(record[key])
            if path.exists() or path.is_symlink():
                path.unlink()
    try:
        refreshed = _translate_and_render(
            session_id, item, record, context, speakers, region_contexts, translation_prompt, clusters, font,
            tracking_offset=tracking_offset, log_callback=log_callback, ocr_model=ocr_model,
        )
    except BaseException:
        if backup.restore() and log_callback is not None:
            log_callback("실패해서 이전 번역과 최종 이미지를 그대로 되돌렸습니다")
        raise
    backup.discard()
    return refreshed


def _translate_and_render(
    session_id: str,
    item: dict[str, Any],
    record: dict[str, Any],
    context: dict[str, Any],
    speakers: Any,
    region_contexts: Any,
    translation_prompt: str,
    clusters: Path,
    font: str,
    *,
    tracking_offset: int | None,
    log_callback,
    ocr_model: str | None,
) -> dict[str, Any]:
    """run_final_for_item의 실행부: 모델 호출 → 번역 저장 → 글자 입히기."""
    analysis_state = analysis_state_from_record(record)
    skip_reason = analysis_state.get("reason")
    if skip_reason:
        missing = analysis_state.get("missing_inputs") or []
        mark_ocr_skipped(record, skip_reason, missing, analysis_state)
        if log_callback is not None:
            suffix = f"({', '.join(missing)})" if missing else ""
            log_callback(f"{ocr_skip_message(skip_reason)} {suffix}".strip())
        return image_record(session_id, Path(item["input_path"]), record.get("image_sha256"))

    ocr_cmd = [
        PYTHON,
        "-m",
        "pipeline.gemini_ocr_translate_v5",
        record["input_path"],
        str(clusters),
        record["integrated_json"],
        "--ocr-sheet-image",
        record["indexed_sheet_jpg"],
        "--ocr-sheet-json",
        record["regions_json"],
        # '-반말로'처럼 '-'로 시작하는 프롬프트도 값으로 넘어가도록 '=' 형식을 쓴다.
        f"--extra-prompt={translation_prompt}",
        *(["--model", ocr_model] if ocr_model else []),
    ]
    if log_callback is None:
        run_subprocess(ocr_cmd, timeout=360)
    else:
        log_callback("Step 4 OpenAI OCR/번역 시작")
        run_subprocess_stream(ocr_cmd, timeout=360, log_callback=log_callback)
        log_callback("Step 6 Text Overlay 시작")
    write_json(Path(record["work_dir"]) / "json" / f"{record['id']}_glossary_snapshot.json", {**context, "speakers": speakers, "region_contexts": region_contexts})
    integrated = load_json(record["integrated_json"], default={})
    if integrated:
        integrated["glossary"] = {"work_id": context.get("work_id"), "version": context.get("version"), "speakers": speakers, "region_contexts": region_contexts}
        write_json(record["integrated_json"], integrated)
    sync_overlay_guidance_for_record(record, log_callback=log_callback)
    render_overlay_for_record(record, font, tracking_offset, log_callback=log_callback, new_page=True)
    mark_ocr_status(record, "done", "OCR/번역 완료", "integrated.json 생성 완료")
    return image_record(session_id, Path(item["input_path"]))


def stream_run_final(req: RunFinalRequest):
    event_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
    glossary_context: dict = {}
    # 여러 페이지를 한 번에 처리하는 요청(전체 또는 지정한 목록)은 페이지별 overlay 편집값을 받지 않는다.
    multi_target = req.image_id in ("all", "batch")

    def emit(payload: dict[str, Any]) -> None:
        event_queue.put(payload)

    def run_one(item: dict[str, Any], index: int, total: int) -> bool:
        image_id = item["id"]
        name = item.get("name") or image_id
        def log_emit(message: str) -> None:
            detail = str(message).strip()
            emit({"type": "log", "image_id": image_id, "message": f"[{name}] {detail}"})
            if detail:
                emit({"type": "image_status", "image_id": image_id, "name": name, "status": "running", "detail": detail[:120]})

        if cancelled.is_set():
            # 아직 모델을 부르지 않은 페이지다. 화면은 이 상태를 받아 다시 대기로 돌린다.
            RUNNING_PAGES.release(req.session_id, image_id)
            emit({"type": "image_status", "image_id": image_id, "name": name, "status": "cancelled", "detail": "중단함"})
            return True
        RUNNING_PAGES.mark_running(req.session_id, image_id)
        try:
            emit({"type": "image_status", "image_id": image_id, "name": name, "status": "running", "detail": "OCR/번역 실행"})
            emit({"type": "log", "image_id": image_id, "message": f"[{index}/{total}] {name} OCR/번역 시작"})
            record = image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"))
            refreshed = run_final_for_item(
                req.session_id,
                item,
                req.extra_prompt,
                req.font_path,
                req.tracking_offset,
                req.overlay_guidance if not multi_target else None,
                force=req.force,
                log_callback=log_emit,
                ocr_model=req.ocr_model,
                replace_overlay=req.replace and not multi_target,
                glossary_context=glossary_context,
            )
            skip_detail = integrated_skip_detail(refreshed.get("integrated"))
            if skip_detail:
                emit({
                    "type": "image_status",
                    "image_id": image_id,
                    "name": name,
                    "status": "skipped",
                    "detail": skip_detail,
                    "image": refreshed,
                })
                emit({"type": "log", "image_id": image_id, "message": f"[{name}] {skip_detail}"})
                return True
            emit({
                "type": "image_status",
                "image_id": image_id,
                "name": name,
                "status": "done",
                "detail": "번역 완료",
                "image": refreshed,
            })
            emit({"type": "log", "image_id": image_id, "message": f"[{name}] OCR/번역 완료"})
            return True
        except Exception as exc:
            record = image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"))
            mark_ocr_status(record, "failed", "실패", str(exc))
            emit({"type": "image_status", "image_id": image_id, "name": name, "status": "failed", "detail": "실패"})
            emit({"type": "final_error", "image_id": image_id, "message": f"[{name}] {exc}"})
            return False
        finally:
            RUNNING_PAGES.release(req.session_id, image_id)

    cancelled = RUNNING_PAGES.register_batch(req.session_id)
    claimed: list[str] = []

    def run() -> None:
        nonlocal glossary_context
        try:
            # 같은 배치 안에서는 조사/검토 시점에 따라 페이지별 용어가 달라지지 않는다.
            data = load_session(req.session_id)
            if req.image_id == "all":
                targets = sorted_image_records(data.get("images", []))
            elif req.image_id == "batch":
                wanted = set(req.image_ids)
                targets = [item for item in sorted_image_records(data.get("images", [])) if item["id"] in wanted]
            elif req.image_id == "failed":
                targets = [
                    item for item in sorted_image_records(data.get("images", []))
                    if (image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256")).get("ocr_status") or {}).get("status") == "failed"
                ]
            else:
                targets = [get_image(req.session_id, req.image_id)]
            targets = [item for item in targets if not page_processing_excluded(req.session_id, item["id"])]
            if targets:
                glossary_context = session_glossary_snapshot(req.session_id)
            total = len(targets)
            if multi_target and not req.force:
                pending_targets = []
                skipped_complete = 0
                for item in targets:
                    record = image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"))
                    # AI 통번역 이미지가 최종 출력인 페이지도 끝난 페이지다. 번역하면 그 이미지를 덮어쓴다.
                    if ocr_completed_for_record(record) or (record["has_image_generation_fallback"] and record["final_url"]):
                        skipped_complete += 1
                    else:
                        pending_targets.append(item)
                if skipped_complete:
                    emit({"type": "log", "message": f"이미 결과가 있는 {skipped_complete}개 파일은 건너뜁니다."})
                targets = pending_targets
                total = len(targets)
            if req.image_id == "all":
                # 영역 분석 전 페이지는 번역할 것이 없다. 대상에 넣으면 '건너뜀' 표시만 남는다.
                analyzed = [
                    item for item in targets
                    if Path(image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"), include_detail=False)["regions_json"]).exists()
                ]
                if len(analyzed) < total:
                    emit({"type": "log", "message": f"영역 분석 전인 {total - len(analyzed)}개 파일은 대상에서 뺍니다."})
                targets = analyzed
                total = len(targets)
            # 새로고침이나 다른 창에서 같은 페이지를 또 보내면 유료 호출이 겹친다. 이미 처리 중인 페이지는 뺀다.
            available = [item for item in targets if RUNNING_PAGES.claim(req.session_id, item["id"], "ocr")]
            claimed.extend(item["id"] for item in available)
            if len(available) < total:
                if len(targets) == 1 and not multi_target and req.image_id != "failed":
                    raise RuntimeError("이 페이지는 이미 번역하거나 이미지를 만드는 중입니다. 끝난 뒤 다시 시도하세요.")
                emit({"type": "log", "message": f"이미 처리 중인 {total - len(available)}개 파일은 대상에서 뺍니다."})
                targets = available
                total = len(targets)
            if total == 0:
                emit({"type": "log", "message": "OCR/번역할 이미지가 없습니다."})
                emit({"type": "complete", "ok": True, "images": session_image_summaries(req.session_id)})
                return
            workers = max(1, min(req.max_workers, total))
            emit({"type": "log", "message": f"OCR/Translation worker {workers}개로 실행"})
            for item in targets:
                emit({"type": "image_status", "image_id": item["id"], "name": item["name"], "status": "queued", "detail": "대기"})
            ok = True
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(run_one, item, index, total): item
                    for index, item in enumerate(targets, start=1)
                }
                for future in as_completed(futures):
                    ok = future.result() and ok
            emit({"type": "complete", "ok": ok, "images": session_image_summaries(req.session_id)})
        except Exception as exc:
            emit({"type": "error", "message": str(exc)})
        finally:
            for image_id in claimed:
                RUNNING_PAGES.release(req.session_id, image_id)
            RUNNING_PAGES.unregister_batch(req.session_id, cancelled)
            event_queue.put(None)

    threading.Thread(target=run, daemon=True).start()

    while True:
        event = event_queue.get()
        if event is None:
            break
        yield json.dumps(event, ensure_ascii=False) + "\n"


def clear_guidance_outputs(session_id: str, image_id: str) -> dict[str, Any]:
    source = get_image(session_id, image_id)
    image_hash = source.get("image_sha256") or ensure_record_hash(source)
    record = image_record(session_id, Path(source["input_path"]), image_hash)
    clear_guidance_cache(image_hash)
    mark_guidance_cleared(record)

    paths_to_delete = [
        record["guidance_json"],
        record["guidance_report_json"],
        record["effective_text_groups_json"],
        record["regions_json"],
        record["indexed_sheet_jpg"],
        record["masked_jpg"],
        record["bubble_vis_jpg"],
        record["integrated_json"],
        record["ocr_status_json"],
        record["final_jpg"],
        record["overlay_layout_json"],
        record["export_recovery_json"],
    ]
    for raw_path in paths_to_delete:
        path = Path(raw_path)
        if path.exists():
            path.unlink()

    mask_dir = Path(record["work_dir"]) / "masks"
    if mask_dir.exists():
        for mask_path in mask_dir.glob(f"{Path(record['input_path']).stem}_R*_mask.png"):
            mask_path.unlink()

    return image_record(session_id, Path(source["input_path"]), image_hash)


def build_session_export_zip(session_id: str) -> Path:
    data = load_session(session_id)
    export_dir = export_directory() / data["session_id"]
    export_dir.mkdir(parents=True, exist_ok=True)
    zip_path = export_dir / export_zip_filename(data.get("project_name", ""), data["session_id"])
    used_names: set[str] = set()

    def export_name_for(item: dict[str, Any], source_path: Path) -> str:
        base_name = safe_filename(item.get("name") or source_path.name)
        archive_path = Path("final") / f"{Path(base_name).stem}{source_path.suffix.lower() or Path(base_name).suffix.lower()}"
        candidate = archive_path.as_posix()
        if candidate not in used_names:
            used_names.add(candidate)
            return candidate
        index = 2
        while True:
            renamed = archive_path.with_name(f"{archive_path.stem}_{index}{archive_path.suffix}").as_posix()
            if renamed not in used_names:
                used_names.add(renamed)
                return renamed
            index += 1

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted_image_records(data.get("images", [])):
            input_path = Path(item["input_path"])
            record = image_record(data["session_id"], input_path, item.get("image_sha256"))
            final_path = Path(record["final_jpg"])
            source_path = final_path if final_path.exists() and not record["processing_excluded"] else input_path
            if not source_path.exists():
                continue
            zf.write(source_path, export_name_for(item, source_path))
    return zip_path


def _export_page_psd_for_record(record: dict[str, Any], output_psd_path: Path) -> tuple[Path, dict[str, Any]]:
    from pipeline.psd_exporter import build_page_psd

    export_recovery = load_json(Path(record["export_recovery_json"]), default={})
    ai_redraw = isinstance(export_recovery, dict) and export_recovery.get("status") == "generated"
    return build_page_psd(
        original_image_path=record["input_path"],
        output_psd_path=output_psd_path,
        masked_image_path=record["masked_jpg"],
        cleaning_layer_path=record["cleaning_layer_png"],
        restore_state_path=record["restore_state_json"],
        integrated_json_path=record["integrated_json"],
        regions_json_path=record["regions_json"],
        overlay_guidance_path=record["overlay_guidance_json"],
        manual_guidance_path=record["guidance_json"],
        final_image_path=record["final_jpg"],
        ai_redraw_generated=ai_redraw,
        processing_excluded=bool(record.get("processing_excluded")),
        source_font_scale=project_font_scale_for_record(record),
        body_font_pt=project_body_font_pt_for_record(record),
        font_set=project_font_set_for_record(record),
    )


def build_page_psd_file(session_id: str, image_id: str) -> Path:
    data = load_session(session_id)
    item = get_image(session_id, image_id)
    input_path = Path(item["input_path"])
    if not input_path.exists():
        raise HTTPException(status_code=404, detail="원본 이미지가 없습니다.")
    record = image_record(session_id, input_path, item.get("image_sha256"), item, probe_image=False, include_detail=False)
    base_name = Path(safe_filename(item.get("name") or input_path.name)).stem
    psd_dir = export_directory() / data["session_id"] / "psd"
    psd_dir.mkdir(parents=True, exist_ok=True)
    psd_path, _layout = _export_page_psd_for_record(record, psd_dir / f"{base_name}.psd")
    return psd_path


def build_session_psd_export_zip(session_id: str) -> Path:
    from pipeline.psd_exporter import PSD_EXPORT_README, build_photoshop_jsx

    data = load_session(session_id)
    export_dir = export_directory() / data["session_id"]
    psd_tmp_dir = export_dir / "psd_stage"
    psd_tmp_dir.mkdir(parents=True, exist_ok=True)
    base_zip_name = export_zip_filename(data.get("project_name", ""), data["session_id"])
    zip_path = export_dir / f"{Path(base_zip_name).stem}_psd.zip"
    used_stems: set[str] = set()

    def unique_stem(item: dict[str, Any], source_path: Path) -> str:
        stem = Path(safe_filename(item.get("name") or source_path.name)).stem
        if stem not in used_stems:
            used_stems.add(stem)
            return stem
        index = 2
        while f"{stem}_{index}" in used_stems:
            index += 1
        renamed = f"{stem}_{index}"
        used_stems.add(renamed)
        return renamed

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("README_PSD.txt", PSD_EXPORT_README)
        for item in sorted_image_records(data.get("images", [])):
            input_path = Path(item["input_path"])
            if not input_path.exists():
                continue
            record = image_record(data["session_id"], input_path, item.get("image_sha256"), item, probe_image=False, include_detail=False)
            stem = unique_stem(item, input_path)
            psd_path = psd_tmp_dir / f"{stem}.psd"
            written_psd, layout_summary = _export_page_psd_for_record(record, psd_path)
            zf.write(written_psd, f"psd/{stem}.psd")
            if layout_summary:
                jsx = build_photoshop_jsx(stem, layout_summary)
                zf.writestr(f"scripts/{stem}_text_layers.jsx", jsx)
    return zip_path


def keep_previous_final(session_id: str, record: dict[str, Any]) -> None:
    """통번역을 다시 시도하기 전에 지금 최종 출력을 생성 결과 폴더에 보관한다. 새 결과가 별도 확정 없이 최종 출력을 바꾸기 때문이다."""
    if Path(record["final_jpg"]).exists():
        ImageGenerationStore(ROOT).preserve_final(session_id, record["id"], record["final_jpg"], "replaced")


def generate_missing_finals_with_openai(req: GenerateMissingFinalRequest) -> dict[str, Any]:
    req = with_translate_model(req)
    data = load_session(req.session_id)
    requested_ids = set(req.image_ids or [])
    targets = [
        item for item in sorted_image_records(data.get("images", []))
        if (not requested_ids or item.get("id") in requested_ids) and not page_processing_excluded(req.session_id, item["id"])
    ]
    logs: list[str] = []
    generated: list[str] = []
    failed: list[dict[str, str]] = []
    lock = threading.Lock()
    # 대상이 없으면(모두 처리 제외 등) 작품 메모도 읽지 않는다
    glossary_prompt = session_glossary_snapshot(req.session_id).get("prompt", "") if targets else ""

    def process_item(item: dict[str, Any]) -> tuple[str, str]:
        record = image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"))
        if Path(record["final_jpg"]).exists() and not req.force:
            with lock:
                logs.append(f"[{record['name']}] final이 이미 있어 건너뜁니다.")
            return record["id"], "skipped"

        def emit(message: str, name: str = record["name"]) -> None:
            with lock:
                logs.append(f"[{name}] {message}")

        keep_previous_final(req.session_id, record)
        ok = redraw_image_with_openai(
            record["input_path"],
            record["final_jpg"],
            model_name=req.model,
            prompt_guide=req.prompt_guide or "",
            glossary_prompt=glossary_prompt,
            text_model_name=req.text_model or "gpt-6.1-terra",
            analyze_first=req.analyze_first,
            quality=req.quality or "medium",
            size=req.size or "match_input",
            output_format=req.output_format or "jpeg",
            output_compression=req.output_compression,
            log_callback=emit,
        )
        if ok:
            write_export_recovery_generated(record, req)
            with lock:
                generated.append(record["id"])
            return record["id"], "generated"
        with lock:
            failed.append({"id": record["id"], "name": record["name"]})
        return record["id"], "failed"

    if targets:
        workers = max(1, min(req.max_workers, len(targets)))
        logs.append(f"이미지 생성 worker {workers}개로 실행")
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(process_item, item) for item in targets]
            for future in as_completed(futures):
                future.result()
    return {
        "ok": not failed,
        "generated": generated,
        "failed": failed,
        "logs": "\n".join(logs),
        "images": session_image_summaries(req.session_id),
    }


def stream_generate_missing_finals(req: GenerateMissingFinalRequest):
    req = with_translate_model(req)
    event_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def emit(payload: dict[str, Any]) -> None:
        event_queue.put(payload)

    def run() -> None:
        try:
            data = load_session(req.session_id)
            requested_ids = set(req.image_ids or [])
            targets = [
                item for item in sorted_image_records(data.get("images", []))
                if (not requested_ids or item.get("id") in requested_ids) and not page_processing_excluded(req.session_id, item["id"])
            ]
            generated: list[str] = []
            failed: list[dict[str, str]] = []
            total = len(targets)
            if total == 0:
                emit({"type": "log", "message": "이미지 생성 대상이 없습니다."})
                emit({"type": "complete", "ok": True, "generated": [], "failed": [], "images": session_image_summaries(req.session_id)})
                return

            emit({"type": "log", "message": f"이미지 생성 후보 {total}개 처리 시작"})
            glossary = session_glossary_snapshot(req.session_id)
            glossary_prompt = glossary.get("prompt", "")
            emit({"type": "log", "message": f"작품 메모 반영: {glossary.get('title')}" if glossary_prompt else "작품 메모 없음(연결된 메모가 비어 있거나 없음)"})
            workers = max(1, min(req.max_workers, total))
            emit({"type": "log", "message": f"이미지 생성 worker {workers}개로 실행"})

            def process_item(index: int, item: dict[str, Any]) -> tuple[str, str, str]:
                """한 장을 만들고 끝난 상태를 바로 알린다. 한 장의 오류가 같은 요청의 다른 페이지를 끊지 않는다."""
                last_message = ""
                if not RUNNING_PAGES.claim(req.session_id, item["id"], "image", "running"):
                    name = item.get("name") or item["id"]
                    emit({"type": "image_status", "image_id": item["id"], "name": name, "status": "failed", "detail": "이미 처리 중인 페이지입니다"})
                    return item["id"], name, "failed"
                try:
                    image_id, name, state = generate_item(index, item)
                except Exception as exc:  # noqa: BLE001 - 페이지별 실패로 돌려준다
                    image_id, name, state, last_message = item["id"], item.get("name") or item["id"], "failed", str(exc)
                    emit({"type": "error", "image_id": image_id, "message": f"[{name}] {exc}"})
                finally:
                    RUNNING_PAGES.release(req.session_id, item["id"])
                status = {"generated": "done"}.get(state, state)
                detail = last_message or {"skipped": "이미 최종 출력이 있습니다", "failed": last_logs.get(image_id) or "이미지 생성 실패"}.get(state, "")
                emit({"type": "image_status", "image_id": image_id, "name": name, "status": status, "detail": detail,
                      **({"image": page_record(req.session_id, image_id)} if status == "done" else {})})
                return image_id, name, state

            last_logs: dict[str, str] = {}

            def generate_item(index: int, item: dict[str, Any]) -> tuple[str, str, str]:
                record = image_record(req.session_id, Path(item["input_path"]), item.get("image_sha256"))
                name = record["name"]
                if Path(record["final_jpg"]).exists() and not req.force:
                    emit({"type": "log", "image_id": record["id"], "message": f"[{name}] final이 이미 있어 건너뜁니다."})
                    return record["id"], name, "skipped"

                def log_callback(message: str, item_name: str = name, image_id: str = record["id"]) -> None:
                    last_logs[image_id] = str(message)
                    emit({"type": "log", "image_id": image_id, "message": f"[{item_name}] {message}"})

                emit({"type": "log", "image_id": record["id"], "message": f"[{index}/{total}] {name} 이미지 생성 시작"})
                keep_previous_final(req.session_id, record)
                ok = redraw_image_with_openai(
                    record["input_path"],
                    record["final_jpg"],
                    model_name=req.model,
                    prompt_guide=req.prompt_guide or "",
                    glossary_prompt=glossary_prompt,
                    text_model_name=req.text_model or "gpt-6.1-terra",
                    analyze_first=req.analyze_first,
                    quality=req.quality or "medium",
                    size=req.size or "match_input",
                    output_format=req.output_format or "jpeg",
                    output_compression=req.output_compression,
                    log_callback=log_callback,
                )
                if ok:
                    write_export_recovery_generated(record, req)
                    emit({"type": "log", "image_id": record["id"], "message": f"[{name}] 이미지 생성 완료"})
                    return record["id"], name, "generated"
                emit({"type": "error", "image_id": record["id"], "message": f"[{name}] 이미지 생성 실패"})
                return record["id"], name, "failed"

            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = [executor.submit(process_item, index, item) for index, item in enumerate(targets, start=1)]
                for future in as_completed(futures):
                    image_id, name, state = future.result()
                    if state == "generated":
                        generated.append(image_id)
                    elif state == "failed":
                        failed.append({"id": image_id, "name": name})
            emit({
                "type": "complete",
                "ok": not failed,
                "generated": generated,
                "failed": failed,
                "images": session_image_summaries(req.session_id),
            })
        except Exception as exc:
            emit({"type": "error", "message": str(exc)})
        finally:
            event_queue.put(None)

    threading.Thread(target=run, daemon=True).start()

    while True:
        event = event_queue.get()
        if event is None:
            break
        yield json.dumps(event, ensure_ascii=False) + "\n"


def run_subprocess(cmd: list[str], timeout: int = 300) -> str:
    return run_subprocess_stream(cmd, timeout=timeout)


def run_subprocess_stream(cmd: list[str], timeout: int = 300, log_callback=None) -> str:
    # pipeline_runner와 같은 reader-thread 방식이라 Windows에서도 동작하고 timeout이 지켜진다.
    def on_line(line: str) -> None:
        message = line.rstrip()
        if message and log_callback is not None:
            log_callback(message)

    try:
        returncode, lines = stream_subprocess(cmd, timeout, on_line)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=500, detail=f"subprocess timeout after {timeout}s")
    combined = "\n".join(lines)
    if returncode != 0:
        raise HTTPException(status_code=500, detail=combined)
    return combined


# ── 배경 글자 복원(LaMa) ───────────────────────────────────────────
# 복원은 서버 프로세스 안의 단일 작업 스레드에서 순서대로 돈다.
_RESTORE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="restore")
_RESTORE_JOBS: dict[str, dict[str, Any]] = {}
_RESTORE_JOBS_LOCK = threading.Lock()
# 끝난 작업 기록은 메모리에만 있어 상시 서버에서 계속 쌓인다. 새 작업을 받을 때 오래된 것만 지운다.
# 편집기는 후보를 띄워 둔 채 한참 뒤에 확정할 수 있으므로 끝난 지 하루가 지나야 지우고,
# 개수가 상한을 넘으면 끝난 지 1시간이 지난 것부터 오래된 순으로 지운다. 대기·실행 중인 작업은 지우지 않는다.
_RESTORE_JOB_TERMINAL = {"done", "error"}
_RESTORE_JOB_MAX_AGE_SEC = 24 * 3600
_RESTORE_JOB_MAX_FINISHED = 200
_RESTORE_JOB_MIN_AGE_SEC = 3600
_RESTORE_STATE_LOCK = threading.Lock()


def _restore_record(session_id: str, image_id: str) -> dict[str, Any]:
    if page_processing_excluded(session_id, image_id):
        raise HTTPException(status_code=409, detail="처리 제외 페이지입니다. 처리 대상으로 복원한 뒤 편집하세요.")
    source = get_image(session_id, image_id)
    return image_record(session_id, Path(source["input_path"]), source.get("image_sha256"))


def _read_bgr(path: str | Path):
    import cv2

    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise HTTPException(status_code=400, detail=f"이미지를 읽을 수 없습니다: {Path(path).name}")
    return image


def _restore_state(record: dict[str, Any]) -> dict[str, Any]:
    state = load_json(record["restore_state_json"], default={})
    return state if isinstance(state, dict) else {}


def _update_restore_state(record: dict[str, Any], **changes: Any) -> dict[str, Any]:
    with _RESTORE_STATE_LOCK:
        state = _restore_state(record)
        state.update(changes)
        state.setdefault("patches", [])
        write_json(record["restore_state_json"], state)
        return state


def _ai_erase_allowed_rects(record: dict[str, Any]) -> list[list[int]] | None:
    """현재 페이지의 유효 영역(+수동 가이드·AI 직접 그리기) 사각형 목록. regions.json이 없으면 None."""
    from pipeline.ai_erase_region import collect_ai_erase_allowed_rects

    regions_path = Path(record["regions_json"])
    if not regions_path.exists():
        return None
    regions_payload = load_json(regions_path, default={})
    guidance_path = Path(record["guidance_json"]) if record.get("guidance_json") else None
    manual_guidance = load_json(guidance_path, default={}) if guidance_path and guidance_path.exists() else None
    ai_draw_path = Path(record["work_dir"]) / "json" / f"{Path(record['input_path']).stem}_ai_draw.json"
    ai_draw_payload = load_json(ai_draw_path, default=None) if ai_draw_path.exists() else None
    return collect_ai_erase_allowed_rects(
        regions_payload,
        manual_guidance=manual_guidance,
        ai_draw_payload=ai_draw_payload,
    )


def restore_source_image(record: dict[str, Any], source: str):
    """복원 입력 페이지. masked: Step 3 결과에 확정 패치를 얹은 현재 상태, original: 원본 입력."""
    from pipeline.background_restore import apply_restore_patches, bubble_shapes

    if source == "masked" and Path(record["masked_jpg"]).exists():
        image = _read_bgr(record["masked_jpg"])
        apply_restore_patches(
            image,
            Path(record["restore_state_json"]),
            allowed_rects=_ai_erase_allowed_rects(record),
            bubbles=bubble_shapes(load_json(record["regions_json"], default={})),
        )
        return image, "masked"
    return _read_bgr(record["input_path"]), "original"


def write_restore_preview(record: dict[str, Any]) -> None:
    """확정 패치를 얹은 현재 페이지 미리보기. 글자를 입힐 영역이 없는 쪽은 series_batch가 이것을 최종 출력으로 쓰므로 무손실로 둔다."""
    preview = Path(record["restore_dir"]) / "preview"
    if not _restore_state(record).get("patches"):
        remove_image(preview)
        return
    image, _ = restore_source_image(record, "masked")
    save_image(preview, image, fast=True)


def ensure_restore_preview(record: dict[str, Any]) -> Path | None:
    """미리보기 파일. '작업 완료'로 지웠으면 다시 만든다. 확정 패치가 없으면 None."""
    preview = Path(record["restore_dir"]) / "preview"
    if find_image(preview) is None:
        write_restore_preview(record)
    return find_image(preview)


def restore_preview_url(session_id: str, image_id: str, restore_dir: Path, masked: Path, has_patches: bool) -> str | None:
    """미리보기 주소. 파일이 없고 확정 패치가 있으면, 열 때 다시 만드는 주소를 준다."""
    preview = find_image(restore_dir / "preview")
    if preview is not None or not has_patches:
        return file_url(preview) if preview else None
    version = max(path.stat().st_mtime_ns if path.exists() else 0 for path in (restore_dir / "state.json", masked))
    return f"/api/restore/preview?session_id={quote(session_id)}&image_id={quote(image_id)}&v={version}"


def restore_info(record: dict[str, Any]) -> dict[str, Any]:
    from pipeline.background_restore import is_grayscale_image

    from pipeline.final_edits import load_edits

    original = _read_bgr(record["input_path"])
    state = _restore_state(record)
    preview = find_image(Path(record["restore_dir"]) / "preview")
    return {
        "image_id": record["id"],
        "width": int(original.shape[1]),
        "height": int(original.shape[0]),
        "is_grayscale": is_grayscale_image(original),
        "state": state,
        "mask_url": record.get("restore_mask_url"),
        "has_masked": Path(record["masked_jpg"]).exists(),
        "preview_url": file_url(preview) if preview else (record.get("restore_preview_url") if state.get("patches") else None),
        "masked_url": record.get("masked_url"),
        "input_url": record.get("input_url"),
        "patches": [
            {
                **patch,
                "patch_url": file_url(image_file(Path(record["restore_dir"]) / patch["patch_png"])),
                "mask_url": file_url(Path(record["restore_dir"]) / patch["mask_png"]),
            }
            for patch in state.get("patches", [])
        ],
        # 통번역 이미지에서 다시 그려 최종 출력에 얹은 곳(배경 복원 패치와 따로 둔다)
        "final_patches": load_edits(final_edits_dir(record), Path(record["final_jpg"]))["patches"] if is_ai_translated_final(record) else [],
    }


def _restore_job_public(job: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in job.items() if not key.startswith("_")}


def active_restore_jobs(session_id: str) -> int:
    """아직 끝나지 않은 복원·AI 지우기 작업 수."""
    with _RESTORE_JOBS_LOCK:
        return sum(1 for job in _RESTORE_JOBS.values() if job.get("session_id") == session_id and job.get("status") not in _RESTORE_JOB_TERMINAL)


def prune_restore_jobs(now: float | None = None) -> list[str]:
    """끝난 복원·AI 지우기 작업 기록을 정리한다. 작업 폴더의 파일은 건드리지 않는다."""
    now = time.time() if now is None else now
    with _RESTORE_JOBS_LOCK:
        finished = sorted(
            ((job.get("finished_at") or job.get("created_at") or 0.0, job_id)
             for job_id, job in _RESTORE_JOBS.items() if job.get("status") in _RESTORE_JOB_TERMINAL),
        )
        drop = {job_id for finished_at, job_id in finished if now - finished_at > _RESTORE_JOB_MAX_AGE_SEC}
        excess = len(finished) - len(drop) - _RESTORE_JOB_MAX_FINISHED
        for finished_at, job_id in finished:
            if excess <= 0:
                break
            if job_id not in drop and now - finished_at > _RESTORE_JOB_MIN_AGE_SEC:
                drop.add(job_id)
                excess -= 1
        for job_id in drop:
            del _RESTORE_JOBS[job_id]
    return sorted(drop)


def submit_restore_job(req: RestoreRunRequest) -> dict[str, Any]:
    import cv2

    from pipeline.background_restore import ENGINES, RESOLUTION_CHOICES, RestoreParams, decode_mask_png

    if req.engine not in ENGINES:
        raise HTTPException(status_code=400, detail=f"engine은 {ENGINES} 중 하나여야 합니다")
    if req.resolution not in RESOLUTION_CHOICES:
        raise HTTPException(status_code=400, detail=f"resolution은 {list(RESOLUTION_CHOICES)} 중 하나여야 합니다")
    record = _restore_record(req.session_id, req.image_id)
    page, source_kind = restore_source_image(record, req.source)
    h, w = page.shape[:2]
    if req.mask_png:
        mask = decode_mask_png(req.mask_png, w, h)
        Path(record["restore_dir"]).mkdir(parents=True, exist_ok=True)
        cv2.imwrite(record["restore_mask_png"], mask)
    elif Path(record["restore_mask_png"]).exists():
        mask = cv2.imread(record["restore_mask_png"], cv2.IMREAD_GRAYSCALE)
        mask = (mask > 127).astype("uint8") * 255
    else:
        raise HTTPException(status_code=400, detail="제거 마스크가 없습니다. 자동 마스크를 만들거나 직접 칠하세요.")
    _update_restore_state(record, context_rect=[int(v) for v in req.context_rect[:4]])

    job_id = f"{dt.datetime.now().strftime('%H%M%S')}_{req.engine}_{hashlib.sha1(str(time.time_ns()).encode()).hexdigest()[:6]}"
    job_dir = Path(record["restore_dir"]) / "jobs" / job_id
    params = RestoreParams(
        engine=req.engine,
        resolution=req.resolution,
        feather_px=max(0, int(req.feather_px)),
    )
    job: dict[str, Any] = {
        "job_id": job_id,
        "session_id": req.session_id,
        "image_id": req.image_id,
        "engine": req.engine,
        "source": source_kind,
        "status": "queued",
        "progress": {"step": 0, "total": 1},
        "created_at": time.time(),
        "_job_dir": str(job_dir),
    }
    prune_restore_jobs()
    with _RESTORE_JOBS_LOCK:
        _RESTORE_JOBS[job_id] = job

    def work() -> None:
        from pipeline.background_restore import run_restore

        job["status"] = "running"
        job["started_at"] = time.time()
        try:
            result = run_restore(page, mask, req.context_rect, params, job_dir)
            job["meta"] = result["meta"]
            job["result"] = {
                "crop_before_url": file_url(image_file(job_dir / "crop_before")),
                "crop_after_url": file_url(image_file(job_dir / "crop_after")),
                "crop_mask_url": file_url(job_dir / "crop_mask.png"),
                "crop_model_raw_url": file_url(image_file(job_dir / "crop_model_raw")),
            }
            job["status"] = "done"
        except Exception as exc:  # noqa: BLE001 - 실패는 작업 상태로 돌려주고 기존 결과는 건드리지 않는다
            job["status"] = "error"
            job["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            job["finished_at"] = time.time()

    _RESTORE_EXECUTOR.submit(work)
    return _restore_job_public(job)


AI_ERASE_ENGINE = "ai-erase"


def _ai_erase_region_info(record: dict[str, Any], region_id: int, extra_region_ids: list[int], w: int, h: int) -> dict[str, Any]:
    """영역 AI 지우기의 대상 영역과 크롭. 여러 영역이면 사각형들의 합집합을 감싸는 크롭 하나를 쓴다.

    실제 요청(submit_ai_erase_job)과 비용 추정(estimate_ai_erase_cost)이 같은 크롭을 쓰도록 한곳에서 계산한다."""
    from pipeline.ai_erase_region import context_rect, region_erase_rect, union_rect

    regions = (load_json(record["regions_json"], default={}) or {}).get("regions", [])
    ids = [int(region_id)] + [int(i) for i in extra_region_ids if int(i) != int(region_id)]
    ids = list(dict.fromkeys(ids))
    picked: list[tuple[int, dict, list[int]]] = []
    for rid in ids:
        region = next((r for r in regions if int(r.get("region_id", -1)) == rid), None)
        rect = region_erase_rect(region) if region else None
        if rect is None:
            raise HTTPException(status_code=404, detail=f"R{rid} 영역을 찾을 수 없습니다. 영역 분석을 먼저 적용하세요.")
        picked.append((rid, region, rect))
    rect = picked[0][2] if len(picked) == 1 else union_rect([item[2] for item in picked])
    info: dict[str, Any] = {
        "region_id": ids[0],
        "region_ref": picked[0][1].get("region_instance_ref") or picked[0][1].get("region_ref"),
        "region_rect": rect,
        "context_rect": context_rect(rect, w, h),
    }
    if len(picked) > 1:
        # 여러 영역을 한 크롭으로 지울 때: 영역마다 사각형·참조를 남겨 교체·정리에 쓴다.
        info["region_ids"] = ids
        info["region_refs"] = [item[1].get("region_instance_ref") or item[1].get("region_ref") for item in picked]
        info["region_rects"] = [item[2] for item in picked]
    return info


def ai_erase_route(req: AiEraseRequest) -> str | None:
    """직접 고른 경로. 이번 요청의 선택이 프로젝트 설정보다 먼저다. 둘 다 없으면 None(기본 경로, 실패하면 대체 경로로 넘어간다)."""
    return (req.engine or "").strip() or project_image_route(req.session_id, "redraw" if req.mode == "redraw" else "erase")


def ai_erase_model(req: AiEraseRequest) -> str:
    """AI 지우기·다시 그리기에 쓸 이미지 모델. 실패하면 작업 안에서 ai_erase_fallback_model로 한 번 더 보낸다.

    지우기는 글자를 그리지 않아 Codex(ChatGPT 요금제)로 충분하다. 다시 그리기는 7권 30쪽 실측(2026-12-22) 세 번에서
    NB3가 모두 맞고 Codex는 두 번 틀려(쌍기역, 납작한 ㅇ) NB3를 기본으로 쓴다."""
    from pipeline.image_routes import JOBS, model_for

    job = "redraw" if req.mode == "redraw" else "erase"
    route = ai_erase_route(req)
    if route and route not in JOBS[job]["routes"]:
        raise HTTPException(status_code=400, detail=f"engine은 {', '.join(JOBS[job]['routes'])} 중 하나여야 합니다")
    return model_for(job, route)


def ai_erase_fallback_model(req: AiEraseRequest) -> str:
    """기본 경로가 실패했을 때(로그인 만료·사용량 소진 등) 대신 쓰는 모델. 다시 그리기는 Codex, 지우기는 세션 API 모델."""
    from pipeline.codex_image import CODEX_IMAGE_MODEL
    from pipeline.gemini_image import image_model_for

    if req.mode == "redraw":
        return CODEX_IMAGE_MODEL
    return image_model_for(req.ocr_model or project_ocr_model(req.session_id), IMAGE_MODEL)


def suggest_sfx_for_region(req: SfxSuggestRequest) -> dict[str, Any]:
    """효과음 다시 그리기의 의성어 후보: 대응표(즉시) + 장면을 본 모델 제안(배치 지시 포함)."""
    from pipeline.ai_erase_region import region_erase_rect, union_rect

    record = _restore_record(req.session_id, req.image_id)
    if req.rects:
        page = _read_bgr(record["input_path"])
        rects = req.rects
        if req.target == "final":
            final = _read_bgr(record["final_jpg"])
            sx, sy = page.shape[1] / final.shape[1], page.shape[0] / final.shape[0]
            rects = [[x * sx, y * sy, w * sx, h * sy] for x, y, w, h in rects]
        area = clean_area_rects(rects, page.shape[1], page.shape[0])
        if not area:
            raise HTTPException(status_code=400, detail="지정한 사각형이 쪽 밖이거나 너무 작습니다")
        texts = redraw_texts_for(record, req.region_id, req.extra_region_ids, req.original)
        return _suggest_for_rect(req, record, area[0] if len(area) == 1 else union_rect(area), texts)
    if req.region_id is None:
        raise HTTPException(status_code=400, detail="영역(R)이나 사각형을 지정하세요")
    regions = (load_json(record["regions_json"], default={}) or {}).get("regions", [])
    ids = list(dict.fromkeys([int(req.region_id)] + [int(i) for i in req.extra_region_ids]))
    rects = []
    for rid in ids:
        region = next((r for r in regions if int(r.get("region_id", -1)) == rid), None)
        rect = region_erase_rect(region) if region else None
        if rect is None:
            raise HTTPException(status_code=404, detail=f"R{rid} 영역을 찾을 수 없습니다. 영역 분석을 먼저 적용하세요.")
        rects.append(rect)
    rect = rects[0] if len(rects) == 1 else union_rect(rects)
    texts = regions_redraw_texts(record, ids)
    if (req.original or "").strip():
        texts["original"] = req.original.strip()
    return _suggest_for_rect(req, record, rect, texts)


def _suggest_for_rect(req: SfxSuggestRequest, record: dict[str, Any], rect: list[int], texts: dict[str, str]) -> dict[str, Any]:
    from pipeline.sfx_suggest import preset_matches, suggest_with_model

    glossary_prompt = session_glossary_snapshot(req.session_id).get("prompt", "")
    try:
        result = suggest_with_model(record["input_path"], rect, texts["original"], req.ocr_model or project_ocr_model(req.session_id), glossary_prompt)
    except Exception as exc:  # noqa: BLE001 - 제안 실패는 대응표만 돌려주고 사유를 남긴다
        result = {"candidates": [], "reading": "", "meaning": "", "error": f"{type(exc).__name__}: {exc}"}
    reading = result.get("reading") or texts["original"]
    return {**result, "reading": reading, "original": texts["original"], "korean": texts["korean"], "presets": preset_matches(reading)}


def regions_redraw_texts(record: dict[str, Any], region_ids: list[int]) -> dict[str, str]:
    """여러 영역을 한 효과음으로 볼 때 원문은 이어 붙이고, 한국어는 처음으로 값이 있는 영역 것을 쓴다."""
    parts = [region_redraw_texts(record, rid) for rid in region_ids]
    return {"original": "".join(p["original"] for p in parts), "korean": next((p["korean"] for p in parts if p["korean"]), "")}


def region_redraw_texts(record: dict[str, Any], region_id: int) -> dict[str, str]:
    """영역의 원문과 한국어. 한국어는 글자 입히기에서 고친 글을 먼저, 없으면 번역 결과를 쓴다."""
    stem = Path(record["input_path"]).stem
    json_dir = Path(record["work_dir"]) / "json"
    integrated = load_json(json_dir / f"{stem}_integrated.json", default={}) or {}
    clusters = [c for c in integrated.get("clusters", []) if isinstance(c, dict) and c.get("source_region_id") == region_id]
    original = " ".join(str(c.get("text") or "").strip() for c in clusters).strip()
    korean = " ".join(str(c.get("text_translated") or "").strip() for c in clusters).strip()
    overlay = load_json(json_dir / f"{stem}_overlay_guidance.json", default={}) or {}
    override = (overlay.get("regions") or {}).get(str(region_id)) if isinstance(overlay, dict) else None
    if isinstance(override, dict) and isinstance(override.get("text_override"), str) and override["text_override"].strip():
        korean = override["text_override"].strip()
    return {"original": original, "korean": korean}


AREA_MAX_RECTS = 8
AREA_MIN_SIDE = 8


def clean_area_rects(raw: list[list[float]], w: int, h: int) -> list[list[int]]:
    """직접 그린 사각형을 쪽 안으로 자르고 너무 작은 것은 뺀다."""
    rects: list[list[int]] = []
    for item in raw[:AREA_MAX_RECTS]:
        if not isinstance(item, (list, tuple)) or len(item) < 4:
            continue
        x, y, rw, rh = (int(round(float(v))) for v in item[:4])
        x1, y1, x2, y2 = max(0, x), max(0, y), min(w, x + rw), min(h, y + rh)
        if x2 - x1 >= AREA_MIN_SIDE and y2 - y1 >= AREA_MIN_SIDE:
            rects.append([x1, y1, x2 - x1, y2 - y1])
    return rects


def clean_sfx_areas(raw: list[SfxAreaItem], w: int, h: int) -> list[dict[str, Any]]:
    """다시 그릴 효과음 목록을 쪽 안으로 자른다. 하나라도 쓸 수 없으면 글과 위치가 어긋나지 않게 거절한다."""
    if len(raw) > AREA_MAX_RECTS:
        raise HTTPException(status_code=400, detail=f"효과음은 한 번에 {AREA_MAX_RECTS}곳까지 다시 그릴 수 있습니다")
    items: list[dict[str, Any]] = []
    for number, item in enumerate(raw, start=1):
        rects = clean_area_rects([item.rect], w, h)
        if not rects:
            raise HTTPException(status_code=400, detail=f"{number}번 사각형이 쪽 밖이거나 너무 작습니다(한 변 {AREA_MIN_SIDE}px 이상)")
        items.append({"rect": rects[0], "korean": item.korean.strip(), "original": item.original.strip(), "layout": item.layout.strip()})
    return items


def _ai_erase_area_info(rects: list[list[int]], w: int, h: int) -> dict[str, Any]:
    from pipeline.ai_erase_region import context_rect, union_rect

    return {"area_rects": rects, "context_rect": context_rect(union_rect(rects), w, h)}


def final_edits_dir(record: dict[str, Any]) -> Path:
    return Path(record["work_dir"]) / "final_edits" / record["id"]


def is_ai_translated_final(record: dict[str, Any]) -> bool:
    recovery = load_json(record["export_recovery_json"], default={})
    return isinstance(recovery, dict) and recovery.get("status") == "generated" and Path(record["final_jpg"]).is_file()


def check_final_target(req: AiEraseRequest, record: dict[str, Any]) -> bool:
    """통번역 이미지 위에 그리는 요청인지. 조건이 맞지 않으면 원본으로 바꿔 보내지 않고 거절한다."""
    if req.target != "final":
        return False
    if req.mode != "redraw" or not req.areas:
        raise HTTPException(status_code=400, detail="통번역 이미지는 지정한 곳을 다시 그리는 작업만 할 수 있습니다")
    if not is_ai_translated_final(record):
        raise HTTPException(status_code=409, detail="AI 통번역 결과가 적용된 쪽이 아닙니다. 쪽을 다시 열어 확인하세요.")
    return True


def redraw_texts_for(record: dict[str, Any], region_id: int | None, extra_region_ids: list[int], original: str | None) -> dict[str, str]:
    """다시 그리기의 원문·한국어. 영역을 함께 넘기면 그 원문·번역문을, 읽기를 넘기면 그것을 원문으로 쓴다."""
    texts = regions_redraw_texts(record, [int(region_id), *[int(i) for i in extra_region_ids]]) if region_id is not None else {"original": "", "korean": ""}
    if (original or "").strip():
        texts["original"] = original.strip()
    return texts


def estimate_ai_erase_cost(req: AiEraseRequest) -> dict[str, Any]:
    """AI 지우기를 보내기 전 비용 추정. 보낼 크롭 크기와 같은 모델의 지난 기록으로 계산한다(모델 호출 없음)."""
    import cv2

    from pipeline.ai_erase_cost import cost_model_for, estimate_cost, request_size_for
    from pipeline.codex_image import is_codex_model
    from pipeline.gemini_image import uses_gemini_image

    model = ai_erase_model(req)
    record = _restore_record(req.session_id, req.image_id)
    page = cv2.imread(str(record["final_jpg"] if check_final_target(req, record) else record["input_path"]), cv2.IMREAD_UNCHANGED)
    if page is None:
        raise HTTPException(status_code=404, detail="원본 이미지를 읽을 수 없습니다")
    h, w = page.shape[:2]
    areas = clean_sfx_areas(req.areas, w, h) if req.mode == "redraw" else []
    if areas:
        crop = _ai_erase_area_info([item["rect"] for item in areas], w, h)["context_rect"]
    elif req.region_id is not None:
        crop = _ai_erase_region_info(record, req.region_id, req.extra_region_ids, w, h)["context_rect"]
    else:
        crop = [0, 0, w, h]
    texts: dict[str, Any] = {}
    if req.mode == "redraw" and req.region_id is not None and not areas:
        from pipeline.sfx_suggest import preset_matches

        texts = redraw_texts_for(record, req.region_id, req.extra_region_ids, None)
        texts["presets"] = preset_matches(texts["original"])
    if is_codex_model(model):
        # ChatGPT 요금제 사용량에서 차감되어 API 비용이 없다
        return {"model": model, "crop_size": [int(crop[2]), int(crop[3])], "request_size": [int(crop[2]), int(crop[3])], "estimated_cost_usd": 0.0, "plan_usage": True, **texts}
    request_w, request_h = request_size_for(model, crop[2], crop[3])
    estimate = estimate_cost(cost_model_for(SESSION_ROOT, model), request_w, request_h)
    if estimate is None and uses_gemini_image(model):
        # 기록이 부족한 Gemini 이미지 모델은 실측(2026-12-21) 장당 값으로 둔다: 2K 약 7센트, 1K 약 4.5센트(생각 토큰 포함)
        mid = 0.07 if req.mode == "redraw" else 0.045
        estimate = {"estimated_cost_usd": mid, "low_usd": round(mid * 0.7, 3), "high_usd": round(mid * 1.5, 3), "samples": 0}
    return {"model": model, "crop_size": [int(crop[2]), int(crop[3])], "request_size": [request_w, request_h], **(estimate or {"estimated_cost_usd": None}), **texts}


def submit_ai_erase_job(req: AiEraseRequest) -> dict[str, Any]:
    """원본 페이지를 이미지 편집 모델로 보내 글자를 지운 배경을 만든다. 끝나면 바로 배경 복원 패치로
    적용되어(job["applied"]) 렌더 때 합성된다. 되돌리기는 /api/restore/patch/remove."""
    import cv2
    import numpy as np

    from pipeline.gemini_image import uses_gemini_image

    if req.mode not in {"erase", "redraw"}:
        raise HTTPException(status_code=400, detail="mode는 erase 또는 redraw 중 하나여야 합니다")
    if req.mode == "redraw" and req.region_id is None and not req.areas:
        raise HTTPException(status_code=400, detail="효과음 다시 그리기는 쪽 위에 사각형을 그려 위치를 지정해야 합니다")
    model = ai_erase_model(req)
    chosen_route = ai_erase_route(req)
    # Gemini 1K가 반투명 말풍선을 주변 색에 더 잘 맞춘다. 다시 그리기는 글자 획이 살도록 2K로 보낸다.
    quality = req.quality or (("medium" if req.mode == "redraw" else "low") if uses_gemini_image(model) else "medium")
    if quality not in {"low", "medium", "high"}:
        raise HTTPException(status_code=400, detail="quality는 low, medium, high 중 하나여야 합니다")
    if req.scope not in {"page", "regions"}:
        raise HTTPException(status_code=400, detail="scope는 page 또는 regions 중 하나여야 합니다")
    record = _restore_record(req.session_id, req.image_id)
    on_final = check_final_target(req, record)
    page = _read_bgr(record["final_jpg"] if on_final else record["input_path"])  # 이전 지우기 결과가 아니라 원본에서 지운다
    h, w = page.shape[:2]
    region_info: dict[str, Any] | None = None
    areas = clean_sfx_areas(req.areas, w, h) if req.mode == "redraw" else []
    final_base = ""
    if on_final:
        from pipeline.final_edits import open_for_redraw

        with _RESTORE_STATE_LOCK:
            page, final_base = open_for_redraw(final_edits_dir(record), Path(record["final_jpg"]), [item["rect"] for item in areas])
    if areas:
        region_info = _ai_erase_area_info([item["rect"] for item in areas], w, h)
    elif req.region_id is not None:
        region_info = _ai_erase_region_info(record, req.region_id, req.extra_region_ids, w, h)
    job_id = f"{dt.datetime.now().strftime('%H%M%S')}_{AI_ERASE_ENGINE}_{hashlib.sha1(str(time.time_ns()).encode()).hexdigest()[:6]}"
    job_dir = Path(record["restore_dir"]) / "jobs" / job_id
    job: dict[str, Any] = {
        "job_id": job_id,
        "session_id": req.session_id,
        "image_id": req.image_id,
        "engine": AI_ERASE_ENGINE,
        "source": req.target,
        "status": "queued",
        "progress": {"step": 0, "total": 1},
        "created_at": time.time(),
        "_job_dir": str(job_dir),
    }
    prune_restore_jobs()
    with _RESTORE_JOBS_LOCK:
        _RESTORE_JOBS[job_id] = job

    def work() -> None:
        from pipeline.ai_text_erase import AiEraseError
        from pipeline.ai_text_erase import erase_page_text as _erase
        def erase_page_text(image, work_dir, **kwargs):
            # 기본 경로가 실패하면 대체 경로로 한 번 더 보낸다. 직접 고른 경로는 그대로 실패한다.
            try:
                return _erase(image, work_dir, **kwargs)
            except AiEraseError as exc:
                if chosen_route or kwargs.get("model") != model:
                    raise
                fallback_model = ai_erase_fallback_model(req)
                job["fallback"] = {"from": kwargs["model"], "to": fallback_model, "reason": str(exc)[:300]}
                kwargs["model"] = fallback_model
                if uses_gemini_image(fallback_model):
                    kwargs["quality"] = "medium" if req.mode == "redraw" else "low"
                return _erase(image, work_dir, **kwargs)

        job["status"] = "running"
        job["started_at"] = time.time()
        sfx_items: list[dict[str, Any]] = []
        sfx_error = ""
        try:
            job_dir.mkdir(parents=True, exist_ok=True)
            if region_info is None:
                erase_prompt = None
                if req.scope == "regions" and req.include_sfx:
                    # 효과음 찾기를 묶어 요청했으면 지우기 호출 전에 위치를 찾는다. 실패해도 대화 영역 지우기는 그대로 진행하고 사유만 남긴다.
                    from pipeline.ai_erase_region import region_erase_rect, sfx_erase_prompt
                    from pipeline.ai_text_erase import ERASE_PROMPT
                    from pipeline.sfx_locator import locate_sfx

                    try:
                        found_regions = (load_json(record["regions_json"], default={}) or {}).get("regions", [])
                        existing = [rect for rect in (region_erase_rect(r) for r in found_regions) if rect]
                        sfx_items = locate_sfx(record["input_path"], req.ocr_model or project_ocr_model(req.session_id), existing)["items"]
                    except Exception as exc:  # noqa: BLE001
                        sfx_error = f"{type(exc).__name__}: {exc}"
                    if sfx_items:
                        erase_prompt = sfx_erase_prompt(ERASE_PROMPT, sfx_items, w, h)
                erased, meta = erase_page_text(page, job_dir, model=model, quality=quality, **({"prompt": erase_prompt} if erase_prompt else {}))
                # 배경 복원 확정 흐름이 그대로 쓰도록 같은 파일 이름으로 남긴다(페이지 전체 = rect)
                save_image(job_dir / "crop_before", page)
                save_image(job_dir / "crop_after", erased)
                context = [0, 0, w, h]
                if req.scope == "regions":
                    # 영역(R) 안의 글자 획 주변만 합성한다. 영역 밖의 효과음·그림 속 글자는 원본 그대로 남는다.
                    from pipeline.ai_erase_region import all_regions_patch_mask

                    regions = (load_json(record["regions_json"], default={}) or {}).get("regions", [])
                    mask = all_regions_patch_mask(page, regions, extra_rects=[item["rect"] for item in sfx_items])
                    cv2.imwrite(str(job_dir / "crop_mask.png"), mask)
                    base_path = Path(record["masked_jpg"])
                    preview = (_read_bgr(str(base_path)) if base_path.exists() else page.copy())
                    preview[mask > 0] = erased[mask > 0]
                    save_image(job_dir / "candidate_page", preview)
                    preview_url = file_url(image_file(job_dir / "candidate_page"))
                else:
                    cv2.imwrite(str(job_dir / "crop_mask.png"), np.full((h, w), 255, dtype=np.uint8))
                    preview_url = file_url(image_file(job_dir / "crop_after"))
            else:
                from pipeline.ai_erase_region import ERASE_PROMPT, areas_redraw_prompt, redraw_prompt, region_patch_mask, spread_rect

                context = region_info["context_rect"]
                cx, cy, cw, ch = context
                crop = page[cy:cy + ch, cx:cx + cw].copy()
                targets = region_info.get("area_rects") or region_info.get("region_rects") or [region_info["region_rect"]]
                if areas:
                    redraw_info = {"redraw_text": "·".join(item["korean"] for item in areas if item["korean"])}
                    prompt = areas_redraw_prompt(areas, context, translated=on_final)
                elif req.mode == "redraw":
                    texts = regions_redraw_texts(record, region_info.get("region_ids") or [int(req.region_id)])
                    korean = (req.redraw_text or "").strip() or texts["korean"]
                    redraw_info = {"redraw_text": korean, "redraw_original": texts["original"]}
                    layout = (req.redraw_layout or "").strip()
                    if layout:
                        redraw_info["redraw_layout"] = layout
                    prompt = redraw_prompt(targets, context, korean, texts["original"], layout)
                else:
                    redraw_info = {}
                    prompt = ERASE_PROMPT
                (job_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
                erased, meta = erase_page_text(crop, job_dir, model=model, quality=quality, prompt=prompt)
                if on_final:
                    from pipeline.background_restore import bubble_shapes, bubbles_over_redraw
                    from pipeline.final_edits import area_mask

                    # 옆 글자가 이미 한국어로 그려져 있으므로 넓히지 않고 감싼 사각형 안쪽만 바꾼다.
                    original = _read_bgr(record["input_path"])
                    shapes = bubble_shapes(load_json(record["regions_json"], default={})) if original.shape[:2] == (h, w) else []
                    bubbles = bubbles_over_redraw({"mode": "redraw", "scope": "area"}, shapes, cx, cy, cw, ch, max(w, h))
                    mask = np.zeros((ch, cw), dtype=np.uint8)
                    for index, rect in enumerate(targets, start=1):
                        one = area_mask(rect, context, bubbles)
                        cv2.imwrite(str(job_dir / f"crop_mask_{index}.png"), one)
                        mask = np.maximum(mask, one)
                elif req.mode == "redraw":
                    # 다시 그린 글자는 획 둘레가 아니라 영역 전체(좌우로 조금 넓혀)를 합성한다.
                    # 넓힌 사각형은 pending_sfx_rects로 남겨 렌더 때 영역 밖이라고 잘리지 않게 한다.
                    spread = [spread_rect(rect, w, h) for rect in targets]
                    mask = np.zeros((ch, cw), dtype=np.uint8)
                    for index, (sx, sy, sw, sh) in enumerate(spread):
                        one = np.zeros((ch, cw), dtype=np.uint8)
                        x1, y1, x2, y2 = max(sx, cx), max(sy, cy), min(sx + sw, cx + cw), min(sy + sh, cy + ch)
                        if x2 > x1 and y2 > y1:
                            one[y1 - cy:y2 - cy, x1 - cx:x2 - cx] = 255
                        mask = np.maximum(mask, one)
                        if areas:
                            cv2.imwrite(str(job_dir / f"crop_mask_{index + 1}.png"), one)
                    redraw_info["pending_sfx_rects"] = spread
                else:
                    mask = region_patch_mask(page, region_info["region_rect"], context) if "region_rects" not in region_info else None
                if mask is None:
                    # 여러 영역: 영역마다 그 사각형 안의 글자 획 마스크를 합친다(영역 사이 그림은 건드리지 않는다).
                    for one_rect in region_info["region_rects"]:
                        one = region_patch_mask(page, one_rect, context)
                        mask = one if mask is None else np.maximum(mask, one)
                save_image(job_dir / "crop_before", crop)
                save_image(job_dir / "crop_after", erased)
                cv2.imwrite(str(job_dir / "crop_mask.png"), mask)
                # 미리보기는 쪽 크기 이미지여야 다른 탭과 나란히 비교된다. 지금 지우기 결과 위에 이 영역만 얹어 보여 준다.
                base_path = Path(record["masked_jpg"])
                base = _read_bgr(str(base_path)) if base_path.exists() and not on_final else page.copy()
                preview = base.copy()
                region_view = preview[cy:cy + ch, cx:cx + cw]
                region_view[mask > 0] = erased[mask > 0]
                save_image(job_dir / "candidate_page", preview)
                preview_url = file_url(image_file(job_dir / "candidate_page"))
            job["meta"] = {
                "context_rect": context,
                "params": {"engine": AI_ERASE_ENGINE, "model": meta["model"], "quality": meta["quality"]},
                "timing": {"total_sec": meta["elapsed_sec"]},
                "usage": {k: meta[k] for k in ("input_tokens", "output_tokens", "estimated_cost_usd", "request_size")},
                **({k: region_info[k] for k in ("region_id", "region_ref", "region_rect", "region_ids", "region_refs", "region_rects") if k in region_info} if region_info else {}),
                **({"scope": req.scope} if region_info is None else {}),
                **({"sfx_items": sfx_items, "sfx_count": len(sfx_items)} if req.include_sfx and region_info is None else {}),
                **({"pending_sfx_rects": [item["rect"] for item in sfx_items]} if req.include_sfx and region_info is None and sfx_items else {}),
                **({"sfx_error": sfx_error} if sfx_error else {}),
                **({"mode": "redraw", **redraw_info} if region_info is not None and req.mode == "redraw" else {}),
                # 직접 그린 사각형 패치는 영역과 무관하다(재분석으로 정리되지 않고, 쪽 전체 패치와도 서로 교체하지 않는다)
                **({"scope": "area", "area_rects": [item["rect"] for item in areas], "area_items": areas, "target": req.target} if areas else {}),
                **({"fallback": job["fallback"]} if job.get("fallback") else {}),
            }
            job["result"] = {
                "crop_before_url": file_url(image_file(job_dir / "crop_before")),
                "crop_after_url": preview_url,
                # 마스크 비교 화면에서 후보가 바꾼 곳을 표시하는 데 쓴다(context_rect 크기, 흰색=지운 곳).
                "crop_mask_url": file_url(job_dir / "crop_mask.png"),
            }
            # 비용을 내고 받은 결과라 끝나는 즉시 적용한다. 화면이 다른 쪽·탭으로 넘어가도 결과가 버려지지 않는다.
            # 마음에 들지 않으면 적용 목록의 '되돌리기'로 기본 지우기 결과로 돌아간다.
            fresh = _restore_record(req.session_id, req.image_id)
            job["applied"] = _accept_final_edit(job, fresh, final_base) if on_final else _accept_finished_restore_job(job, fresh)
            job["status"] = "done"
        except Exception as exc:  # noqa: BLE001 - 실패는 작업 상태로 돌려주고 기존 결과는 건드리지 않는다
            job["status"] = "error"
            job["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            job["finished_at"] = time.time()

    _RESTORE_EXECUTOR.submit(work)
    return _restore_job_public(job)


def accept_restore_job(req: RestoreAcceptRequest) -> dict[str, Any]:
    with _RESTORE_JOBS_LOCK:
        job = _RESTORE_JOBS.get(req.job_id)
    if job is None or job.get("session_id") != req.session_id or job.get("image_id") != req.image_id:
        raise HTTPException(status_code=404, detail="복원 작업을 찾을 수 없습니다")
    if job.get("status") != "done":
        raise HTTPException(status_code=400, detail="완료된 복원 결과만 확정할 수 있습니다")
    if job.get("applied"):
        # AI 지우기는 끝날 때 서버가 이미 적용했다. 같은 결과를 다시 적용하지 않는다.
        return restore_info(_restore_record(req.session_id, req.image_id))
    return _accept_finished_restore_job(job, _restore_record(req.session_id, req.image_id))


def _accept_final_edit(job: dict[str, Any], record: dict[str, Any], base_sha: str) -> dict[str, Any]:
    """통번역 이미지에서 다시 그린 곳을 최종 출력에 얹는다. 배경 복원 패치·마스크는 건드리지 않는다."""
    from pipeline.final_edits import FinalChangedError, add_patches

    if not is_ai_translated_final(record):
        raise FinalChangedError("그리는 동안 통번역 결과가 되돌려져 적용하지 않았습니다.")
    job_dir, job_id, meta = Path(job["_job_dir"]), job["job_id"], job["meta"]
    edits_dir = final_edits_dir(record)
    (edits_dir / "patches").mkdir(parents=True, exist_ok=True)
    patch_file = link_image(job_dir / "crop_after", edits_dir / "patches" / f"{job_id}_patch")
    patches = []
    for index, item in enumerate(meta["area_items"], start=1):
        one_id = f"{job_id}_{index}"
        shutil.copy2(job_dir / f"crop_mask_{index}.png", edits_dir / "patches" / f"{one_id}_mask.png")
        patches.append({
            "id": one_id, "job_id": job_id, "engine": job["engine"], "mode": "redraw", "scope": "area", "target": "final",
            "rect": meta["context_rect"], "area_rects": [item["rect"]], "redraw_text": item["korean"],
            "patch_png": f"patches/{patch_file.name}", "mask_png": f"patches/{one_id}_mask.png",
            "params": meta["params"], "timing": meta["timing"], "usage": meta["usage"] if index == 1 else None,
            "accepted_at": dt.datetime.now().isoformat(timespec="seconds"),
        })
    with _RESTORE_STATE_LOCK:
        add_patches(edits_dir, Path(record["final_jpg"]), base_sha, patches)
    return {**restore_info(record), "final_rerender": "final_edited"}


def _accept_finished_restore_job(job: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """끝난 복원 작업 결과를 배경 복원 패치로 저장하고 미리보기·최종 출력을 다시 만든다.

    쪽 전체 AI 지움은 하나만 두므로 이전 쪽 전체 AI 지움 패치를 교체한다. 영역 AI 지움은 같은 영역 것만 교체한다."""
    job_dir = Path(job["_job_dir"])
    patches_dir = Path(record["restore_dir"]) / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)
    patch_id = job["job_id"]
    patch_file = link_image(job_dir / "crop_after", patches_dir / f"{patch_id}_patch")
    meta = job.get("meta", {})
    area_items = meta.get("area_items") or []
    if not area_items:
        shutil.copy2(job_dir / "crop_mask.png", patches_dir / f"{patch_id}_mask.png")
    patch = {
        "id": patch_id,
        "engine": job["engine"],
        "rect": meta.get("context_rect"),
        "patch_png": f"patches/{patch_file.name}",
        "mask_png": f"patches/{patch_id}_mask.png",
        "params": meta.get("params"),
        "timing": meta.get("timing"),
        "usage": meta.get("usage"),
        "source": job.get("source"),
        "accepted_at": dt.datetime.now().isoformat(timespec="seconds"),
        # 영역 모드로 만든 패치는 어느 영역 것인지 남겨 두 가지에 쓴다: 같은 영역을 다시 지울 때 교체, 영역이 지워지면 정리
        **{k: meta[k] for k in ("region_id", "region_ref", "region_rect", "region_ids", "region_refs", "region_rects", "scope", "sfx_count", "pending_sfx_rects", "mode", "redraw_text", "area_rects") if meta.get(k) is not None},
    }
    new_patches = [patch]
    if area_items:
        # 효과음마다 패치를 따로 둔다. 그림은 함께 쓰고 마스크만 나눠서, 하나만 되돌리거나 다시 그려도 나머지가 남는다.
        new_patches = []
        for index, item in enumerate(area_items, start=1):
            one_id = f"{patch_id}_{index}"
            shutil.copy2(job_dir / f"crop_mask_{index}.png", patches_dir / f"{one_id}_mask.png")
            new_patches.append({
                **patch,
                "id": one_id,
                "job_id": patch_id,
                "mask_png": f"patches/{one_id}_mask.png",
                # 비용은 요청 한 번 값이라 첫 패치에만 남긴다(비용 추정이 같은 요청을 여러 번 세지 않게)
                "usage": patch["usage"] if index == 1 else None,
                "area_rects": [item["rect"]],
                "pending_sfx_rects": [meta["pending_sfx_rects"][index - 1]],
                "redraw_text": item["korean"],
            })
    new_ids = {p["id"] for p in new_patches}
    with _RESTORE_STATE_LOCK:
        state = _restore_state(record)
        # 같은 영역을 다시 지운 결과는 그 영역의 이전 패치만 교체한다. 다른 영역·쪽 전체 패치는 그대로 둔다.
        # 새 패치가 덮는 영역 조합에 모두 들어가는 이전 영역 패치를 교체한다(같은 영역 하나, 또는 R3+R4로 다시 지운 경우 R3·R4 각각의 이전 패치).
        new_refs = set(patch.get("region_refs") or ([patch["region_ref"]] if patch.get("region_ref") else []))
        same_region = lambda p: (  # noqa: E731
            bool(new_refs) and p.get("engine") == patch["engine"]
            and bool(set(p.get("region_refs") or ([p["region_ref"]] if p.get("region_ref") else [])))
            and set(p.get("region_refs") or [p["region_ref"]]) <= new_refs
        )
        # 쪽 전체 AI 지움 결과는 이전 쪽 전체 AI 지움을 교체한다(영역 AI 지움은 남긴다).
        same_page_wide = lambda p: (  # noqa: E731
            patch["engine"] == AI_ERASE_ENGINE and patch.get("region_id") is None and patch.get("scope") != "area"
            and p.get("engine") == AI_ERASE_ENGINE and p.get("region_id") is None and p.get("scope") != "area"
        )
        # 직접 그린 사각형 패치는 같은 자리(사각형이 절반 이상 겹침)를 다시 그렸을 때만 교체한다.
        from pipeline.ai_erase_region import overlap_ratio

        same_area = lambda p: (  # noqa: E731
            patch.get("scope") == "area" and p.get("scope") == "area" and p.get("engine") == patch["engine"]
            and any(overlap_ratio(old, new) >= 0.5 or overlap_ratio(new, old) >= 0.5
                    for old in (p.get("area_rects") or []) for new in (patch.get("area_rects") or []))
        )
        state["patches"] = [p for p in state.get("patches", []) if p.get("id") not in new_ids and not same_region(p) and not same_page_wide(p) and not same_area(p)] + new_patches
        write_json(record["restore_state_json"], state)
    write_restore_preview(record)
    info = restore_info(record)
    if patch["engine"] == AI_ERASE_ENGINE:
        info["final_rerender"] = rerender_final_after_restore(record)
    return info


def rerender_final_after_restore(record: dict[str, Any]) -> str:
    """AI 지움 패치를 적용·되돌린 직후 최종 출력(글자 입히기)을 다시 그려 바로 반영한다.

    렌더가 확정 패치를 합성하므로 다시 그리기만 하면 된다. 유료 호출은 없다.
    AI 통번역으로 바꾼 최종 출력은 렌더하면 지워지므로 건드리지 않는다.
    """
    recovery = load_json(record["export_recovery_json"], default={})
    if isinstance(recovery, dict) and recovery.get("status") == "generated":
        return "kept_ai_translation"
    if not all(Path(record[key]).exists() for key in ("integrated_json", "masked_jpg")):
        return "no_final"
    if not Path(record["final_jpg"]).exists() and not wordless_page_has_output(
        record, load_json(record["integrated_json"], default={})
    ):
        return "no_final"
    try:
        render_overlay_for_record(record, None)
    except HTTPException as exc:
        logger.warning("AI 지움 뒤 최종 출력 재렌더 실패: %s", exc.detail)
        return "failed"
    return "rendered"


def sync_page_patches_with_regions(record: dict[str, Any], prev_rects: list[list[int]] | None = None) -> None:
    """영역 분석을 다시 적용한 뒤, 쪽의 글자를 한 번에 지운 묶음 조각을 현재 영역 목록에 맞춘다.

    - 파란 박스로 고르는 그림(`is_own_layer`)은 영역과 따로라서 건드리지 않는다. 영역을 지우면 그 그림이 보인다.
    - `pending_sfx_rects`는 변경사항 적용이 끝났으므로 비운다(이제 guidance/regions가 기준).
    - 쪽 전체 AI 지우기 패치(`scope == "page"` 또는 마스크 전체 255)는 이번 변경에서 삭제된 영역을
      `excluded_rects`에 기록해(되살린 영역은 제거) 삭제한 영역이 원본으로 돌아오게 한다.
    """
    import cv2

    from pipeline.ai_erase_region import region_erase_rect, sync_patch_excluded_rects
    from pipeline.background_restore import is_own_layer

    regions = (load_json(record["regions_json"], default={}) or {}).get("regions", [])
    rects = [rect for rect in (region_erase_rect(r) for r in regions if isinstance(r, dict)) if rect]
    changed = False
    has_patches = False
    with _RESTORE_STATE_LOCK:
        state = _restore_state(record)
        patches = list(state.get("patches", []))
        restore_dir = Path(record["restore_dir"])
        for patch in patches:
            if patch.get("engine") != AI_ERASE_ENGINE or is_own_layer(patch):
                continue
            if "pending_sfx_rects" in patch:
                patch.pop("pending_sfx_rects", None)
                changed = True
            if prev_rects is not None:
                is_full_page = patch.get("scope") == "page"
                if not is_full_page and patch.get("scope") is None and patch.get("mask_png"):
                    pmask = cv2.imread(str(restore_dir / patch["mask_png"]), cv2.IMREAD_GRAYSCALE)
                    is_full_page = pmask is not None and bool(pmask.size) and bool((pmask > 127).all())
                if is_full_page:
                    updated_excluded = sync_patch_excluded_rects(patch.get("excluded_rects"), prev_rects, rects)
                    if updated_excluded != (patch.get("excluded_rects") or []):
                        if updated_excluded:
                            patch["excluded_rects"] = updated_excluded
                        else:
                            patch.pop("excluded_rects", None)
                        changed = True
        if changed:
            state["patches"] = patches
            write_json(record["restore_state_json"], state)
        has_patches = bool(patches)
    if changed or has_patches:
        write_restore_preview(record)


def apply_dot_fill_patch(req: RestoreDotFillRequest) -> dict[str, Any]:
    """칠한 곳을 지금 지우기 결과(마스크 + 확정 패치)의 주변 도트로 채워 배경 복원 패치로 저장한다. 유료 호출 없음."""
    import uuid

    import cv2
    import numpy as np

    from pipeline.background_restore import clone_from_offset, fill_dots_from_surroundings, tone_fill
    from pipeline.dialogue_extractor import _custom_mask_shapes

    record = _restore_record(req.session_id, req.image_id)
    image, _ = restore_source_image(record, "masked")
    mask = np.zeros(image.shape[:2], dtype=np.uint8)
    for shape in _custom_mask_shapes([{"strokes": req.strokes, "rects": req.rects, "polygons": req.polygons}], image.shape):
        mask |= shape["mask"]
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        raise HTTPException(status_code=400, detail="칠한 곳이 없습니다")
    result = image.copy()
    clone = req.clone_offset if req.clone_offset and len(req.clone_offset) >= 2 else None
    if clone:
        tiles = clone_from_offset(result, mask, (clone[0], clone[1]))
        if tiles == 0:
            raise HTTPException(status_code=400, detail="도장 원본 자리가 이미지 밖입니다. Alt+클릭으로 원본을 다시 지정하세요")
    else:
        # 둘레가 규칙적인 망점이면 그 간격에 맞춰 이어 채운다(큰 사각형·그러데이션도 이음매 없이). 아니면 조각 찾기.
        method = "tone"
        tiles = tone_fill(result, mask)
        if tiles == 0:
            method = "tiles"
            tiles = fill_dots_from_surroundings(result, mask)
        if tiles == 0:
            raise HTTPException(status_code=400, detail="주변에서 맞출 도트 조각을 찾지 못했습니다. 칠한 곳 둘레에 지워지지 않은 배경이 더 필요합니다")
    x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    patch_id = f"dots_{uuid.uuid4().hex[:10]}"
    patches_dir = Path(record["restore_dir"]) / "patches"
    patches_dir.mkdir(parents=True, exist_ok=True)
    patch_file = save_image(patches_dir / f"{patch_id}_patch", result[y1:y2, x1:x2])
    cv2.imwrite(str(patches_dir / f"{patch_id}_mask.png"), mask[y1:y2, x1:x2])
    patch = {
        "id": patch_id,
        "engine": "dot-fill",
        "rect": [x1, y1, x2 - x1, y2 - y1],
        "patch_png": f"patches/{patch_file.name}",
        "mask_png": f"patches/{patch_id}_mask.png",
        "params": {"tiles": tiles, **({"clone_offset": [int(round(clone[0])), int(round(clone[1]))]} if clone else {"method": method})},
        "accepted_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
    with _RESTORE_STATE_LOCK:
        state = _restore_state(record)
        state["patches"] = [*state.get("patches", []), patch]
        write_json(record["restore_state_json"], state)
    write_restore_preview(record)
    return restore_info(record)


def remove_restore_patch(req: RestorePatchRemoveRequest) -> dict[str, Any]:
    from pipeline.final_edits import remove_patches

    record = _restore_record(req.session_id, req.image_id)
    with _RESTORE_STATE_LOCK:
        if is_ai_translated_final(record) and remove_patches(final_edits_dir(record), Path(record["final_jpg"]), req.patch_id):
            return restore_info(record)
        state = _restore_state(record)
        # 작업 id를 주면 그 작업이 남긴 효과음 패치를 모두 되돌린다(완료 알림의 되돌리기)
        removed = [p for p in state.get("patches", []) if req.patch_id in (p.get("id"), p.get("job_id"))]
        # 잘못 지웠을 때 되살릴 수 있게 지운 그림의 기록과 차례를 남긴다
        state["removed_patches"] = [*state.get("removed_patches", []), *({**p, "removed_index": i} for i, p in enumerate(state.get("patches", [])) if p in removed)][-REMOVED_PATCH_LIMIT:]
        state["patches"] = [p for p in state.get("patches", []) if p not in removed]
        write_json(record["restore_state_json"], state)
    return _after_patch_change(record, removed)


REMOVED_PATCH_LIMIT = 30


def _after_patch_change(record: dict[str, Any], changed: list[dict]) -> dict[str, Any]:
    write_restore_preview(record)
    info = restore_info(record)
    if any(p.get("engine") == AI_ERASE_ENGINE for p in changed):
        info["final_rerender"] = rerender_final_after_restore(record)
    return info


def undo_remove_restore_patch(req: RestorePatchRemoveRequest) -> dict[str, Any]:
    """지운 AI 그림을 원래 차례에 되살린다."""
    record = _restore_record(req.session_id, req.image_id)
    with _RESTORE_STATE_LOCK:
        state = _restore_state(record)
        gone = state.get("removed_patches", [])
        back = [p for p in gone if req.patch_id in (p.get("id"), p.get("job_id"))]
        if not back:
            raise HTTPException(status_code=404, detail="되살릴 그림이 없습니다")
        state["removed_patches"] = [p for p in gone if p not in back]
        patches = list(state.get("patches", []))
        for patch in back:
            patches.insert(patch["removed_index"], {key: value for key, value in patch.items() if key != "removed_index"})
        state["patches"] = patches
        write_json(record["restore_state_json"], state)
    return _after_patch_change(record, back)


def build_restore_auto_mask(req: RestoreAutoMaskRequest) -> dict[str, Any]:
    import cv2

    from pipeline.background_restore import MaskParams, build_text_stroke_mask, seeds_from_regions, suggest_context_rect

    record = _restore_record(req.session_id, req.image_id)
    # 글자 획은 원본에서 찾는다. masked.jpg는 이미 LaMa가 지운 상태일 수 있다.
    original = _read_bgr(record["input_path"])
    seeds: list[dict[str, Any]] = []
    if req.use_region_seeds:
        groups_path = record["effective_text_groups_json"] if Path(record["effective_text_groups_json"]).exists() else record["text_groups_json"]
        seeds = seeds_from_regions(load_json(record["regions_json"], default={}), load_json(groups_path, default=[]))
    seeds += [{"rect": [int(v) for v in rect[:4]], "fragments": [], "source": "user"} for rect in req.extra_seed_rects if len(rect) >= 4]
    params = MaskParams(polarity=req.polarity, threshold=req.threshold, dilate_px=max(0, min(32, int(req.dilate_px))), min_area=max(1, int(req.min_area)))
    mask = build_text_stroke_mask(original, seeds, params)
    if not req.save:
        ok, buf = cv2.imencode(".png", mask)
        return {
            "mask_png": "data:image/png;base64," + base64.b64encode(buf.tobytes()).decode() if ok else None,
            "seeds": [{"rect": s["rect"], "source": s.get("source"), "region_id": s.get("region_id")} for s in seeds],
            "mask_pixels": int((mask > 0).sum()),
        }
    Path(record["restore_dir"]).mkdir(parents=True, exist_ok=True)
    cv2.imwrite(record["restore_mask_png"], mask)
    _update_restore_state(record, mask_params={
        "dilate_px": params.dilate_px, "polarity": params.polarity, "threshold": params.threshold, "min_area": params.min_area,
    }, extra_seed_rects=[s["rect"] for s in seeds if s.get("source") == "user"])
    refreshed = _restore_record(req.session_id, req.image_id)
    return {
        **restore_info(refreshed),
        "seeds": [{"rect": s["rect"], "source": s.get("source"), "region_id": s.get("region_id")} for s in seeds],
        "suggested_context_rect": suggest_context_rect(mask),
        "mask_pixels": int((mask > 0).sum()),
    }


class RevalidatingStaticFiles(StaticFiles):
    """UI 자산은 매 요청마다 재검증한다(바뀌지 않았으면 304).

    index.html이 버전 없는 /app.bundle.js를 참조하므로, 기본 휴리스틱 캐시를 두면
    번들을 다시 빌드한 뒤에도 브라우저가 옛 JS를 계속 실행한다.
    """

    def file_response(self, *args: Any, **kwargs: Any):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


# 서버가 불러온 프로젝트 Python 파일의 수정 시각. 실행 중에 바뀌면 재시작이 필요하다.
_CODE_MTIMES: dict[str, int] = {}


_PROJECT_MODULES: dict[str, Any] = {"count": -1, "root": None, "files": []}


def project_module_files() -> list[tuple[str, Path]]:
    # 모듈 수가 바뀔 때만 다시 훑는다. 상태등이 5초마다 부르므로 매번 수천 개 경로를 풀지 않는다.
    if _PROJECT_MODULES["count"] != len(sys.modules) or _PROJECT_MODULES["root"] != ROOT:
        files = []
        for module in list(sys.modules.values()):
            path = getattr(module, "__file__", None)
            if not path or not path.endswith(".py"):
                continue
            file = Path(path).resolve()
            if not file.is_relative_to(ROOT) or any(part.startswith(".venv") for part in file.relative_to(ROOT).parts):
                continue
            files.append((str(file.relative_to(ROOT)), file))
        _PROJECT_MODULES.update(count=len(sys.modules), root=ROOT, files=files)
    return _PROJECT_MODULES["files"]


def loaded_code_mtimes() -> dict[str, int]:
    result = {}
    for name, file in project_module_files():
        try:
            result[name] = file.stat().st_mtime_ns
        except OSError:
            continue
    return result


def stale_code_files() -> list[str]:
    changed = []
    for name, mtime in loaded_code_mtimes().items():
        # 나중에 지연 import된 모듈은 처음 본 시각을 기준으로 삼는다.
        if _CODE_MTIMES.setdefault(name, mtime) != mtime:
            changed.append(name)
    return sorted(changed)


def bundle_version() -> str:
    # 문자열로 보낸다. 나노초 정수는 JS 숫자 정밀도를 넘는다.
    try:
        return str((UI_DIR / "app.bundle.js").stat().st_mtime_ns)
    except OSError:
        return ""


# 처리 중인 /api 요청 수. 스트리밍 응답은 마지막 body를 보낼 때까지 센다. 서버 재시작 전 확인용.
_INFLIGHT = {"count": 0}
_INFLIGHT_LOCK = threading.Lock()
_UNCOUNTED_PATHS = {"/api/health", "/api/server/restart", "/api/lama/release", "/api/lama/status", "/api/lama/warm"}


class InflightCounter:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or not path.startswith("/api/") or path in _UNCOUNTED_PATHS:
            await self.app(scope, receive, send)
            return
        with _INFLIGHT_LOCK:
            _INFLIGHT["count"] += 1
        finished = False

        def finish():
            nonlocal finished
            if not finished:
                finished = True
                with _INFLIGHT_LOCK:
                    _INFLIGHT["count"] -= 1

        async def counted_send(message):
            if message["type"] == "http.response.body" and not message.get("more_body"):
                finish()
            await send(message)

        try:
            await self.app(scope, receive, counted_send)
        finally:
            finish()


def busy_job_count() -> int:
    with _INFLIGHT_LOCK:
        requests = _INFLIGHT["count"]
    return requests + len(_LOAD_HYDRATE_RUNNING)


def restart_current_process(delay: float = 0.4) -> None:
    """같은 명령으로 프로세스를 갈아 끼운다. PID·포트·작업 폴더는 유지된다."""
    time.sleep(delay)  # 재시작 요청의 응답이 브라우저에 도착한 뒤 교체한다.
    os.environ["COMIC_TRANSLATOR_RESTARTED"] = "1"
    os.execv(sys.executable, [sys.executable, *sys.argv])


def use_lama_worker_process() -> None:
    """서버 안의 LaMa 호출(Step 3 재적용·배경 복원)을 작업 프로세스로 보낸다. 기록: docs/BATCH_MEMORY_GROWTH_NOTES.md"""
    from pipeline import dialogue_extractor
    from pipeline.lama_worker import shared_client

    dialogue_extractor.set_lama_provider(shared_client)


def release_lama_worker(reason: str) -> dict[str, Any]:
    """다른 작업이 없을 때만 LaMa 작업 프로세스를 끝낸다. 작업 중이면 그대로 두고, 유휴 시간 기준으로 나중에 끝난다."""
    from pipeline.lama_worker import release_shared, shared_status

    busy = busy_job_count()
    if busy:
        return {"released": False, "busy": busy, "status": shared_status()}
    return {"released": release_shared(reason), "busy": 0, "status": shared_status()}


def create_app() -> FastAPI:
    app = FastAPI(title="Comic Translator Review UI")
    app.add_middleware(InflightCounter)
    use_lama_worker_process()

    _CODE_MTIMES.update(loaded_code_mtimes())

    # 라우트 묶음은 routers/에 있다. 처리기가 이 모듈의 전역을 호출 시점에 찾도록 모듈 객체를 넘긴다(__main__ 실행 포함).
    app_module = sys.modules[__name__]
    for router_module in (sessions_routes, analysis_routes, glossary_routes, final_routes, restore_routes, system_routes):
        app.include_router(router_module.build_router(app_module))

    fonts_dir = ROOT / "Fonts"
    if fonts_dir.exists():
        app.mount("/fonts", StaticFiles(directory=str(fonts_dir)), name="fonts")
    app.mount("/", RevalidatingStaticFiles(directory=str(UI_DIR), html=True), name="ui")
    return app


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Comic Translator Review UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7870)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    # 서버 진단 로그는 PM2가 받는 stdout(정보)·stderr(경고 이상)로 보낸다. 수준과 모듈 이름을 앞에 붙여 골라 볼 수 있게 한다.
    from pipeline.logging_setup import SERVER_FORMAT, configure_logging

    configure_logging(SERVER_FORMAT)

    import uvicorn

    recovered = recover_interrupted_retranslations()
    if recovered:
        logger.info(f"[ocr] 번역 중에 서버가 꺼진 {recovered}쪽의 이전 번역을 되살렸습니다")

    url = f"http://{args.host}:{args.port}"
    # 앱 안에서 재시작한 경우에는 브라우저 탭을 새로 열지 않는다.
    if not args.no_browser and not os.environ.get("COMIC_TRANSLATOR_RESTARTED"):
        webbrowser.open(url)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
