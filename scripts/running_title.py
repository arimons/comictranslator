#!/usr/bin/env python3
"""쪽마다 같은 자리에 되풀이되는 머리글(작품 제목 등)을 찾아 한글 그림 하나로 통일한다.

단계(--stage):
  find   쪽 위아래 가장자리를 서로 비교해 같은 그림이 3쪽 이상 되풀이되는 곳을 찾고, 비전 모델에 한 번만 물어 종류를 가른다.
         작품 제목이면 앱 글꼴로 한글 견본을 만든다. 되풀이되는 것이 없으면 아무것도 하지 않는다. 쪽은 바꾸지 않는다.
         결과: work/running_title/title.json, title_<번호>.png(붙일 그림), sample.png(원본과 견본)
  apply  견본을 확인한 뒤 실행한다. 찾은 모든 쪽에 같은 그림을 패치로 붙이고, 대사로 잡힌 제목의 앱 글자는 숨긴다.
문구·크기·글꼴은 title.json의 lines를 고친 뒤 `--stage sample`로 견본만 다시 만든다(모델 호출 없음). 이미지 생성은 하지 않는다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
BAND_RATIO = 0.12  # 쪽 높이의 위아래 12%만 본다
TILE_W, TILE_H = 64, 32
MIN_PAGES = 3
SAME_TILE = 0.9  # 두 쪽의 같은 칸이 이만큼 닮으면 같은 그림
SAME_BLOCK = 0.85  # 견본으로 다른 쪽을 찾을 때의 기준
MIN_TILES = 4
INK_DEPTH = 60  # 바탕보다 이만큼 어두우면 글자 획


def page_files(project: Path) -> list[Path]:
    folder = project / "input" if (project / "input").is_dir() else project  # 그림 폴더를 바로 줄 수도 있다
    return sorted(path for path in folder.iterdir() if path.suffix.lower() in IMAGE_SUFFIXES and not path.name.startswith("."))


def tile_vectors(band: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """칸마다 (정규화한 무늬, 쓸 만한지). 칸 테두리 같은 곧은 가로·세로줄은 여러 쪽에서 우연히 겹치므로 빼고 비교한다."""
    band = cv2.GaussianBlur(band, (0, 0), 1.5).astype(np.float32)
    rows, cols = band.shape[0] // TILE_H, band.shape[1] // TILE_W
    tiles = band[:rows * TILE_H, :cols * TILE_W].reshape(rows, TILE_H, cols, TILE_W).swapaxes(1, 2)
    tiles = tiles - tiles.mean(2, keepdims=True) - tiles.mean(3, keepdims=True) + tiles.mean((2, 3), keepdims=True)
    flat = tiles.reshape(rows * cols, -1)
    norm = np.linalg.norm(flat, axis=1)
    return flat / np.maximum(norm, 1e-6)[:, None], norm / np.sqrt(TILE_W * TILE_H) > 14


def repeated_blocks(bands: list[np.ndarray]) -> list[dict]:
    """같은 크기의 가장자리 그림들에서 되풀이되는 블록 [{"rect", "pages"(번호)}]을 찾는다."""
    if len(bands) < MIN_PAGES:
        return []
    vectors, useful = zip(*(tile_vectors(band) for band in bands))
    vectors, useful = np.stack(vectors), np.stack(useful)  # (쪽, 칸, 화소), (쪽, 칸)
    count, tiles = useful.shape
    cols = bands[0].shape[1] // TILE_W
    same = np.zeros((count, count, tiles), bool)
    for tile in range(tiles):
        pages = np.flatnonzero(useful[:, tile])
        if len(pages) >= MIN_PAGES:
            same[np.ix_(pages, pages, [tile])] = (vectors[pages, tile] @ vectors[pages, tile].T >= SAME_TILE)[..., None]
    shared = same.sum(2)
    np.fill_diagonal(shared, 0)
    # 견본과 많이 닮은 쪽일수록 앞에 둔다. 칸 테두리 모서리처럼 몇 칸만 겹치는 쪽은 가장 닮은 쪽들의 절반에 못 미쳐 빠진다.
    blocks, left = [], set(range(count))
    while len(left) >= MIN_PAGES:
        rest = sorted(left)
        ranked = -np.sort(-shared[np.ix_(rest, rest)], axis=1)
        strength = ranked[:, MIN_PAGES - 2]  # 견본까지 3쪽이 되게 하는 쪽과 겹치는 칸 수
        best = max(range(len(rest)), key=lambda n: (int(strength[n]), int(ranked[n].sum())))
        if strength[best] < MIN_TILES:
            break
        seed, needed = rest[best], max(MIN_TILES, strength[best] / 2)
        pages = sorted([page for page in rest if shared[seed, page] >= needed] + [seed])
        share = same[seed][[page for page in pages if page != seed]].mean(0)
        hits = np.flatnonzero(share >= 0.5)
        if len(hits):
            ys, xs = hits // cols, hits % cols
            # 한 칸씩 넉넉히 잡은 뒤 글자에 맞춰 줄인다
            x0, y0 = max(0, xs.min() - 1) * TILE_W, max(0, ys.min() - 1) * TILE_H
            x1, y1 = min(bands[0].shape[1], (xs.max() + 2) * TILE_W), min(bands[0].shape[0], (ys.max() + 2) * TILE_H)
            blocks.append({"rect": shared_ink_rect([bands[page] for page in pages], (x0, y0, x1, y1)), "pages": pages, "seed": seed})
        left -= set(pages)
    # 글자가 들어갈 만한 크기만 남긴다. 쪽 폭을 거의 다 차지하는 것은 바탕 무늬나 장식 테두리다.
    width = bands[0].shape[1]
    return [block for block in blocks if block["rect"] and width * 0.08 <= block["rect"][2] <= width * 0.9 and block["rect"][3] >= 16]


def shared_ink_rect(bands: list[np.ndarray], window: tuple[int, int, int, int]) -> list[int] | None:
    """모든 쪽에 똑같이 있는 획만 남겨 블록을 글자에 맞춘다. 쪽마다 다른 그림과 칸 테두리는 빠진다."""
    x0, y0, x1, y1 = window
    crops = np.stack([band[y0:y1, x0:x1] for band in bands[:12]]).astype(np.int16)
    ink = (crops.max(0) < crops.max() - INK_DEPTH).astype(np.uint8)
    total, _labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    boxes = [stats[n] for n in range(1, total) if stats[n][4] >= 6 and max(stats[n][2], stats[n][3]) < 120]
    if not boxes:
        return None
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    right, bottom = max(b[0] + b[2] for b in boxes), max(b[1] + b[3] for b in boxes)
    return [int(x0 + left), int(y0 + top), int(right - left), int(bottom - top)]


def find_blocks(project: Path) -> list[dict]:
    """[{"rect"(견본 쪽 좌표), "seed", "places": {쪽: [x, y]}}]. 크기가 다른 쪽은 따로 비교한다."""
    files = page_files(project)
    with ThreadPoolExecutor(8) as pool:
        pages = {path.stem: image for path, image in zip(files, pool.map(lambda p: cv2.imread(str(p), cv2.IMREAD_GRAYSCALE), files)) if image is not None}
    groups: dict[tuple[int, int], list[str]] = {}
    for name, image in pages.items():
        groups.setdefault(image.shape, []).append(name)
    found = []
    for (height, _width), names in groups.items():
        band = int(height * BAND_RATIO) // TILE_H * TILE_H
        for offset in (0, height - band):
            for block in repeated_blocks([pages[name][offset:offset + band] for name in names]):
                x, y, w, h = block["rect"]
                rect = [x, y + offset, w, h]
                seed = names[block["seed"]]
                found.append({"rect": rect, "seed": seed, "places": locate(pages, seed, rect)})
    return merge_blocks(found)


def locate(pages: dict[str, np.ndarray], seed: str, rect: list[int]) -> dict[str, list[int]]:
    """견본 그림이 조금 어긋난 자리나 좌우가 바뀐 자리에 있는 쪽까지 찾는다."""
    x, y, w, h = rect
    template = pages[seed][y:y + h, x:x + w]
    slack = round(pages[seed].shape[0] * 0.03)

    def match(item: tuple[str, np.ndarray]) -> tuple[str, list[int]] | None:
        name, image = item
        if image.shape != pages[seed].shape:
            return None
        top = max(0, y - slack)
        strip = image[top:y + h + slack]
        if strip.shape[0] < h or strip.shape[1] < w:
            return None
        _, score, _, (px, py) = cv2.minMaxLoc(cv2.matchTemplate(strip, template, cv2.TM_CCOEFF_NORMED))
        return (name, [int(px), int(top + py)]) if score >= SAME_BLOCK else None

    with ThreadPoolExecutor(8) as pool:
        return dict(sorted(hit for hit in pool.map(match, pages.items()) if hit))


def merge_blocks(blocks: list[dict]) -> list[dict]:
    """같은 쪽들의 같은 자리를 두 번 찾은 것은 쪽이 많은 하나만 남긴다."""
    kept: list[dict] = []
    for block in sorted(blocks, key=lambda b: -len(b["places"])):
        if len(block["places"]) < MIN_PAGES:
            continue
        shared = [other for other in kept if set(block["places"]) & set(other["places"]) and _touch(block, other)]
        if not shared:
            kept.append(block)
    return kept


def _touch(a: dict, b: dict) -> bool:
    page = next(iter(set(a["places"]) & set(b["places"])))
    (ax, ay), (bx, by) = a["places"][page], b["places"][page]
    return ax < bx + b["rect"][2] and bx < ax + a["rect"][2] and ay < by + b["rect"][3] and by < ay + a["rect"][3]


# --- 종류 판정과 한글 견본 ----------------------------------------------------

MODEL = "vertex:gemini-3.8-flash"
SERIF = ("SourceHanSerifK-Medium.otf", "SourceHanSerifK-Heavy.otf")
SANS = ("Pretendard-Medium.otf", "Pretendard-Black.otf")
JUDGE = """Each image is a strip that repeats identically at the edge of several pages of one manga. The work's Korean title is 「{title}」.
Decide for each image what it is. kind:
- "work_title": the title or subtitle of this work printed as a running header or footer
- "other": magazine name or logo, publisher slogan, website watermark, page frame, pattern, artwork, page number, or a strip cut out of a larger title picture
For "work_title" list every line of Japanese title text. Leave volume numbers and the box around them out: they stay as they are.
- korean: translate naturally; use exactly the given Korean title for the main title{fixed}
- Judge the font of each line separately, looking at the strokes of its kana. "serif" (mincho): strokes swell and taper like a brush, thin where they
  start or turn. "sans" (gothic): every stroke has the same thickness with blunt ends. "logo": a drawn or decorated logo.
