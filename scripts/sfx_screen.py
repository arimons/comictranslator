#!/usr/bin/env python3
"""효과음 스크리닝: 대사까지 렌더한 쪽에서 남은 일본어(효과음·놓친 글)를 찾아 그리기 전에 확인할 목록을 만든다.

단계(--stage, 기본 all):
  screen  쪽마다 비전 모델이 1차로 찾고, 찾은 상자를 그린 그림으로 빠진 조각·틀린 항목을 다시 확인한다.
          work/json/<id>_sfx.json에 저장한다. 파일이 있으면 건너뛰므로 중단 뒤 이어서 실행할 수 있다.
          쪽을 겹치는 6조각으로 확대하고 대비를 올려, 옅은 글·칠판 글씨·구석의 작은 글을 한 번 더 찾는다.
          마지막으로 원본 한 장만 놓고 상자를 다시 잡고(refine), 글씨를 하나씩 확대해 읽기와 번역을 다시 정한다.
  left    지금 완성본에 남은 일본어만 6조각으로 다시 찾아 work/json/<id>_sfx_left.json에 따로 저장한다(그린 뒤 점검용).
          확인을 마친 _sfx.json은 바꾸지 않는다. 직접 실행할 때만 돈다.
  typed   앱이 대사로 잡아 앱 글꼴로 넣은 글 가운데 인쇄체가 아닌 글씨(손글씨 대사·숨소리·효과음, 화 제목, 칠판·간판·옷)를 골라
          work/json/<id>_sfx_typed.json에 저장한다. screen에서는 _sfx.json의 from_dialogue에 함께 들어간다.
  sheet   work/sfx_screen/index.html에 쪽 그림과 목록을 모은다(모델 호출 없음).
  learn   확인을 마친 목록(json의 reviewed_by가 채워진 쪽)의 효과음을 작품 공통 어휘집 pipeline/sfx_lexicon.json에 더한다.
          직접 실행할 때만 돈다(all에는 들어가지 않는다).
이미지 생성은 하지 않는다. 목록의 korean·place는 json을 직접 고친 뒤 sheet만 다시 만들어도 된다.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from pipeline.gemini_ocr_translate_v5 import _run_model_json  # noqa: E402
from pipeline.paths import PROJECTS_DIR  # noqa: E402
from pipeline.sfx_suggest import LEXICON_PATH, load_lexicon, normalize_reading, preset_matches  # noqa: E402

MODEL = "vertex:gemini-3.8-flash"
RETRY_WAITS = (0, 10, 25, 45)
TEXTURED_RATIO = 0.5  # 말풍선 안에서 바탕색이 이보다 적으면 무늬나 그림 위로 본다
FORMAT = """Return JSON only:
{"items": [{"group": 1, "kind": "sfx|text", "reading": "<the kana of this piece only>", "full": "<the whole sound effect>",
 "korean": "<Hangul to draw at this piece>", "place": "<where, in Korean, short>",
 "scene": "<what makes the sound or what it expresses here, in Korean, max 15 characters>", "big": true, "box_2d": [ymin, xmin, ymax, xmax]}]}
box_2d is normalized to 0-1000 on image 1 and must enclose every stroke, dot and tail of the piece."""
RULES = """Rules
- kind "sfx": hand-drawn onomatopoeia or mimetic lettering. kind "text": other Japanese that was missed (dialogue, narration, handwritten asides).
- Do list faint or small lettering that belongs to the scene: white letters on gray, chalk on a blackboard, signs, notes, tiny asides in corners,
  and the one or two handwritten words that often sit on or just outside a balloon outline.
- Ignore copyright lines, credits, page numbers, watermarks, leftover furigana, erasing residue, and Korean text that is already there.
- A sound effect is often broken into pieces far apart, e.g. 「ギィ」 at the top left and 「ン」 at the lower right. List every separated piece
  as its own item with the same group number. A large ン is just a short slab plus one long diagonal stroke and easily passes for artwork: look for it
  whenever a sound effect seems unfinished.
- Letters that stand together are one item.
- korean: natural Korean comic onomatopoeia for this scene, not a transliteration. The pieces of one group must join into one Korean word:
  for 「ギィ」 + detached 「ン」 write "까" at the first piece and the bare consonant "ㅇ" at the ン piece (never 앙), so the reader sees 까…ㅇ.
- The same sound written twice (「ボロ…」 and another 「ボロ…」) is two groups, each with its own complete Korean word. Only pieces of one
  unfinished word share a group.
