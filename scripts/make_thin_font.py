"""TrueType 글꼴의 획을 안쪽으로 깎아 얇은 파생 글꼴을 만든다.

얇은 굵기가 따로 없는 손글씨 글꼴에 쓴다. 글자 폭과 자리는 그대로 두고 윤곽만 줄인다.

라이선스: 나눔손글씨 펜은 SIL OFL 1.1이고 "Nanum"은 예약 글꼴 이름이다. 수정본은 예약 이름을 쓸 수 없으므로
--family로 이름을 바꾼다. 저작권 표기(nameID 0)와 라이선스 표기는 그대로 둔다.

사용 예:
    python scripts/make_thin_font.py Fonts/NanumPenScript-Regular.ttf Fonts/PenThin.ttf --inset 6 --family "Pen Thin" --family-ko "얇은 펜"
개발용 의존성: fonttools, shapely, pyclipper (requirements-dev.txt)
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pyclipper
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from shapely.geometry import Polygon
from shapely.ops import unary_union

HINTING_TABLES = ("fpgm", "prep", "cvt ", "hdmx", "LTSH", "VDMX")
CURVE_STEPS = 4
CLIPPER_SCALE = 1000
SIMPLIFY = 0.6  # 깎은 뒤 생기는 촘촘한 점을 줄이는 허용 오차(1000분의 1 em 기준)


def _area(ring: list[tuple[float, float]]) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, [*ring[1:], ring[0]])) / 2


def _rings(glyph_set, name: str) -> list[list[tuple[float, float]]]:
    """글자 윤곽을 짧은 직선으로 펼친다. 합성 글자는 부품까지 푼다."""
    pen = DecomposingRecordingPen(glyph_set)
    glyph_set[name].draw(pen)
    rings: list[list[tuple[float, float]]] = []
    ring: list[tuple[float, float]] = []
    for op, args in pen.value:
        if op == "moveTo":
            ring = [args[0]]
        elif op == "lineTo":
            ring.append(args[0])
        elif op == "qCurveTo":
            points = list(args)
            if points[-1] is None:  # 윤곽 위의 점이 하나도 없는 곡선
                points = points[:-1]
                first = ((points[-1][0] + points[0][0]) / 2, (points[-1][1] + points[0][1]) / 2)
                ring, points = [first], [*points, first]
            start = ring[-1]
            for index, control in enumerate(points[:-1]):
                following = points[index + 1]
                end = following if index == len(points) - 2 else ((control[0] + following[0]) / 2, (control[1] + following[1]) / 2)
                for step in range(1, CURVE_STEPS + 1):
                    t = step / CURVE_STEPS
                    ring.append(tuple((1 - t) ** 2 * s + 2 * t * (1 - t) * c + t * t * e for s, c, e in zip(start, control, end)))
                start = end
        elif op in ("closePath", "endPath") and len(ring) > 2:
            rings.append(ring)
    return rings


def _inset(rings: list[list[tuple[float, float]]], inset: float):
    # 글꼴 엔진처럼 감김 수가 0이 아닌 곳을 칠한다. 겹치거나 방향이 섞인 윤곽이 있는 글자에서 획이 빠지지 않는다.
    paths = pyclipper.scale_to_clipper(rings, CLIPPER_SCALE)
    merged = pyclipper.scale_from_clipper(pyclipper.SimplifyPolygons(paths, pyclipper.PFT_NONZERO), CLIPPER_SCALE)
    shape = Polygon()
    for ring in merged:  # 합친 윤곽은 서로 겹치지 않으므로, 안팎을 번갈아 뒤집으면 속공간과 그 안의 획이 모두 살아난다
        if len(ring) > 2:
            shape = shape.symmetric_difference(Polygon(ring).buffer(0))
    thinned = []
    for part in getattr(shape, "geoms", [shape]):
        smaller = part.buffer(-inset)
        if smaller.area < part.area * 0.25:  # 점이나 아주 가는 획이 사라지지 않게 절반만 깎는다
            smaller = part.buffer(-inset / 2)
        thinned.append(smaller)
    return unary_union(thinned).simplify(SIMPLIFY)


def thin(src: Path, dst: Path, inset: float, family: str, family_ko: str, style: str) -> None:
    font = TTFont(str(src))
    glyf, hmtx, glyph_set = font["glyf"], font["hmtx"], font.getGlyphSet()
    drawn = {}
    for name in font.getGlyphOrder():
        rings = _rings(glyph_set, name)
        if not rings:
            continue
        shape = _inset(rings, inset * font["head"].unitsPerEm / 1000)
        pen = TTGlyphPen(None)
        for part in getattr(shape, "geoms", [shape]):
            if part.is_empty:
                continue
            for ring, outer in [(part.exterior, True), *((hole, False) for hole in part.interiors)]:
                points = [(round(x), round(y)) for x, y in ring.coords[:-1]]
                if len(points) < 3:
                    continue
                if (_area(points) < 0) != outer:
                    points.reverse()
                pen.moveTo(points[0])
                for point in points[1:]:
                    pen.lineTo(point)
                pen.closePath()
        drawn[name] = pen.glyph()
    # 왼쪽 여백(lsb)이 윤곽의 xMin과 다르면 그 차이만큼 밀려 그려진다. 원본의 차이를 지켜 글자 자리를 유지한다.
    offsets = {name: hmtx[name][1] - glyf[name].xMin for name in drawn}
    for name, glyph in drawn.items():
        glyf[name] = glyph
        glyph.recalcBounds(glyf)
        hmtx[name] = (hmtx[name][0], getattr(glyph, "xMin", 0) + offsets[name])
    for tag in HINTING_TABLES:
        if tag in font:
            del font[tag]
    if "gasp" in font:
        font["gasp"].gaspRange = {0xFFFF: 0x000A}

    ps_name = f"{family.replace(' ', '')}-{style.replace(' ', '')}"
    names = {1: family, 2: style, 3: f"{ps_name};inset-{inset:g}", 4: f"{family} {style}", 6: ps_name, 16: family, 17: style}
    for record in font["name"].names:
        if record.nameID in names:
            korean = record.platformID == 3 and record.langID == 0x0412
            record.string = {1: family_ko, 4: f"{family_ko} {style}", 16: family_ko}.get(record.nameID, names[record.nameID]) if korean else names[record.nameID]
    font.save(str(dst))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", type=Path)
    parser.add_argument("dst", type=Path)
    parser.add_argument("--inset", type=float, default=6.0, help="윤곽을 안쪽으로 깎는 거리(1000분의 1 em)")
    parser.add_argument("--family", required=True)
    parser.add_argument("--family-ko", required=True)
    parser.add_argument("--style", default="Regular")
    args = parser.parse_args()
    thin(args.src, args.dst, args.inset, args.family, args.family_ko, args.style)
    print(f"{args.dst} (획을 양쪽에서 {args.inset:g}/1000 em씩 깎음)")


if __name__ == "__main__":
    main()