- heavy: compare the characters within a line. If some (often kanji) are printed clearly bolder than the others, give the Korean words that carry
  their meaning, copied exactly from korean. Empty if all are equal.
{glossary}
Return JSON only: {"strips": [{"image": 1, "kind": "work_title|other", "what": "<short, in Korean>",
 "lines": [{"text": "", "korean": "", "font": "serif|sans|logo", "heavy": [""], "box_2d": [ymin, xmin, ymax, xmax]}]}]}
box_2d is normalized to 0-1000 on that image."""


def load_glossary(project: Path) -> dict:
    binding = project / "work/glossary_binding.json"
    if not binding.exists():
        return {}
    from pipeline.paths import DATA_HOME

    path = DATA_HOME / "glossaries" / f"{json.loads(binding.read_text(encoding='utf-8')).get('work_id')}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def ink_mask(crop: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(글자 획, 바탕색). 바탕은 가장 흔한 색으로 본다."""
    gray = crop.reshape(-1, 3)
    values, counts = np.unique(gray // 8, axis=0, return_counts=True)
    base = np.median(gray[(gray // 8 == values[counts.argmax()]).all(1)], axis=0)
    return np.abs(crop.astype(np.float32) - base).max(2) > INK_DEPTH, base


def judge_blocks(project: Path, blocks: list[dict], title: str, subtitle: str, glossary: dict) -> None:
    """블록마다 kind, what, lines(견본 쪽 좌표)를 채운다. 모델은 한 번만 부른다."""
    from scripts.sfx_screen import ask_model

    images = [read_page(project, block["seed"]) for block in blocks]
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for number, (block, image) in enumerate(zip(blocks, images), 1):
            x, y, w, h = block["rect"]
            zoom = max(1.0, min(3.0, 1400 / w))
            paths.append(str(Path(tmp) / f"{number}.png"))
            cv2.imwrite(paths[-1], cv2.resize(image[y:y + h, x:x + w], None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC))
        fixed = f" and 「{subtitle}」 for the subtitle" if subtitle else ""
        rules = "Follow this glossary: " + json.dumps({key: glossary[key] for key in ("terms", "notes") if glossary.get(key)}, ensure_ascii=False) if glossary else ""
        data = ask_model(paths, JUDGE.replace("{title}", title).replace("{fixed}", fixed).replace("{glossary}", rules), MODEL, [])
    strips = {strip.get("image"): strip for strip in (data or {}).get("strips", []) if isinstance(strip, dict)}
    for number, (block, image) in enumerate(zip(blocks, images), 1):
        strip = strips.get(number) or {}
        block.update(kind=strip.get("kind") or "other", what=strip.get("what") or "", lines=[])
        if block["kind"] == "work_title":
            raws = [raw for raw in strip.get("lines") or [] if len(raw.get("box_2d") or []) == 4 and str(raw.get("korean") or "").strip()]
            block["lines"] = fit_lines(image, block["rect"], raws)
            if not block["lines"]:
                block.update(kind="other", what="제목 줄을 찾지 못함")


def text_rows(ink: np.ndarray, left: float, right: float) -> list[list[int]]:
    """left-right 안에서 가로로 늘어선 글줄 [x0, y0, x1, y1]을 위에서부터 찾는다. 칸 테두리와 권수 상자 같은 큰 도형은 뺀다."""
    height, width = ink.shape
    count, labels, stats, centers = cv2.connectedComponentsWithStats(ink.astype(np.uint8))
    keep = np.zeros(count, bool)
    for n in range(1, count):
        _x, _y, w, h, area = stats[n]
        keep[n] = area >= 3 and w < width * 0.3 and h < height * 0.8 and left - 4 <= centers[n][0] <= right + 4
    kept = keep[labels]
    busy = kept.sum(1) >= max(2, width * 0.004)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], busy.astype(np.int8), [0]])))
    rows = []
    for top, bottom in zip(edges[::2], edges[1::2]):
        if bottom - top < 8:
            continue
        columns = np.flatnonzero(kept[top:bottom].any(0))
        rows.append([int(columns[0]), int(top), int(columns[-1]) + 1, int(bottom)])
    return rows


