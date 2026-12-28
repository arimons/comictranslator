"""프로젝트 내부 페이지 ID·파일명 및 연관 작업 산출물을 5자리 순번(00001, 00002, ...)으로 일괄 리네이밍한다.

안전 원칙:
- 외부 원본(심볼릭 링크 대상)은 절대 수정하지 않는다. input/ 안의 심볼릭 링크 이름만 바꾼다.
- 원래 확장자(.jpg/.png 등)를 유지해 재인코딩 손실과 디스크 용량 증가를 막는다.
- 2단계 임시 이름(stage → commit)으로 치환해 번호 겹침(예: 00002→00003, 00003→00004) 충돌을 원천 차단한다.
- 새 번호와 충돌할 수 있는 기존 고아 산출물(이전 분할의 남은 부모 JSON 등)은 삭제하지 않고 work/orphan_before_renumber/로 옮겨 오염을 막는다.
"""
from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from pipeline.manual_guidance import load_json, write_json

# 접두어 `{stem}_*` 형태로 페이지 파일이 저장되는 디렉토리들
PREFIX_DIRS = (
    "work/json",
    "work/masked",
    "work/vis",
    "work/sheets",
    "work/masks",
    "work/ctd_mask",
    "work/merge",
    "work/cover_title",
    "output/final",
    "output/final_fullredraw",
)

# `{stem}.json` 형태로 페이지 파일이 저장되는 디렉토리들
EXACT_JSON_DIRS = (
    "work/speakers",
    "work/page_policy",
)

# `{stem}/` 디렉토리 단위로 저장되는 디렉토리들
PAGE_SUBDIRS = (
    "work/restore",
    "work/image_generation",
    "work/page_rebase",
)


def _match_prefix_stem(filename: str, stems_desc: list[str]) -> tuple[str, str] | None:
    """가장 긴 stem부터 매칭해 (matched_stem, rest)를 반환한다."""
    for stem in stems_desc:
        if filename.startswith(stem + "_"):
            return stem, filename[len(stem) :]
        if filename.startswith(stem + "."):
            return stem, filename[len(stem) :]
    return None


def _move_to_orphan(base: Path, target: Path) -> None:
    rel = target.relative_to(base)
    orphan_dst = base / "work" / "orphan_before_renumber" / rel
    orphan_dst.parent.mkdir(parents=True, exist_ok=True)
    if orphan_dst.exists() or orphan_dst.is_symlink():
        if orphan_dst.is_dir() and not orphan_dst.is_symlink():
            shutil.rmtree(orphan_dst)
        else:
            orphan_dst.unlink()
    os.rename(target, orphan_dst)


def _two_phase_rename(base: Path, pairs: list[tuple[Path, Path]], token: str) -> int:
    """(src, dst) 목록을 2단계 임시 이름으로 충돌 없이 이동한다.

    dst에 이동 대상이 아닌 기존 고아 파일/폴더가 있으면 work/orphan_before_renumber/로 대피시킨다.
    """
    active = [(src, dst) for src, dst in pairs if src != dst and (src.exists() or src.is_symlink())]
    if not active:
        return 0
    src_set = {src for src, _ in active}
    # Phase 0: 목적지에 남아 있는 비활성(고아) 파일·폴더를 안전하게 대피시킨다.
    for _src, dst in active:
        if dst not in src_set and (dst.exists() or dst.is_symlink()):
            _move_to_orphan(base, dst)
    # Phase 1: 모든 원본을 고유 임시 이름으로 이동
    staged: list[tuple[Path, Path]] = []
    for idx, (src, dst) in enumerate(active):
        tmp = src.with_name(f".renum_{token}_{idx}_{src.name}")
        os.rename(src, tmp)
        staged.append((tmp, dst))
    # Phase 2: 최종 이름으로 커밋
    for tmp, dst in staged:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.rename(tmp, dst)
    return len(staged)


