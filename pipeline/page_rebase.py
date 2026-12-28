"""AI 통번역 이미지를 페이지의 새 바탕(입력 이미지)으로 삼아 다시 분석·편집할 수 있게 한다.

통번역 이미지는 글자가 그림에 붙어 있어 편집기에서 고칠 수 없다. 그 이미지를 입력으로 놓으면 분석이 한글 대사를
영역으로 잡아 지우고, 같은 글을 편집할 수 있는 글자로 다시 입힌다. 효과음처럼 영역이 되지 않은 글자는 그림에 남는다.

이전 입력(심볼릭 링크 포함)과 분석·번역·최종 출력은 지우지 않고 work/page_rebase/{페이지}/{번호}/로 옮긴다.
파일 이름의 페이지 ID는 `@`로 바꿔 보관해, 순번을 정리한 뒤에도 새 ID로 되돌릴 수 있다.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from pipeline.manual_guidance import load_json, write_json
from pipeline.page_renumber import EXACT_JSON_DIRS, PREFIX_DIRS, _match_prefix_stem

BACKUP_DIR = "work/page_rebase"
MARK = "@"
# 처리 제외 같은 페이지 정책은 바탕이 바뀌어도 그대로 쓴다. 생성 결과 보관함(work/image_generation)도 옮기지 않는다.
MOVED_EXACT_DIRS = tuple(name for name in EXACT_JSON_DIRS if name != "work/page_policy")
MOVED_SUBDIRS = ("work/restore", "work/final_edits")


def _exists(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _page_files(base: Path, stem: str, stems: list[str]) -> list[tuple[Path, str]]:
    """페이지의 산출물과 보관 이름. `01`과 `01_p01_R`처럼 앞부분이 같은 페이지는 가장 긴 ID로 구분한다."""
    ordered = sorted({stem, *stems}, key=len, reverse=True)
    found: list[tuple[Path, str]] = []
    for folder in PREFIX_DIRS:
        directory = base / folder
        for path in sorted(directory.iterdir()) if directory.is_dir() else []:
            match = _match_prefix_stem(path.name, ordered)
            if match and match[0] == stem:
                found.append((path, f"{folder}/{MARK}{match[1]}"))
    for folder in MOVED_EXACT_DIRS:
        path = base / folder / f"{stem}.json"
        if _exists(path):
            found.append((path, f"{folder}/{MARK}.json"))
    for folder in MOVED_SUBDIRS:
        path = base / folder / stem
        if _exists(path):
            found.append((path, f"{folder}/{MARK}"))
    return found


def _move_all(moves: list[tuple[Path, Path]]) -> None:
    """모두 옮기거나, 도중에 실패하면 옮긴 것을 제자리로 돌려놓는다."""
    done: list[tuple[Path, Path]] = []
    try:
        for source, target in moves:
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(source, target)
            done.append((source, target))
    except OSError:
        for source, target in reversed(done):
            os.rename(target, source)
        raise


def backup_slots(base: Path, stem: str) -> list[Path]:
    folder = base / BACKUP_DIR / stem
    return sorted((path for path in folder.iterdir() if path.name.isdigit()), key=lambda path: int(path.name)) if folder.is_dir() else []


def rebase_on_final(*, base: Path, stem: str, stems: list[str], input_path: Path, final_path: Path, item: dict[str, Any]) -> Path:
    """최종 출력(통번역 이미지)을 새 입력으로 놓고 새 입력 경로를 돌려준다. 이전 상태는 보관함에 남는다."""
    if not final_path.is_file():
        raise FileNotFoundError(f"통번역 이미지를 찾을 수 없습니다: {final_path}")
    slots = backup_slots(base, stem)
    slot = base / BACKUP_DIR / stem / str(int(slots[-1].name) + 1 if slots else 1)
    slot.mkdir(parents=True)
    try:
        fresh = slot / f"new_input{final_path.suffix.lower()}"
        shutil.copy2(final_path, fresh)
        moves = [(path, slot / "files" / name) for path, name in _page_files(base, stem, stems)]
        input_dir = base / "input"
        owned = input_path.parent.resolve() == input_dir.resolve()
        if owned and _exists(input_path):
            moves.append((input_path, slot / "files/input" / f"{MARK}{input_path.suffix}"))
        write_json(slot / "item.json", {"item": item, "input_suffix": input_path.suffix if owned else ""})
        target = input_dir / f"{stem}{fresh.suffix}"
        moves.append((fresh, target))
        _move_all(moves)
    except BaseException:
        shutil.rmtree(slot, ignore_errors=True)
        raise
    return target


def restore_before_rebase(*, base: Path, stem: str, stems: list[str], input_path: Path) -> dict[str, Any]:
    """마지막 전환 전 상태로 되돌리고 그때의 페이지 항목을 돌려준다. 전환한 뒤의 작업은 after/에 보관한다."""
    slots = backup_slots(base, stem)
    if not slots:
        raise FileNotFoundError("전환 전 상태가 보관되어 있지 않습니다")
    slot = slots[-1]
    saved = load_json(slot / "item.json", default={})
    item = dict(saved["item"])
    files = slot / "files"
    kept = base / BACKUP_DIR / stem / f"after_{slot.name}"
    number = 1
    while kept.exists():
        number += 1
        kept = kept.with_name(f"after_{slot.name}_{number}")
    moves = [(path, kept / name) for path, name in _page_files(base, stem, stems)]
    if input_path.parent.resolve() == (base / "input").resolve() and _exists(input_path):
        moves.append((input_path, kept / "input" / f"{MARK}{input_path.suffix}"))
    for folder in (*PREFIX_DIRS, *MOVED_EXACT_DIRS, *MOVED_SUBDIRS, "input"):
        directory = files / folder
        for path in sorted(directory.iterdir()) if directory.is_dir() else []:
            moves.append((path, base / folder / f"{stem}{path.name.removeprefix(MARK)}"))
    _move_all(moves)
    if saved.get("input_suffix"):
        restored = base / "input" / f"{stem}{saved['input_suffix']}"
        item["input_path"] = str(restored)
        if item.get("id") != stem:  # 전환한 뒤 순번을 정리했으면 이름도 새 순번을 따른다
            item["name"] = restored.name
    if item.get("id") != stem:
        item["id"] = stem
        recovery_path = base / "work/json" / f"{stem}_export_recovery.json"
        recovery = load_json(recovery_path, default={})
        if isinstance(recovery, dict) and "final_path" in recovery:
            recovery["final_path"] = str(base / "output/final" / f"{stem}_final.jpg")
            write_json(recovery_path, recovery)
    shutil.rmtree(slot)
    return item