- big: true if the lettering takes up more than about 3% of the page."""
FIND = """Image 1 is a manga page whose dialogue has already been replaced with Korean. Image 2 is the untouched Japanese original.
Images 3 and 4 are the upper and lower halves of image 1, enlarged.
Find all Japanese lettering that REMAINS on image 1.
""" + RULES + "\n" + FORMAT
CHECK = """Image 1 is a manga page whose dialogue has already been replaced with Korean. Image 2 is the same page with numbered red boxes around
the Japanese lettering found so far. Images 3 and 4 are the upper and lower halves of image 1, enlarged.
Current list: {items}
"presets" are the Korean renderings this publisher usually uses. Prefer one of them when it fits the scene.
Check it strictly and return the full corrected list: add pieces that were missed (especially a detached ン, ッ or long mark), remove boxes that
hold no Japanese lettering, fix boxes that cut off strokes, and fix wrong readings or unnatural Korean.
""" + RULES + "\n" + FORMAT

REFINE = """The image is one Japanese manga page (read right to left). Below is a rough candidate list of lettering that an artist will redraw in Korean.
Its boxes are often shifted or split and some readings are wrong. Make the FINAL list by looking at the picture itself.
Include every piece of HAND-DRAWN lettering: sound effects and mimetic words (big and small), handwritten mumbles and asides, sighs, writing on things, drawn chapter titles.
Exclude: dialogue, thoughts and narration set in a regular printed typeface (even bold), furigana, page numbers, credits, website watermarks, drawing strokes and motion lines.
One word or phrase is ONE item, but letters of one word that stand far apart are separate items; the same sound drawn at separate places is separate items.
Read each one again letter by letter, including the small ッ ァ and the dakuten.
Candidates: {items}
Return JSON only: {"items": [{"reading": "…", "korean": "<short natural Korean for this scene; keep a good candidate>", "kind": "sfx|text", "big": false,
 "place": "<where, in Korean, short>", "scene": "<in Korean, max 15 characters>", "box_2d": [ymin, xmin, ymax, xmax]}]}
box_2d is normalized 0-1000 on this image and must tightly enclose ALL strokes of that piece and nothing else. big is true only for lettering that
dominates a panel. "text" is for handwritten phrases and writing on things, "sfx" for sounds and mimetic words."""
REREAD = """Image 1 is a Japanese manga page (read right to left). Image 2 shows {n} numbered close-ups of hand-drawn lettering cut from it.
For every number, read the letters strictly as drawn in the close-up (kana one by one, with dakuten, handakuten, small ッ ァ ィ ゥ ォ, ー and …).
Similar shapes are easily confused: シ/ツ, ソ/ン, ス/フ/ワ/ク, ボ/ポ/ホ, ゴ/コ, ヒ/ピ/ビ, サ/ザ/ガ.
Then find it on image 1, see what happens there, and give the Korean that a professionally lettered Korean edition would use: a short natural
onomatopoeia or mimetic word for sounds (no transliteration, no invented syllables), a natural spoken phrase for handwriting. Use the same Korean for
the same word with the same meaning. When one word is scattered over several close-ups, split its Korean over them.
Return JSON only: {"items": [{"n": 1, "reading": "…", "korean": "…"}]}
If a close-up holds no hand-drawn letters, or only dialogue in a printed typeface, or a website watermark, return reading "" for it."""
TILES = """Images 1 to 6 are overlapping enlarged parts of ONE manga page (left and right of the top, middle and bottom), with contrast raised so
that faint lettering shows. Image 7 is the untouched Japanese original of the whole page. The dialogue has already been replaced with Korean.
List every piece of Japanese lettering still visible on images 1 to 6. Look especially for what is easily overlooked: white letters on gray,
gray or chalk writing on a blackboard, small handwriting in corners or beside a character, writing on signs, screens and paper, chapter titles.
Text that is one phrase is one item, even if it runs over several lines. Do not report drawing strokes, hatching or motion lines as letters:
report a piece only if you can read it, and check it against image 7.
""" + RULES + """
Return JSON only:
{"items": [{"image": 1, "kind": "sfx|text", "reading": "<Japanese exactly as written>", "korean": "<natural Korean>", "place": "<where, in Korean, short>",
 "scene": "<in Korean, max 15 characters>", "big": false, "box_2d": [ymin, xmin, ymax, xmax]}]}
