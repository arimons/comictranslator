"""글자 입히기의 "글꼴 후보" 창: 기본 세트에 없는 글꼴로 박스의 대사를 그려 비교하게 한다(AI 호출 없음).

글꼴은 Fonts/ 폴더에 실제로 있는 것만 후보가 된다. 무료 글꼴은 scripts/fetch_candidate_fonts.py가 받아 온다.
"""
from __future__ import annotations

import base64
import random
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from pipeline import render_text_overlay as rto
from pipeline.font_sets import DEFAULT_FONT_SET, FONTS_DIR, font_set_style_filenames

# (파일 이름, 화면 이름, 계열). 계열 안에서는 앞쪽을 먼저 보여 준다.
CANDIDATE_FONTS: tuple[tuple[str, str, str], ...] = (
    ("DoHyeon-Regular.ttf", "배민 도현", "고딕"),
    ("BlackHanSans-Regular.ttf", "검은고딕", "고딕"),
    ("GowunDodum-Regular.ttf", "고운돋움", "고딕"),
    ("a트랙터.ttf", "a트랙터", "고딕"),
    ("Sunflower-Bold.ttf", "해바라기 Bold", "고딕"),
    ("SCoreDreamCond-6Bold.otf", "에스코어드림 Bold", "고딕"),
    ("KORAILCondensed-Regular.ttf", "코레일 Condensed", "고딕"),
    ("Orbit-Regular.ttf", "오르빗", "고딕"),
    ("Pretendard-Black.otf", "Pretendard Black", "고딕"),
    ("Sunflower-Light.ttf", "해바라기 Light", "고딕"),
    ("MobilePopCond.otf", "모바일 POP", "고딕"),
    ("Jua-Regular.ttf", "배민 주아", "둥근"),
    ("Cafe24Dongdong.ttf", "카페24 동동", "둥근"),
    ("Dongle-Bold.ttf", "동글 Bold", "둥근"),
    ("BagelFatOne-Regular.ttf", "베이글팻", "둥근"),
    ("NanumSquareRoundB.ttf", "나눔스퀘어라운드 Bold", "둥근"),
    ("Dongle-Regular.ttf", "동글", "둥근"),
    ("KCC-Ahnjunggeun.otf", "안중근체", "붓"),
    ("EastSeaDokdo-Regular.ttf", "동해독도", "붓"),
    ("NanumBrushScript-Regular.ttf", "나눔손글씨 붓", "붓"),
    ("Griun_PolSensibility-Rg.ttf", "그리운 폴센스", "붓"),
    ("YeonSung-Regular.ttf", "배민 연성", "붓"),
    ("Dokdo-Regular.ttf", "독도", "붓"),
    ("ChosunGs.ttf", "조선궁서", "붓"),
    ("NanumPenScript-Regular.ttf", "나눔손글씨 펜", "손글씨"),
    ("NanumBarunpenB.otf", "나눔바른펜 Bold", "손글씨"),
    ("HiMelody-Regular.ttf", "하이멜로디", "손글씨"),
    ("GamjaFlower-Regular.ttf", "감자꽃", "손글씨"),
    ("Gaegu-Bold.ttf", "개구 Bold", "손글씨"),
    ("PoorStory-Regular.ttf", "푸어스토리", "손글씨"),
    ("Nanum-Rose.ttf", "나눔손글씨 장미체", "손글씨"),
    ("NanumGiBbeumBarkEum.ttf", "나눔손글씨 기쁨밝음", "손글씨"),
    ("NanumBarunpenR.otf", "나눔바른펜", "손글씨"),
    ("Gaegu-Light.ttf", "개구 Light", "손글씨"),
    ("SongMyung-Regular.ttf", "송명", "명조"),
    ("GowunBatang-Bold.ttf", "고운바탕 Bold", "명조"),
    ("NanumMyeongjo-ExtraBold.ttf", "나눔명조 ExtraBold", "명조"),
    ("SourceHanSerifKCond-Bold.otf", "본명조 Condensed Bold", "명조"),
    ("RIDIBatang.otf", "리디바탕", "명조"),
    ("GowunBatang-Regular.ttf", "고운바탕", "명조"),
    ("Diphylleia-Regular.ttf", "산하엽", "명조"),
    ("Stylish-Regular.ttf", "스타일리시", "장식"),
    ("BlackAndWhitePicture-Regular.ttf", "흑백사진", "장식"),
    ("Gugi-Regular.ttf", "구기", "장식"),
    ("KirangHaerang-Regular.ttf", "기랑해랑", "장식"),
    ("GasoekOne-Regular.ttf", "가속원", "장식"),
    ("SingleDay-Regular.ttf", "싱글데이", "장식"),
    ("CuteFont-Regular.ttf", "큐트폰트", "장식"),
    ("GrandifloraOne-Regular.ttf", "그랜디플로라", "장식"),
    ("MoiraiOne-Regular.ttf", "모이라이", "장식"),
)
MAX_FAVORITES_FIRST = 4
TILE_MAX_WIDTH = 420
TILE_MAX_HEIGHT = 360


