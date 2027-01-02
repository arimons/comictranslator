#!/usr/bin/env python3
"""확인을 마친 효과음 목록(scripts/sfx_screen.py)대로 효과음만 다시 그려 대사 아래층에 얹는다(유료 이미지 호출, 쪽당 1회).

대사까지 렌더한 쪽을 통째로 이미지 모델에 보내고, 돌아온 그림에서 목록의 자리 근처에서 실제로 바뀐 곳만 배경 복원 패치로 남긴다.
같은 요청으로 그림 위의 글(텍스트 기반 영역)도 지우게 한다. 그 자리는 원본으로 되돌려 보내고, 한글은 앱이 글자로 얹는다.
말풍선 안의 글은 앱이 지우므로 보내지 않는다.
효과음마다 패치가 따로라 편집기에서 하나씩 되돌릴 수 있고, 대사를 나중에 고치거나 영역을 나눠도 다시 그릴 필요가 없다.
work/json/<id>_sfx.json의 reviewed_by가 비어 있는 쪽은 그리지 않는다. 이미 그린 쪽은 건너뛰므로 중단 뒤 이어서 실행할 수 있다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from pipeline.image_store import find_image, image_file, link_image, save_image  # noqa: E402

load_dotenv(ROOT / ".env")

RATE_WAITS = (0, 30, 45, 60, 60, 90, 90, 120)  # 429는 건너뛰지 않고 기다렸다가 같은 쪽을 다시 보낸다
DIFF_LEVEL = 40        # 흐린 밝기 차이가 이보다 크면 바뀐 곳으로 본다(0-255)
INK_LEVEL = 40         # 획으로 보는 밝기 차이
INK_SLACK_RATIO = 0.03  # 원래 글씨 상자에서 이만큼 벗어난 획까지 말풍선 위에 올린다
FAINT_LEVEL = 14       # 목록의 상자 안에서는 회색 바탕의 흰 글씨처럼 옅은 변화도 살린다
MIN_AREA_RATIO = 0.0002  # 쪽 넓이 대비 이보다 작은 변화는 버린다
WEAK_LEVEL, WEAK_AREA_RATIO = 18, 0.00005  # 상자 바로 곁(SLACK_RATIO)에서는 숨소리 같은 작은 글자도 잡도록 기준을 낮춘다
SLACK_RATIO = 0.03
ART_RATIO = 0.06       # 글자 둘레가 이보다 많이 어두우면 그림 위의 글로 본다
ERASE_PAD_RATIO = 0.012
SPILL_RATIO = 0.04     # 다시 그린 글씨가 원문 자리에서 이만큼 벗어난 획까지 가져온다
HANGUL_SCALE = 0.85    # 앱 글꼴 대사와 어울리도록 한글을 원문 글자보다 조금 작게 그리게 한다(넓이 비율)
SHRINK = 0.85          # 고른 바탕의 작은 글씨를 이만큼 줄여 얹는다. 지시문으로는 모델이 원문 자리를 늘 꽉 채운다
# 물건에 적힌 글씨는 물건 크기에 맞아야 하고, 설명 그림의 글씨는 옆 그림까지 함께 줄어든다
ON_OBJECT = re.compile("간판|화면|알림|표지|네임택|명찰|문패|칠판|안내문|안내장|안내판|손에 든 안내|원고지|상자|설명도|티셔츠|등판|스웨터|현수막|깃발|포스터|메뉴|트럭|똥 그림|화살표|문자 메시지|달력|시간표|책등|띠지|쇼핑백|팻말|메시지|날짜|캘린더|제목|그래프|그림 아래|작은 손그림")
FLAT_RATIO = 0.93      # 글씨 둘레가 이보다 고르지 않으면 무늬나 그림 위로 보고 줄이지 않는다
NEAR_RATIO = 0.08      # 목록의 상자에서 긴 변의 이 비율 안에 있는 변화만 그 효과음으로 본다
PROMPT = """Edit this manga page. The Korean dialogue is already finished: leave every Korean word, bubble, panel and all artwork exactly as they are.
Only replace the remaining Japanese lettering listed below with correctly formed Hangul, in place, at the same angle, colour and hand-drawn style.
Copy the look of the original lettering exactly: if its strokes are hollow outlines, grey, or have a white or double contour, the Hangul must be too.
Match the stroke thickness as well: thin, light handwriting stays thin and light. Never make the Hangul bolder than the original.
Letter size: one Hangul syllable is no larger than one kana of the original, and slightly smaller is better. Korean usually needs fewer letters, so the text
takes up less room than the Japanese did. Do not enlarge or stretch it to fill the old space: keep it centred there and leave the rest as clean background.
Remove every kana and kanji stroke of the listed lettering and restore the artwork behind it. Do not add any other marks.
Pieces marked with the same word number are one sound effect drawn apart: draw at each place only the Hangul given for that piece.
A single consonant such as ㅇ is a dropped final consonant: draw just that consonant, large, as a hand-brushed shape.
"""


STYLE_PROMPT = """Each image is one piece of hand-drawn Japanese lettering cropped from a manga page, in order: {names}.
Describe only how the lettering itself is drawn, so that another artist can letter a different word in exactly the same look.
Return JSON only: {"styles": [{"n": 1, "fill": "black|white|grey|screentone|colour", "outline": "<every contour layer from the inside out, with thickness, e.g. none / thick black / thin black then thick grey halo / white halo>",
 "look": "<max 20 English words: inside of the strokes, contour colour and thickness, halo, brush or pen or marker, stroke ends, texture>"}]}