def fit_lines(image: np.ndarray, rect: list[int], raws: list[dict]) -> list[dict]:
    """모델이 준 줄을 그림에서 잰 글줄에 위에서부터 짝짓는다. 모델의 세로 위치는 한 줄쯤 어긋나기도 해 순서만 믿는다.

    줄 수가 맞지 않으면 엉뚱한 자리를 덮을 수 있으므로 빈 목록을 돌려준다."""
    if not raws:
        return []
    x, y, w, h = rect
    crop = image[y:y + h, x:x + w]
    ink, base = ink_mask(crop)
    left, right = min(raw["box_2d"][1] for raw in raws) * w / 1000, max(raw["box_2d"][3] for raw in raws) * w / 1000
    rows = text_rows(ink, left, right)
    if len(rows) != len(raws):
        return []
    lines = []
    for raw, (x0, y0, x1, y1) in zip(sorted(raws, key=lambda raw: raw["box_2d"][0] + raw["box_2d"][2]), rows):
        inside = crop[y0:y1, x0:x1][ink[y0:y1, x0:x1]].astype(np.float32)
        depth = np.abs(inside - base).max(1)
        korean = str(raw["korean"]).strip()
        lines.append({
            "text": raw.get("text", ""), "korean": korean, "font": raw.get("font", "sans"), "heavy": [part for part in raw.get("heavy") or [] if part and part in korean],
            "rect": [x + x0, y + y0, x1 - x0, y1 - y0],
            "color": [int(v) for v in np.median(inside[depth >= np.percentile(depth, 85)], axis=0)], "background": [int(v) for v in base],
        })
    return lines