def candidate_pool(text: str, font_set: str | None, fonts_dir: Path = FONTS_DIR) -> list[dict[str, str]]:
    """쓸 수 있는 후보: 파일이 있고, 지금 세트의 스타일 버튼에 없으며, 대사의 한글을 모두 그릴 수 있는 글꼴."""
    in_set = {Path(name).name for name in font_set_style_filenames(font_set).values() if name}
    hangul = {ch for ch in text if "가" <= ch <= "힣"}
    pool = []
    for name, label, family in CANDIDATE_FONTS:
        path = fonts_dir / name
        if name in in_set or not path.exists() or not all(rto.font_has_glyph(str(path), ch) for ch in hangul):
            continue
        pool.append({"name": name, "label": label, "family": family, "path": str(path)})
    return pool


def pick_candidates(
    pool: list[dict[str, str]], count: int, exclude: list[str], favorites: list[str], shuffle: bool = False, seed: int | None = None,
) -> tuple[list[dict[str, str]], int]:
    """이미 보여 준 글꼴(exclude)을 뺀 다음 묶음과 남은 수. 처음에는 자주 고른 글꼴 뒤에 계열을 번갈아, 이후(shuffle)는 무작위로 뽑는다."""
    left = [item for item in pool if item["name"] not in set(exclude)]
    if shuffle:
        random.Random(seed).shuffle(left)
        return left[:count], max(0, len(left) - count)
    by_name = {item["name"]: item for item in left}
    picked = [by_name[name] for name in dict.fromkeys(favorites) if name in by_name][:MAX_FAVORITES_FIRST]
    families: dict[str, list[dict[str, str]]] = {}
    for item in left:
        if item not in picked:
            families.setdefault(item["family"], []).append(item)
    while len(picked) < count and any(families.values()):
        for items in families.values():
            if items and len(picked) < count:
                picked.append(items.pop(0))
    return picked, len(left) - len(picked)


def render_tiles(
    background: np.ndarray,
    fonts: list[dict[str, str]],
    *,
    text: str,
    font_size: int,
    inner_rect: list[int],
    override: dict[str, Any],
    stroke_width: int,
    vertical: bool = False,
    font_set: str | None = None,
) -> list[dict[str, str]]:
    """글자를 지운 배경에서 박스 둘레를 잘라, 글꼴만 바꿔 최종 렌더와 같은 방식으로 그린다."""
    page_h, page_w = background.shape[:2]
    x, y, w, h = [int(v) for v in inner_rect]
    pad = max(int(font_size), int(max(w, h) * 0.12))
    x0, y0 = max(0, min(x - pad, page_w - 1)), max(0, min(y - pad, page_h - 1))
    x1, y1 = max(x0 + 1, min(page_w, x + w + pad)), max(y0 + 1, min(page_h, y + h + pad))
    crop = Image.fromarray(cv2.cvtColor(background[y0:y1, x0:x1], cv2.COLOR_BGR2RGB))
    inner = (x - x0, y - y0, w, h)
    ratio = min(1.0, TILE_MAX_WIDTH / crop.width, TILE_MAX_HEIGHT / crop.height)
    size = (max(1, round(crop.width * ratio)), max(1, round(crop.height * ratio)))
    tiles = []
    with rto._RENDER_LOCK:
        try:
            rto.set_page_scale(page_h)
            rto.set_active_font_set(font_set)
            rto.set_stroke_tracking(stroke_width)
            for item in fonts:
                merged = {**override, "text_override": text, "font_style": "etc", "font_path": item["path"], "custom_font_path": "", "font_weight": None}
                font_path, faux_bold = rto.resolve_overlay_font(merged, Path(item["path"]), {})
                draw = ImageDraw.Draw(crop)
                columns = rto.vertical_text_columns(text) or [rto.vertical_units(text)] if vertical else None
                if columns:
                    layout = rto.vertical_columns_layout(draw, columns, inner, font_path, font_size=font_size)
                else:
                    layout = rto.layout_from_manual_lines_with_font_size(draw, text.splitlines(), inner, font_path, font_size)
                fill = rto.overlay_override_font_color(override, (0, 0, 0))
                tile, _ = rto.draw_text_block_pil(
                    crop.copy(), text, list(inner), font_path, layout=layout,
                    text_fill=fill,
                    text_stroke_width=stroke_width,
                    text_stroke_fill=rto.overlay_override_stroke_color(override, (255, 255, 255)),
                    rotation_deg=rto.overlay_override_rotation_deg(override),
                    text_align=rto.overlay_override_text_align(override),
                    text_tremble=rto.overlay_override_text_tremble(override),
                    char_size_jitter=rto.overlay_override_char_size_jitter(override),
                    faux_bold=faux_bold,
                    font_italic=rto.overlay_override_font_italic(override),
                    rich_lines=rto.overlay_rich_lines(merged, layout, font_path, {}, fill),
                )
                if ratio < 1.0:
                    tile = tile.resize(size, Image.Resampling.LANCZOS)
                ok, data = cv2.imencode(".jpg", cv2.cvtColor(np.array(tile), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])
                if ok:
                    tiles.append({**item, "image": "data:image/jpeg;base64," + base64.b64encode(data.tobytes()).decode("ascii")})
        finally:
            rto.set_stroke_tracking(0)
            rto.set_page_scale(None)
            rto.set_active_font_set(DEFAULT_FONT_SET)
    return tiles