def _patch_renamed_json_internals(base: Path, mapping: list[dict[str, Any]]) -> None:
    """이름이 바뀐 페이지의 내부 JSON 경로/ID 참조를 새 이름으로 맞춘다."""
    json_dir = base / "work" / "json"
    for entry in mapping:
        old_id = entry["old_id"]
        new_id = entry["new_id"]
        new_input = entry["new_input_path"]
        if old_id == new_id and entry["old_name"] == entry["new_name"]:
            continue

        # 1) export_recovery.json의 final_path 갱신
        er_path = json_dir / f"{new_id}_export_recovery.json"
        if er_path.is_file():
            er = load_json(er_path, default=None)
            if isinstance(er, dict) and "final_path" in er:
                er["final_path"] = str(base / "output" / "final" / f"{new_id}_final.jpg")
                write_json(er_path, er)

        # 2) regions.json의 image 필드 갱신
        reg_path = json_dir / f"{new_id}_regions.json"
        if reg_path.is_file():
            reg = load_json(reg_path, default=None)
            if isinstance(reg, dict) and isinstance(reg.get("image"), str):
                reg["image"] = str(new_input)
                write_json(reg_path, reg)

        # 3) image_generation/{new_id} 안의 JSON 메타데이터 갱신
        ig_dir = base / "work" / "image_generation" / new_id
        if ig_dir.is_dir():
            old_seg = f"/image_generation/{old_id}/"
            new_seg = f"/image_generation/{new_id}/"
            for jf in ig_dir.rglob("*.json"):
                if jf.is_symlink():
                    continue
                payload = load_json(jf, default=None)
                if not isinstance(payload, dict):
                    continue
                dirty = False
                if payload.get("image_id") == old_id:
                    payload["image_id"] = new_id
                    dirty = True
                for key in ("preview_path", "source_path"):
                    val = payload.get(key)
                    if isinstance(val, str) and old_seg in val:
                        payload[key] = val.replace(old_seg, new_seg)
                        dirty = True
                if dirty:
                    write_json(jf, payload)