def heavy_flags(text: str, heavy: list[str]) -> list[bool]:
    flags = [False] * len(text)
    for part in heavy:
        start = text.find(part)
        while start >= 0:
            flags[start:start + len(part)] = [True] * len(part)
            start = text.find(part, start + len(part))
    return flags


def draw_line(canvas: np.ndarray, line: dict, origin: tuple[int, int]) -> None:
    """원본 줄의 자리를 바탕색으로 덮고, 같은 높이와 폭으로 한글을 놓는다."""
    scale = 4
    x, y, w, h = line["rect"]
    pad = 3
    left, top = x - origin[0] - pad, y - origin[1] - pad
    layer = Image.new("RGB", ((w + 2 * pad) * scale, (h + 2 * pad) * scale), tuple(line["background"][::-1]))
    names = SERIF if line["font"] == "serif" else SANS
    flags = heavy_flags(line["korean"], line["heavy"])

    def fonts(size: float) -> list[ImageFont.FreeTypeFont]:
        pair = [ImageFont.truetype(str(ROOT / "Fonts" / name), max(8, round(size))) for name in names]
        return [pair[flag] for flag in flags]

    probe = ImageFont.truetype(str(ROOT / "Fonts" / names[0]), 1000).getbbox("가")
    size = line.get("size") or h * 1000 / (probe[3] - probe[1])
    used = fonts(size * scale)
    width = sum(font.getlength(char) for char, font in zip(line["korean"], used))
    if width > w * scale:
        size *= w * scale / width
        used = fonts(size * scale)
        width = sum(font.getlength(char) for char, font in zip(line["korean"], used))
    # 원본과 폭을 맞추되 글자 사이가 반 칸보다 벌어지지는 않게 한다
    gap = min((w * scale - width) / max(1, len(used) - 1), size * scale * 0.5)
    box = used[0].getbbox("가", anchor="ls")
    baseline = (pad + h / 2) * scale - (box[1] + box[3]) / 2
    pen, cursor = ImageDraw.Draw(layer), float(pad * scale)
    for char, font in zip(line["korean"], used):
        pen.text((cursor, baseline), char, font=font, fill=tuple(line["color"][::-1]), anchor="ls")
        cursor += font.getlength(char) + gap
    patch = cv2.cvtColor(np.array(layer.resize((w + 2 * pad, h + 2 * pad), Image.LANCZOS)), cv2.COLOR_RGB2BGR)
    y0, x0 = max(0, top), max(0, left)
    y1, x1 = min(canvas.shape[0], top + patch.shape[0]), min(canvas.shape[1], left + patch.shape[1])
    canvas[y0:y1, x0:x1] = patch[y0 - top:y1 - top, x0 - left:x1 - left]


