"""AI가 한글까지 그린 자리에 글만 비운 채 남아 있는 영역을 지운다. 이미지 생성 없음.

층 순서는 원본 → 앱이 지운 바탕 → AI 그림 → 앱 글자이고, 살아 있는 말풍선 자리에는 AI 그림을 얹지 않는다.
그래서 그림을 쓰는 자리에는 영역이 없어야 한다. 쪽마다 먼저 백업하고, 남은 영역이나 그림 밖의 화면이 달라지면 되돌린다.

    python scripts/retire_drawn_regions.py <프로젝트 ID> [--ids 쪽 ...] [--apply]
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

KEPT_FILES = ("guidance_json", "regions_json", "masked_jpg", "indexed_sheet_jpg", "bubble_vis_jpg", "effective_text_groups_json", "guidance_report_json",
              "overlay_guidance_json", "restore_state_json", "final_jpg")


def drawn_over_refs(regions: list[dict], patches: list[dict], texts: dict[str, dict]) -> set[str]:
    """그림이 글씨를 맡았는데 글만 비운 채 남은 영역. 글씨 자리와 절반 이상 겹치는 것만 본다."""
    from pipeline.ai_erase_region import overlap_ratio, region_erase_rect
    from pipeline.background_restore import is_page_fixture

    spots = [patch.get("region_rect") or (patch.get("area_rects") or [None])[0] for patch in patches
             if patch.get("redraw_text") and patch.get("enabled") is not False and not (is_page_fixture(patch) and not patch.get("fixed"))]
    found = set()
    for region in regions:
        rect, ref = region_erase_rect(region), region.get("region_ref")
        if not rect or not ref or (texts.get(ref) or {}).get("text_override") != "":
            continue
        x, y, w, h = region.get("bubble_rect") or region.get("unboxed_rect") or rect
        boxes = [box["safe_text_rect"] for key, box in texts.items() if key.startswith("free:") and box.get("safe_text_rect") and box.get("text_override")]
        if any(x <= bx + bw / 2 <= x + w and y <= by + bh / 2 <= y + h for bx, by, bw, bh in boxes):
            continue  # 글상자로 대사를 옮겨 적은 말풍선이다. 지우면 그 밑의 일본어가 돌아온다
        if any(spot and max(overlap_ratio(spot, rect), overlap_ratio(rect, spot)) >= 0.5 for spot in spots):
            found.add(ref)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("session_id")
    parser.add_argument("--ids", nargs="*")
    parser.add_argument("--apply", action="store_true", help="실제로 바꾼다. 없으면 대상만 적는다")
    args = parser.parse_args()
    import app as comic_app
    from pipeline.masking_layer import cleaning_layer_path_for_masked

    base = comic_app.session_dir(args.session_id)
    backup = comic_app.DATA_HOME / "backups" / f"{args.session_id}_before_retire_regions"
    done, undone = 0, []
    for state_path in sorted((base / "work/restore").glob("*/state.json")):
        image_id = state_path.parent.name
        if args.ids and image_id not in args.ids:
            continue
        record = comic_app._restore_record(args.session_id, image_id)
        regions = (comic_app.load_json(record["regions_json"], default={}) or {}).get("regions", [])
        overlay = comic_app.load_json(record["overlay_guidance_json"], default={}) or {}
        refs = drawn_over_refs(regions, comic_app._restore_state(record).get("patches", []), overlay.get("regions_by_ref") or {})
        if not refs or comic_app.is_ai_translated_final(record):
            continue
        if not args.apply:
            print(image_id, sorted(refs), flush=True)
            continue
        kept = backup / image_id
        if not kept.exists():
            kept.mkdir(parents=True)
            layer = cleaning_layer_path_for_masked(record["masked_jpg"])
            if layer.exists():
                shutil.copy2(layer, kept / layer.name)
            for key in KEPT_FILES:
                if Path(record[key]).exists():
                    shutil.copy2(record[key], kept / f"{key}{Path(record[key]).suffix}")
        comic_app.rerender_final_after_restore(record)  # 예전 렌더러로 그린 차이가 섞이지 않게 지금 규칙으로 먼저 그린다
        before = cv2.imread(str(record["final_jpg"]))
        started = time.time()
        comic_app.give_regions_to_drawing(args.session_id, image_id, refs)
        comic_app.rerender_final_after_restore(record)
        left = (comic_app.load_json(record["regions_json"], default={}) or {}).get("regions", [])
        place = lambda items: {r["region_ref"]: r.get("bubble_rect") or r.get("unboxed_rect") for r in items}  # noqa: E731
        expected = {ref: rect for ref, rect in place(regions).items() if ref not in refs}
        changed = (np.abs(cv2.imread(str(record["final_jpg"])).astype(np.int16) - before).max(axis=2) > 40).astype(np.uint8)
        count = int(cv2.morphologyEx(changed, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)).sum())
        same = place(left) == expected
        print(json.dumps({"id": image_id, "refs": sorted(refs), "regions_same": same, "changed": count, "box": list(cv2.boundingRect(changed)), "sec": round(time.time() - started, 1)},
                         ensure_ascii=False), flush=True)
        done += 1
        if not same:
            undone.append(image_id)
    print(f"바꾼 쪽 {done}, 남은 영역이 달라진 쪽 {undone}, 백업 {backup}" if args.apply else "대상만 적었습니다")


if __name__ == "__main__":
    main()
