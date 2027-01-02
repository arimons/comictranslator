#!/usr/bin/env python3
"""배경이 비치거나 회색·무늬가 있는 말풍선이 하얗게 칠해진 곳을 찾아, 원본 배경을 되살리고 글자 획만 메운다(이미지 모델 호출 없음).

앱은 말풍선을 흰색으로 지우므로 반투명 말풍선 뒤의 그림이나 회색 바탕이 사라진다. 원본을 그대로 되돌린 뒤 글자와 흰 테두리 자리만
둘레의 무늬로 채워 고정 조각으로 얹고, 그 위의 앱 글자에는 흰 외곽선을 둘러 읽히게 한다.

  python scripts/balloon_background.py <프로젝트 경로>            # 찾기와 견본(work/balloon_background/)
  python scripts/balloon_background.py <프로젝트 경로> --stage apply [--skip 00024:tg:13 …] [--only 00017:tg:4 …]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.background_restore import fill_dots_from_surroundings, image_file  # noqa: E402

TAG = "_ai-erase_balloonbg"
FAR_RATIO, LOST_RATIO = 0.06, 0.55  # 글자에서 떨어진 곳이 하얘진 비율, 전체에서 하얘진 비율(촘촘한 망점)


def region_mask(region: dict, shape: tuple[int, int]) -> np.ndarray:
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.array(region["polygon"], np.int32).reshape(-1, 1, 2)], 255)
    return mask


def whitened(original: np.ndarray, final: np.ndarray, area: np.ndarray) -> bool:
    """원본은 회색·무늬인데 완성본은 흰 곳이 넓은가. 글자 획 둘레는 원래 바뀌는 곳이라 따로 센다."""
    inner = cv2.erode(area, np.ones((9, 9), np.uint8)) > 0
    if inner.sum() < 600:
        return False
    lost = inner & (cv2.blur(original, (7, 7)) < 243) & (cv2.blur(final, (7, 7)) > 250)
    near = cv2.dilate((original < 110).astype(np.uint8), np.ones((15, 15), np.uint8)) > 0
    return (lost & ~near).sum() / inner.sum() > FAR_RATIO or lost.sum() / inner.sum() > LOST_RATIO


def letter_mask(gray: np.ndarray, area: np.ndarray, lines: list[list[int]], found: np.ndarray | None, page_long: int) -> np.ndarray:
    """말풍선 안의 글자 획과 둘레의 흰 테두리. 망점처럼 작은 점과 글줄 밖의 그림 선은 넣지 않는다."""
    room = np.zeros(gray.shape, np.uint8)
    pad = round(page_long / 250)
    for x, y, w, h in lines:
        room[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad * 3] = 255  # 오른쪽은 후리가나까지
    mask = np.zeros(gray.shape, np.uint8)
    if found is not None and found.shape == gray.shape:
        mask[found > 127] = 255
        room = np.maximum(room, cv2.dilate(mask, np.ones((pad * 2 + 1, pad * 2 + 1), np.uint8)))
    inner = cv2.erode(area, np.ones((pad * 2 + 1, pad * 2 + 1), np.uint8))
    count, labels, stats, centers = cv2.connectedComponentsWithStats((gray < 120).astype(np.uint8))
    small, large = page_long / 250, page_long / 22
    for index in range(1, count):
        _x, _y, w, h, size = stats[index]
        cx, cy = centers[index]
        if max(w, h) >= small and (max(w, h) < large or min(w, h) < small * 1.5) and size > small * 2 and room[int(cy), int(cx)]:
            mask[labels == index] = 255
        elif h > page_long / 60 and w <= small * 1.5 and size > w * h * 0.7 and inner[_y:_y + h, _x:_x + w].all():
            mask[labels == index] = 255  # 글줄 밖에 홀로 선 긴 줄표
    grow = max(5, round(page_long / 210)) | 1
    return cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1))) & area


def fill_letters(original: np.ndarray, letters: np.ndarray, area: np.ndarray) -> np.ndarray:
    """글자 자리를 말풍선 안의 무늬로만 채운다. 둘레가 흰 글자는 흰색으로 둔다."""
    filled = original.copy()
    filled[letters > 0] = 255
    gray = cv2.cvtColor(original, cv2.COLOR_BGR2GRAY)
    inside = cv2.erode(area, np.ones((9, 9), np.uint8))
    todo = np.zeros_like(letters)
    count, labels, stats, _centers = cv2.connectedComponentsWithStats(letters)
    for index in range(1, count):
        x, y, w, h, _size = stats[index]
        x0, y0, x1, y1 = max(0, x - 12), max(0, y - 12), x + w + 12, y + h + 12
        part = (labels[y0:y1, x0:x1] == index).astype(np.uint8)
        ring = (cv2.dilate(part, np.ones((21, 21), np.uint8)) > 0) & (letters[y0:y1, x0:x1] == 0) & (inside[y0:y1, x0:x1] > 0)
        if ring.any() and (gray[y0:y1, x0:x1][ring] > 238).mean() < 0.93:
            todo[y0:y1, x0:x1][part > 0] = 255
    if not todo.any():
        return filled
    # 말풍선 테두리와 바깥 그림을 베껴 오지 않도록 바깥도 모르는 곳으로 둔다
    x, y, w, h = cv2.boundingRect(area)
    crop, unknown = filled[y:y + h, x:x + w].copy(), letters[y:y + h, x:x + w].copy()
    unknown[inside[y:y + h, x:x + w] == 0] = 255
    fill_dots_from_surroundings(crop, unknown)
    spot = todo[y:y + h, x:x + w] > 0
    filled[y:y + h, x:x + w][spot] = crop[spot]
    return filled


def load_page(folder: Path, image_id: str) -> dict | None:
    source = next((folder / "input").glob(f"{image_id}.*"), None)
    final = folder / f"output/final/{image_id}_final.jpg"
    if source is None or not final.exists():
        return None
    original, done = cv2.imread(str(source)), cv2.imread(str(final))
    if original is None or done is None or original.shape != done.shape:
        return None
    base = folder / f"work/restore/{image_id}"
    drawn = np.zeros(original.shape[:2], np.uint8)
    state = base / "state.json"
    for patch in json.loads(state.read_text(encoding="utf-8")).get("patches", []) if state.exists() else []:
        if TAG in str(patch.get("job_id")) or patch.get("enabled") is False:
            continue
        mask = cv2.imread(str(base / patch["mask_png"]), cv2.IMREAD_GRAYSCALE)
        x, y, w, h = patch["rect"]
        if mask is None or mask.shape != (h, w):
            continue
        if "sitemark" in str(patch.get("job_id")):  # 사이트 글자를 걷어 낸 그림을 바탕으로 쓴다
            pixels = cv2.imread(str(image_file(base / patch["patch_png"])))
            original[y:y + h, x:x + w][mask > 127] = pixels[mask > 127]
        elif patch.get("redraw_text"):
            drawn[y:y + h, x:x + w] = np.maximum(drawn[y:y + h, x:x + w], mask)
    # 효과음 자리는 그린 그림이 원문보다 작을 수 있어, 상자째로 빼지 않으면 일본어 획이 돌아온다
    for name in ("sfx", "sfx_left"):
        path = folder / f"work/json/{image_id}_{name}.json"
        listed = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        for item in (listed.get("items") or []) + (listed.get("from_dialogue") or []):
            x, y, w, h = item["rect"]
            if item.get("korean"):
                pad = round(max(original.shape[:2]) / 150)
                drawn[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad] = 255
    regions = json.loads((folder / f"work/json/{image_id}_regions.json").read_text(encoding="utf-8"))["regions"]
    return {"original": original, "final": done, "drawn": drawn, "regions": regions}


def text_lines(folder: Path, image_id: str) -> list[list[int]]:
    for name in ("text_groups_effective", "text_groups"):
        path = folder / f"work/json/{image_id}_{name}.json"
        if path.exists():
            groups = json.loads(path.read_text(encoding="utf-8"))
            groups = groups.get("groups", []) if isinstance(groups, dict) else groups
            lines = [line.get("bbox") for group in groups for line in (group.get("lines") or [{"bbox": group.get("bounding_rect")}])]
            if lines := [[int(v) for v in rect] for rect in lines if isinstance(rect, list) and len(rect) == 4]:
                return lines
    return []


def restore_page(folder: Path, image_id: str, only: set[str] | None = None) -> list[dict]:
    """하얗게 칠해진 말풍선마다 되살린 그림과 마스크를 돌려준다(저장하지 않음)."""
    page = load_page(folder, image_id)
    if page is None:
        return []
    original, shape = page["original"], page["original"].shape[:2]
    gray, done = (cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) for image in (original, page["final"]))
    balloons = [region for region in page["regions"] if region.get("type") != "unboxed" and region.get("polygon")]
    found = cv2.imread(str(folder / f"work/ctd_mask/{image_id}_ctd_seg.png"), cv2.IMREAD_GRAYSCALE)
    lines, results = None, []
    for region in balloons:
        area = region_mask(region, shape)
        if (only is not None and region["region_ref"] not in only) or (only is None and not whitened(gray, done, area)):
            continue
        lines = text_lines(folder, image_id) if lines is None else lines
        # 한 말풍선을 둘로 나눈 경계에는 흰 틈이 남는다. 가까이에서 하얗게 바뀐 곳까지 넓힌다
        wide = cv2.dilate(area, np.ones((41, 41), np.uint8))
        wide[(done < 245) | (gray > 245)] = 0
        area = np.maximum(cv2.dilate(area, np.ones((5, 5), np.uint8)), cv2.morphologyEx(wide, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8)))
        for other in balloons:
            if other is not region:
                area[region_mask(other, shape) > 0] = 0
        letters = letter_mask(gray, area, lines, found, max(shape))
        filled = fill_letters(original, letters, area)
        area[page["drawn"] > 127] = 0  # 먼저 그려 얹은 효과음은 가리지 않는다
        results.append({"image_id": image_id, "region_ref": region["region_ref"], "rect": list(cv2.boundingRect(area)), "filled": filled, "mask": area,
                        "original": original, "final": page["final"]})
    return results


def sheet_cell(item: dict, size: tuple[int, int] = (230, 300)) -> np.ndarray:
    x, y, w, h = item["rect"]
    shown = item["final"].copy()
    shown[item["mask"] > 0] = item["filled"][item["mask"] > 0]
    cell = np.full((size[1] + 22, size[0] * 3, 3), 235, np.uint8)
    scale = min((size[0] - 6) / w, size[1] / h)
    for index, image in enumerate((item["original"], item["final"], shown)):
        crop = cv2.resize(image[y:y + h, x:x + w], (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        cell[20:20 + crop.shape[0], index * size[0]:index * size[0] + crop.shape[1]] = crop
    cv2.putText(cell, f"{item['image_id']} {item['region_ref']}", (2, 14), 0, 0.45, (0, 0, 255), 1)
    return cell


def find_page(job: tuple[str, str]) -> tuple[list[dict], list[np.ndarray]]:
    items = restore_page(Path(job[0]), job[1])
    return [{key: item[key] for key in ("image_id", "region_ref", "rect")} for item in items], [sheet_cell(item) for item in items]


def apply_page(comic_app, folder: Path, image_id: str, refs: set[str]) -> str:
    from pipeline.region_refs import legacy_digest

    record = comic_app._restore_record(folder.name, image_id)
    base = Path(record["restore_dir"])
    (base / "patches").mkdir(parents=True, exist_ok=True)
    job_id, patches = f"{dt.datetime.now():%Y%m%d_%H%M%S}{TAG}", []
    for index, item in enumerate(restore_page(folder, image_id, refs), 1):
        x, y, w, h = item["rect"]
        if not w or not h:
            continue
        names = [f"patches/{job_id}_{index}_{kind}.png" for kind in ("patch", "mask")]
        cv2.imwrite(str(base / names[0]), item["filled"][y:y + h, x:x + w])
        cv2.imwrite(str(base / names[1]), item["mask"][y:y + h, x:x + w])
        patches.append({
            "id": f"{job_id}_{index}", "job_id": job_id, "engine": comic_app.AI_ERASE_ENGINE, "fixed": True, "rect": item["rect"], "region_rect": item["rect"],
            "pending_sfx_rects": [item["rect"]], "patch_png": names[0], "mask_png": names[1], "source": "original", "usage": {}, "timing": {"total_sec": 0},
            "params": {"engine": comic_app.AI_ERASE_ENGINE, "model": "local", "quality": "-"}, "accepted_at": dt.datetime.now().isoformat(timespec="seconds"),
        })
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        state["patches"] = [patch for patch in state.get("patches", []) if TAG not in str(patch.get("job_id"))] + patches
        comic_app.write_json(record["restore_state_json"], state)
    # 바탕이 비치므로 글자에 흰 외곽선을 두른다. 이미 사람이 정한 외곽선은 그대로 둔다
    clusters = json.loads((folder / f"work/json/{image_id}_integrated.json").read_text(encoding="utf-8"))["clusters"]
    saved = comic_app.load_json(record["overlay_guidance_json"], default={}).get("regions_by_ref") or {}
    outline = {"stroke_color": "#FFFFFF", "stroke_width": max(3, round(max(cv2.imread(str(record["input_path"])).shape[:2]) / 350))}
    styles = {}
    for ref in refs:
        parts = [c.get("source_segment_index") for c in clusters if c.get("source_region_ref") == ref]
        for key in [ref] if len(parts) < 2 else [f"{ref}#{part}" for part in parts]:
            if "stroke_color" not in (saved.get(key) or {}):
                styles[key] = outline
    if styles:
        comic_app.store_overlay_guidance(record, {"key_scheme": comic_app.REGION_REF_SCHEME, "regions": {}, "legacy_digest": legacy_digest({}), "regions_by_ref": styles}, replace=False)
    comic_app.write_restore_preview(record)
    return str(comic_app.rerender_final_after_restore(record))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path)
    parser.add_argument("--stage", choices=("find", "apply"), default="find")
    parser.add_argument("--only", nargs="*", help="쪽:영역. 찾기 결과 대신 이것만 처리한다")
    parser.add_argument("--skip", nargs="*", default=[], help="뺄 쪽:영역")
    args = parser.parse_args()
    folder = args.project.expanduser().resolve()
    out = folder / "work/balloon_background"
    out.mkdir(parents=True, exist_ok=True)
    if args.stage == "find":
        ids = [path.name.removesuffix("_regions.json") for path in sorted((folder / "work/json").glob("*_regions.json"))]
        with ProcessPoolExecutor(4) as pool:
            results = list(pool.map(find_page, [(str(folder), image_id) for image_id in ids]))
        found, cells = [item for items, _cells in results for item in items], [cell for _items, page in results for cell in page]
        (out / "found.json").write_text(json.dumps(found, ensure_ascii=False, indent=2), encoding="utf-8")
        for start in range(0, len(cells), 18):
            group = cells[start:start + 18]
            group += [np.full_like(group[0], 255)] * (-len(group) % 3)
            cv2.imwrite(str(out / f"sample_{start // 18 + 1}.jpg"), np.vstack([np.hstack(group[i:i + 3]) for i in range(0, len(group), 3)]))
        print(f"{len(found)}곳 {len({item['image_id'] for item in found})}쪽:", *(f"{item['image_id']}:{item['region_ref']}" for item in found))
        return
    import app as comic_app

    chosen = args.only or [f"{item['image_id']}:{item['region_ref']}" for item in json.loads((out / "found.json").read_text(encoding="utf-8"))]
    pages: dict[str, set[str]] = {}
    for key in chosen:
        if key not in args.skip:
            pages.setdefault(key.split(":", 1)[0], set()).add(key.split(":", 1)[1])
    for image_id, refs in sorted(pages.items()):
        print(image_id, sorted(refs), apply_page(comic_app, folder, image_id, refs), flush=True)


if __name__ == "__main__":
    main()