def title_rect(block: dict) -> list[int]:
    """견본 쪽에서 바뀌는 자리(줄 전체를 감싼 사각형에 3px 여유)."""
    boxes = [line["rect"] for line in block["lines"]]
    x0, y0 = min(b[0] for b in boxes) - 3, min(b[1] for b in boxes) - 3
    return [x0, y0, max(b[0] + b[2] for b in boxes) + 3 - x0, max(b[1] + b[3] for b in boxes) + 3 - y0]


def drawable(block: dict) -> bool:
    return block["kind"] == "work_title" and all(line["font"] != "logo" for line in block["lines"])


def write_samples(project: Path, blocks: list[dict], folder: Path) -> Path | None:
    rows = []
    for number, block in enumerate(blocks, 1):
        if not drawable(block):
            continue
        page = read_page(project, block["seed"])
        x, y, w, h = title_rect(block)
        image = page[y:y + h, x:x + w].copy()
        for line in block["lines"]:
            draw_line(image, line, (x, y))
        cv2.imwrite(str(folder / f"title_{number}.png"), image)
        edge = 40
        top, left = max(0, y - edge), max(0, x - edge)
        after = page.copy()
        after[y:y + h, x:x + w] = image
        rows += [view[top:y + h + edge, left:x + w + edge * 3] for view in (page, after)]
    if not rows:
        return None
    width = max(row.shape[1] for row in rows)
    sheet = np.vstack([cv2.copyMakeBorder(row, 0, 8, 0, width - row.shape[1], cv2.BORDER_CONSTANT, value=(200, 200, 200)) for row in rows])
    cv2.imwrite(str(folder / "sample.png"), sheet)
    return folder / "sample.png"


