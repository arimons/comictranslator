#!/usr/bin/env python3
"""글자 입히기 "글꼴 후보" 창에 쓰는 무료 한글 글꼴(SIL OFL 1.1)을 Fonts/에 내려받는다.

용량이 약 120MB라 git에는 넣지 않는다. 이미 있는 파일은 건너뛴다.
실행: .venv/bin/python scripts/fetch_candidate_fonts.py
"""
from __future__ import annotations

import os
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FONTS_DIR = Path(__file__).resolve().parent.parent / "Fonts"
# 저장소 내용이 바뀌어도 같은 파일을 받도록 커밋을 고정한다.
BASE = "https://raw.githubusercontent.com/google/fonts/d50d12f162efc7bde4ce60f64b03949c56c9f317/ofl/"
FILES = (
    "bagelfatone/BagelFatOne-Regular.ttf", "blackandwhitepicture/BlackAndWhitePicture-Regular.ttf", "blackhansans/BlackHanSans-Regular.ttf",
    "cutefont/CuteFont-Regular.ttf", "diphylleia/Diphylleia-Regular.ttf", "dohyeon/DoHyeon-Regular.ttf", "dokdo/Dokdo-Regular.ttf",
    "dongle/Dongle-Bold.ttf", "dongle/Dongle-Regular.ttf", "gaegu/Gaegu-Bold.ttf", "gaegu/Gaegu-Light.ttf", "gamjaflower/GamjaFlower-Regular.ttf",
    "gasoekone/GasoekOne-Regular.ttf", "gowunbatang/GowunBatang-Bold.ttf", "gowunbatang/GowunBatang-Regular.ttf", "gowundodum/GowunDodum-Regular.ttf",
    "grandifloraone/GrandifloraOne-Regular.ttf", "gugi/Gugi-Regular.ttf", "himelody/HiMelody-Regular.ttf", "jua/Jua-Regular.ttf",
    "kiranghaerang/KirangHaerang-Regular.ttf", "moiraione/MoiraiOne-Regular.ttf", "nanumbrushscript/NanumBrushScript-Regular.ttf",
    "nanummyeongjo/NanumMyeongjo-ExtraBold.ttf", "nanumpenscript/NanumPenScript-Regular.ttf", "orbit/Orbit-Regular.ttf",
    "poorstory/PoorStory-Regular.ttf", "singleday/SingleDay-Regular.ttf", "songmyung/SongMyung-Regular.ttf", "stylish/Stylish-Regular.ttf",
    "sunflower/Sunflower-Bold.ttf", "sunflower/Sunflower-Light.ttf", "yeonsung/YeonSung-Regular.ttf",
)


# 원본 서체 판정(pipeline/source_font_match.py)에 쓰는 일본어 기준 글꼴. 편집기 글꼴 목록에 나오지 않게 따로 둔다.
REFERENCE_FILES = ("shipporiantique/ShipporiAntique-Regular.ttf",)


def fetch(relative: str) -> str:
    folder = FONTS_DIR / "reference" if relative in REFERENCE_FILES else FONTS_DIR
    folder.mkdir(exist_ok=True)
    target = folder / Path(relative).name
    if target.exists():
        return f"있음  {target.name}"
    partial = target.with_suffix(".part")
    try:
        with urllib.request.urlopen(BASE + relative, timeout=120) as response:
            data = response.read()
        if data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            return f"실패  {target.name}: 글꼴 파일이 아닙니다"
        partial.write_bytes(data)
        os.replace(partial, target)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        return f"실패  {target.name}: {exc}"
    return f"받음  {target.name}"


def main() -> int:
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(fetch, FILES + REFERENCE_FILES))
    print("\n".join(results))
    return 1 if any(line.startswith("실패") for line in results) else 0


if __name__ == "__main__":
    sys.exit(main())