box_2d is normalized to 0-1000 on the image named in "image"."""

TYPED = """Image 1 is an untouched Japanese manga page. Image 2 is the same page with numbered boxes around texts that were typeset as dialogue in a plain font.
The texts: {texts}
Pick EVERY number whose Japanese lettering in image 1 is hand-lettered or drawn, so an artist should redraw it in Korean:
- hand-drawn sound effects and mimetic words (also small ones, also inside a balloon-like shape)
- handwritten speech, mumbled asides, thoughts, sighs and breaths, long or short, wherever they are
- writing on things in the scene, handwritten or printed: blackboard, sign, poster, clothes, book, screen, package
- handwritten labels, arrows with notes and captions drawn onto the picture
- a chapter number and chapter title laid over the picture on a chapter's opening page (one item; keep the whole title, natural Korean)
Do NOT pick text set in a regular printed typeface (even-width mincho or gothic type, neatly aligned columns): dialogue in balloons, narration in
boxes and printed narration directly on the picture stay editable text, also when the type is bold or large. Judge by the letter shapes, not by
where the text sits. Do not pick the small running title printed at the page edge on many pages.
Return JSON only: {"items": [{"n": 1, "reading": "<Japanese>", "korean": "<natural Korean; for sounds a Korean onomatopoeia fitting this scene>",
 "place": "<where and what it looks like, in Korean, short>", "big": false}]}"""


def leftover_summary(project: Path, ids: list[str]) -> str:
    """남은 일본어가 있는 쪽과 번역이 비어 있는 영역을 쪽 번호로 모은다. 쪽별 출력이 길어 앞부분을 놓치기 쉬워 마지막에 적는다."""
    def load(name: str) -> dict:
        path = project / f"work/json/{name}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    left = [image_id for image_id in ids if load(f"{image_id}_sfx_left").get("items")]
    empty = []
    for image_id in ids:
        page = load(f"{image_id}_integrated")
        # 조각으로 나뉜 번역은 sentence_id가 901처럼 달라 원래 영역 번호로 맞춘다.
        done = {row.get("source_region_id") or row.get("sentence_id") for row in page.get("clusters", []) if str(row.get("text_translated") or "").strip()}
        edited = load(f"{image_id}_overlay_guidance").get("regions_by_ref", {})
        if page and any(region["region_id"] not in done and region.get("region_ref") not in edited and not region.get("preserve_original")
                        for region in load(f"{image_id}_regions").get("regions", [])):
            empty.append(image_id)
    return f"남은 일본어 {len(left)}쪽: {' '.join(left) or '없음'}\n번역이 빈 영역 {len(empty)}쪽(그림인지 대사인지 눈으로 확인): {' '.join(empty) or '없음'}"


def typed_texts(project: Path, image_id: str) -> list[dict]:
    """앱이 대사로 넣은 글과 원문 자리. 번역이 없거나 이미 숨긴 글은 뺀다."""
    def load(name: str) -> object:
        path = project / f"work/json/{image_id}_{name}.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    regions = {region.get("region_ref"): region for region in (load("regions") or {}).get("regions", [])}
    groups = {int(group.get("cluster_id", index)): group for index, group in enumerate(load("text_groups") or [], 1)}
    manual = (load("overlay_guidance") or {}).get("regions_by_ref") or {}
    found = []
    for cluster in (load("integrated") or {}).get("clusters", []):
        ref = cluster.get("source_region_ref")
        region = regions.get(ref)
        override = (manual.get(ref) or {}).get("text_override")
        if not region or not str(cluster.get("text_translated") or "").strip() or (isinstance(override, str) and not override.strip()):
            continue
        rect = region.get("unboxed_rect") if region.get("type") == "unboxed" else None
        if not rect:
            own = [groups.get(int(anchor), {}) for anchor in region.get("anchor_ids", [])]
            # 큰 손글씨는 글자 줄이 일부 획(`ブーーッ`의 `ッ`)만 잡히기도 한다. 묶음 상자까지 합쳐야 다시 그린 글씨가 잘리지 않는다
            boxes = [line["bbox"][:4] for group in own for line in group.get("lines") or []]
            boxes += [group["tight_rect"][:4] for group in own if boxes and group.get("tight_rect")]
            if not boxes and cluster.get("union_bbox"):  # 자동으로 나뉜 조각(`…/s0`)에는 글자 줄이 따로 없다
                boxes = [cluster["union_bbox"]]
            if not boxes:
                continue
            x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
            rect = [x, y, max(b[0] + b[2] for b in boxes) - x, max(b[1] + b[3] for b in boxes) - y]
        found.append({"hide": ref, "reading": str(cluster.get("text") or "").replace("\n", ""), "korean": str(cluster["text_translated"]).replace("\n", " "),
                      "rect": [int(v) for v in rect], **({"balloon": region["bubble_rect"], "polygon": region["polygon"]} if region.get("type") == "bubble" and region.get("polygon") else {})})
    # 한 영역을 여러 대사가 나눠 쓰면 하나만 숨길 수 없다
    refs = [item["hide"] for item in found]
    return [item for item in found if refs.count(item["hide"]) == 1]


def is_textured(original: np.ndarray, polygon: list[list[int]]) -> bool:
    """말풍선 안쪽이 흰색·고른 회색이 아니라 무늬나 집중선, 그러데이션인지. 고른 바탕은 앱이 그 색으로 칠하므로 AI가 필요 없다."""
    mask = np.zeros(original.shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.array(polygon, np.int32).reshape(-1, 1, 2)], 255)
    values = cv2.cvtColor(original, cv2.COLOR_BGR2GRAY)[mask > 0]
    if not values.size:
        return False
    level = int(np.bincount(values, minlength=256).argmax())
    return bool((np.abs(values.astype(np.int16) - level) <= 10).mean() < TEXTURED_RATIO)


def painted_asides(texts: list[dict], original: np.ndarray, taken: set[int]) -> list[dict]:
    """그림 위 인쇄체 내레이션인데 말풍선으로 잡혀 배경까지 하얗게 칠해진 글. AI로 글자만 지워 배경을 되살리고, 한국어는 앱 글자로 남긴다."""
    return [{"group": 900 + n, "kind": "aside", "reading": text["reading"], "full": text["reading"], "korean": "", "typed_korean": text["korean"], "place": "", "scene": "",
             "big": False, "rect": text["rect"], "own": text["hide"], "zone": text["balloon"], "pad": 0}
            for n, text in enumerate(texts, 1) if n not in taken and text.get("polygon") and any(c.isalnum() for c in text["reading"]) and is_textured(original, text["polygon"])]


def find_typed(project: Path, image_id: str, original: np.ndarray, model: str, retries: list[str]) -> list[dict]:
    texts = typed_texts(project, image_id)
    if not texts:
        return []
    listed = [{"n": n, "japanese": text["reading"], "korean": text["korean"]} for n, text in enumerate(texts, 1)]
    with tempfile.TemporaryDirectory() as tmp:
        paths = [str(Path(tmp) / name) for name in ("original.jpg", "boxes.jpg")]
        for path, image in zip(paths, (original, draw_boxes(original, [{**text, "kind": "sfx"} for text in texts]))):
            cv2.imwrite(path, image, [cv2.IMWRITE_JPEG_QUALITY, 90])
        data = ask_model(paths, TYPED.replace("{texts}", json.dumps(listed, ensure_ascii=False)), model, retries)
    picked = []
    for item in (data.get("items") if isinstance(data, dict) else data) or []:
        number = item.get("n") if isinstance(item, dict) else None
        if isinstance(number, int) and 1 <= number <= len(texts):
            text = texts[number - 1]
            picked.append({"group": 900 + number, "kind": "sfx", "reading": text["reading"], "full": text["reading"], "korean": str(item.get("korean") or text["korean"]).strip(),
                           "typed_korean": text["korean"], "place": str(item.get("place") or ""), "scene": "", "big": bool(item.get("big")), "rect": text["rect"], "hide": text["hide"]})
    return picked + painted_asides(texts, original, {item["group"] - 900 for item in picked})


def close_ups(original: np.ndarray, items: list[dict], cell: int = 300, columns: int = 5) -> np.ndarray:
    """글씨마다 번호를 붙여 확대한 그림을 한 장에 모은다."""
    cells = []
    for number, item in enumerate(items, 1):
        x, y, w, h = item["rect"]
        pad = max(12, round(0.12 * max(w, h)))
        crop = original[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
        scale = cell / max(crop.shape[:2])
        crop = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)[:cell, :cell]
        canvas = np.full((cell + 40, cell + 10, 3), 255, np.uint8)
        canvas[38:38 + crop.shape[0], :crop.shape[1]] = crop
        cv2.putText(canvas, str(number), (2, 32), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 255), 3)
        cells.append(canvas)
    cells += [np.full((cell + 40, cell + 10, 3), 255, np.uint8)] * (-len(cells) % columns)
    return np.vstack([np.hstack(cells[i:i + columns]) for i in range(0, len(cells), columns)])


def refine(original: np.ndarray, candidates: list[dict], model: str, retries: list[str]) -> list[dict]:
    """여러 그림을 함께 준 요청의 상자는 자주 빗나간다. 원본 한 장만 놓고 목록과 상자를 다시 정하고, 확대한 글씨로 읽기와 번역을 다시 정한다."""
    if not candidates:
        return []
    height, width = original.shape[:2]
    zoom = max(1.0, min(1.5, 2100 / height))
    listed = [{"reading": item["full"] or item["reading"], "korean": item["korean"], "rough_box_2d": [round(1000 * v) for v in (
        item["rect"][1] / height, item["rect"][0] / width, (item["rect"][1] + item["rect"][3]) / height, (item["rect"][0] + item["rect"][2]) / width)]} for item in candidates]
    with tempfile.TemporaryDirectory() as tmp:
        page, sheet = str(Path(tmp) / "page.jpg"), str(Path(tmp) / "close.jpg")
        cv2.imwrite(page, cv2.resize(original, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC), [cv2.IMWRITE_JPEG_QUALITY, 92])
        items = clean_items(ask_model([page], REFINE.replace("{items}", json.dumps(listed, ensure_ascii=False)), model, retries), width, height)
        if not items:
            return []
        cv2.imwrite(sheet, close_ups(original, items), [cv2.IMWRITE_JPEG_QUALITY, 92])
        data = ask_model([page, sheet], REREAD.replace("{n}", str(len(items))), model, retries)
    answers = {answer.get("n"): answer for answer in (data.get("items") if isinstance(data, dict) else data) or [] if isinstance(answer, dict)}
    kept = []
    for number, item in enumerate(items, 1):
        answer = answers.get(number)
        if answer is not None:
            item["reading"] = item["full"] = str(answer.get("reading") or "").strip()
            item["korean"] = str(answer.get("korean") or item["korean"]).strip()
        if item["reading"]:
            kept.append({**item, "group": len(kept) + 1})
    return kept


def link_typed(items: list[dict], typed: list[dict]) -> tuple[list[dict], list[dict]]:
    """앱이 이미 대사로 넣은 글과 같은 글씨는 앱 글자를 숨길 수 있게 from_dialogue로 옮긴다. (남은 효과음, 대사로 들어간 글씨)를 돌려준다."""
    def plain(text: str) -> str:
        return re.sub(r"[\W_ー]+", "", text)

    rest, linked = [], []
    for item in items:
        best = None
        for text in typed:
            share = overlap_share(item["rect"], text["rect"])
            same = SequenceMatcher(None, plain(item["reading"]), plain(text["reading"])).ratio() if plain(text["reading"]) else 0
            size = item["rect"][2] * item["rect"][3] / max(1, text["rect"][2] * text["rect"][3])
            # 읽기가 달라도 자리가 꼭 맞으면 같은 글씨다
            if (share > 0.5 and (same > 0.45 or 0.5 < size < 2)) or (share > 0.3 and same > 0.75):
                best = max(best or (0, text), (share, text), key=lambda pair: pair[0])
        if best:
            linked.append({**item, "group": 900 + item["group"], "kind": "sfx", "typed_korean": best[1]["korean"], "hide": best[1]["hide"]})
        else:
            rest.append(item)
    return rest, linked


def tile_rects(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """쪽 전체를 덮는 겹치는 조각 6개(세로 3 × 가로 2)."""
    w, h = round(width * 0.55), round(height * 0.4)
    return [(x, y, w, h) for y in (0, (height - h) // 2, height - h) for x in (0, width - w)]


def raise_contrast(image: np.ndarray) -> np.ndarray:
    """회색 바탕의 흰 글씨처럼 옅은 글이 드러나게 구역별로 대비를 올린다."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(cv2.createCLAHE(2.5, (6, 6)).apply(gray), cv2.COLOR_GRAY2BGR)


