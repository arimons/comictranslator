"""TrueType 글꼴의 글자 폭을 가로로만 줄인 파생 글꼴을 만든다(장체).

자간이 아니라 글자 모양 자체를 좁힌다. 렌더러(PIL)와 글자 입히기 편집창(브라우저 FontFace)이 같은 파일을
쓰므로 측정·줄바꿈·편집 화면이 함께 맞는다.

라이선스: 나눔글꼴은 SIL OFL 1.1이고 "NanumSquareRound"는 예약 글꼴 이름(RFN)이다. 수정본은 예약 이름을
쓸 수 없으므로 이름 테이블의 글꼴 이름을 --family로 바꾼다. 저작권 표기(nameID 0)와 라이선스 표기는 그대로 둔다.

사용 예:
    python scripts/make_condensed_font.py Fonts/NanumSquareRoundR.ttf Fonts/SqRoundCondR.ttf \
        --scale 0.9 --family "SqRound Condensed" --family-ko "스퀘어라운드 장체" --style Regular
개발용 의존성: fonttools (requirements-dev.txt)
"""
from __future__ import annotations

import argparse
from pathlib import Path

from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

HINTING_TABLES = ("fpgm", "prep", "cvt ", "hdmx", "LTSH", "VDMX")


def _condense_cff(font: TTFont, scale: float, ps_name: str, family: str, style: str, tracking: float = 0.0) -> None:
    delta = round(tracking * font["head"].unitsPerEm)
    cff = font["CFF "].cff
    top_dict = cff.topDictIndex[0]
    charstrings = top_dict.CharStrings
    hmtx = font["hmtx"]
    glyph_set = font.getGlyphSet()
    is_cid = hasattr(top_dict, "FDArray") and bool(top_dict.FDArray)

    for gid, name in enumerate(font.getGlyphOrder()):
        advance, lsb = hmtx[name]
        new_adv = int(round(advance * scale))
        # 자간은 글자 양옆에 반씩 나눈다. 폭이 거의 없는 글자는 그대로 둔다.
        shift = delta if new_adv > abs(delta) * 2 else 0
        new_adv += shift
        pen = T2CharStringPen(width=new_adv, glyphSet=None)
        tpen = TransformPen(pen, (scale, 0, 0, 1, shift // 2, 0))
        glyph_set[name].draw(tpen)
        if is_cid:
            fd_index = top_dict.FDSelect[gid]
            private = top_dict.FDArray[fd_index].Private
            cs = pen.getCharString(private=private)
            cs.fdSelectIndex = fd_index
        else:
            cs = pen.getCharString(private=top_dict.Private)
        charstrings[name] = cs
        hmtx[name] = (new_adv, int(round(lsb * scale)) + shift // 2)

    if is_cid:
        for fd in top_dict.FDArray:
            if hasattr(fd, "Private") and hasattr(fd.Private, "Subrs"):
                del fd.Private.Subrs
    elif hasattr(top_dict, "Private") and hasattr(top_dict.Private, "Subrs"):
        del top_dict.Private.Subrs
    if hasattr(cff, "GlobalSubrs"):
        cff.GlobalSubrs.items = []

    cff.fontNames = [ps_name]
    top_dict.FullName = f"{family} {style}"
    top_dict.FamilyName = family


def _tighten_glyf(font: TTFont, tracking: float) -> None:
    """모든 글자의 진행 폭에 자간(em 비율, 음수면 좁힘)을 더하고 글자를 그 절반만큼 옮겨 가운데를 유지한다."""
    glyf, hmtx = font["glyf"], font["hmtx"]
    delta = round(tracking * font["head"].unitsPerEm)
    for name in font.getGlyphOrder():
        advance, lsb = hmtx[name]
        if advance <= abs(delta) * 2:
            continue
        glyph = glyf[name]
        if glyph.numberOfContours > 0:  # 합성 글자는 부품이 이미 옮겨지므로 폭만 바꾼다
            glyph.coordinates.translate((delta // 2, 0))
            glyph.recalcBounds(glyf)
            lsb = glyph.xMin
        hmtx[name] = (advance + delta, lsb)


def _thicken_dashes(font: TTFont) -> None:
    """대시(— ―)를 하이픈만큼 굵게, 한글 「가」의 세로 가운데에 다시 그린다(본고딕 Heavy의 대시는 가늘고 위로 떠 있다)."""
    glyph_set, cmap, hmtx = font.getGlyphSet(), font.getBestCmap(), font["hmtx"]

    def bounds(char: str) -> tuple[float, float, float, float]:
        pen = BoundsPen(glyph_set)
        glyph_set[cmap[ord(char)]].draw(pen)
        return pen.bounds

    hyphen, hangul = bounds("-"), bounds("가")
    half, middle = (hyphen[3] - hyphen[1]) / 2, (hangul[1] + hangul[3]) / 2
    charstrings = font["CFF "].cff.topDictIndex[0].CharStrings
    for name in {cmap[code] for code in (0x2014, 0x2015) if code in cmap}:
        advance = hmtx[name][0]
        pen = T2CharStringPen(width=advance, glyphSet=None)
        pen.moveTo((0, round(middle - half)))
        for point in ((advance, middle - half), (advance, middle + half), (0, middle + half)):
            pen.lineTo((round(point[0]), round(point[1])))
        pen.closePath()
        old = charstrings[name]
        new = pen.getCharString(private=old.private)
        if hasattr(old, "fdSelectIndex"):
            new.fdSelectIndex = old.fdSelectIndex
        charstrings[name] = new
        hmtx[name] = (advance, 0)


def condense(
    src: Path, dst: Path, scale: float, family: str, family_ko: str, style: str, tracking: float = 0.0, thick_dash: bool = False
) -> None:
    font = TTFont(str(src))
    hmtx = font["hmtx"]
    ps_name = f"{family.replace(' ', '')}-{style.replace(' ', '')}"

    if "glyf" in font:
        glyf = font["glyf"]
        for name in font.getGlyphOrder():
            glyph = glyf[name]
            if glyph.isComposite():
                for component in glyph.components:
                    component.x = int(round(component.x * scale))
            elif glyph.numberOfContours > 0:
                coords = glyph.coordinates
                for index in range(len(coords)):
                    x, y = coords[index]
                    coords[index] = (int(round(x * scale)), y)
            # 가로로 줄이면 힌팅 명령이 가리키는 점 위치가 어긋나므로 지운다(작은 크기에서 깨지는 것을 막는다).
            glyph.removeHinting()
        for name in font.getGlyphOrder():
            glyf[name].recalcBounds(glyf)
            advance, _lsb = hmtx[name]
            glyph = glyf[name]
            lsb = getattr(glyph, "xMin", 0) if getattr(glyph, "numberOfContours", 0) else 0
            hmtx[name] = (int(round(advance * scale)), int(lsb))
        if tracking:
            _tighten_glyf(font, tracking)
    elif "CFF " in font:
        _condense_cff(font, scale, ps_name, family, style, tracking)
        if thick_dash:
            _thicken_dashes(font)
    else:
        raise ValueError(f"지원하지 않는 글꼴 윤곽 형식: {src}")

    for tag in HINTING_TABLES:
        if tag in font:
            del font[tag]
    if "gasp" in font:
        # 힌팅을 지웠으니 모든 크기에서 부드럽게(그레이스케일) 그리게 한다.
        font["gasp"].gaspRange = {0xFFFF: 0x000A}

    if "kern" in font:
        for table in font["kern"].kernTables:
            if hasattr(table, "kernTable"):
                table.kernTable = {pair: int(round(value * scale)) for pair, value in table.kernTable.items()}
    # GPOS의 위치 조정값(커닝 등)은 그대로 둔다. 한글 대사에서는 거의 쓰이지 않고, 줄인 폭 대비 약간 넓은 정도다.

    head = font["head"]
    head.xMin = int(round(head.xMin * scale))
    head.xMax = int(round(head.xMax * scale))
    hhea = font["hhea"]
    hhea.advanceWidthMax = max(advance for advance, _ in hmtx.metrics.values())
    if "OS/2" in font:
        font["OS/2"].xAvgCharWidth = int(round(font["OS/2"].xAvgCharWidth * scale))
        font["OS/2"].usWidthClass = 3 if scale < 0.95 else font["OS/2"].usWidthClass  # 3 = Condensed

    names = {
        1: family,
        2: style,
        3: f"{ps_name};condensed-{scale:g}",
        4: f"{family} {style}",
        6: ps_name,
        16: family,
        17: style,
    }
    name_table = font["name"]
    for record in list(name_table.names):
        if record.nameID not in names:
            continue
        is_korean = record.platformID == 3 and record.langID == 0x0412
        value = names[record.nameID]
        if is_korean and record.nameID in (1, 4, 16):
            value = family_ko if record.nameID != 4 else f"{family_ko} {style}"
        record.string = value

    dst.parent.mkdir(parents=True, exist_ok=True)
    font.save(str(dst))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("src", type=Path)
    parser.add_argument("dst", type=Path)
    parser.add_argument("--scale", type=float, default=0.9, help="가로 배율(0.9 = 글자 폭 90%%)")
    parser.add_argument("--tracking", type=float, default=0.0, help="글자 폭에 더할 자간(em 비율, -0.04 = 4%% 좁힘)")
    parser.add_argument("--thick-dash", action="store_true", help="대시(— ―)를 하이픈 굵기로 다시 그린다(CFF 글꼴)")
    parser.add_argument("--family", required=True)
    parser.add_argument("--family-ko", required=True)
    parser.add_argument("--style", default="Regular")
    args = parser.parse_args()
    condense(args.src, args.dst, args.scale, args.family, args.family_ko, args.style, args.tracking, args.thick_dash)
    print(f"{args.dst} (가로 {args.scale:g}배)")


if __name__ == "__main__":
    main()
