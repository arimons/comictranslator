#!/usr/bin/env python3
"""쪽별 정합성 검사: 영역(regions)·수동값(overlay_guidance)·배치 기록(overlay_layout)·번역(integrated)이 서로 맞는지 본다.

읽기 전용이다. 파일을 고치지 않는다.

  python scripts/check_page_consistency.py                 # 데이터 홈의 모든 프로젝트
  python scripts/check_page_consistency.py 20260530_144110 # 특정 프로젝트(폴더 이름)
  python scripts/check_page_consistency.py --json out.json # 결과를 JSON으로도 저장

규칙(코드 → 뜻):
  missing_layout    번역문이나 직접 입력한 글이 있는 영역인데 배치 기록이 없다(라벨 글자 크기 누락 등)
  duplicate_box     한 영역에 조각 번호 없는 박스가 둘 이상 기록됐다(같은 글이 두 번 그려짐)
  box_outside       박스가 자기 영역에서 크게 벗어났다(옛 위치를 쓰는 경우)
  orphan_layout     배치 기록이 가리키는 영역이 지금 영역 목록에 없다
  foreign_text      직접 입력한 글이 이 쪽 번역문에는 없고 다른 쪽 번역문과 같다(다른 쪽 글이 섞임)
  unmatched_override 짝을 못 찾은 수동값이 남아 있다(영역을 다시 잡은 뒤 붙을 곳이 없어짐, 정보)
  stale_layout      배치 기록이 영역·수동값보다 오래됐다(다시 그리기 전 상태, 정보)
  legacy_layout     배치 기록이 영역 참조 이전 형식이다(그 쪽을 다시 그리면 새 형식이 됨, 정보). 이 쪽은 참조 기반 규칙을 건너뛴다
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.render_text_overlay import (  # noqa: E402
    _rect_contained_ratio,
    build_ref_context,
    load_overlay_guidance,
    overlay_region_overrides,
)

DATA_HOME = Path.home() / "ComicTranslator" / "projects"
INFO_RULES = {"unmatched_override", "stale_layout", "legacy_layout"}
# 박스 넓이 중 영역 안에 든 비율이 이보다 작으면 벗어난 것으로 본다
BOX_INSIDE_MIN = 0.5
# 다른 쪽 글로 의심할 최소 글자 수(「응」「네」 같은 짧은 말은 여러 쪽에 흔하다)
FOREIGN_TEXT_MIN_CHARS = 6


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    except Exception:
        return None


def _region_rect(region: dict) -> list[int] | None:
    rect = region.get("bubble_rect") or region.get("unboxed_rect") or region.get("erase_rect") or region.get("source_rect")
    return [int(v) for v in rect[:4]] if isinstance(rect, list) and len(rect) >= 4 else None


def _norm(text: str) -> str:
    return "".join(str(text or "").split())


def check_page(json_dir: Path, stem: str, other_page_texts: dict[str, set[str]]) -> list[dict]:
    issues: list[dict] = []

    def add(rule: str, detail: str, ref: str | None = None) -> None:
        issues.append({"page": stem, "rule": rule, "ref": ref, "detail": detail})

    regions_path = json_dir / f"{stem}_regions.json"
    integrated_path = json_dir / f"{stem}_integrated.json"
    guidance_path = json_dir / f"{stem}_overlay_guidance.json"
    layout_path = json_dir / f"{stem}_overlay_layout.json"
    if not layout_path.exists() or not regions_path.exists():
        return issues
    integrated = _load(integrated_path) or {}
    clusters = integrated.get("clusters") if isinstance(integrated, dict) else None
    clusters = clusters if isinstance(clusters, list) else []
    guidance = load_overlay_guidance(guidance_path)
    manual = load_overlay_guidance(json_dir / f"{stem}_manual_guidance.json")
    text_groups = _load(json_dir / f"{stem}_text_groups.json")
    ctx = build_ref_context(
        clusters, regions_path, guidance, True, False, manual, text_groups if isinstance(text_groups, list) else None,
    )
    if ctx is None:
        return issues
    region_by_ref: dict[str, dict] = ctx["region_info_by_ref"]
    overrides = overlay_region_overrides(ctx["overlay_guidance"])
    layout = (_load(layout_path) or {}).get("regions") or {}
    if layout and not any(isinstance(e, dict) and e.get("region_ref") for e in layout.values()):
        add("legacy_layout", f"영역 참조 없는 예전 배치 기록 {len(layout)}개")
        return issues

    # 그려져야 할 영역: 번역문이 붙은 영역 + 직접 입력한 글이 있는 영역. 빈 글로 지운 영역은 뺀다.
    suppressed = set(ctx.get("suppressed_refs") or set())
    expected: set[str] = set()
    for cluster in ctx["clusters"]:
        ref = cluster.get("overlay_ref")
        if ref and ref in region_by_ref and str(cluster.get("text_translated") or "").strip():
            expected.add(ref)
    for key, value in overrides.items():
        base = str(key).split("#", 1)[0]
        text = value.get("text_override")
        if base in region_by_ref and isinstance(text, str) and text.strip():
            expected.add(base)
    expected -= suppressed
    # 원문 그대로 두기(restore_original) 영역은 그리지 않는다.
    expected -= {str(k).split("#", 1)[0] for k, v in overrides.items() if v.get("restore_original")}

    layout_refs: dict[str, list[str]] = defaultdict(list)
    for key, entry in layout.items():
        if not isinstance(entry, dict):
            continue
        ref = entry.get("region_ref")
        if not ref:
            continue
        layout_refs[ref].append(key)
        if ref not in region_by_ref:
            add("orphan_layout", f"배치 기록 {key}가 없는 영역 {ref}를 가리킴", ref)
            continue
        rect = _region_rect(region_by_ref[ref])
        bbox = entry.get("bbox")
        manual_rect = entry.get("bbox_source") == "manual_overlay_safe_text_rect"
        if rect and isinstance(bbox, list) and len(bbox) >= 4 and not manual_rect:
            ratio = _rect_contained_ratio([int(v) for v in bbox[:4]], rect)
            if ratio < BOX_INSIDE_MIN:
                add("box_outside", f"R{entry.get('region_id')} 박스 {bbox}가 영역 {rect} 안에 {ratio:.0%}만 들어감", ref)

    for ref in sorted(expected - set(layout_refs)):
        add("missing_layout", f"R{region_by_ref[ref].get('region_id')} 배치 기록 없음", ref)

    ref_key_counts = Counter(
        entry.get("overlay_ref_key") for entry in layout.values()
        if isinstance(entry, dict) and entry.get("overlay_ref_key") and "#" not in str(entry.get("overlay_ref_key"))
    )
    for ref_key, count in ref_key_counts.items():
        if count > 1:
            region_id = region_by_ref.get(ref_key, {}).get("region_id")
            add("duplicate_box", f"R{region_id} 박스 {count}개", ref_key)

    own_texts = {_norm(c.get("text_translated")) for c in clusters if isinstance(c, dict)}
    for key, value in overrides.items():
        text = _norm(value.get("text_override"))
        if len(text) < FOREIGN_TEXT_MIN_CHARS or text in own_texts:
            continue
        others = sorted(page for page, texts in other_page_texts.items() if page != stem and text in texts)
        if others:
            add("foreign_text", f"{key} 직접 입력 글이 {', '.join(others[:3])}쪽 번역문과 같음: {value.get('text_override')!r}", key)

    raw_guidance = _load(guidance_path) or {}
    unmatched = raw_guidance.get("unmatched_regions") if isinstance(raw_guidance, dict) else None
    if isinstance(unmatched, dict) and unmatched:
        add("unmatched_override", f"짝 없는 수동값 {len(unmatched)}개: {', '.join(list(unmatched)[:4])}")

    layout_mtime = layout_path.stat().st_mtime
    newer = [p.name for p in (regions_path, guidance_path) if p.exists() and p.stat().st_mtime > layout_mtime + 1]
    if newer:
        add("stale_layout", f"{', '.join(newer)}가 배치 기록보다 새로움")
    return issues


def check_project(project_dir: Path) -> list[dict]:
    json_dir = project_dir / "work" / "json"
    if not json_dir.is_dir():
        return []
    stems = sorted(p.name[: -len("_overlay_layout.json")] for p in json_dir.glob("*_overlay_layout.json"))
    page_texts: dict[str, set[str]] = {}
    for stem in stems:
        data = _load(json_dir / f"{stem}_integrated.json") or {}
        page_texts[stem] = {
            _norm(c.get("text_translated")) for c in data.get("clusters") or [] if isinstance(c, dict)
        } - {""}
    issues: list[dict] = []
    for stem in stems:
        try:
            issues.extend(check_page(json_dir, stem, page_texts))
        except Exception as exc:  # 검사 자체의 실패도 결과로 남긴다
            issues.append({"page": stem, "rule": "check_error", "ref": None, "detail": f"{type(exc).__name__}: {exc}"})
    return issues


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("projects", nargs="*", help="프로젝트 폴더 이름(생략하면 전부)")
    parser.add_argument("--home", type=Path, default=DATA_HOME)
    parser.add_argument("--json", type=Path, help="결과 JSON 저장 경로")
    parser.add_argument("--info", action="store_true", help="정보성 규칙(unmatched_override, stale_layout)도 줄마다 출력")
    args = parser.parse_args()

    dirs = [args.home / name for name in args.projects] if args.projects else sorted(p for p in args.home.iterdir() if p.is_dir())
    report: dict[str, list[dict]] = {}
    for project_dir in dirs:
        project = _load(project_dir / "project.json") or {}
        issues = check_project(project_dir)
        if not issues:
            continue
        name = project.get("project_name") or project_dir.name
        report[f"{project_dir.name} ({name})"] = issues
        counts = Counter(issue["rule"] for issue in issues)
        print(f"\n## {name}  [{project_dir.name}]  " + ", ".join(f"{rule} {n}" for rule, n in sorted(counts.items())))
        for issue in issues:
            if issue["rule"] in INFO_RULES and not args.info:
                continue
            print(f"  {issue['page']}  {issue['rule']:<16} {issue['detail']}")
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    total = Counter(issue["rule"] for issues in report.values() for issue in issues)
    print("\n합계: " + (", ".join(f"{rule} {n}" for rule, n in sorted(total.items())) or "문제 없음"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