def read_page(project: Path, name: str) -> np.ndarray:
    return cv2.imread(str(next(path for path in page_files(project) if path.stem == name)))


def carry_over(earlier: Path, project: Path) -> list[dict]:
    """앞 권에서 정한 제목을 이 권에서 찾는다. 권마다 바뀌는 권수 상자는 빼고 글줄 자리만 비교한다.

    앞 권의 문구와 글꼴을 그대로 쓰므로 모델 판정이 없고, 제목이 한두 쪽뿐이어도 찾는다."""
    found = []
    files = page_files(project)
    with ThreadPoolExecutor(6) as pool:
        pages = dict(zip([path.stem for path in files], pool.map(lambda path: cv2.imread(str(path), cv2.IMREAD_GRAYSCALE), files)))
    for block in json.loads((earlier / "work/running_title/title.json").read_text(encoding="utf-8"))["blocks"]:
        if not drawable(block):
            continue
        x, y, w, h = title_rect(block)
        origin = cv2.cvtColor(read_page(earlier, block["seed"]), cv2.COLOR_BGR2GRAY)
        seed = origin[y:y + h, x:x + w]
        paper = origin[max(0, y - 5):y + h + 5, max(0, x - 5):x + w + 5] > 245

        def spot(name: str, page: np.ndarray) -> list[int] | None:
            band = round(page.shape[0] * BAND_RATIO) + h
            for top in (0, max(0, page.shape[0] - band)):
                strip = page[top:top + band]
                if strip.shape[0] < h or strip.shape[1] < w:
                    continue
                _, score, _, (px, py) = cv2.minMaxLoc(cv2.matchTemplate(strip, seed, cv2.TM_CCOEFF_NORMED))
                if score < SAME_BLOCK:
                    continue
                # 그림 위에 얹힌 제목은 붙이면 네모난 바탕이 남는다. 앞 권에서 빈 종이였던 자리가 여기서도 비어 있어야 한다.
                here = strip[max(0, py - 5):py + h + 5, max(0, px - 5):px + w + 5]
                if here.shape == paper.shape and (here[paper] < 240).mean() > 0.05:
                    print(f"{name}: 제목이 그림 위에 있어 건너뜀")
                    continue
                return [px, top + py]
            return None

        spots = {name: at for name, page in pages.items() if page is not None and (at := spot(name, page))}
        if not spots:
            continue
        name, (px, py) = next(iter(spots.items()))
        moved = json.loads(json.dumps(block))
        for line in moved["lines"]:
            line["rect"][0] += px - x
            line["rect"][1] += py - y
        moved.update(seed=name, rect=[px, py, w, h], places=spots)
        found.append(moved)
    return found


# --- 붙이기 --------------------------------------------------------------------