def overlap_share(a: list[int], b: list[int]) -> float:
    """겹친 넓이를 작은 쪽 넓이로 나눈 값."""
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / max(1, min(a[2] * a[3], b[2] * b[3]))


def tile_items(data: object, tiles: list[tuple[int, int, int, int]]) -> list[dict]:
    """조각 좌표를 쪽 좌표로 옮기고, 겹치는 조각에서 두 번 나온 글은 넓은 상자 하나만 남긴다."""
    raw = data.get("items") if isinstance(data, dict) else data
    found = []
    for item in raw if isinstance(raw, list) else []:
        try:
            number = int(item["image"])
        except (KeyError, TypeError, ValueError):
            continue
        if not 1 <= number <= len(tiles):
            continue
        x, y, w, h = tiles[number - 1]
        for cleaned in clean_items([item], w, h):
            rect = cleaned["rect"]
            found.append({**cleaned, "rect": [rect[0] + x, rect[1] + y, *rect[2:]]})
    found.sort(key=lambda item: -item["rect"][2] * item["rect"][3])
    kept: list[dict] = []
    for item in found:
        if all(overlap_share(item["rect"], other["rect"]) < 0.4 for other in kept):
            kept.append(item)
    return kept


def known_renderings(reading: str) -> list[dict]:
    """읽기가 같은 후보만. 앞부분만 같은 후보(「グッ」에 「グサッ」의 푹)는 여기서는 방해가 된다."""
    return [item for item in preset_matches(reading, 6) if item["source"] == "preset"]


