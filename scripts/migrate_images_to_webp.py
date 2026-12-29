#!/usr/bin/env python3
"""예전 프로젝트의 PNG 중간 이미지(AI 결과 조각, jobs 이미지, 미리보기)를 무손실 WebP로 바꾼다.

기본은 dry-run이다. 아무것도 바꾸지 않고 종류별 표본을 메모리에서 변환해 예상 절감량을 출력한다. 실제 변환은 --apply.

쪽 하나씩 다음 순서로 바꾼다. 어느 단계에서 끊겨도 다시 실행하면 이어진다(PNG는 맨 마지막에 지운다).
  1. 임시 파일로 저장  2. 다시 읽어 픽셀이 PNG와 완전히 같은지 비교  3. .webp 이름으로 교체
  4. state.json의 파일 이름 갱신  5. PNG 삭제
같은 내용의 파일(crop_after와 조각 등)은 하드 링크로 한 번만 저장한다. 파일 시각은 PNG의 것을 물려받아 정렬과 새로움 비교가 바뀌지 않는다.

건너뛰는 것: 심볼릭 링크, 최근 24시간 안에 파일이 바뀐 프로젝트, 앱이 처리 중인 프로젝트, 마스크, 모델에 보낼 때 다시 읽는 style_*.png,
WebP로 바꿔도 작아지지 않는 파일.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.image_store import write_webp  # noqa: E402
from pipeline.manual_guidance import write_json  # noqa: E402
from pipeline.paths import PROJECTS_DIR  # noqa: E402

RECENT_SEC = 24 * 3600
TEMP_MARK = ".to-webp.tmp"
KINDS = {"preview": "복원 미리보기", "patch": "AI 결과 조각", "job": "jobs 이미지"}
SAMPLES_PER_KIND = 40


def page_dirs(project: Path) -> list[Path]:
    """state.json·patches·jobs·preview가 있는 쪽 폴더. 바탕 전환 보관본(work/page_rebase)과 고아 보관본 안의 것도 포함한다."""
    found = []
    for folder, names, _files in os.walk(project / "work"):
        path = Path(folder)
        if path.name in {"restore", "final_edits"} and path.parent.name == "work":
            found += [path / name for name in sorted(names) if not (path / name).is_symlink()]
            names.clear()
    return found


def targets(page: Path) -> list[tuple[str, Path]]:
    """바꿀 PNG와 종류."""
    found = [("preview", page / "preview.png"), *(("patch", path) for path in sorted((page / "patches").glob("*_patch.png")))]
    for path in sorted((page / "jobs").glob("*/*.png")):
        if "mask" not in path.name and not path.name.startswith("style_") and not path.parent.is_symlink():
            found.append(("job", path))
    return [(kind, path) for kind, path in found if path.is_file() and not path.is_symlink()]


def last_change(project: Path) -> float:
    latest = 0.0
    for folder, _names, files in os.walk(project):
        for name in files:
            if not name.endswith(TEMP_MARK):
                latest = max(latest, os.lstat(os.path.join(folder, name)).st_mtime)
    return latest


def busy_reason(server: str, project_id: str) -> str:
    """앱이 이 프로젝트를 처리 중이면 이유. 앱이 꺼져 있으면 처리 중이 아니다. 답을 이해하지 못하면 안전하게 멈춘다."""
    if not server:
        return ""
    try:
        with urllib.request.urlopen(f"{server}/api/session/{urllib.parse.quote(project_id)}/running", timeout=10) as response:
            state = json.load(response)
    except urllib.error.HTTPError as exc:
        return f"앱 상태 확인 실패(HTTP {exc.code})"
    except urllib.error.URLError as exc:
        return "" if isinstance(exc.reason, ConnectionRefusedError) else f"앱 상태 확인 실패({exc.reason})"
    except (OSError, ValueError) as exc:
        return f"앱 상태 확인 실패({exc})"
    if "hydrating" not in state:
        return "앱이 예전 코드로 돌고 있어 처리 중인지 알 수 없음(재시작 필요)"
    return "앱이 처리 중" if state["pages"] or state["restore_jobs"] or state["hydrating"] else ""


def same_pixels(png: Path, webp: Path) -> bool:
    """앱이 읽는 방식(OpenCV)과 알파를 포함한 원래 값(Pillow) 모두 같아야 한다."""
    with Image.open(png) as a, Image.open(webp) as b:
        if a.size != b.size or not np.array_equal(np.asarray(a.convert("RGBA")), np.asarray(b.convert("RGBA"))):
            return False
    left, right = cv2.imread(str(png), cv2.IMREAD_COLOR), cv2.imread(str(webp), cv2.IMREAD_COLOR)
    return left is not None and right is not None and np.array_equal(left, right)


def encode(job: tuple[str, str]) -> tuple[str, str]:
    """PNG 하나를 임시 WebP로 만들고 검증한다. 결과: ok | bigger | unsupported | mismatch | error."""
    source, temporary = Path(job[0]), Path(job[1])
    try:
        with Image.open(source) as image:
            if not write_webp(image, temporary):
                return job[0], "unsupported"
        if not same_pixels(source, temporary):
            temporary.unlink()
            return job[0], "mismatch"
        if temporary.stat().st_size >= source.stat().st_size:
            temporary.unlink()
            return job[0], "bigger"
        return job[0], "ok"
    except (OSError, ValueError) as exc:
        temporary.unlink(missing_ok=True)
        return job[0], f"error: {exc}"


def signature(path: Path) -> tuple[int, int, int]:
    stat = path.stat()
    return stat.st_ino, stat.st_size, stat.st_mtime_ns


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def groups_of_same_content(paths: list[Path]) -> list[list[Path]]:
    by_size: dict[int, list[Path]] = defaultdict(list)
    for path in paths:
        by_size[path.stat().st_size].append(path)
    groups: dict[object, list[Path]] = defaultdict(list)
    for size, same in by_size.items():
        for path in same:
            groups[(size, digest(path)) if len(same) > 1 else path].append(path)
    return list(groups.values())


def update_state(page: Path, renamed: set[str]) -> None:
    """state.json의 patch_png 이름을 바꾼다. renamed는 쪽 폴더 기준 상대 경로(.png)."""
    path = page / "state.json"
    if not path.is_file() or path.is_symlink():
        return
    stat = path.stat()
    state = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for patch in state.get("patches", []) if isinstance(state, dict) else []:
        name = patch.get("patch_png") if isinstance(patch, dict) else None
        if isinstance(name, str) and name in renamed:
            patch["patch_png"] = name.removesuffix(".png") + ".webp"
            changed = True
    if changed:
        write_json(path, state)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def convert_page(page: Path, pool: ProcessPoolExecutor, still_free) -> dict:
    """쪽 하나를 바꾼다. still_free()가 거짓이면(앱이 처리 시작) 이름을 바꾸기 전에 멈춘다."""
    result = {"converted": 0, "saved": 0, "skipped": [], "stopped": False}
    for leftover in page.rglob(f".*{TEMP_MARK}"):
        leftover.unlink()
    pending, ready = [], []  # ready: 지난 실행이 이름까지 바꾸고 끊긴 것
    for _kind, png in targets(page):
        webp = png.with_suffix(".webp")
        if not webp.exists():
            pending.append(png)
        elif same_pixels(png, webp):
            ready.append(png)
        else:
            result["skipped"].append((str(png), "같은 이름의 WebP와 내용이 다름"))
    before = {png: signature(png) for png in [*pending, *ready]}
    size_before = sum({(sig[0]): sig[1] for sig in before.values()}.values())
    groups = groups_of_same_content(pending)
    temporary = {group[0]: group[0].with_name(f".{group[0].stem}{TEMP_MARK}") for group in groups}
    outcome = dict(pool.map(encode, [(str(png), str(temp)) for png, temp in temporary.items()]))
    try:
        if not still_free() or any(signature(png) != sig for png, sig in before.items() if png.exists()) or not all(png.exists() for png in before):
            result["stopped"] = True
            return result
        done = list(ready)
        for group in groups:
            status = outcome[str(group[0])]
            if status != "ok":
                result["skipped"] += [(str(png), status) for png in group]
                continue
            newest = max(png.stat().st_mtime_ns for png in group)
            os.utime(temporary[group[0]], ns=(newest, newest))
            for png in group[1:]:
                link = png.with_name(f".{png.stem}{TEMP_MARK}")
                os.link(temporary[group[0]], link)
                os.replace(link, png.with_suffix(".webp"))
            os.replace(temporary[group[0]], group[0].with_suffix(".webp"))
            done += group
        update_state(page, {png.relative_to(page).as_posix() for png in done})
        for png in done:
            png.unlink()
        after = {}
        for png in done:
            stat = png.with_suffix(".webp").stat()
            after[stat.st_ino] = stat.st_size
        kept = sum({before[png][0]: before[png][1] for png in before if png.exists()}.values())
        result.update(converted=len(done), saved=size_before - kept - sum(after.values()))
        return result
    finally:
        for temp in temporary.values():
            temp.unlink(missing_ok=True)


def sample_ratio(path: str) -> tuple[int, int]:
    source = Path(path)
    buffer = io.BytesIO()
    with Image.open(source) as image:
        ok = write_webp(image, buffer)
    size = source.stat().st_size
    return size, min(size, len(buffer.getvalue())) if ok else size


def select(root: Path, only: list[str], server: str, include_recent: bool = False) -> tuple[list[Path], list[tuple[str, str]]]:
    chosen, skipped = [], []
    for project in sorted(root.iterdir()):
        if only and project.name not in only:
            continue
        if project.is_symlink():
            skipped.append((project.name, "심볼릭 링크"))
        elif not project.is_dir() or not any((project / name).is_file() for name in ("project.json", "session.json")):
            continue
        elif not include_recent and (age := time.time() - last_change(project)) < RECENT_SEC:
            skipped.append((project.name, f"최근 24시간 안에 바뀜({age / 3600:.1f}시간 전)"))
        elif reason := busy_reason(server, project.name):
            skipped.append((project.name, reason))
        else:
            chosen.append(project)
    return chosen, skipped


def dry_run(projects: list[Path], pool: ProcessPoolExecutor) -> None:
    files: dict[str, list[Path]] = defaultdict(list)
    per_project: dict[str, dict[str, int]] = {}
    duplicate: dict[str, int] = defaultdict(int)
    for project in projects:
        sizes: dict[str, int] = defaultdict(int)
        for page in page_dirs(project):
            kinds = {path: kind for kind, path in targets(page)}
            for group in groups_of_same_content(list(kinds)):
                group.sort(key=lambda path: kinds[path] != "patch")  # 조각을 원본으로, 나머지를 중복으로 센다
                files[kinds[group[0]]].append(group[0])
                sizes[kinds[group[0]]] += group[0].stat().st_size
                extra = sum(path.stat().st_size for path in group[1:])
                sizes["duplicate"] += extra
                duplicate["files"] += len(group) - 1
        per_project[project.name] = sizes
    picker = random.Random(0)
    ratio: dict[str, float] = {}
    for kind, paths in files.items():
        picked = picker.sample(paths, min(SAMPLES_PER_KIND, len(paths)))
        results = list(pool.map(sample_ratio, map(str, picked)))
        ratio[kind] = sum(new for _old, new in results) / max(1, sum(old for old, _new in results))
    print(f"\n{'종류':<14}{'파일':>7}{'지금':>10}{'변환 뒤(예상)':>14}{'비율':>7}")
    now = later = 0.0
    for kind in KINDS:
        size = sum(sizes[kind] for sizes in per_project.values())
        now, later = now + size, later + size * ratio.get(kind, 1)
        print(f"{KINDS[kind]:<14}{len(files[kind]):>7}{size / 1e9:>9.2f}G{size * ratio.get(kind, 1) / 1e9:>13.2f}G{ratio.get(kind, 1):>7.0%}")
    same = sum(sizes["duplicate"] for sizes in per_project.values())
    print(f"{'같은 내용 중복':<14}{duplicate['files']:>7}{same / 1e9:>9.2f}G{0:>13.2f}G{'0%':>7}")
    print(f"{'합계':<14}{sum(map(len, files.values())) + duplicate['files']:>7}{(now + same) / 1e9:>9.2f}G{later / 1e9:>13.2f}G")
    print(f"\n예상 절감량 {(now + same - later) / 1e9:.2f}GB (종류마다 최대 {SAMPLES_PER_KIND}장을 실제로 변환해 본 비율로 계산)")
    print("\n프로젝트별 예상 절감량")
    for name, sizes in per_project.items():
        saved = sizes["duplicate"] + sum(sizes[kind] * (1 - ratio.get(kind, 1)) for kind in KINDS)
        if saved:
            print(f"  {name:<34}{saved / 1e6:>8.0f}MB")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="실제로 바꾼다")
    parser.add_argument("--project", nargs="*", default=[], help="이 프로젝트 ID만")
    parser.add_argument("--include-recent", action="store_true", help="최근 24시간 안에 바뀐 프로젝트도 넣는다. 작업 중이 아닐 때만 쓴다")
    parser.add_argument("--root", type=Path, default=PROJECTS_DIR, help="프로젝트 폴더들이 있는 곳")
    parser.add_argument("--server", default="http://127.0.0.1:7873", help="처리 중인지 물어볼 앱 주소. 앱과 무관한 복사본이면 빈 문자열")
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    args = parser.parse_args()

    projects, skipped = select(args.root, args.project, args.server, args.include_recent)
    print(f"{'변환' if args.apply else 'dry-run(바꾸지 않음)'}: 대상 프로젝트 {len(projects)}개, 건너뜀 {len(skipped)}개")
    for name, reason in skipped:
        print(f"  건너뜀 {name}: {reason}")
    failed = 0
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        if not args.apply:
            dry_run(projects, pool)
            return 0
        total = 0
        for project in projects:
            converted = saved = 0
            for page in page_dirs(project):
                result = convert_page(page, pool, lambda name=project.name: not busy_reason(args.server, name))
                converted, saved = converted + result["converted"], saved + result["saved"]
                for path, reason in result["skipped"]:
                    failed += reason not in {"bigger", "unsupported"}
                    print(f"  PNG로 둠 {Path(path).relative_to(project)}: {reason}", flush=True)
                if result["stopped"]:
                    print(f"  {project.name}: 앱이 쓰기 시작해 나머지 쪽은 건너뜁니다. 나중에 다시 실행하세요.", flush=True)
                    failed += 1
                    break
            total += saved
            print(f"{project.name}: {converted}개 변환, {saved / 1e6:.0f}MB 줄임", flush=True)
        print(f"합계 {total / 1e9:.2f}GB 줄임, 확인이 필요한 항목 {failed}개")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