Look closely at the inside of the strokes. Hollow letters, drawn as contours whose inside is the paper white, are fill "white" with a black outline, never fill "black"."""


def read_styles(original: np.ndarray, items: list[dict], work_dir: Path) -> None:
    """효과음마다 글자 외형(속, 외곽선, 붓 느낌)을 원본에서 읽어 item["style"]에 적는다. 이미 적힌 항목은 그대로 둔다."""
    from pipeline.gemini_ocr_translate_v5 import _run_model_json
    from scripts.sfx_screen import MODEL

    todo = [item for item in items if not item.get("style") and not item["korean"].startswith("(")]
    if not todo:
        return
    paths = []
    for number, item in enumerate(todo, 1):
        x, y, w, h = item["rect"]
        pad = round(max(w, h) * 0.12) + 6
        crop = original[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad]
        scale = min(4.0, max(0.2, 640 / max(crop.shape[:2])))
        paths.append(str(work_dir / f"style_{number}.png"))
        cv2.imwrite(paths[-1], cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC))
    names = ", ".join(f"{n}. 「{item['reading']}」" for n, item in enumerate(todo, 1))
    data, _elapsed = _run_model_json(paths, STYLE_PROMPT.replace("{names}", names), 0.0, MODEL)
    for row in data.get("styles", []) if isinstance(data, dict) else []:
        number = int(row.get("n") or 0)
        if 1 <= number <= len(todo):
            todo[number - 1]["style"] = {key: str(row.get(key) or "").strip() for key in ("fill", "outline", "look")}


def style_line(style: dict) -> str:
    text = f"  Lettering look: {style['fill']} inside, outline {style['outline']}; {style['look']}."
    if style["fill"] == "white" and "none" not in style["outline"]:
        text += " HOLLOW letters: draw only the contours and leave the inside of every Hangul stroke white. Do not fill the strokes with black."
    return text


ERASE_PROMPT = """
ERASE ONLY. Also remove the Japanese text listed here, every stroke including its white outline and small ruby characters, and write nothing in its place.
Continue the surrounding artwork through the gap: clothing patterns, furniture, people, hair, screentone and hatching must join up with what is around them. No blank patch, no blur.
If the text sits inside a balloon or a caption box, keep its outline and its background and remove the letters only.
"""


def art_texts(record: dict, original: np.ndarray, items: list[dict]) -> list[dict]:
    """말풍선이 아니라 그림이나 무늬 위에 놓인 글 목록. 흰 바탕의 글은 앱이 깨끗이 지우므로 넣지 않는다."""
    from pipeline.ai_erase_region import overlap_ratio

    regions = json.loads(Path(record["regions_json"]).read_text(encoding="utf-8")).get("regions", [])
    groups = json.loads(Path(record["text_groups_json"]).read_text(encoding="utf-8"))
    integrated = Path(record["integrated_json"])
    read = json.loads(integrated.read_text(encoding="utf-8")).get("clusters", []) if integrated.exists() else []
    by_id = {int(group.get("cluster_id", index)): group for index, group in enumerate(groups, 1)}
    state_path = Path(record["restore_state_json"])
    patches = json.loads(state_path.read_text(encoding="utf-8")).get("patches", []) if state_path.exists() else []
    done = [rect for patch in patches for rect in [*(patch.get("area_rects") or []), *([patch["region_rect"]] if patch.get("region_rect") else [])]]
    gray = cv2.cvtColor(original, cv2.COLOR_BGR2GRAY)
    found = []
    for region in regions:
        rect = region.get("unboxed_rect")
        if region.get("type") != "unboxed" or not rect:
            continue
        # 효과음 목록에 있거나 이미 AI로 다시 그린 자리는 두 번 손대지 않는다
        if any(overlap_ratio(rect, other) >= 0.5 for other in [item["rect"] for item in items] + done):
            continue
        x, y, w, h = rect
        ring = np.zeros(gray.shape, bool)
        ring[max(0, y - 12):y + h + 12, max(0, x - 12):x + w + 12] = True
        texts = [str(c.get("text") or "").replace("\n", "") for c in read if c.get("source_region_ref") and c["source_region_ref"] == region.get("region_ref")]
        for anchor in region.get("anchor_ids", []):
            group = by_id.get(int(anchor), {})
            for line in group.get("lines") or []:
                lx, ly, lw, lh = (int(v) for v in line["bbox"][:4])
                ring[max(0, ly - 3):ly + lh + 3, max(0, lx - 6):lx + lw + 14] = False
        if ring.any() and (gray[ring] < 232).mean() > ART_RATIO:
            found.append({"reading": "".join(texts), "korean": "", "rect": [int(v) for v in rect], "erase": True})
    return found


def drawn_elsewhere(record: dict, job_id: str | None, shape: tuple[int, int]) -> np.ndarray:
    """다른 요청으로 이미 그려 얹은 효과음의 자리. 옆 글씨를 다시 그릴 때 이 자리까지 원본으로 되돌리면 효과음이 일본어로 돌아간다."""
    taken = np.zeros(shape, np.uint8)
    path = Path(record["restore_state_json"])
    for patch in json.loads(path.read_text(encoding="utf-8")).get("patches", []) if path.exists() else []:
        if patch.get("scope") != "area" or not patch.get("redraw_text") or patch.get("job_id") == job_id or patch.get("enabled") is False:
            continue
        mask = cv2.imread(str(path.parent / patch["mask_png"]), cv2.IMREAD_GRAYSCALE)
        x, y, w, h = patch["rect"]
        if mask is not None and mask.shape == (h, w):
            taken[y:y + h, x:x + w] = np.maximum(taken[y:y + h, x:x + w], mask)
    return taken


def keep_other_patches(comic_app, record: dict, earlier: list[dict], job_id: str) -> None:
    """합성하면서 같은 자리로 잘못 판단해 뺀 다른 요청의 패치를 새 패치 아래에 되돌린다. 흩어진 효과음은 외접 사각형이 넓어 겹친 것으로 잡힌다."""
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        left = {patch["id"] for patch in state.get("patches", [])}
        if all(patch["id"] in left for patch in earlier):
            return
        state["patches"] = earlier + [patch for patch in state["patches"] if patch.get("job_id") == job_id]
        comic_app.write_json(record["restore_state_json"], state)


def drawn_refs(text: dict, regions: list[dict]) -> set[str]:
    """그림 글씨가 대신하는 영역들. 앱이 한 문장을 여러 조각(`tg:5`, `tg:5/s1`)으로 나눴으면 글씨 자리에 든 조각을 모두 센다.

    한 조각만 세면 나머지 조각이 그림을 자기 모양대로 잘라 내고 앱 글자까지 얹는다(제발 3권 10쪽 R4·R5).
    """
    if not text.get("hide"):
        return set()
    x, y, w, h = text["rect"]
    refs = {text["hide"]}
    for region in regions:
        ref, rect = str(region.get("region_ref") or ""), region.get("bubble_rect")
        if region.get("type") == "unboxed" or not rect or ref.split("/")[0] != text["hide"].split("/")[0]:
            continue
        inside = max(0, min(x + w, rect[0] + rect[2]) - max(x, rect[0])) * max(0, min(y + h, rect[1] + rect[3]) - max(y, rect[1]))
        if inside >= rect[2] * rect[3] * 0.5:
            refs.add(ref)
    return refs


def erase_zones(record: dict, texts: list[dict], shape: tuple[int, int], extra: int = 0, job_id: str | None = None) -> list[np.ndarray]:
    """그림 위 글마다 원본으로 되돌려 보내고 결과를 가져올 자리. 옆 말풍선은 뺀다."""
    regions = json.loads(Path(record["regions_json"]).read_text(encoding="utf-8")).get("regions", [])
    zones, taken = [], drawn_elsewhere(record, job_id, shape)
    for text in texts:
        own = drawn_refs(text, regions)
        balloons = np.zeros(shape, np.uint8)
        for region in regions:
            # 그림 글씨가 말풍선으로 잘못 잡힌 경우 그 영역 자신은 빼지 않는다
            if region.get("type") != "unboxed" and region.get("polygon") and region.get("region_ref") not in {*own, text.get("own")}:
                cv2.fillPoly(balloons, [np.array(region["polygon"], np.int32)], 255)
        balloons = cv2.dilate(balloons, np.ones((9, 9), np.uint8))
        pad = text.get("pad", round(max(shape) * ERASE_PAD_RATIO)) + (extra if text.get("korean") else 0)
        # 앱이 글씨보다 넓게 지운 곳은 zone으로 배경까지 원본에서 되살린다
        x, y, w, h = text.get("zone") or text["rect"]
        zone = np.zeros(shape, np.uint8)
        zone[max(0, y - pad):y + h + pad, max(0, x - pad):x + w + pad] = 255
        # 그림 글씨를 말풍선으로 잘못 잡으면 앱이 그 모양 전체를 하얗게 칠한다. 글씨 둘레의 그림까지 원본에서 되살린다
        for region in regions:
            if region.get("region_ref") in own and region.get("type") != "unboxed" and region.get("polygon"):
                shape_mask = np.zeros(shape, np.uint8)
                cv2.fillPoly(shape_mask, [np.array(region["polygon"], np.int32)], 255)
                zone = np.maximum(zone, cv2.dilate(shape_mask, np.ones((7, 7), np.uint8)))
        # 둘레에서는 먼저 그린 효과음이, 글씨 자신의 자리에서는 이 글씨가 이긴다
        around = taken.copy()
        tx, ty, tw, th = text["rect"]
        around[ty:ty + th, tx:tx + tw] = 0
        zone[(balloons > 0) | (around > 0)] = 0
        zones.append(zone)
    return zones


def room_share(item: dict, items: list[dict]) -> float:
    """한국어가 원문 자리에서 차지할 넓이 비율. 모델은 글자 수가 줄어도 자리를 꽉 채워 글자를 키우므로 숫자로 알려 준다.

    큰 효과음과 여러 조각으로 나눈 효과음은 그림의 크기가 중요하므로 줄이지 않는다.
    """
    if item.get("big") or sum(other["group"] == item["group"] for other in items) > 1:
        return 1.0
    source, target = (sum(char.isalnum() for char in text) for text in (item["reading"], item["korean"]))
    if not source or not target:
        return 1.0
    return max(0.35, min(1.0, target / source) * HANGUL_SCALE)


def build_prompt(items: list[dict], width: int, height: int, texts: list[dict] | None = None) -> str:
    lines = []
    for item in items:
        x, y, w, h = item["rect"]
        spot = f"around {round((x + w / 2) / width * 100)}% from the left, {round((y + h / 2) / height * 100)}% from the top"
        korean = item["korean"].replace("\n", " / ")
        lines.append(f"- word {item['group']}: {item['reading']} -> {korean} ({spot}; {item.get('place', '')}{'; huge' if item.get('big') else ''})")
        if (share := room_share(item, items)) < 1:
            lines.append(f"  Size: the whole Korean text covers only about {round(share * 100)}% of the area the Japanese covered.")
        if item.get("style"):
            lines.append(style_line(item["style"]))
        if item["reading"].strip("….・!！") in {"ン", "ん"}:
            lines.append("  This katakana ン is TWO separate strokes: a short slab and one long diagonal brush stroke beside or below it. The long stroke may cross"
                         " a panel border and look like part of the drawing, but it is lettering: erase both strokes completely.")
    prompt = PROMPT + "\n".join(lines) if items else PROMPT.split("Only replace")[0]
    if texts:
        prompt += "\n" + ERASE_PROMPT
        for text in texts:
            x, y, w, h = text["rect"]
            prompt += (f"- 「{text['reading']}」 at left {round(x / width * 100)}%, top {round(y / height * 100)}%, "
                       f"width {round(w / width * 100)}%, height {round(h / height * 100)}%\n")
    return prompt


def change_masks(before: np.ndarray, after: np.ndarray, rects: list[list[int]]) -> list[np.ndarray]:
    """바뀐 덩어리를 가장 가까운 상자에 나눠 준 마스크들. 어느 상자와도 먼 변화는 모델이 멋대로 고친 것이라 버린다."""
    height, width = before.shape[:2]
    long_side = max(height, width)

    def soft(image: np.ndarray) -> np.ndarray:
        return cv2.GaussianBlur(image, (0, 0), long_side / 480).astype(np.int16)

    diff = np.abs(soft(before) - soft(after)).max(axis=2)
    beside = np.zeros((height, width), bool)
    inside = np.zeros((height, width), bool)
    edge = round(long_side / 200)
    slack = round(long_side * SLACK_RATIO)
    for x, y, w, h in rects:
        beside[max(0, y - slack):y + h + slack, max(0, x - slack):x + w + slack] = True
        inside[max(0, y - edge):y + h + edge, max(0, x - edge):x + w + edge] = True
    whole = np.zeros((height, width), bool)
    for x, y, w, h in rects:
        spot = diff[y:y + h, x:x + w]
        # 글씨 전체가 옅으면 획마다 차이가 들쭉날쭉해 옛 글자 조각이 남는다. 상자를 통째로 가져온다
        if spot.size and (spot > DIFF_LEVEL).mean() < 0.05 and (spot > FAINT_LEVEL).mean() > 0.04:
            whole[max(0, y - edge):y + h + edge, max(0, x - edge):x + w + edge] = True
    changed = (whole | (diff > DIFF_LEVEL) | (beside & (diff > WEAK_LEVEL)) | (inside & (diff > FAINT_LEVEL))).astype(np.uint8)
    size = max(3, round(long_side / 60))
    changed = cv2.morphologyEx(changed, cv2.MORPH_CLOSE, np.ones((size, size), np.uint8))
    count, labels, stats, _centers = cv2.connectedComponentsWithStats(changed)
    masks = [np.zeros((height, width), np.uint8) for _ in rects]
    for index in range(1, count):
        left, top, w, h, area = stats[index]
        smallest = WEAK_AREA_RATIO if beside[labels == index].any() else MIN_AREA_RATIO
        if area < height * width * smallest:
            continue
        gaps = []
        for rx, ry, rw, rh in rects:
            gaps.append(max(0, rx - (left + w), left - (rx + rw)) + max(0, ry - (top + h), top - (ry + rh)))
        nearest = int(np.argmin(gaps))
        if gaps[nearest] <= long_side * NEAR_RATIO:
            masks[nearest][labels == index] = 255
    grow = max(3, round(long_side / 75))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1))
    return [cv2.dilate(mask, kernel) for mask in masks]


def draw_page(comic_app, session_id: str, image_id: str, page: dict, model: str, quality: str) -> tuple[float, list[str]]:
    """쪽을 보내 받은 그림을 작업 폴더에 남기고 합성한다."""
    from pipeline import gemini_image

    record = comic_app._restore_record(session_id, image_id)
    source = record["final_jpg"] if Path(record["final_jpg"]).exists() else record["input_path"]
    before = comic_app._read_bgr(source)
    height, width = before.shape[:2]
    items = page["items"]
    job_id = f"{dt.datetime.now().strftime('%H%M%S')}_ai-erase_sfx{image_id[-5:]}"
    job_dir = Path(record["restore_dir"]) / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    original = comic_app._read_bgr(record["input_path"])
    texts: list[dict] = []
    # 대사로 잡혀 앱 글꼴로 들어간 그림 글씨(칠판·옷·간판·큰 효과음). 원본으로 되돌려 보내 모델이 그리게 하고 앱 글자는 숨긴다
    redraw = [{**text, "erase": True} for text in page.get("from_dialogue") or []]
    if redraw and original.shape[:2] != before.shape[:2]:
        raise ValueError("원본과 완성본의 크기가 달라 대사로 잡힌 글씨를 다시 그릴 수 없습니다")
    if original.shape[:2] == before.shape[:2]:
        read_styles(original, items + redraw, job_dir)
        texts = redraw + ([] if page.get("only_listed") else art_texts(record, original, items + redraw))
        for zone in erase_zones(record, texts, (height, width)):
            before[zone > 0] = original[zone > 0]
    if not items and not texts:
        raise ValueError("그릴 효과음도 지울 글도 없습니다")
    page["art_texts"] = texts
    prompt = build_prompt(items + [text for text in redraw if text["korean"]], width, height, [text for text in texts if not text["korean"]])
    (job_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    for turn, wait in enumerate(RATE_WAITS):
        time.sleep(wait)
        try:
            after, meta = gemini_image.edit_image(before, prompt, job_dir, model=model, quality=quality)
            break
        except Exception as exc:  # noqa: BLE001 - 429는 google-genai의 ClientError로 그대로 올라온다. 다른 오류는 바로 넘긴다
            limited = "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc)
            if not limited or turn == len(RATE_WAITS) - 1:
                raise
    save_image(job_dir / "crop_before", before)
    save_image(job_dir / "crop_after", after)
    (job_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    page["draw_job"] = job_id
    return float(meta["estimated_cost_usd"] or 0), compose_page(comic_app, session_id, image_id, page)


def remove_patches(comic_app, record: dict, job_id: str) -> None:
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        state["patches"] = [patch for patch in state.get("patches", []) if patch.get("job_id") != job_id]
        comic_app.write_json(record["restore_state_json"], state)


def blend_erased(before: np.ndarray, after: np.ndarray, masks: list[np.ndarray], zones: list[np.ndarray]) -> list[np.ndarray]:
    """지운 자리에서 바뀐 곳만 모델 그림을 쓰고 나머지는 원본 픽셀로 채운다(after를 고친다). 패치 마스크는 자리 전체라 앱이 메운 자국이 남지 않는다."""
    changed = np.maximum.reduce(masks)
    soft = np.maximum(cv2.GaussianBlur(changed, (0, 0), 3), changed).astype(np.float32)[..., None] / 255
    mixed = (after * soft + before * (1 - soft)).astype(np.uint8)
    for zone in zones:
        after[zone > 0] = mixed[zone > 0]
    return zones


def detach_erase_patches(comic_app, record: dict, job_id: str, kept: list[tuple[dict, np.ndarray]]) -> None:
    """글을 지운 패치는 효과음 자리(scope=area)가 아니라 영역 패치로 남긴다. 효과음 패치는 옆 영역의 모양에서 잘리기 때문이다."""
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        for patch in state.get("patches", []):
            if patch.get("job_id") != job_id:
                continue
            item, mask = kept[int(str(patch["id"]).rsplit("_", 1)[1]) - 1]
            if item.get("erase"):
                patch.pop("scope", None)
                patch["region_rect"] = item["rect"]
                patch["pending_sfx_rects"] = [list(cv2.boundingRect(mask))]
                if item.get("typed") or str(item.get("hide") or "").startswith("free:"):
                    patch["fixed"] = True  # 앱이 영역으로 잡지 못한 글이라 짝이 되는 영역이 없다
        comic_app.write_json(record["restore_state_json"], state)


def lettering_ink(before: np.ndarray, after: np.ndarray, mask: np.ndarray, rect: list[int]) -> np.ndarray:
    """마스크 안에서 실제로 바뀐 획. 말풍선 경계선 위의 글씨가 말풍선 모양대로 잘리지 않게 패치에 함께 남긴다."""
    height, width = before.shape[:2]
    slack = round(max(height, width) * INK_SLACK_RATIO)
    x, y, w, h = rect
    near = np.zeros((height, width), bool)
    near[max(0, y - slack):y + h + slack, max(0, x - slack):x + w + slack] = True
    # 글씨는 원래 자리보다 길어질 수 있어, 상자 근처에서 시작해 이어지는 획까지 함께 잡는다
    diff = (np.abs(before.astype(np.int16) - after.astype(np.int16)).max(axis=2) > INK_LEVEL) & (mask > 0)
    diff = cv2.morphologyEx(diff.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    diff[~near] = 0
    grow = max(2, round(max(height, width) / 500))
    return cv2.dilate(diff * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow * 2 + 1, grow * 2 + 1)))


def attach_ink(comic_app, record: dict, job_id: str, kept: list[tuple[dict, np.ndarray]], before: np.ndarray, after: np.ndarray) -> None:
    """효과음 패치마다 획 마스크를 붙인다."""
    base = Path(record["restore_state_json"]).parent
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        for patch in state.get("patches", []):
            if patch.get("job_id") != job_id or patch.get("scope") != "area":
                continue
            item, mask = kept[int(str(patch["id"]).rsplit("_", 1)[1]) - 1]
            if not any("가" <= char <= "힣" or "ㄱ" <= char <= "ㅣ" for char in item["korean"]):
                continue  # 지우기만 하는 자리는 옛 대사가 말풍선 위로 올라올 수 있어 붙이지 않는다
            x, y, w, h = patch["rect"]
            name = str(Path(patch["mask_png"]).with_name(f"{patch['id']}_ink.png"))
            cv2.imwrite(str(base / name), lettering_ink(before, after, mask, item["rect"])[y:y + h, x:x + w])
            patch["ink_png"] = name
        comic_app.write_json(record["restore_state_json"], state)


def shrinkable(item: dict, items: list[dict]) -> bool:
    """큰 효과음, 화 제목, 여러 조각으로 흩어진 효과음은 크기가 연출이라 줄이지 않는다."""
    if item.get("big") or not re.search("[가-힣]", item.get("korean") or "") or item["korean"].startswith("(") or ON_OBJECT.search(item.get("place") or ""):
        return False
    if re.match(r"제\s*\d+\s*화|[~(]*끝[~)]*$", item["korean"]):
        return False
    return item.get("group") is None or sum(other.get("group") == item["group"] for other in items) == 1


def shrink_lettering(image: np.ndarray, rect: list[int], done: np.ndarray | None = None, scale: float = SHRINK) -> tuple[np.ndarray, np.ndarray] | None:
    """고른 바탕 위의 글씨를 바탕색으로 메우고 줄여서 가운데에 다시 놓는다. 새 그림과 줄인 획의 마스크를 돌려주고, 무늬 위면 None.

    done은 옆 글씨를 줄이면서 이미 손댄 획이다. 붙어 있는 글씨가 두 번 줄지 않게 뺀다.
    """
    height, width = image.shape[:2]
    unit = max(height, width) / 2160
    pad, near, below = round(40 * unit), 14 * unit, 45 * unit
    x, y, w, h = rect
    left, top, right, bottom = max(0, x - pad), max(0, y - pad), min(width, x + w + pad), min(height, y + h + pad + round(30 * unit))
    crop = image[top:bottom, left:right]
    if (crop.max(axis=2).astype(int) - crop.min(axis=2) > 40).mean() > 0.05:
        return None  # 색이 있는 바탕은 회색 기준으로 메울 수 없다
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    x, y = x - left, y - top
    paper = int(np.bincount(gray[max(0, y):y + h, max(0, x):x + w].ravel(), minlength=256).argmax())
    contrast = np.abs(gray.astype(int) - paper)
    count, labels, stats, centers = cv2.connectedComponentsWithStats(cv2.dilate((contrast > 18).astype(np.uint8), np.ones((3, 3), np.uint8)))
    touched = np.zeros(gray.shape, bool) if done is None else done[top:bottom, left:right] > 0
    strokes, peaks, dots = np.zeros(gray.shape, np.uint8), [], 0
    for index in range(1, count):
        a, b, cw, ch, _area = stats[index]
        cx, cy = centers[index]
        if a <= 0 or b <= 0 or a + cw >= gray.shape[1] or b + ch >= gray.shape[0]:
            continue  # 가장자리에 닿는 선은 말풍선이나 그림이다
        if touched[labels == index].any():
            continue
        if x - near <= cx <= x + w + near and y - near <= cy <= y + h + below:
            strokes[labels == index] = 1
            peaks.append(int(contrast[labels == index].max()))
            dots += max(cw, ch) < 16 * unit
    ys, xs = np.nonzero(strokes)
    if len(xs) < 60 * unit * unit:
        return None
    if sum(peak < max(peaks) * 0.6 for peak in peaks) >= 4 or dots >= 12:
        return None  # 글씨보다 옅은 덩어리나 작은 점이 여럿이면 물방울·망점 무늬다
    hull = np.zeros(gray.shape, np.uint8)
    cv2.fillConvexPoly(hull, cv2.convexHull(np.stack([xs, ys], 1).astype(np.int32)), 1)
    rest = (hull > 0) & (strokes == 0) & ~touched
    if rest.any() and (contrast[rest] <= 12).mean() < FLAT_RATIO:
        return None
    hole = cv2.dilate(strokes, np.ones((5, 5), np.uint8))
    base = cv2.inpaint(crop, hole, 5, cv2.INPAINT_TELEA).astype(np.float32)
    far = (np.abs(base - paper) >= 14).any(axis=2) & (hole > 0)
    base[far] = paper
    move = np.float32([[scale, 0, (1 - scale) * (xs.min() + xs.max() + 1) / 2], [0, scale, (1 - scale) * (ys.min() + ys.max() + 1) / 2]])
    size = (crop.shape[1], crop.shape[0])
    ink = cv2.GaussianBlur((crop.astype(np.float32) - base) * hole[..., None], (0, 0), 0.5)
    result, mask = image.copy(), np.zeros((height, width), np.uint8)
    result[top:bottom, left:right] = np.clip(base + cv2.warpAffine(ink, move, size, flags=cv2.INTER_CUBIC), 0, 255).astype(np.uint8)
    mask[top:bottom, left:right] = (cv2.warpAffine(hole * 255, move, size) > 0).astype(np.uint8) * 255
    return result, mask


def typed_boxes(texts: list[dict], height: int) -> dict[str, dict]:
    """앱이 놓친 말풍선 밖 손글씨 대사(`typed`)를 편집할 수 있는 자유 글상자로 만든다. 번호는 그림 글씨 번호와 겹치지 않게 901부터."""
    boxes = {}
    for index, text in enumerate(text for text in texts if text.get("typed")):
        x, y, w, h = text["rect"]
        size = round(height / 50)
        # 자유 글상자는 줄을 저절로 나누지 않는다. 세로로 길던 원문 자리에 맞춰 낱말 단위로 나눈다
        room, lines = max(4, round(w * 1.3 / size)), [""]
        for word in text["typed"].split():
            if lines[-1] and len(lines[-1]) + 1 + len(word) > room:
                lines.append("")
            lines[-1] = f"{lines[-1]} {word}".strip()
        # 그림 위에서도 읽히게 흰 외곽선을 두른다
        boxes[f"free:{901 + index}"] = {"text_override": "\n".join(lines), "safe_text_rect": [x, y, w, h], "font_style": "handwritten", "font_size": size,
                                        "stroke_color": "#FFFFFF", "stroke_width": max(3, round(height / 450)),
                                        "force_horizontal": True, "force_vertical": False}
    return boxes


def compose_page(comic_app, session_id: str, image_id: str, page: dict) -> list[str]:
    """받아 둔 그림에서 바뀐 곳만 효과음별 패치로 얹는다(모델 호출 없음). 그대로 남은 효과음을 돌려준다."""
    record = comic_app._restore_record(session_id, image_id)
    job_id = page["draw_job"]
    job_dir = Path(record["restore_dir"]) / "jobs" / job_id
    # crop_model은 모델이 준 그대로다. crop_after는 합성용이라 다시 합성할 때마다 새로 만든다
    raw = find_image(job_dir / "crop_model") or link_image(job_dir / "crop_after", job_dir / "crop_model")
    before, after = comic_app._read_bgr(image_file(job_dir / "crop_before")), comic_app._read_bgr(raw)
    meta = json.loads((job_dir / "meta.json").read_text(encoding="utf-8"))
    height, width = before.shape[:2]
    texts = page.get("art_texts") or []
    items = page["items"] + texts
    done = np.zeros((height, width), np.uint8)
    for item in items:
        if shrinkable(item, items) and (small := shrink_lettering(after, item["rect"], done)):
            after, done = small[0], np.maximum(done, small[1])
    save_image(job_dir / "crop_after", after)
    masks = change_masks(before, after, [item["rect"] for item in items])
    if texts:
        zones = erase_zones(record, texts, (height, width), job_id=job_id)
        # 한국어가 원문보다 길면 획이 자리 밖으로 나간다. 둘레에서는 실제로 바뀐 곳만 더 가져와 끝이 잘리지 않게 한다
        around = erase_zones(record, texts, (height, width), round(max(height, width) * SPILL_RATIO), job_id)
        zones = [np.maximum(zone, np.minimum(wide, mask)) for zone, wide, mask in zip(zones, around, masks[len(page["items"]):])]
        masks[len(page["items"]):] = blend_erased(before, after, masks, zones)
        save_image(job_dir / "crop_after", after)
    kept = [(item, mask) for item, mask in zip(items, masks) if mask.any()]
    # 붙어 있는 조각은 변화가 한 덩어리로 잡혀 한쪽 마스크에만 들어간다. 자리 근처가 정말 그대로일 때만 알린다.
    union, slack = np.maximum.reduce(masks), round(max(height, width) * SLACK_RATIO)
    missed = []
    for item in items:
        x, y, w, h = item["rect"]
        if not union[max(0, y - slack):y + h + slack, max(0, x - slack):x + w + slack].any():
            missed.append(f"{item['reading']}→{item['korean'] or '지우기'}")
    if not kept:
        raise ValueError("바뀐 효과음이 없습니다")
    for index, (_item, mask) in enumerate(kept, 1):
        cv2.imwrite(str(job_dir / f"crop_mask_{index}.png"), mask)
    areas = [{"rect": list(cv2.boundingRect(mask)), "korean": item["korean"], "original": item["reading"]} for item, mask in kept]
    job = {
        "job_id": job_id, "engine": comic_app.AI_ERASE_ENGINE, "source": "original", "_job_dir": str(job_dir),
        "meta": {
            "context_rect": [0, 0, width, height], "mode": "redraw", "scope": "area", "area_items": areas,
            "area_rects": [area["rect"] for area in areas], "pending_sfx_rects": [area["rect"] for area in areas],
            "params": {"engine": comic_app.AI_ERASE_ENGINE, "model": meta["model"], "quality": meta["quality"]},
            "timing": {"total_sec": meta["elapsed_sec"]},
            "usage": {key: meta[key] for key in ("input_tokens", "output_tokens", "estimated_cost_usd", "request_size")},
        },
    }
    remove_patches(comic_app, record, job_id)  # 다시 합성하면 같은 그림의 이전 패치를 모두 바꾼다
    earlier = comic_app._restore_state(record).get("patches", [])
    comic_app._accept_finished_restore_job(job, record)
    keep_other_patches(comic_app, record, earlier, job_id)
    if texts:
        detach_erase_patches(comic_app, record, job_id, kept)
    attach_ink(comic_app, record, job_id, kept, before, after)
    regions = (comic_app.load_json(record["regions_json"], default={}) or {}).get("regions", []) if texts else []
    drawn = {ref for text in texts for ref in drawn_refs(text, regions)}
    hidden = {ref: {"text_override": ""} for ref in drawn if ref.startswith("free:")}
    guidance = comic_app.load_json(record["overlay_guidance_json"], default={}) if "overlay_guidance_json" in record else {}
    # 이미 있는 글상자는 사람이 고쳤을 수 있으므로 덮어쓰지 않는다
    hidden |= {ref: box for ref, box in typed_boxes(texts, height).items() if ref not in (guidance.get("regions_by_ref") or {})}
    if hidden:
        from pipeline.region_refs import legacy_digest

        # 확인값이 없으면 영역 참조 값이 버려진다
        comic_app.store_overlay_guidance(record, {"key_scheme": comic_app.REGION_REF_SCHEME, "regions": {}, "legacy_digest": legacy_digest({}),
                                                  "regions_by_ref": hidden}, replace=False)
    # 그림이 맡은 글의 영역은 지운다. 살아 있는 영역 자리에는 그림이 얹히지 않는다
    if regions and drawn - set(hidden):
        comic_app.give_regions_to_drawing(session_id, image_id, drawn - set(hidden))
    info = {"final_rerender": comic_app.rerender_final_after_restore(record)}
    if info.get("final_rerender") != "rendered":
        missed.append(f"최종 출력 갱신 안 됨({info.get('final_rerender')})")
    return missed


def has_art_text(comic_app, session_id: str, image_id: str) -> bool:
    record = comic_app._restore_record(session_id, image_id)
    return Path(record["regions_json"]).exists() and bool(art_texts(record, comic_app._read_bgr(record["input_path"]), []))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session_id", help="프로젝트 ID")
    parser.add_argument("--ids", nargs="*", help="쪽 ID. 비우면 확인을 마친 모든 쪽")
    parser.add_argument("--skip", nargs="*", default=[], help="빼놓을 쪽 ID(통째로 통번역할 표지 등)")
    parser.add_argument("--quality", choices=("low", "medium", "high"), default="medium", help="1K / 2K / 4K")
    parser.add_argument("--recompose", action="store_true", help="새로 그리지 않고 받아 둔 그림으로 합성만 다시 한다")
    parser.add_argument("--left", action="store_true", help="그린 뒤 점검 목록(_sfx_left.json)에서 확인을 마친 것만 추가로 그린다")
    parser.add_argument("--force", action="store_true", help="이미 그린 쪽도 다시 그린다")
    args = parser.parse_args()
    import app as comic_app
    from pipeline.gemini_image import VERTEX_IMAGE_MODEL

    folder = comic_app.session_dir(args.session_id) / "work/json"
    total, failed, started = 0.0, 0, time.time()
    suffix = "_sfx_left.json" if args.left else "_sfx.json"
    for path in sorted(folder.glob(f"*{suffix}")):
        image_id = path.name.removesuffix(suffix)
        page = json.loads(path.read_text(encoding="utf-8"))
        if args.left:  # 앞서 그린 결과 위에 목록의 것만 더한다. 그림 위 글을 새로 찾아 지우지 않는다
            page["only_listed"] = True
        if (args.ids and image_id not in args.ids) or image_id in args.skip:
            continue
        if (page["items"] or page.get("from_dialogue")) and not page.get("reviewed_by"):
            print(image_id, "확인 전이라 건너뜀", flush=True)
            continue
        if args.recompose:
            if page.get("draw_job"):
                notes = compose_page(comic_app, args.session_id, image_id, page)
                print(image_id, "다시 합성", "안 바뀜: " + ", ".join(notes) if notes else "", flush=True)
            continue
        if not page["items"] and not page.get("from_dialogue") and (args.left or not has_art_text(comic_app, args.session_id, image_id)):
            continue
        if page.get("drawn_at") and not args.force:
            print(image_id, "이미 그림", flush=True)
            continue
        redraw = bool(page.get("draw_job"))
        try:
            if redraw:  # 이미 한국어로 바뀐 그림이 아니라 효과음을 얹기 전 상태에서 다시 그린다
                record = comic_app._restore_record(args.session_id, image_id)
                remove_patches(comic_app, record, page["draw_job"])
                comic_app.rerender_final_after_restore(record)
            cost, notes = draw_page(comic_app, args.session_id, image_id, page, VERTEX_IMAGE_MODEL, args.quality)
        except Exception as exc:  # noqa: BLE001 - 한 쪽이 실패해도 다음 쪽은 계속한다
            failed += 1
            if redraw:
                compose_page(comic_app, args.session_id, image_id, json.loads(path.read_text(encoding="utf-8")))
            print(image_id, "실패", type(exc).__name__, str(exc)[:300], flush=True)
            continue
        total += cost
        page["drawn_at"] = dt.datetime.now().isoformat(timespec="seconds")
        path.write_text(json.dumps(page, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"{image_id} 완료 ${cost:.3f} {time.time() - started:.0f}초", "안 바뀜: " + ", ".join(notes) if notes else "", flush=True)
    print(f"이미지 비용 약 ${total:.2f}, {time.time() - started:.0f}초, 실패 {failed}쪽")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
