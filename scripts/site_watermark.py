#!/usr/bin/env python3
"""수집 사이트가 모든 쪽의 같은 자리에 찍은 반투명 색 글자(DL-Raw.Se 등)를 걷어 내고 밑그림을 되살린다.

덮어 지우지 않는다. 찍힌 그림 = 밑그림 × (1 - 투명도) + 글자색 × 투명도 이므로, 여러 쪽에서 글자 모양과 투명도를 재어 거꾸로 푼다.
그래서 선이나 무늬 위에 찍힌 글자도 밑그림이 그대로 나온다. 이미지 생성과 모델 호출은 없다.

단계(--stage):
  clean  가져오기 전에 그림 폴더에 쓴다. 글자를 걷어 낸 사본 폴더를 만들고, 그 폴더를 가져오면 아래 두 단계가 필요 없다.
  find   흑백 쪽들에서 같은 자리에 되풀이되는 색 글자를 찾아 work/site_watermark/marks.npz에 저장하고 견본 sample_<번호>.png를 만든다.
  apply  견본을 확인한 뒤 실행한다. 글자가 있는 쪽마다 그 자리만 작은 패치로 얹는다. 원본 파일은 바꾸지 않는다.
색이 없는 글자, 쪽마다 자리가 다른 글자, 불투명한 글자는 찾지 않는다(책 본래의 저작권 표시나 쪽 번호는 대상이 아니다).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.region_refs import legacy_digest  # noqa: E402
from scripts.running_title import page_files  # noqa: E402

MIN_PAGES = 8
TINT = 15  # 회색에서 이만큼 벗어나면 색이 있는 화소
ALIKE = 0.85  # 쪽의 색 무늬가 견본과 이만큼 닮아야 글자가 있는 쪽으로 본다
MARK_TAG = "_ai-erase_sitemark"


def tint_of(image: np.ndarray) -> np.ndarray:
    values = image.astype(np.int16)
    return (values.max(2) - values.min(2)).astype(np.float32)


def find_marks(pages: list[np.ndarray]) -> list[dict]:
    """크기가 같은 쪽들에서 되풀이되는 색 글자마다 {"rect", "tint", "alpha"(화소별 투명도), "color"}를 구한다."""
    if len(pages) < MIN_PAGES:
        return []
    height, width = pages[0].shape[:2]
    counts = np.zeros((height, width), np.int32)
    gray_pages = []
    for page in pages:
        tint = tint_of(page)
        if (tint > TINT).mean() < 0.02:  # 컬러 쪽은 글자와 그림 색을 가를 수 없어 찾을 때는 뺀다
            counts += tint > TINT
            gray_pages.append(page)
    common = (counts >= max(MIN_PAGES, len(gray_pages) * 0.15)).astype(np.uint8)
    total, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(common, np.ones((9, 25), np.uint8)))
    order = sorted(range(1, total), key=lambda n: -stats[n][4])[:4]
    return [mark for mark in (measure_mark(gray_pages, common, stats[n][:4]) for n in order) if mark]


def measure_mark(gray_pages: list[np.ndarray], common: np.ndarray, box: np.ndarray) -> dict | None:
    height, width = common.shape
    x, y, w, h = (int(v) for v in box)
    pad = 6
    x0, y0, x1, y1 = max(0, x - pad), max(0, y - pad), min(width, x + w + pad), min(height, y + h + pad)
    if w < 40 or h < 12:
        return None
    crops = np.stack([page[y0:y1, x0:x1] for page in gray_pages]).astype(np.float32)
    tints = crops.max(3) - crops.min(3)
    shape = np.median(tints[(tints > TINT).mean((1, 2)) > 0.5 * common[y0:y1, x0:x1].mean()], axis=0)
    marked = np.array([alike(tint, shape) >= ALIKE for tint in tints])
    if marked.sum() < MIN_PAGES:
        return None
    crops = crops[marked]
    core, near = shape >= np.percentile(shape[shape > TINT], 50), cv2.dilate((shape > 4).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    line = fit_opacity(crops, shape, core, near)
    if line is None:
        return None
    opacity, color = line
    # 흰 바탕 쪽에서 화소마다 얼마나 진하게 찍혔는지 잰다(글자 가장자리는 옅다)
    edge = np.concatenate([crops[:, :3].reshape(len(crops), -1), crops[:, -3:].reshape(len(crops), -1)], 1)
    white = crops[(edge.min(1) > 245) & (crops.min((1, 2, 3)) > 255 - (255 - color.min()) * opacity - 20)]
    rect = [int(x0), int(y0), int(x1 - x0), int(y1 - y0)]
    shaded = fit_each_pixel(crops, shape)
    if len(white) >= 3:
        plain = np.median(white, axis=0)
    elif shaded:  # 그림자나 테두리가 있어 한 가지 색이 아닌 글자
        return {"rect": rect, "tint": shape, **shaded}
    else:
        # 칸 선이 늘 글자를 가로질러 통째로 흰 쪽이 없는 책. 화소마다 흰 바탕에 찍힌 쪽의 값을 모은다
        plain = np.percentile(crops, 97, axis=0)
        if (plain[~near].min(-1) > 248).mean() < 0.95:
            return None
        plain[~near] = 254
    darkest = int(np.argmin(color))
    alpha = np.clip((254 - plain[..., darkest]) / (254 - color[darkest]), 0, opacity * 1.05)
    alpha[alpha < 0.012] = 0
    if shaded:  # 검은 바탕에 찍혔을 때의 색이 한 가지 색으로 본 것과 크게 다르면 화소별로 구한 쪽을 쓴다
        gap = np.abs(shaded["alpha"][..., None] * shaded["color"] - alpha[..., None] * color).max(2)
        if gap[shaded["alpha"] > 0.1].mean() > 15:
            return {"rect": rect, "tint": shape, **shaded}
    return {"rect": rect, "tint": shape, "alpha": alpha.astype(np.float32), "color": color.astype(np.float32)}


def alike(tint: np.ndarray, shape: np.ndarray) -> float:
    if tint.std() < 1e-3 or shape.std() < 1e-3:
        return 0.0
    return float(np.corrcoef(tint.ravel(), shape.ravel())[0, 1])


def fit_opacity(crops: np.ndarray, shape: np.ndarray, core: np.ndarray, near: np.ndarray) -> tuple[float, np.ndarray] | None:
    """글자 안 밝기와 바로 바깥 바탕 밝기를 짝지어 (투명도, 글자색)을 맞춘다. 어두운 바탕이 섞여 있어야 가를 수 있다."""
    count, labels = cv2.connectedComponents((shape > TINT).astype(np.uint8))
    pairs = []
    for label in range(1, count):
        letter = labels == label
        ring = (cv2.dilate(letter.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0) & ~near
        if (letter & core).sum() < 15 or ring.sum() < 20:
            continue
        for crop in crops:
            around = crop[ring]
            if around.std(0).max() < 14:
                pairs.append([around.mean(), *crop[letter & core].mean(0)])
    if len(pairs) < 12:
        return None
    data = np.array(pairs)
    if data[:, 0].max() - data[:, 0].min() < 60:
        return None
    slopes, offsets = zip(*(np.polyfit(data[:, 0], data[:, channel], 1) for channel in (1, 2, 3)))
    opacity = 1 - float(np.mean(slopes))
    if not 0.05 < opacity < 0.8:
        return None
    return opacity, np.clip(np.array(offsets) / opacity, 0, 255)


def fit_each_pixel(crops: np.ndarray, shape: np.ndarray) -> dict | None:
    """글자색이 여러 가지일 때 화소마다 투명도와 색을 따로 구한다. 세로 띠마다 바탕이 고른 쪽만 모아 밝기 변화를 맞춘다."""
    height, width = shape.shape
    reach = cv2.dilate((shape > 4).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
    alpha, color = np.zeros((height, width), np.float32), np.zeros((height, width, 3), np.float32)
    for left in range(0, width, 8):
        near = slice(max(0, left - 10), min(width, left + 18))
        around = ~reach[:, near]
        if not reach[:, left:left + 8].any():
            continue
        outside = crops[:, :, near][:, around]
        if outside.shape[1] < 40:
            return None
        flat = outside.std(1).max(1) < 10
        ground = outside[flat].mean((1, 2))
        dark, bright = ground < 60, ground > 235
        if dark.sum() < 3 or bright.sum() < 3:
            return None
        part = crops[flat][:, :, left:left + 8]
        low, high = np.median(part[dark], 0), np.median(part[bright], 0)
        ground_low, ground_high = np.median(ground[dark]), np.median(ground[bright])
        slope = ((high - low) / (ground_high - ground_low)).mean(2)
        opacity = np.clip(1 - slope, 0, 0.9)
        opacity[(opacity < 0.012) | ~reach[:, left:left + 8]] = 0
        alpha[:, left:left + 8] = opacity
        offset = low - ground_low * (1 - opacity)[..., None]
        color[:, left:left + 8] = np.clip(offset / np.maximum(opacity, 0.012)[..., None], 0, 255)
    return {"alpha": alpha, "color": color}


def restore(crop: np.ndarray, mark: dict) -> np.ndarray:
    """글자를 걷어 낸 그림. 글자 가장자리에 남는 옅은 압축 자국만 다듬고 선은 지킨다."""
    alpha = mark["alpha"][..., None]
    source = crop.astype(np.float32)
    clean = np.clip((source - alpha * mark["color"]) / (1 - alpha), 0, 255)
    outside = mark["alpha"] == 0
    if np.abs(source[outside].max(1) - source[outside].min(1)).mean() < 6:  # 흑백 쪽은 색 얼룩이 남지 않게 회색으로
        clean = np.repeat((clean @ np.array([0.114, 0.587, 0.299], np.float32))[..., None], 3, axis=2)
    smooth = clean.astype(np.float32)
    for _ in range(3):
        smooth = cv2.bilateralFilter(smooth, 9, 26, 4)
    # 망점처럼 잘게 변하는 곳은 다듬으면 뭉개지므로 푼 그대로 둔다. 압축 자국은 이보다 훨씬 옅다.
    light = clean.mean(2)
    spread = np.sqrt(np.maximum(cv2.blur(light * light, (7, 7)) - cv2.blur(light, (7, 7)) ** 2, 0))
    keep = np.clip((spread - 9) / 6, 0, 1)[..., None]
    smooth = smooth * (1 - keep) + clean * keep
    # 둘레가 고른 색(새까만 머리카락 등)이면 그 색으로 메운다. 어두운 바탕에서는 푼 값의 오차가 윤곽으로 남기 쉽다.
    far = (cv2.dilate((mark["alpha"] > 0).astype(np.uint8), np.ones((5, 5), np.uint8)) == 0).astype(np.float32)
    count = np.maximum(cv2.blur(far, (21, 21)), 1e-6)
    around = cv2.blur(source * far[..., None], (21, 21)) / count[..., None]
    gray = source.mean(2)
    mean = cv2.blur(gray * far, (21, 21)) / count
    uneven = np.sqrt(np.maximum(cv2.blur(gray * gray * far, (21, 21)) / count - mean ** 2, 0))
    flat = (count > 0.07) & (uneven < 4) & (np.abs(smooth.mean(2) - mean) < 45)
    smooth = np.where(flat[..., None], around, smooth)
    zone = cv2.GaussianBlur((cv2.dilate((mark["alpha"] > 0).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0).astype(np.float32), (0, 0), 1)[..., None]
    return np.clip(source * (1 - zone) + smooth * zone + 0.5, 0, 255).astype(np.uint8)


def has_mark(page: np.ndarray, mark: dict) -> bool:
    x, y, w, h = mark["rect"]
    crop = page[y:y + h, x:x + w].astype(np.float32)
    if crop.shape[:2] != (h, w):
        return False
    if alike(crop.max(2) - crop.min(2), mark["tint"]) >= ALIKE:
        return True
    # 컬러 바탕에서는 색 무늬가 묻힌다. 걷어 냈을 때 글자 모양 윤곽이 뚜렷이 줄어드는지로 본다.
    ink = cv2.Laplacian(mark["alpha"], cv2.CV_32F).ravel()
    clean = np.clip((crop - mark["alpha"][..., None] * mark["color"]) / (1 - mark["alpha"][..., None]), 0, 255)
    before, after = (max(abs(float(np.corrcoef(cv2.Laplacian(view[..., c], cv2.CV_32F).ravel(), ink)[0, 1])) for c in range(3)) for view in (crop, clean))
    return before > 0.35 and after < before * 0.5


def clean_folder(source: Path, target: Path) -> str:
    """가져오기 전에 쓴다. source의 그림에서 사이트 글자를 걷어 낸 사본을 target에 만든다. 글자가 없는 쪽은 원본을 가리키는 링크로 둔다.
    분석 전에 지우면 글자 검출기가 사이트 글자를 대사로 잡는 일이 없다. source는 바꾸지 않는다."""
    target.mkdir(parents=True)
    pages = load_pages(source)
    sizes = [page.shape[:2] for page in pages.values()]
    size = max(set(sizes), key=sizes.count)
    marks = find_marks([page for page in pages.values() if page.shape[:2] == size])

    def one(path: Path) -> bool:
        page = pages.get(path.stem)
        found = [mark for mark in marks if page is not None and page.shape[:2] == size and has_mark(page, mark)]
        if not found:
            (target / path.name).symlink_to(path.resolve())
            return False
        for mark in found:
            x, y, w, h = mark["rect"]
            page[y:y + h, x:x + w] = restore(page[y:y + h, x:x + w], mark)
        cv2.imwrite(str(target / path.name), page, [cv2.IMWRITE_JPEG_QUALITY, 97])
        return True

    with ThreadPoolExecutor(4) as pool:
        done = sum(pool.map(one, page_files(source)))
    return f"{len(marks)}종 · {done}/{len(pages)}쪽에서 걷어 냄"


def load_pages(project: Path) -> dict[str, np.ndarray]:
    files = page_files(project)
    with ThreadPoolExecutor(8) as pool:
        return {path.stem: image for path, image in zip(files, pool.map(lambda p: cv2.imread(str(p)), files)) if image is not None}


def write_sample(pages: dict[str, np.ndarray], names: list[str], mark: dict, target: Path) -> None:
    """바탕이 가장 복잡한 쪽부터 원본과 결과를 나란히 놓는다."""
    x, y, w, h = mark["rect"]
    outside = mark["alpha"] == 0
    busiest = sorted(names, key=lambda name: -float(pages[name][y:y + h, x:x + w][outside].std()))
    rows = []
    for name in busiest[:10] + busiest[10::max(1, len(busiest) // 8)][:6]:
        crop = pages[name][y:y + h, x:x + w]
        zoom = 420 / w
        pair = np.hstack([cv2.resize(view, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC) for view in (crop, restore(crop, mark))])
        pair = cv2.copyMakeBorder(pair, 22, 4, 0, 8, cv2.BORDER_CONSTANT, value=(0, 200, 255))
        cv2.putText(pair, name.encode("ascii", "ignore").decode(), (3, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 0), 1)
        rows.append(pair)
    rows += [np.full_like(rows[0], 255)] * (len(rows) % 2)
    cv2.imwrite(str(target), np.vstack([np.hstack(rows[n:n + 2]) for n in range(0, len(rows), 2)]))


def read_as_text(record: dict, area: list[int]) -> dict[str, list[int]]:
    """글자 검출기가 사이트 글자를 대사로 잡은 영역 {영역 참조: 글자 사각형}. 숨기지 않으면 앱이 그 글자를 다시 쓰거나 원본을 되돌린다.
    흰 칸에 찍히면 칸 전체가 영역이 되므로 영역 크기가 아니라 글자 묶음의 자리로 가린다."""
    path = Path(record["regions_json"])
    groups_path = path.with_name(path.name.replace("_regions.json", "_text_groups.json"))
    if not path.exists() or not groups_path.exists():
        return {}
    x, y, w, h = area
    inside = {}
    for group in json.loads(groups_path.read_text(encoding="utf-8")):
        bx, by, bw, bh = (int(v) for v in group["tight_rect"])
        shared = max(0, min(x + w, bx + bw) - max(x, bx)) * max(0, min(y + h, by + bh) - max(y, by))
        if shared >= 0.7 * bw * bh:
            inside[str(group["text_group_id"])] = [bx, by, bw, bh]
    regions = json.loads(path.read_text(encoding="utf-8")).get("regions") or {}
    found = {}
    for region in regions.values() if isinstance(regions, dict) else regions:
        kind, _, numbers = str(region.get("region_ref") or "").partition(":")
        boxes = [inside.get(number) for number in numbers.split(",")]
        if kind == "tg" and all(boxes):
            x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
            found[region["region_ref"]] = [x0, y0, max(b[0] + b[2] for b in boxes) - x0, max(b[1] + b[3] for b in boxes) - y0]
    return found


def apply_page(comic_app, session_id: str, image_id: str, marks: list[tuple[int, dict]]) -> str:
    record = comic_app._restore_record(session_id, image_id)
    page = comic_app._read_bgr(record["input_path"])
    masked = cv2.imread(str(record["masked_jpg"])) if record.get("masked_jpg") and Path(record["masked_jpg"]).exists() else None
    now = dt.datetime.now()
    job_id = f"{now:%Y%m%d_%H%M%S}{MARK_TAG}"
    folder = Path(record["restore_dir"]) / "patches"
    folder.mkdir(parents=True, exist_ok=True)
    patches, hidden = [], {}
    unmarked = page.copy()
    for _, mark in marks:
        x, y, w, h = mark["rect"]
        unmarked[y:y + h, x:x + w] = restore(page[y:y + h, x:x + w], mark)
    for number, mark in marks:
        x, y, w, h = mark["rect"]
        read = read_as_text(record, mark["rect"])
        hidden.update({ref: {"text_override": ""} for ref in read})
        mask = np.zeros(page.shape[:2], np.uint8)
        mask[y:y + h, x:x + w] = (cv2.dilate((mark["alpha"] > 0).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0) * 255
        if masked is not None and masked.shape == page.shape:  # 대사를 지운 자리에 원본 일본어가 되살아나지 않게 비켜 간다
            # 지워진 글자가 사이트 글자였으면 걷어 낸 그림과 같으므로 덮어도 된다. 색은 JPEG로 저장되며 번지므로 밝기로만 견준다
            source, erased, clean = (cv2.blur(cv2.cvtColor(view, cv2.COLOR_BGR2GRAY), (3, 3)).astype(np.int16) for view in (page, masked, unmarked))
            gone = (np.abs(erased - source) > 40) & (np.abs(erased - clean) > 40)
            mask[cv2.dilate(gone.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0] = 0
        for bx, by, bw, bh in read.values():  # 사이트 글자를 대사로 알고 지운 자리는 글자보다 넓게 뭉개져 있다
            mask[max(0, by - 20):by + bh + 20, max(0, bx - 20):bx + bw + 20] = 255
        rows, columns = np.where(mask.any(1))[0], np.where(mask.any(0))[0]
        if not len(rows):
            continue
        x, y = int(columns[0]), int(rows[0])
        w, h = int(columns[-1]) + 1 - x, int(rows[-1]) + 1 - y
        cv2.imwrite(str(folder / f"{job_id}_{number}_patch.png"), unmarked[y:y + h, x:x + w])
        cv2.imwrite(str(folder / f"{job_id}_{number}_mask.png"), mask[y:y + h, x:x + w])
        patches.append({
            "id": f"{job_id}_{number}", "job_id": job_id, "engine": comic_app.AI_ERASE_ENGINE, "rect": [x, y, w, h],
            "patch_png": f"patches/{job_id}_{number}_patch.png", "mask_png": f"patches/{job_id}_{number}_mask.png",
            "params": {"engine": comic_app.AI_ERASE_ENGINE, "model": "local-unblend", "quality": "-"}, "timing": {"total_sec": 0}, "usage": {},
            "source": "original", "accepted_at": now.isoformat(timespec="seconds"), "region_rect": [x, y, w, h], "pending_sfx_rects": [[x, y, w, h]],
        })
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        # 맨 아래에 깔아 효과음 등 먼저 얹은 그림을 덮지 않는다
        state["patches"] = patches + [old for old in state.get("patches", []) if MARK_TAG not in str(old.get("job_id"))]
        comic_app.write_json(record["restore_state_json"], state)
    if hidden:
        comic_app.store_overlay_guidance(record, {"key_scheme": comic_app.REGION_REF_SCHEME, "regions": {}, "legacy_digest": legacy_digest({}),
                                                  "regions_by_ref": hidden}, replace=False)
    comic_app.write_restore_preview(record)
    return comic_app.rerender_final_after_restore(record)


def save_marks(store: Path, size: tuple[int, int], marks: list[dict]) -> None:
    arrays = {f"{key}_{number}": np.array(value) for number, mark in enumerate(marks, 1) for key, value in mark.items()}
    np.savez(store, size=np.array(size), count=len(marks), **arrays)


def load_marks(store: Path) -> tuple[tuple[int, int], list[dict]]:
    saved = np.load(store)
    marks = [{"rect": [int(v) for v in saved[f"rect_{n}"]], **{key: saved[f"{key}_{n}"] for key in ("tint", "alpha", "color")}} for n in range(1, int(saved["count"]) + 1)]
    return tuple(int(v) for v in saved["size"]), marks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path, help="프로젝트 폴더")
    parser.add_argument("--stage", choices=("find", "apply", "clean"), default="find")
    parser.add_argument("--out", type=Path, help="clean에서 사본을 둘 새 폴더. 이때 project에는 그림 폴더를 준다")
    parser.add_argument("--ids", nargs="*", help="apply에서 처리할 쪽. 비우면 글자가 있는 모든 쪽")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    project = args.project.expanduser().resolve()
    if args.stage == "clean":
        if not args.out:
            parser.error("--out이 필요합니다")
        print(clean_folder(project, args.out.expanduser()))
        return
    folder = project / "work/site_watermark"
    store = folder / "marks.npz"
    pages = load_pages(project)
    if args.stage == "find":
        sizes: dict[tuple[int, int], int] = {}
        for page in pages.values():
            sizes[page.shape[:2]] = sizes.get(page.shape[:2], 0) + 1
        size = max(sizes, key=sizes.get)
        marks = find_marks([page for page in pages.values() if page.shape[:2] == size])
        if not marks:
            print("걷어 낼 수 있는 사이트 글자 없음")
            return
        folder.mkdir(parents=True, exist_ok=True)
        save_marks(store, size, marks)
    if not store.exists():
        parser.error("먼저 --stage find를 실행하세요")
    size, marks = load_marks(store)
    places = {number: [name for name, page in pages.items() if page.shape[:2] == size and has_mark(page, mark)] for number, mark in enumerate(marks, 1)}
    if args.stage == "find":
        for number, mark in enumerate(marks, 1):
            sample = folder / f"sample_{number}.png"
            write_sample(pages, places[number], mark, sample)
            print(f"{number}. 자리 {mark['rect']} · 투명도 {float(mark['alpha'].max()):.2f} · 색(BGR) {[round(float(v)) for v in np.asarray(mark['color']).reshape(-1, 3).max(0)]} · {len(places[number])}쪽 · 견본 {sample}")
        return
    import app as comic_app

    jobs = {name: [(number, mark) for number, mark in enumerate(marks, 1) if name in places[number]] for name in pages}
    jobs = {name: found for name, found in jobs.items() if found and (not args.ids or name in args.ids)}
    with ThreadPoolExecutor(max(1, args.workers)) as pool:
        for name, result in zip(jobs, pool.map(lambda name: apply_page(comic_app, project.name, name, jobs[name]), jobs)):
            print(name, result)


if __name__ == "__main__":
    main()
