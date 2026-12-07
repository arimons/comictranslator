#!/usr/bin/env python3
"""영역 편집 시뮬레이션: 번역·글자 입히기까지 끝난 쪽에서 영역을 추가·삭제·병합·번호 변경했을 때
글자 입히기(overlay)가 제대로 따라오는지 자동으로 본다.

실제 쪽의 JSON을 임시 폴더에 복사해 regions.json만 바꾼 뒤 렌더러로 다시 그린다. 원본 데이터는 고치지 않는다.
OCR·번역은 다시 돌리지 않는다(사용자가 영역만 고치고 재번역은 안 한 상황).

판정 기준(변형 전 렌더를 정답으로 삼는다):
  untouched_changed   편집과 무관한 영역의 글·글자 크기·방향·박스가 바뀌었다
  untouched_missing   편집과 무관한 영역이 사라졌다(배치 기록 없음)
  untouched_size_drift (정보) 고정 전 영역의 글자 크기가 ±2 이내로 바뀌었다(쪽 중앙값 기준 원문 크기 보정)
  duplicate_box       한 영역에 조각 번호 없는 박스가 둘 이상
  merged_not_single   두 영역을 합친 영역이 박스 하나가 아니다
  merged_box_partial  합친 박스가 원래 두 박스 중 하나를 거의 덮지 못한다
  merged_text_lost    합친 영역 글에 원래 두 글 중 하나가 빠졌다
  added_wrong         새 영역에 엉뚱한 글이 그려졌다(직접 입력 글이 아닌 것)
  added_text_missing  새 영역에 직접 입력한 글이 그려지지 않았다
  deleted_leaked      지운 영역의 글이 다른 영역에 그려졌다
  render_error        렌더가 예외로 실패했다

각 변형은 두 번 본다: 편집 직후, 그리고 모든 박스를 "첫 편집 고정"(글자 크기 저장)한 뒤.

  python scripts/simulate_region_edits.py 20261020_083312_pages_13ba97f6
  python scripts/simulate_region_edits.py 20261020_083312_pages_13ba97f6 --pages 00107 00008
"""
from __future__ import annotations

import argparse
import copy
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app as editor_app  # noqa: E402  (편집기 서버의 수동값 저장·동기화 함수를 그대로 쓴다)
from pipeline.region_refs import SCHEME as REGION_REF_SCHEME, annotate_regions  # noqa: E402
from pipeline.render_text_overlay import _rect_contained_ratio, apply_text_overlay  # noqa: E402

DATA_HOME = Path.home() / "ComicTranslator" / "projects"
SIM_SEED = "manual_seed_sim"
SIM_TEXT = "시뮬레이션입력"
# 무관한 영역 글자 크기 변화 중 정보로만 볼 폭(px)
SIZE_DRIFT_PX = 2
# 병합 시뮬레이션 대상 두 영역 사이 최대 간격(px)
MERGE_MAX_GAP = 40
PAGE_FILES = ("regions", "integrated", "overlay_guidance", "manual_guidance", "text_groups", "text_groups_effective", "ai_draw")


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except Exception:
        return None


def _norm(text) -> str:
    """비교용: 공백을 빼고, 세로쓰기 렌더가 바꿔 적는 말줄임표·대시를 같은 모양으로 맞춘다."""
    text = "".join(str(text or "").split()).replace("…", "...").replace("‥", "..")
    return re.sub(r"[｜—―ーｰ\-]+", "-", text)


def _rect(region: dict) -> list[int] | None:
    rect = region.get("bubble_rect") or region.get("unboxed_rect") or region.get("erase_rect")
    return [int(v) for v in rect[:4]] if isinstance(rect, list) and len(rect) >= 4 else None


def _union(a: list[int], b: list[int]) -> list[int]:
    x1, y1 = min(a[0], b[0]), min(a[1], b[1])
    x2, y2 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return [x1, y1, x2 - x1, y2 - y1]