def renumber_session_pages(
    *,
    session_base: Path,
    images: list[dict[str, Any]],
    sort_fn,
    save_fn,
    session_data: dict[str, Any],
    digits: int = 5,
    dry_run: bool = False,
) -> dict[str, Any]:
    """프로젝트의 모든 페이지를 현재 정렬 순서대로 00001..NNNNN(+원래 확장자)으로 리네이밍한다.

    반환: {"total": int, "renamed_pages": int, "moved_files": int, "quarantined_orphans": int, "sample": list}
    """
    ordered = sort_fn(list(images))
    if not ordered:
        return {"total": 0, "renamed_pages": 0, "moved_files": 0, "quarantined_orphans": 0, "sample": []}

    input_dir = session_base / "input"
    mapping: list[dict[str, Any]] = []
    for index, item in enumerate(ordered, start=1):
        old_id = str(item["id"])
        old_input = Path(item["input_path"])
        old_name = item.get("name") or old_input.name
        ext = old_input.suffix.lower() or Path(old_name).suffix.lower() or ".png"
        new_id = f"{index:0{digits}d}"
        new_name = f"{new_id}{ext}"
        new_input = old_input.with_name(new_name) if old_input.parent.resolve() == input_dir.resolve() else old_input
        mapping.append({
            "item": item,
            "old_id": old_id,
            "new_id": new_id,
            "old_name": old_name,
            "new_name": new_name,
            "old_input_path": old_input,
            "new_input_path": new_input,
        })

    renamed_pages = sum(1 for m in mapping if m["old_id"] != m["new_id"] or m["old_name"] != m["new_name"])
    if renamed_pages == 0:
        return {"total": len(ordered), "renamed_pages": 0, "moved_files": 0, "quarantined_orphans": 0, "sample": []}

    if dry_run:
        sample = [f"{m['old_name']} -> {m['new_name']}" for m in mapping if m["old_name"] != m["new_name"]][:8]
        return {"total": len(ordered), "renamed_pages": renamed_pages, "moved_files": 0, "quarantined_orphans": 0, "sample": sample}

    token = uuid.uuid4().hex[:8]
    old_to_new = {m["old_id"]: m["new_id"] for m in mapping}
    active_old_ids = set(old_to_new.keys())
    new_ids = set(old_to_new.values())
    stems_desc = sorted(active_old_ids, key=len, reverse=True)
    moved_files = 0
    quarantined = 0

    # 1) input/ 파일(및 심볼릭 링크) 리네이밍
    input_pairs = [(m["old_input_path"], m["new_input_path"]) for m in mapping]
    moved_files += _two_phase_rename(session_base, input_pairs, token)

    # 2) 접두어 기반 디렉토리들(work/json, work/masked, work/vis, work/sheets, output/final 등)
    for rel_dir in PREFIX_DIRS:
        folder = session_base / rel_dir
        if not folder.is_dir():
            continue
        pairs: list[tuple[Path, Path]] = []
        orphan_candidates: list[Path] = []
        entries = list(folder.iterdir())
        for entry in entries:
            matched = _match_prefix_stem(entry.name, stems_desc)
            if matched is not None:
                old_stem, rest = matched
                new_stem = old_to_new[old_stem]
                pairs.append((entry, folder / f"{new_stem}{rest}"))
            else:
                # 비활성 고아 파일이 새 ID 접두어와 겹치면 안전하게 대피시킨다(오염 방지).
                for nid in new_ids:
                    if entry.name.startswith(nid + "_") or entry.name.startswith(nid + "."):
                        orphan_candidates.append(entry)
                        break
        for orphan in orphan_candidates:
            if orphan.exists() or orphan.is_symlink():
                _move_to_orphan(session_base, orphan)
                quarantined += 1
        moved_files += _two_phase_rename(session_base, pairs, token)

    # 3) `{stem}.json` 디렉토리들(work/speakers, work/page_policy)
    for rel_dir in EXACT_JSON_DIRS:
        folder = session_base / rel_dir
        if not folder.is_dir():
            continue
        pairs = []
        for entry in list(folder.iterdir()):
            if entry.suffix != ".json":
                continue
            stem = entry.stem
            if stem in old_to_new:
                pairs.append((entry, folder / f"{old_to_new[stem]}.json"))
            elif stem in new_ids:
                _move_to_orphan(session_base, entry)
                quarantined += 1
        moved_files += _two_phase_rename(session_base, pairs, token)

    # 4) `{stem}/` 페이지별 서브디렉토리들(work/restore, work/image_generation)
    for rel_dir in PAGE_SUBDIRS:
        folder = session_base / rel_dir
        if not folder.is_dir():
            continue
        pairs = []
        for entry in list(folder.iterdir()):
            if not entry.is_dir():
                continue
            stem = entry.name
            if stem in old_to_new:
                pairs.append((entry, folder / old_to_new[stem]))
            elif stem in new_ids:
                _move_to_orphan(session_base, entry)
                quarantined += 1
        moved_files += _two_phase_rename(session_base, pairs, token)

    # 5) JSON 내부 경로/ID 필드 보정
    _patch_renamed_json_internals(session_base, mapping)

    # 6) project.json 갱신
    updated_images: list[dict[str, Any]] = []
    for m in mapping:
        item = dict(m["item"])
        item["id"] = m["new_id"]
        item["name"] = m["new_name"]
        item["input_path"] = str(m["new_input_path"])
        updated_images.append(item)
    session_data["images"] = updated_images
    save_fn(session_data)

    sample = [f"{m['old_name']} -> {m['new_name']}" for m in mapping if m["old_name"] != m["new_name"]][:8]
    return {
        "total": len(ordered),
        "renamed_pages": renamed_pages,
        "moved_files": moved_files,
        "quarantined_orphans": quarantined,
        "sample": sample,
    }
