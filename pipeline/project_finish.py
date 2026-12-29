"""프로젝트 "작업 완료": 다시 만들 수 있거나 보기만 하는 중간 이미지를 지워 용량을 줄인다. 내보내기와는 별개다.

- 지우는 것: `work/restore/{쪽}/preview.*`, `jobs/{작업}/`의 비교·요청 이미지.
- 남기는 것: AI 결과 조각(patches), 편집 상태, 마스크, 완성본, 입력. 결과 조각은 다시 만들려면 AI 비용이 들고 같은 그림이 나오지 않는다.
- 비교·요청 이미지라도 다음은 남긴다.
  - 확정 패치가 직접 가리키는 파일
  - 조각으로 저장된 적 없는 AI 결과(적용 직전에 실패한 작업의 crop_after). 이 파일이 유일한 결과다.
  - `scripts/sfx_draw.py`로 그린 쪽의 crop_before와 모델 원본. 받아 둔 그림으로 다시 합성할 때(--recompose) 읽는다.
  - 다시 만들 재료(지우기 결과나 조각 파일)가 없는 미리보기
"""
from __future__ import annotations

import filecmp
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from pipeline.image_store import find_image
from pipeline.manual_guidance import load_json

JOB_IMAGES = ("crop_before", "crop_after", "candidate_page", "gemini_image_request", "codex_request", "ai_erase_request")


@dataclass
class FinishPlan:
    remove: list[Path] = field(default_factory=list)
    kept: Counter = field(default_factory=Counter)

    def freed_bytes(self) -> int:
        """실제로 비는 용량. 다른 이름(조각)이 함께 쓰는 하드 링크는 지워도 용량이 줄지 않아 세지 않는다."""
        stats = [path.stat() for path in self.remove]
        names = Counter((stat.st_dev, stat.st_ino) for stat in stats)
        sizes = {(stat.st_dev, stat.st_ino): stat.st_size for stat in stats if stat.st_nlink == names[(stat.st_dev, stat.st_ino)]}
        return sum(sizes.values())

    def summary(self) -> dict[str, Any]:
        return {"files": len(self.remove), "bytes": self.freed_bytes(), "kept": dict(self.kept)}


def _patches(folder: Path) -> list[dict[str, Any]]:
    state = load_json(folder / "state.json", default={})
    patches = state.get("patches") if isinstance(state, dict) else None
    return [patch for patch in patches if isinstance(patch, dict)] if isinstance(patches, list) else []


def _referenced(folder: Path) -> list[Path | None]:
    """상태 JSON이 가리키는 실제 파일들. 적힌 파일이 없으면 None이 들어간다."""
    return [find_image(folder / str(patch[key])) for patch in _patches(folder) for key in ("patch_png", "mask_png") if patch.get(key)]


def _same_image(left: Path, right: Path) -> bool:
    if left.samefile(right):
        return True
    if left.suffix == right.suffix and left.stat().st_size == right.stat().st_size and filecmp.cmp(left, right, shallow=False):
        return True
    if left.suffix == right.suffix:
        return False
    a, b = cv2.imread(str(left), cv2.IMREAD_UNCHANGED), cv2.imread(str(right), cv2.IMREAD_UNCHANGED)
    return a is not None and b is not None and np.array_equal(a, b)


def _plan_page(plan: FinishPlan, base: Path, page: Path) -> None:
    edits = base / "work/final_edits" / page.name
    own = _referenced(page)
    in_use = {path.resolve() for path in [*own, *_referenced(edits)] if path is not None}
    preview = find_image(page / "preview")
    if preview is not None and not preview.is_symlink():
        rebuildable = not own or (None not in own and (base / "work/masked" / f"{page.name}_masked.jpg").is_file())
        if rebuildable:
            plan.remove.append(preview)
        else:
            plan.kept["preview_not_rebuildable"] += 1
    drawing = load_json(base / "work/json" / f"{page.name}_sfx.json", default={})
    draw_job = drawing.get("draw_job") if isinstance(drawing, dict) else None
    jobs = page / "jobs"
    for job in sorted(jobs.iterdir()) if jobs.is_dir() else []:
        if job.is_symlink() or not job.is_dir():
            continue
        # 예전에 그린 쪽은 모델 원본(crop_model)을 따로 두지 않아 crop_after가 그 역할을 한다(조각과 같은 파일이라 용량은 늘지 않는다)
        recompose_from = {"crop_before"} if find_image(job / "crop_model") else {"crop_before", "crop_after"}
        for name in JOB_IMAGES:
            path = find_image(job / name)
            if path is None or path.is_symlink():
                continue
            if path.resolve() in in_use:
                plan.kept["in_use"] += 1
            elif name in recompose_from and job.name == draw_job:
                plan.kept["recompose_source"] += 1
            elif name == "crop_after" and not any(
                copy is not None and _same_image(path, copy)
                for copy in (find_image(folder / "patches" / f"{job.name}_patch") for folder in (page, edits))
            ):
                plan.kept["only_result"] += 1
            else:
                plan.remove.append(path)


def plan_finish(base: Path) -> FinishPlan:
    """지울 파일을 고른다. 아무것도 바꾸지 않는다."""
    plan = FinishPlan()
    restore = base / "work/restore"
    for page in sorted(restore.iterdir()) if restore.is_dir() else []:
        if page.is_dir() and not page.is_symlink():
            _plan_page(plan, base, page)
    return plan


def finish_project(base: Path) -> dict[str, Any]:
    plan = plan_finish(base)
    summary = plan.summary()
    for path in plan.remove:
        path.unlink(missing_ok=True)
    return summary