class Sandbox:
    """프로젝트 하나의 임시 사본. JSON만 복사하고 이미지·마스크 폴더는 심볼릭 링크로 읽는다."""

    def __init__(self, project_dir: Path):
        self.src = project_dir
        self.root = Path(tempfile.mkdtemp(prefix="simedit_"))
        shutil.copy(project_dir / "project.json", self.root / "project.json")
        (self.root / "work" / "json").mkdir(parents=True)
        for item in (project_dir / "work").iterdir():
            if item.name != "json":
                os.symlink(item, self.root / "work" / item.name)
        for item in project_dir.iterdir():
            if item.name not in {"work", "project.json", "output"}:
                os.symlink(item, self.root / item.name)
        (self.root / "out").mkdir()

    def json_path(self, stem: str, kind: str) -> Path:
        return self.root / "work" / "json" / f"{stem}_{kind}.json"

    def reset_page(self, stem: str) -> None:
        for kind in PAGE_FILES:
            src = self.src / "work" / "json" / f"{stem}_{kind}.json"
            dst = self.json_path(stem, kind)
            if dst.exists():
                dst.unlink()
            if src.exists():
                shutil.copy2(src, dst)  # 파일 시각을 유지한다(수동값·번역·영역의 새로움 비교에 쓰인다)

    def record(self, stem: str) -> dict:
        return {
            "id": stem,
            "overlay_guidance_json": str(self.json_path(stem, "overlay_guidance")),
            "integrated_json": str(self.json_path(stem, "integrated")),
            "regions_json": str(self.json_path(stem, "regions")),
            "guidance_json": str(self.json_path(stem, "manual_guidance")),
            "text_groups_json": str(self.json_path(stem, "text_groups")),
        }

    def write_regions(self, stem: str, regions_payload: dict) -> None:
        """영역을 다시 분석한 것처럼 regions.json을 쓰고, 앱이 Step 3 뒤에 하는 수동값 동기화를 돌린다."""
        self.json_path(stem, "regions").write_text(json.dumps(regions_payload, ensure_ascii=False), encoding="utf-8")
        editor_app.sync_overlay_guidance_for_record(self.record(stem))

    def save_overlay(self, stem: str, changes: dict[str, dict]) -> None:
        """편집기 저장과 같은 모양으로 보낸다: 서버가 준 regions_by_ref 전체에 바꾼 값을 얹어
        `regions`(영역 참조 키)로 보내고 replace=True(App.jsx의 /api/overlay/apply)."""
        stored = _load(self.json_path(stem, "overlay_guidance")) or {}
        regions = copy.deepcopy(stored.get("regions_by_ref") or {})
        for key, value in changes.items():
            regions[key] = {**(regions.get(key) or {}), **value}
        payload = {"regions": regions, "eraser_rects": stored.get("eraser_rects") or [], "key_scheme": REGION_REF_SCHEME}
        editor_app.store_overlay_guidance(self.record(stem), payload, replace=True)

    def render(self, stem: str) -> dict:
        guidance_path = self.json_path(stem, "overlay_guidance")
        layout_path = self.root / "out" / f"{stem}_layout.json"
        masked = self.root / "work" / "masked" / f"{stem}_masked.jpg"
        original = next(iter(sorted((self.root / "input").glob(f"{stem}.*"))), None)
        apply_text_overlay(
            masked,
            self.json_path(stem, "integrated"),
            self.root / "out" / f"{stem}.jpg",
            regions_json=self.json_path(stem, "regions"),
            original_image_path=original,
            overlay_guidance_path=guidance_path if guidance_path.exists() else None,
            overlay_layout_output=layout_path,
            manual_guidance_path=self.json_path(stem, "manual_guidance"),
        )
        return (_load(layout_path) or {}).get("regions") or {}

    def close(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def summarize(layout: dict) -> dict[str, list[dict]]:
    """overlay_ref_key → 그 키로 기록된 박스 목록."""
    by_key: dict[str, list[dict]] = defaultdict(list)
    for entry in layout.values():
        if isinstance(entry, dict) and entry.get("overlay_ref_key"):
            by_key[str(entry["overlay_ref_key"])].append(entry)
    return by_key


def _signature(entry: dict) -> tuple:
    return (_norm(entry.get("text_layout")), entry.get("font_size"), entry.get("writing_mode"), tuple(entry.get("bbox") or []))


def renumber(regions: list[dict]) -> list[dict]:
    for index, region in enumerate(regions, start=1):
        region["region_id"] = index
        for key in ("region_ref", "region_instance_ref", "region_origin"):
            if key == "region_origin" and str(region.get(key, "")).startswith("manual_"):
                continue
            region.pop(key, None)
    return regions


def mutations(regions: list[dict], baseline_refs: list[str], drawn: set[str]) -> list[tuple[str, list[dict], dict]]:
    """(이름, 바뀐 영역 목록, 정보) 목록. 정보: touched(편집 대상 참조), added, merged_from, deleted."""
    out: list[tuple[str, list[dict], dict]] = []
    out.append(("renumber_reverse", renumber(copy.deepcopy(regions[::-1])), {"touched": set()}))

    # 새 영역 추가: 맨 앞(R1)에 수동 지정점 영역. 위치는 첫 영역 왼쪽 위 작은 칸.
    first_rect = _rect(regions[0]) or [0, 0, 40, 40]
    new_region = {
        "region_id": 1, "anchor_ids": [], "type": "bubble", "processing_basis": "boundary_based",
        "bubble_rect": [max(0, first_rect[0] - 60), max(0, first_rect[1] - 60), 50, 50],
        "safe_text_rect": [max(0, first_rect[0] - 58), max(0, first_rect[1] - 58), 46, 46],
        "source_method": "manual_bubble_seed_rescue", "region_origin": SIM_SEED,
    }
    out.append(("add_front", renumber([copy.deepcopy(new_region)] + copy.deepcopy(regions)), {"touched": set(), "added": f"guide:{SIM_SEED}"}))
    out.append(("add_front_with_text", renumber([copy.deepcopy(new_region)] + copy.deepcopy(regions)),
                {"touched": set(), "added": f"guide:{SIM_SEED}", "added_text": SIM_TEXT}))

    drawn_indexes = [i for i, ref in enumerate(baseline_refs) if ref in drawn]
    if len(drawn_indexes) >= 3:
        mid = drawn_indexes[len(drawn_indexes) // 2]
        kept = copy.deepcopy(regions[:mid] + regions[mid + 1:])
        out.append(("delete_middle", renumber(kept), {"touched": {baseline_refs[mid]}, "deleted": baseline_refs[mid]}))
    if len(drawn_indexes) >= 2:
        # 글이 그려진 TG 기반 영역 중 가장 가까운 두 영역을 합친다(효과음 두 조각을 Edge 박스 하나로 잡는 경우).
        def _gap(i: int, j: int) -> float:
            ra, rb = _rect(regions[i]), _rect(regions[j])
            dx = max(0, max(ra[0], rb[0]) - min(ra[0] + ra[2], rb[0] + rb[2]))
            dy = max(0, max(ra[1], rb[1]) - min(ra[1] + ra[3], rb[1] + rb[3]))
            return (dx * dx + dy * dy) ** 0.5
        usable = [i for i in drawn_indexes if regions[i].get("anchor_ids") and _rect(regions[i])]
        pairs = sorted(((_gap(i, j), i, j) for n, i in enumerate(usable) for j in usable[n + 1:]))
        # 멀리 떨어진 두 말풍선을 합치는 편집은 실제로 하지 않는다(합친 영역 모양도 가짜가 된다). 가까운 쌍만 본다.
        if pairs and pairs[0][0] <= MERGE_MAX_GAP:
            _, a, b = pairs[0]
            merged = copy.deepcopy(regions[a])
            merged["anchor_ids"] = sorted(set(regions[a]["anchor_ids"]) | set(regions[b]["anchor_ids"]))
            union = _union(_rect(regions[a]), _rect(regions[b]))
            for key in ("bubble_rect", "unboxed_rect", "erase_rect", "safe_text_rect"):
                if merged.get(key):
                    merged[key] = union
            for key in ("contour", "polygon", "mask_ref", "split_parent_rect", "split_order"):
                merged.pop(key, None)
            new = [copy.deepcopy(r) for i, r in enumerate(regions) if i != b]
            new[a] = merged
            out.append(("merge_neighbors", renumber(new), {"touched": {baseline_refs[a], baseline_refs[b]},
                                                         "merged_from": (baseline_refs[a], baseline_refs[b])}))
    return out


def pin_values(layout: dict) -> dict[str, dict]:
    """편집기의 첫 편집 고정처럼, 그려진 모든 박스의 글자 크기를 수동값으로 저장할 값(영역 참조 키)."""
    # 편집기(lib.js pinAutoLayoutOnFirstEdit)는 렌더가 정한 글자 크기·줄(text_layout)·쓰기 방향을 함께 저장한다.
    pins: dict[str, dict] = {}
    for entry in layout.values():
        if not (isinstance(entry, dict) and entry.get("overlay_ref_key") and entry.get("font_size")):
            continue
        vertical = entry.get("writing_mode") == "vertical"
        pins[str(entry["overlay_ref_key"])] = {
            "font_size": int(entry["font_size"]),
            "text_override": entry.get("text_layout") or "",
            "force_vertical": vertical,
            "force_horizontal": not vertical,
        }
    return pins


def check(name: str, info: dict, base: dict[str, list[dict]], after: dict[str, list[dict]], page_texts: dict[str, str]) -> list[dict]:
    issues: list[dict] = []

    def add(rule: str, detail: str) -> None:
        issues.append({"variant": name, "rule": rule, "detail": detail})

    touched = set(info.get("touched") or set())
    for key, entries in after.items():
        if "#" not in key and len(entries) > 1:
            add("duplicate_box", f"{key} 박스 {len(entries)}개")
    for key, entries in base.items():
        if key.split("#")[0] in touched:
            continue
        now = after.get(key)
        if not now:
            add("untouched_missing", f"{key} ({_norm(entries[0].get('text_layout'))[:12]}) 사라짐")
            continue
        if len(entries) == 1 and len(now) == 1 and _signature(entries[0]) != _signature(now[0]):
            a, b = _signature(entries[0]), _signature(now[0])
            diffs = [label for label, x, y in zip(("글", "크기", "방향", "박스"), a, b) if x != y]
            # 고정 전 영역의 글자 크기 ±2 이내 변화는 쪽 중앙값 기준 원문 크기 보정(source_font_size) 때문이다(정보).
            drift = diffs == ["크기"] and abs(int(a[1] or 0) - int(b[1] or 0)) <= SIZE_DRIFT_PX
            add("untouched_size_drift" if drift else "untouched_changed", f"{key} {'/'.join(diffs)}: {a[1]}→{b[1]} {list(a[3])}→{list(b[3])}")

    added = info.get("added")
    if added:
        now = after.get(added) or []
        texts = [_norm(e.get("text_layout")) for e in now]
        expected = info.get("added_text")
        if expected and _norm(expected) not in texts:
            add("added_text_missing", f"{added} 그려진 글 {texts}")
        if any(text and text != _norm(expected) for text in texts):
            add("added_wrong", f"{added} 그려진 글 {texts}")

    deleted = info.get("deleted")
    if deleted and page_texts.get(deleted):
        lost = page_texts[deleted]
        for key, entries in after.items():
            if any(lost and lost == _norm(e.get("text_layout")) for e in entries):
                add("deleted_leaked", f"지운 {deleted}의 글이 {key}에 그려짐")

    merged_from = info.get("merged_from")
    if merged_from:
        a, b = merged_from
        merged_keys = [k for k, entries in after.items() if any(set(e.get("matched_cluster") or []) & set(_tgs(a)) and set(e.get("matched_cluster") or []) & set(_tgs(b)) for e in entries)]
        candidates = [e for k in after for e in after[k] if k.split("#")[0] not in base and k not in base]
        if len([e for e in candidates if "#" not in str(e.get("overlay_ref_key"))]) != 1 and not merged_keys:
            add("merged_not_single", f"{a}+{b} → 새 박스 {len(candidates)}개")
        if len(candidates) == 1:
            box = candidates[0].get("bbox") or [0, 0, 0, 0]
            text = _norm(candidates[0].get("text_layout"))
            for old in (a, b):
                for entry in base.get(old, []):
                    old_box = entry.get("bbox")
                    if old_box and _rect_contained_ratio(old_box, box) < 0.5:
                        add("merged_box_partial", f"{old} 박스 {old_box}가 합친 박스 {box} 안에 {_rect_contained_ratio(old_box, box):.0%}")
                    if _norm(entry.get("text_layout")) and _norm(entry.get("text_layout")) not in text:
                        add("merged_text_lost", f"{old} 글 {_norm(entry.get('text_layout'))[:12]} 빠짐")
    return issues


def _tgs(ref: str) -> list[int]:
    if not ref.startswith("tg:"):
        return []
    body = ref[3:].split("/")[0].split("@")[0].split("#")[0]
    return [int(v) for v in body.split(",") if v.strip().isdigit()]


def simulate_page(box: Sandbox, stem: str) -> list[dict]:
    box.reset_page(stem)
    payload = _load(box.json_path(stem, "regions")) or {}
    regions = payload.get("regions") or []
    if len(regions) < 2 or not box.json_path(stem, "integrated").exists():
        return []
    manual = _load(box.json_path(stem, "manual_guidance"))
    baseline_refs = [r["region_ref"] for r in annotate_regions(copy.deepcopy(regions), manual)]
    base = summarize(box.render(stem))
    drawn = {k.split("#")[0] for k in base}
    page_texts = {k.split("#")[0]: _norm(v[0].get("text_layout")) for k, v in base.items()}
    issues: list[dict] = []
    for name, new_regions, info in mutations(regions, baseline_refs, drawn):
        box.reset_page(stem)
        try:
            box.write_regions(stem, {**payload, "regions": new_regions})
            if info.get("added_text"):
                box.save_overlay(stem, {info["added"]: {"text_override": info["added_text"]}})
            for phase in ("edit", "pinned"):
                after_layout = box.render(stem)
                issues.extend(check(f"{name}/{phase}", info, base, summarize(after_layout), page_texts))
                if phase == "edit":
                    box.save_overlay(stem, pin_values(after_layout))
        except Exception as exc:
            issues.append({"variant": name, "rule": "render_error", "detail": f"{type(exc).__name__}: {exc}"})
    box.reset_page(stem)
    return [{"page": stem, **issue} for issue in issues]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project", help="프로젝트 폴더 이름")
    parser.add_argument("--pages", nargs="*", help="쪽 이름(생략하면 영역 참조 형식 배치 기록이 있는 모든 쪽)")
    parser.add_argument("--home", type=Path, default=DATA_HOME)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)

    project_dir = args.home / args.project
    json_dir = project_dir / "work" / "json"
    stems = args.pages or sorted(
        p.name[: -len("_overlay_layout.json")] for p in json_dir.glob("*_overlay_layout.json")
        if any(isinstance(e, dict) and e.get("region_ref") for e in ((_load(p) or {}).get("regions") or {}).values())
    )
    box = Sandbox(project_dir)
    all_issues: list[dict] = []
    try:
        for stem in stems:
            issues = simulate_page(box, stem)
            all_issues.extend(issues)
            for issue in issues:
                print(f"  {issue['page']}  {issue['variant']:<28} {issue['rule']:<20} {issue['detail']}")
    finally:
        box.close()
    counts = Counter(issue["rule"] for issue in all_issues)
    pages = len({issue["page"] for issue in all_issues})
    print(f"\n{len(stems)}쪽 검사, 문제 있는 쪽 {pages}: " + (", ".join(f"{r} {n}" for r, n in sorted(counts.items())) or "없음"))
    if args.json:
        args.json.write_text(json.dumps(all_issues, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