def join_pieces(pieces: list[str]) -> str:
    """떨어뜨려 그린 조각을 한 낱말로 잇는다. 받침만 따로 있으면(까 + ㅇ) 앞 글자에 붙인다(깡)."""
    word = ""
    for piece in (text.strip("….~ ") for text in pieces):
        final = {"ㄱ": 1, "ㄴ": 4, "ㅇ": 21, "ㅅ": 19, "ㅋ": 24}.get(piece)
        if final and word and "가" <= word[-1] <= "힣" and (ord(word[-1]) - 0xAC00) % 28 == 0:
            word = word[:-1] + chr(ord(word[-1]) + final)
        else:
            word += piece
    return word


def learn(project: Path, work: str) -> tuple[int, int]:
    """확인을 마친 쪽의 효과음을 어휘집에 더한다. (새 항목 수, 전체 항목 수)를 돌려준다. 여러 번 실행해도 같은 쪽을 두 번 세지 않는다."""
    entries = load_lexicon()
    before = len(entries)
    for path in sorted((project / "work/json").glob("*_sfx.json")):
        page = json.loads(path.read_text(encoding="utf-8"))
        if not page.get("reviewed_by"):
            continue
        words: dict[tuple, list[dict]] = {}
        for item in page["items"]:
            if item["kind"] == "sfx" and item["korean"]:
                words.setdefault((item["group"], item["full"]), []).append(item)
        for (_group, full), pieces in words.items():
            korean = join_pieces([piece["korean"] for piece in pieces])
            entry = next((e for e in entries if normalize_reading(e["reading"]) == normalize_reading(full) and e["korean"] == korean), None)
            if entry is None:
                entry = {"reading": full, "korean": korean, "scene": pieces[0].get("scene", ""), "tags": [], "seen": []}
                entries.append(entry)
            seen = f"{work} {path.name.removesuffix('_sfx.json')}"
            if seen not in entry["seen"]:
                entry["seen"].append(seen)
    entries.sort(key=lambda entry: (normalize_reading(entry["reading"]), entry["korean"]))
    LEXICON_PATH.write_text(json.dumps({"entries": entries}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(entries) - before, len(entries)


def clean_items(data: object, width: int, height: int) -> list[dict]:
    """모델 응답을 픽셀 좌표 목록으로 바꾼다. 좌표가 없거나 넓이가 없는 항목은 버린다."""
    raw = data.get("items") if isinstance(data, dict) else data
    items = []
    for item in raw if isinstance(raw, list) else []:
        try:
            y1, x1, y2, x2 = (min(1000.0, max(0.0, float(v))) for v in item["box_2d"][:4])
        except (KeyError, TypeError, ValueError):
            continue
        x1, x2, y1, y2 = *sorted((x1, x2)), *sorted((y1, y2))
        rect = [round(x1 * width / 1000), round(y1 * height / 1000), round((x2 - x1) * width / 1000), round((y2 - y1) * height / 1000)]
        if min(rect[2:]) < 4:
            continue
        full = str(item.get("full") or item.get("reading") or "").strip()
        items.append({
            "group": item.get("group") or len(items) + 1,
            "kind": "text" if item.get("kind") == "text" else "sfx",
            "reading": str(item.get("reading") or "").strip(),
            "full": full,
            "korean": str(item.get("korean") or "").strip(),
            "place": str(item.get("place") or "").strip(),
            "scene": str(item.get("scene") or "").strip(),
            "big": bool(item.get("big")),
            "rect": rect,
        })
    return items


def draw_boxes(page: np.ndarray, items: list[dict]) -> np.ndarray:
    out = page.copy()
    line = max(3, round(max(page.shape[:2]) / 350))
    for number, item in enumerate(items, 1):
        x, y, w, h = item["rect"]
        color = (0, 0, 255) if item["kind"] == "sfx" else (220, 110, 0)
        cv2.rectangle(out, (x, y), (x + w, y + h), color, line)
        size = line * 0.35
        (tw, th), _ = cv2.getTextSize(str(number), cv2.FONT_HERSHEY_SIMPLEX, size, line)
        top = min(max(0, y), out.shape[0] - th - 2 * line)
        cv2.rectangle(out, (x, top), (x + tw + 2 * line, top + th + 2 * line), color, -1)
        cv2.putText(out, str(number), (x + line, top + th + line), cv2.FONT_HERSHEY_SIMPLEX, size, (255, 255, 255), line)
    return out


def ask_model(paths: list[str], prompt: str, model: str, retries: list[str]) -> object:
    for turn, wait in enumerate(RETRY_WAITS):
        time.sleep(wait)
        try:
            return _run_model_json(paths, prompt, 0.0, model)[0]
        except Exception as exc:  # noqa: BLE001 - 사유를 남기고 정해 둔 횟수만 다시 보낸다
            retries.append(f"{type(exc).__name__}: {str(exc)[:120]}")
            if turn == len(RETRY_WAITS) - 1:
                raise
    return None


def find_left(page: np.ndarray, original: np.ndarray, model: str, retries: list[str]) -> list[dict]:
    """쪽을 6조각으로 확대해 아직 남은 일본어를 찾는다."""
    height, width = page.shape[:2]
    tiles = tile_rects(width, height)
    zoom = max(1.0, min(2.0, 1300 / tiles[0][2]))
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for number, (x, y, w, h) in enumerate(tiles, 1):
            paths.append(str(Path(tmp) / f"{number}.jpg"))
            crop = raise_contrast(page[y:y + h, x:x + w])
            cv2.imwrite(paths[-1], cv2.resize(crop, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC), [cv2.IMWRITE_JPEG_QUALITY, 90])
        paths.append(str(Path(tmp) / "original.jpg"))
        cv2.imwrite(paths[-1], original, [cv2.IMWRITE_JPEG_QUALITY, 90])
        return tile_items(ask_model(paths, TILES, model, retries), tiles)


def screen_page(final_path: Path, original_path: Path, model: str, retries: list[str]) -> dict:
    page, original = cv2.imread(str(final_path)), cv2.imread(str(original_path))
    if page is None or original is None:
        raise ValueError("완성본이나 원본을 읽을 수 없습니다")
    height, width = page.shape[:2]
    with tempfile.TemporaryDirectory() as tmp:
        def save(name: str, image: np.ndarray, scale: float = 1.0) -> str:
            path = str(Path(tmp) / f"{name}.jpg")
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale != 1 else image
            cv2.imwrite(path, image, [cv2.IMWRITE_JPEG_QUALITY, 90])
            return path

        def ask(paths: list[str], prompt: str) -> list[dict]:
            return clean_items(ask_model(paths, prompt, model, retries), width, height)

        overlap = height // 12
        zoom = max(1.0, min(2.0, 1600 / width))
        whole = save("page", page)
        halves = [save("upper", page[:height // 2 + overlap], zoom), save("lower", page[height // 2 - overlap:], zoom)]
        first = ask([whole, save("original", original), *halves], FIND)
        listed = [{"n": n, **{k: item[k] for k in ("group", "kind", "reading", "full", "korean", "place")}, "presets": [f"{p['text']}({p['note']})" for p in known_renderings(item["full"])] if item["kind"] == "sfx" else []} for n, item in enumerate(first, 1)]
        items = ask([whole, save("boxes", draw_boxes(page, first)), *halves], CHECK.replace("{items}", json.dumps(listed, ensure_ascii=False)))
    top_group = max((int(item["group"]) for item in items if str(item["group"]).isdigit()), default=0)
    for item in find_left(page, original, model, retries):
        if all(overlap_share(item["rect"], other["rect"]) < 0.3 for other in items):
            top_group += 1
            items.append({**item, "group": top_group, "found_by": "tiles"})
    for item in items:
        if item["kind"] == "sfx":
            item["presets"] = [preset["text"] for preset in known_renderings(item["full"])]
    return {"model": model, "size": [width, height], "first_count": len(first), "items": items}


def original_path(project: Path, image_id: str) -> Path:
    return next(path for path in (project / "input").iterdir() if path.stem == image_id)


def page_path(project: Path, image_id: str) -> Path:
    """대사를 넣은 완성본. 글자가 없어 완성본이 만들어지지 않은 쪽은 원본을 본다(효과음만 있는 쪽을 놓치지 않게)."""
    final = project / f"output/final/{image_id}_final.jpg"
    return final if final.exists() else original_path(project, image_id)


def write_sheet(project: Path, ids: list[str]) -> Path:
    out = project / "work/sfx_screen"
    out.mkdir(parents=True, exist_ok=True)
    cards, sfx_pages, total = [], 0, 0
    for image_id in ids:
        path = project / f"work/json/{image_id}_sfx.json"
        if not path.exists():
            continue
        saved = json.loads(path.read_text(encoding="utf-8"))
        items = saved["items"] + (saved.get("from_dialogue") or [])
        sfx_pages += bool(items)
        total += len(items)
        if not items:
            continue
        cv2.imwrite(str(out / f"{image_id}.jpg"), draw_boxes(cv2.imread(str(page_path(project, image_id))), items), [cv2.IMWRITE_JPEG_QUALITY, 85])
        rows = "".join(
            f"<tr><td>{n}</td><td>{html.escape(i['reading'])}{' <small>(' + html.escape(i['full']) + ')</small>' if i['full'] != i['reading'] else ''}</td>"
            f"<td><b>{html.escape(i['korean'])}</b></td><td>{'대사로 들어간 그림 글씨' if i.get('hide') else '놓친 글' if i['kind'] == 'text' else '큰 효과음' if i['big'] else '효과음'}</td>"
            f"<td>{html.escape(i['place'])}</td><td>{html.escape(', '.join(i.get('presets', [])))}</td></tr>" for n, i in enumerate(items, 1))
        cards.append(f"<section><img src='{html.escape(image_id)}.jpg' loading='lazy'><div><h2>{html.escape(image_id)}</h2><table><tr><th>번호</th><th>일본어</th>"
                     f"<th>그릴 한국어</th><th>종류</th><th>자리</th><th>대응표 후보</th></tr>{rows}</table></div></section>")
    page = out / "index.html"
    page.write_text("<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>효과음 스크리닝</title>"
                    "<style>:root{color-scheme:light dark}body{font:15px/1.5 sans-serif;margin:24px}section{display:flex;flex-wrap:wrap;gap:20px;margin:0 0 32px;border-top:1px solid #8886;padding-top:16px}"
                    "img{width:min(480px,100%);align-self:flex-start}td,th{padding:4px 10px;text-align:left;border-bottom:1px solid #8884}</style>"
                    f"<h1>효과음 스크리닝</h1><p>{len(ids)}쪽 중 {sfx_pages}쪽에서 {total}개를 찾았습니다. 빨간 상자는 효과음, 파란 상자는 번역에서 빠진 글입니다.</p>" + "".join(cards), encoding="utf-8")
    return page


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", type=Path, help="프로젝트 폴더 또는 프로젝트 번호")
    parser.add_argument("--stage", choices=("all", "screen", "left", "typed", "sheet", "learn"), default="all")
    parser.add_argument("--ids", nargs="*", help="쪽 ID. 비우면 모든 쪽")
    parser.add_argument("--model", default=MODEL)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--work", help="learn에서 어휘집에 남길 작품 이름")
    parser.add_argument("--force", action="store_true", help="저장된 목록이 있어도 다시 찾는다(직접 고친 내용도 덮어쓴다)")
    args = parser.parse_args()
    project = args.project.expanduser()
    if not project.is_dir():
        project = PROJECTS_DIR / args.project
    if not (project / "work/json").is_dir():
        parser.error(f"프로젝트를 찾지 못했습니다: {args.project}")
    if args.stage == "learn":
        if not args.work:
            parser.error("--stage learn에는 --work 작품 이름이 필요합니다")
        added, total = learn(project, args.work)
        print(f"어휘집에 새 항목 {added}개, 전체 {total}개: {LEXICON_PATH}")
        return
    ids = args.ids or sorted(path.stem for path in (project / "input").iterdir() if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"})
    failed = 0
    if args.stage != "sheet":
        retries: list[str] = []
        lock = threading.Lock()
        started = time.time()

        def run(image_id: str) -> str:
            if args.stage == "typed":
                items = find_typed(project, image_id, cv2.imread(str(original_path(project, image_id))), args.model, retries)
                (project / f"work/json/{image_id}_sfx_typed.json").write_text(json.dumps({"model": args.model, "from_dialogue": items}, ensure_ascii=False, indent=2), encoding="utf-8")
                return " / ".join(f"{i['reading']}→{i['korean']}(앱: {i['typed_korean']})" for i in items) or "없음"
            if args.stage == "left":
                items = find_left(cv2.imread(str(page_path(project, image_id))), cv2.imread(str(original_path(project, image_id))), args.model, retries)
                (project / f"work/json/{image_id}_sfx_left.json").write_text(json.dumps({"model": args.model, "items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
                return " / ".join(f"{i['reading']}→{i['korean']}" for i in items) or "없음"
            target = project / f"work/json/{image_id}_sfx.json"
            if target.exists() and not args.force:
                return "이미 있음"
            result = screen_page(page_path(project, image_id), original_path(project, image_id), args.model, retries)
            original = cv2.imread(str(original_path(project, image_id)))
            typed = find_typed(project, image_id, original, args.model, retries)
            drawn = refine(original, result["items"] + [item for item in typed if item.get("hide")], args.model, retries)
            result["items"], linked = link_typed(drawn, typed_texts(project, image_id))
            for item in result["items"]:
                item["presets"] = [preset["text"] for preset in known_renderings(item["full"])] if item["kind"] == "sfx" else []
            result["from_dialogue"] = linked + [item for item in typed if item.get("kind") == "aside" and item.get("own") not in {found["hide"] for found in linked}]
            with lock:
                target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return " / ".join(f"{i['reading']}→{i['korean']}" for i in result["items"] + result["from_dialogue"]) or "없음"

        with ThreadPoolExecutor(max(1, args.workers)) as pool:
            jobs = {pool.submit(run, image_id): image_id for image_id in ids}
            for job in as_completed(jobs):
                try:
                    print(jobs[job], job.result(), flush=True)
                except Exception as exc:  # noqa: BLE001 - 한 쪽이 실패해도 나머지는 계속한다
                    failed += 1
                    print(jobs[job], "실패", type(exc).__name__, str(exc)[:200], flush=True)
        limited = sum("429" in line or "RESOURCE_EXHAUSTED" in line for line in retries)
        print(f"{len(ids)}쪽, {time.time() - started:.0f}초, 다시 보낸 요청 {len(retries)}번(429는 {limited}번), 실패 {failed}쪽")
        if args.stage == "left":
            print(leftover_summary(project, ids))
    if args.stage not in ("screen", "left", "typed"):
        print("확인 화면:", write_sheet(project, ids))
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
