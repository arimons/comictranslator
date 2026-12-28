#!/usr/bin/env python3
"""확인을 마친 효과음 목록(scripts/sfx_screen.py)대로 효과음만 다시 그려 대사 아래층에 얹는다(유료 이미지 호출, 쪽당 1회).

대사까지 렌더한 쪽을 통째로 이미지 모델에 보내고, 돌아온 그림에서 목록의 자리 근처에서 실제로 바뀐 곳만 배경 복원 패치로 남긴다.
효과음마다 패치가 따로라 편집기에서 하나씩 되돌릴 수 있고, 대사를 나중에 고치거나 영역을 나눠도 다시 그릴 필요가 없다.
work/json/<id>_sfx.json의 reviewed_by가 비어 있는 쪽은 그리지 않는다. 이미 그린 쪽은 건너뛰므로 중단 뒤 이어서 실행할 수 있다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

RATE_WAITS = (0, 30, 45, 60, 60, 90, 90, 120)  # 429는 건너뛰지 않고 기다렸다가 같은 쪽을 다시 보낸다
DIFF_LEVEL = 40        # 흐린 밝기 차이가 이보다 크면 바뀐 곳으로 본다(0-255)
MIN_AREA_RATIO = 0.0002  # 쪽 넓이 대비 이보다 작은 변화는 버린다
WEAK_LEVEL, WEAK_AREA_RATIO = 18, 0.00005  # 상자 바로 곁(SLACK_RATIO)에서는 숨소리 같은 작은 글자도 잡도록 기준을 낮춘다
SLACK_RATIO = 0.03
NEAR_RATIO = 0.08      # 목록의 상자에서 긴 변의 이 비율 안에 있는 변화만 그 효과음으로 본다
PROMPT = """Edit this manga page. The Korean dialogue is already finished: leave every Korean word, bubble, panel and all artwork exactly as they are.
Only replace the remaining Japanese lettering listed below with correctly formed Hangul, in place, at the same size, angle, colour and hand-drawn style.
Remove every kana and kanji stroke of the listed lettering and restore the artwork behind it. Do not add any other marks.
Pieces marked with the same word number are one sound effect drawn apart: draw at each place only the Hangul given for that piece.
A single consonant such as ㅇ is a dropped final consonant: draw just that consonant, large, as a hand-brushed shape.
"""


def build_prompt(items: list[dict], width: int, height: int) -> str:
    lines = []
    for item in items:
        x, y, w, h = item["rect"]
        spot = f"around {round((x + w / 2) / width * 100)}% from the left, {round((y + h / 2) / height * 100)}% from the top"
        korean = item["korean"].replace("\n", " / ")
        lines.append(f"- word {item['group']}: {item['reading']} -> {korean} ({spot}; {item.get('place', '')}{'; huge' if item.get('big') else ''})")
        if item["reading"].strip("….・!！") in {"ン", "ん"}:
            lines.append("  This katakana ン is TWO separate strokes: a short slab and one long diagonal brush stroke beside or below it. The long stroke may cross"
                         " a panel border and look like part of the drawing, but it is lettering: erase both strokes completely.")
    return PROMPT + "\n".join(lines)


def change_masks(before: np.ndarray, after: np.ndarray, rects: list[list[int]]) -> list[np.ndarray]:
    """바뀐 덩어리를 가장 가까운 상자에 나눠 준 마스크들. 어느 상자와도 먼 변화는 모델이 멋대로 고친 것이라 버린다."""
    height, width = before.shape[:2]
    long_side = max(height, width)

    def soft(image: np.ndarray) -> np.ndarray:
        return cv2.GaussianBlur(image, (0, 0), long_side / 480).astype(np.int16)

    diff = np.abs(soft(before) - soft(after)).max(axis=2)
    beside = np.zeros((height, width), bool)
    slack = round(long_side * SLACK_RATIO)
    for x, y, w, h in rects:
        beside[max(0, y - slack):y + h + slack, max(0, x - slack):x + w + slack] = True
    changed = ((diff > DIFF_LEVEL) | (beside & (diff > WEAK_LEVEL))).astype(np.uint8)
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
    prompt = build_prompt(items, width, height)
    job_id = f"{dt.datetime.now().strftime('%H%M%S')}_ai-erase_sfx{image_id[-5:]}"
    job_dir = Path(record["restore_dir"]) / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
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
    cv2.imwrite(str(job_dir / "crop_before.png"), before)
    cv2.imwrite(str(job_dir / "crop_after.png"), after)
    (job_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    page["draw_job"] = job_id
    return float(meta["estimated_cost_usd"] or 0), compose_page(comic_app, session_id, image_id, page)


def remove_patches(comic_app, record: dict, job_id: str) -> None:
    with comic_app._RESTORE_STATE_LOCK:
        state = comic_app._restore_state(record)
        state["patches"] = [patch for patch in state.get("patches", []) if patch.get("job_id") != job_id]
        comic_app.write_json(record["restore_state_json"], state)


def compose_page(comic_app, session_id: str, image_id: str, page: dict) -> list[str]:
    """받아 둔 그림에서 바뀐 곳만 효과음별 패치로 얹는다(모델 호출 없음). 그대로 남은 효과음을 돌려준다."""
    record = comic_app._restore_record(session_id, image_id)
    job_id = page["draw_job"]
    job_dir = Path(record["restore_dir"]) / "jobs" / job_id
    before, after = comic_app._read_bgr(job_dir / "crop_before.png"), comic_app._read_bgr(job_dir / "crop_after.png")
    meta = json.loads((job_dir / "meta.json").read_text(encoding="utf-8"))
    height, width = before.shape[:2]
    items = page["items"]
    masks = change_masks(before, after, [item["rect"] for item in items])
    kept = [(item, mask) for item, mask in zip(items, masks) if mask.any()]
    # 붙어 있는 조각은 변화가 한 덩어리로 잡혀 한쪽 마스크에만 들어간다. 자리 근처가 정말 그대로일 때만 알린다.
    union, slack = np.maximum.reduce(masks), round(max(height, width) * SLACK_RATIO)
    missed = []
    for item in items:
        x, y, w, h = item["rect"]
        if not union[max(0, y - slack):y + h + slack, max(0, x - slack):x + w + slack].any():
            missed.append(f"{item['reading']}→{item['korean']}")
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
    info = comic_app._accept_finished_restore_job(job, record)
    if info.get("final_rerender") != "rendered":
        missed.append(f"최종 출력 갱신 안 됨({info.get('final_rerender')})")
    return missed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session_id", help="프로젝트 ID")
    parser.add_argument("--ids", nargs="*", help="쪽 ID. 비우면 확인을 마친 모든 쪽")
    parser.add_argument("--skip", nargs="*", default=[], help="빼놓을 쪽 ID(통째로 통번역할 표지 등)")
    parser.add_argument("--quality", choices=("low", "medium", "high"), default="medium", help="1K / 2K / 4K")
    parser.add_argument("--recompose", action="store_true", help="새로 그리지 않고 받아 둔 그림으로 합성만 다시 한다")
    parser.add_argument("--force", action="store_true", help="이미 그린 쪽도 다시 그린다")
    args = parser.parse_args()
    import app as comic_app
    from pipeline.gemini_image import VERTEX_IMAGE_MODEL

    folder = comic_app.session_dir(args.session_id) / "work/json"
    total, failed, started = 0.0, 0, time.time()
    for path in sorted(folder.glob("*_sfx.json")):
        image_id = path.name.removesuffix("_sfx.json")
        page = json.loads(path.read_text(encoding="utf-8"))
        if (args.ids and image_id not in args.ids) or image_id in args.skip or not page["items"]:
            continue
        if not page.get("reviewed_by"):
            print(image_id, "확인 전이라 건너뜀", flush=True)
            continue
        if args.recompose:
            if page.get("draw_job"):
                notes = compose_page(comic_app, args.session_id, image_id, page)
                print(image_id, "다시 합성", "안 바뀜: " + ", ".join(notes) if notes else "", flush=True)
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