def typed_title_regions(record: dict, area: list[int]) -> dict[str, list[int]]:
    """앱이 대사로 잡아 글자를 넣은 제목 {영역 참조: 사각형}. 제목 자리에 거의 들어 있는 영역만 고른다."""
    path = Path(record["overlay_layout_json"]) if record.get("overlay_layout_json") else Path(record["regions_json"]).with_name(f"{Path(record['regions_json']).name.split('_regions')[0]}_overlay_layout.json")
    if not path.exists():
        return {}
    regions = json.loads(path.read_text(encoding="utf-8")).get("regions") or []
    x, y, w, h = area
    found = {}
    for region in regions.values() if isinstance(regions, dict) else regions:
        ref, box = region.get("region_ref"), region.get("bbox")
        if not ref or not box:
            continue
        bx, by, bw, bh = (int(v) for v in box[:4])
        shared = max(0, min(x + w, bx + bw) - max(x, bx)) * max(0, min(y + h, by + bh) - max(y, by))
        if shared >= 0.6 * bw * bh and str(ref).split(":")[0] != "free":
            found[ref] = [bx, by, bw, bh]
    return found


def apply_page(comic_app, session_id: str, image_id: str, stamps: list[tuple[np.ndarray, list[int]]]) -> str:
    """stamps: [(제목 그림, [x, y])]. 다시 실행하면 이전에 붙인 제목을 바꾼다."""
    from pipeline.region_refs import legacy_digest

    record = comic_app._restore_record(session_id, image_id)
    patch = comic_app._read_bgr(record["input_path"]).copy()
    height, width = patch.shape[:2]
    areas, hidden = [], {}
    # 다시 붙일 때는 앱 글자가 이미 숨겨져 자리를 알 수 없다. 지난번에 되돌린 자리를 이어받는다.
    earlier = [old["region_rect"] for old in comic_app._restore_state(record).get("patches", []) if "_ai-erase_title" in str(old.get("job_id"))]
    for image, (x, y) in stamps:
        h, w = image.shape[:2]
        patch[y:y + h, x:x + w] = image
        typed = typed_title_regions(record, [x - w // 20, y - h // 3, w + w // 5, h * 5 // 3])
        hidden.update({ref: {"text_override": ""} for ref in typed})
        # 앱이 지운 자리는 제목보다 넓다. 그만큼 원본으로 되돌린다.
        boxes = [[x, y, w, h], *typed.values()]
        x0, y0 = max(0, min(b[0] for b in boxes) - 6), max(0, min(b[1] for b in boxes) - 6)
        x1, y1 = min(width, max(b[0] + b[2] for b in boxes) + 6), min(height, max(b[1] + b[3] for b in boxes) + 6)
        area = [x0, y0, x1 - x0, y1 - y0] if typed else [x, y, w, h]
        for ex, ey, ew, eh in earlier:
            if ex < x + w and x < ex + ew and ey < y + h and y < ey + eh:
                x0, y0 = min(area[0], ex), min(area[1], ey)
                area = [x0, y0, max(area[0] + area[2], ex + ew) - x0, max(area[1] + area[3], ey + eh) - y0]
        areas.append(area)
    now = dt.datetime.now()
    job_id = f"{now:%Y%m%d_%H%M%S}_ai-erase_title"
    folder = Path(record["restore_dir"]) / "patches"
    folder.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(folder / f"{job_id}_patch.png"), patch)
    patches = []
    for number, area in enumerate(areas, 1):
        mask = np.zeros((height, width), np.uint8)
        mask[area[1]:area[1] + area[3], area[0]:area[0] + area[2]] = 255
        cv2.imwrite(str(folder / f"{job_id}_{number}_mask.png"), mask)
        patches.append({
            "id": f"{job_id}_{number}", "job_id": job_id, "engine": comic_app.AI_ERASE_ENGINE, "rect": [0, 0, width, height],
            "patch_png": f"patches/{job_id}_patch.png", "mask_png": f"patches/{job_id}_{number}_mask.png",
            "params": {"engine": comic_app.AI_ERASE_ENGINE, "model": "local-title", "quality": "-"}, "timing": {"total_sec": 0}, "usage": {},
            "source": "original", "accepted_at": now.isoformat(timespec="seconds"), "mode": "redraw", "redraw_text": "제목",
            "region_rect": area, "area_rects": [area], "pending_sfx_rects": [area],
        })
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        state["patches"] = [old for old in state.get("patches", []) if "_ai-erase_title" not in str(old.get("job_id"))] + patches
        comic_app.write_json(record["restore_state_json"], state)
    if hidden:
        comic_app.store_overlay_guidance(record, {"key_scheme": comic_app.REGION_REF_SCHEME, "regions": {}, "legacy_digest": legacy_digest({}),
                                                  "regions_by_ref": hidden}, replace=False)
    comic_app.write_restore_preview(record)
    result = comic_app.rerender_final_after_restore(record)
    return f"{result}{' · 앱 글자 숨김 ' + ', '.join(hidden) if hidden else ''}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path, help="프로젝트 폴더")
    parser.add_argument("--stage", choices=("find", "sample", "apply"), default="find")
    parser.add_argument("--title", help="한글 작품 제목. 비우면 연결된 용어집의 제목")
    parser.add_argument("--subtitle", default="", help="한글 부제(정해 둔 것이 있을 때)")
    parser.add_argument("--from", dest="earlier", type=Path, help="제목을 이미 정한 앞 권의 프로젝트 폴더. 그 문구와 글꼴을 그대로 쓴다")
    parser.add_argument("--ids", nargs="*", help="apply에서 붙일 쪽. 비우면 찾은 모든 쪽")
    args = parser.parse_args()
    project = args.project.expanduser().resolve()
    folder = project / "work/running_title"
    store = folder / "title.json"
    if args.stage == "find":
        blocks = carry_over(args.earlier.expanduser().resolve(), project) if args.earlier else find_blocks(project)
        if not blocks:
            print("되풀이되는 머리글 없음")
            return
        if not args.earlier:
            glossary = load_glossary(project)
            judge_blocks(project, blocks, args.title or glossary.get("title") or "(unknown)", args.subtitle, glossary)
        folder.mkdir(parents=True, exist_ok=True)
        store.write_text(json.dumps({"blocks": blocks}, ensure_ascii=False, indent=2), encoding="utf-8")
    if not store.exists():
        parser.error("먼저 --stage find를 실행하세요")
    blocks = json.loads(store.read_text(encoding="utf-8"))["blocks"]
    if args.stage != "apply":
        for number, block in enumerate(blocks, 1):
            note = "" if drawable(block) else (" → 로고라 앱 글꼴로 만들지 않음" if block["kind"] == "work_title" else " → 그대로 둠")
            print(f"{number}. {block['what']} ({block['kind']}) {len(block['places'])}쪽{note}: {' '.join(block['places'])}")
            for line in block["lines"]:
                print(f"   {line['text']} → {line['korean']} [{line['font']}{', 굵게 ' + '·'.join(line['heavy']) if line['heavy'] else ''}]")
        sample = write_samples(project, blocks, folder)
        print(f"견본: {sample}" if sample else "바꿀 작품 제목 없음")
        return
    import app as comic_app

    stamps: dict[str, list[tuple[np.ndarray, list[int]]]] = {}
    for number, block in enumerate(blocks, 1):
        if not drawable(block):
            continue
        image = cv2.imread(str(folder / f"title_{number}.png"))
        x, y, _w, _h = title_rect(block)
        for name, (px, py) in block["places"].items():
            if not args.ids or name in args.ids:
                stamps.setdefault(name, []).append((image, [px + x - block["rect"][0], py + y - block["rect"][1]]))
    with ThreadPoolExecutor(3) as pool:
        for name, result in zip(stamps, pool.map(lambda name: apply_page(comic_app, project.name, name, stamps[name]), stamps)):
            print(name, result)


if __name__ == "__main__":
    main()
