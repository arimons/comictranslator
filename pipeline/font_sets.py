"""프로젝트 폰트 세트(Font Set) 정의와 폰트별 시각 크기 정규화."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import statistics
from typing import Any

from PIL import ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = REPO_ROOT / "Fonts"

DEFAULT_FONT_SET = "editorial_kopub"

# 프리셋 목록: 각 스타일은 존재하는 첫 번째 폰트 파일(Fonts/ 기준)을 사용한다.
# 4번 슬롯은 UI에서 궁서(gungseo)로 교체되었으나, 기존 프로젝트 호환을 위해 light도 유지한다.
FONT_SETS: dict[str, dict[str, Any]] = {
    "editorial_light": {
        "id": "editorial_light",
        "label": "정발 얇은 톤",
        "note": "에스코어 3 Light → 4 Regular → 5 Medium · 공식 정발 만화 굵기",
        "styles": {
            "normal": ("SCoreDreamCond-3Light.otf", "Freesentation-5Medium.ttf"),
            "semibold": ("SCoreDreamCond-4Regular.otf", "Freesentation-6SemiBold.ttf"),
            "bold": ("SCoreDreamCond-4Regular.otf", "Freesentation-7Bold.ttf"),
            "impact": ("SCoreDreamCond-5Medium.otf", "Pretendard-Black.otf"),
            "light": ("SCoreDreamCond-2ExtraLight.otf", "SCoreDreamCond-3Light.otf", "Freesentation-3Light.ttf"),
            "gungseo": ("ChosunGs.ttf", "SourceHanSerifKCond-Bold.otf", "Freesentation-5Medium.ttf"),
            "memory_serif": ("SqRoundCondR.ttf", "NanumSquareRoundR.ttf", "SourceHanSerifK-Medium.otf", "RIDIBatang.otf"),
            "serif_bold": ("SourceHanSerifKCond-SemiBold.otf", "SourceHanSerifKCond-Bold.otf", "SqRoundCondB.ttf", "NanumSquareRoundB.ttf", "SourceHanSerifK-Bold.otf", "RIDIBatang.otf"),
            "handwritten": ("PenThin.ttf", "NanumGiBbeumBarkEum.ttf"),
            "serif_emphasis": ("a트랙터.ttf", "a트랙터.ttf", "Pretendard-Black.otf"),
        },
    },
    "editorial_regular": {
        "id": "editorial_regular",
        "label": "진한 고딕 톤",
        "note": "에스코어 4 Regular → 5 Medium → 6 Bold · 액션·굵은 대사 톤",
        "styles": {
            "normal": ("SCoreDreamCond-4Regular.otf", "Freesentation-5Medium.ttf"),
            "semibold": ("SCoreDreamCond-5Medium.otf", "Freesentation-6SemiBold.ttf"),
            "bold": ("SCoreDreamCond-5Medium.otf", "Freesentation-7Bold.ttf"),
            "impact": ("SCoreDreamCond-6Bold.otf", "Pretendard-Black.otf"),
            "light": ("SCoreDreamCond-3Light.otf", "Freesentation-3Light.ttf"),
            "gungseo": ("ChosunGs.ttf", "SourceHanSerifKCond-Bold.otf", "Freesentation-5Medium.ttf"),
            "memory_serif": ("SqRoundCondR.ttf", "NanumSquareRoundR.ttf", "SourceHanSerifK-Medium.otf", "RIDIBatang.otf"),
            "serif_bold": ("SourceHanSerifKCond-SemiBold.otf", "SourceHanSerifKCond-Bold.otf", "SqRoundCondB.ttf", "NanumSquareRoundB.ttf", "SourceHanSerifK-Bold.otf", "RIDIBatang.otf"),
            "handwritten": ("PenThin.ttf", "NanumGiBbeumBarkEum.ttf"),
            "serif_emphasis": ("a트랙터.ttf", "a트랙터.ttf", "Pretendard-Black.otf"),
        },
    },
    "legacy_freesentation": {
        "id": "legacy_freesentation",
        "label": "기존 Freesentation",
        "note": "Freesentation 5 Medium → 7 Bold → Pretendard Black · 이전 기본 세트",
        "styles": {
            "normal": ("Freesentation-5Medium.ttf", "SCoreDreamCond-4Regular.otf"),
            "semibold": ("Freesentation-6SemiBold.ttf", "SCoreDreamCond-5Medium.otf"),
            "bold": ("Freesentation-7Bold.ttf", "SCoreDreamCond-6Bold.otf"),
            "impact": ("Pretendard-Black.otf",),
            "light": ("Freesentation-3Light.ttf", "SCoreDreamCond-3Light.otf"),
            "gungseo": ("ChosunGs.ttf", "SourceHanSerifKCond-Bold.otf", "Freesentation-5Medium.ttf"),
            "memory_serif": ("SqRoundCondR.ttf", "NanumSquareRoundR.ttf", "SourceHanSerifK-Medium.otf", "RIDIBatang.otf"),
            "serif_bold": ("SqRoundCondB.ttf", "SourceHanSerifKCond-Bold.otf", "NanumSquareRoundB.ttf", "RIDIBatang.otf"),
            "handwritten": ("PenThin.ttf", "NanumGiBbeumBarkEum.ttf"),
            "serif_emphasis": ("a트랙터.ttf", "a트랙터.ttf", "Pretendard-Black.otf"),
        },
    },
    "editorial_kopub": {
        "id": "editorial_kopub",
        "label": "정발 KoPub 톤 (기본)",
        "note": "KoPub돋움 Light(B는 Medium) → Bold, Shout 모바일 POP, 내레이션·Serif KoPub바탕 · 자간이 좁은 정발 톤",
        # 자동 분류된 내레이션만 Serif로 그린다. 사용자가 고른 Round는 나눔스퀘어라운드 그대로다.
        "auto_styles": {"memory_serif": "serif_bold"},
        "styles": {
            "normal": ("KpDotumT-Light.ttf", "KpDotumT-Medium.ttf", "SCoreDreamCond-4Regular.otf", "Freesentation-5Medium.ttf"),
            # 약간 굵은 대사는 Normal과 같은 굵기로 그려 평범한 대사끼리 굵기가 섞이지 않게 한다.
            "semibold": ("KpDotumT-Light.ttf", "KpDotumT-Medium.ttf", "SCoreDreamCond-4Regular.otf", "Freesentation-5Medium.ttf"),
            "bold": ("KpDotumT-Bold.ttf", "SCoreDreamCond-5Medium.otf", "Freesentation-7Bold.ttf"),
            "impact": ("MobilePopCond.otf", "SCoreDreamCond-6Bold.otf", "Pretendard-Black.otf"),
            "light": ("KpDotumT-Light.ttf", "SCoreDreamCond-3Light.otf", "Freesentation-3Light.ttf"),
            "gungseo": ("ChosunGs.ttf", "SourceHanSerifKCond-Bold.otf", "Freesentation-5Medium.ttf"),
            "memory_serif": ("SqRoundCondR.ttf", "NanumSquareRoundR.ttf", "SourceHanSerifK-Medium.otf", "RIDIBatang.otf"),
            "serif_bold": ("KpBatangT-Medium.ttf", "SourceHanSerifKCond-SemiBold.otf", "SourceHanSerifK-Medium.otf", "RIDIBatang.otf"),
            "handwritten": ("PenThin.ttf", "NanumGiBbeumBarkEum.ttf"),
            "serif_emphasis": ("YEONGJUSeonbi.ttf", "EastSeaDokdo-Regular.ttf", "a트랙터.ttf", "Pretendard-Black.otf"),
        },
    },
}

UI_STYLE_IDS: tuple[str, ...] = (
    "normal",
    "bold",
    "impact",
    "gungseo",
    "light",
    "memory_serif",
    "serif_bold",
    "handwritten",
    "serif_emphasis",
)

# 한글 시각 크기 정규화 기준: Freesentation-5Medium 48px 렌더 시 한글 글리프 실제 높이 = 40px.
_VISUAL_PROBE_SIZE = 48
_VISUAL_PROBE_TEXT = "가나다라마바사아자차카타파하"
_VISUAL_FALLBACK_TEXT = "Hg"
_VISUAL_REFERENCE_HEIGHT = 40.0
_VISUAL_SCALE_MIN = 0.75
_VISUAL_SCALE_MAX = 1.55


def normalize_font_set_id(font_set: str | None) -> str:
    """유효한 폰트 세트 id를 돌려준다. 비었거나 알 수 없으면 기본 세트."""
    if isinstance(font_set, str):
        cleaned = font_set.strip()
        if cleaned in FONT_SETS:
            return cleaned
    return DEFAULT_FONT_SET


def effective_font_set(session: dict[str, Any] | None) -> str:
    """프로젝트(session)의 적용 폰트 세트 id."""
    if isinstance(session, dict):
        saved = session.get("overlay_font_set")
        if isinstance(saved, str) and saved in FONT_SETS:
            return saved
    return DEFAULT_FONT_SET


def _first_existing_in_fonts_dir(candidates: tuple[str, ...]) -> Path:
    for name in candidates:
        path = FONTS_DIR / name
        if path.exists():
            return path
    return FONTS_DIR / candidates[0]


def font_path_for_set_style(font_set: str | None, style: str) -> Path:
    """지정한 폰트 세트와 스타일에 매핑된 실제 폰트 경로를 돌려준다."""
    set_id = normalize_font_set_id(font_set)
    styles = FONT_SETS[set_id]["styles"]
    candidates = styles.get(style) or styles["normal"]
    return _first_existing_in_fonts_dir(candidates)


def auto_style_for_set(font_set: str | None, style: str) -> str:
    """자동 분류 스타일을 이 세트에서 실제로 그릴 스타일로 바꾼다. 사용자가 직접 고른 스타일에는 쓰지 않는다."""
    return FONT_SETS[normalize_font_set_id(font_set)].get("auto_styles", {}).get(style, style)


def default_normal_font_paths() -> frozenset[Path]:
    """모든 기본 폰트 세트의 normal 폰트 경로 집합(절대 경로 기준)."""
    paths: set[Path] = set()
    for set_id in FONT_SETS:
        for name in FONT_SETS[set_id]["styles"]["normal"]:
            paths.add((FONTS_DIR / name).resolve())
    return frozenset(paths)


def is_builtin_set_normal_font(path: Path | str | None) -> bool:
    """path가 기본 폰트 세트 중 하나의 normal 폰트인지 판별한다."""
    if not path:
        return True
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    return resolved in default_normal_font_paths()


# 진짜 Bold 웨이트 파일이 있는 폰트 → 한 단계 굵은 형제 파일 매핑.
# 여기 없는 단일 웨이트 폰트(궁서·손글씨·동동·트랙터 등)는 렌더러가 4배 소프트 볼드로 보완한다.
TRUE_BOLD_NEXT_BY_FILENAME: dict[str, str] = {
    "SCoreDreamCond-2ExtraLight.otf": "SCoreDreamCond-3Light.otf",
    "SCoreDreamCond-3Light.otf": "SCoreDreamCond-4Regular.otf",
    "SCoreDreamCond-4Regular.otf": "SCoreDreamCond-5Medium.otf",
    "SCoreDreamCond-5Medium.otf": "SCoreDreamCond-6Bold.otf",
    "Freesentation-3Light.ttf": "Freesentation-5Medium.ttf",
    "Freesentation-4Regular.ttf": "Freesentation-6SemiBold.ttf",
    "Freesentation-5Medium.ttf": "Freesentation-7Bold.ttf",
    "Freesentation-6SemiBold.ttf": "Freesentation-7Bold.ttf",
    "SqRoundCondR.ttf": "SqRoundCondB.ttf",
    "NanumSquareRoundL.ttf": "NanumSquareRoundR.ttf",
    "NanumSquareRoundR.ttf": "NanumSquareRoundB.ttf",
    "SourceHanSerifKCond-SemiBold.otf": "SourceHanSerifKCond-Bold.otf",
    "SourceHanSerifK-Regular.otf": "SourceHanSerifK-Bold.otf",
    "SourceHanSerifK-Medium.otf": "SourceHanSerifK-Bold.otf",
    "SourceHanSerifK-SemiBold.otf": "SourceHanSerifK-Bold.otf",
    "SourceHanSerifK-Bold.otf": "SourceHanSerifK-Heavy.otf",
    "SourceHanSansKR-Regular.otf": "SourceHanSansKR-Bold.otf",
    "SourceHanSansKR-Bold.otf": "SourceHanSansKR-Heavy.otf",
    "NanumBarunpenR.otf": "NanumBarunpenB.otf",
    "Pretendard-Light.otf": "Pretendard-Medium.otf",
    "Pretendard-Regular.otf": "Pretendard-Bold.otf",
    "Pretendard-Medium.otf": "Pretendard-Bold.otf",
    "Pretendard-SemiBold.otf": "Pretendard-ExtraBold.otf",
    "Pretendard-Bold.otf": "Pretendard-Black.otf",
    "KoPub Dotum_Pro Light.otf": "KoPub Dotum_Pro Medium.otf",
    "KpDotumT-Light.ttf": "KpDotumT-Medium.ttf",
    "KpDotumT-Medium.ttf": "KpDotumT-Bold.ttf",
    # KoPub돋움에는 Bold보다 굵은 파일이 없다. 획을 번지게 하면 글자끼리 붙고 속공간이 메워져 본고딕 Heavy 장체를 쓴다.
    "KpDotumT-Bold.ttf": "HanGothicCond-Heavy.otf",
    "KpBatangT-Medium.ttf": "KpBatangT-Bold.ttf",
    # Hand의 굵게: 얇은 펜을 번지게 하지 않고 획이 굵은 장미체로 바꾼다.
    "PenThin.ttf": "Nanum-Rose.ttf",
}


def true_bold_variant_for_path(font_path: Path | str | None) -> Path | None:
    """font_path와 같은 패밀리의 실제 Bold 폰트 파일이 있으면 경로를, 없으면 None을 돌려준다."""
    if not font_path:
        return None
    src = Path(font_path)
    next_name = TRUE_BOLD_NEXT_BY_FILENAME.get(src.name)
    if not next_name:
        return None
    for parent in (src.parent, FONTS_DIR):
        candidate = parent / next_name
        if candidate.is_file():
            return candidate
    return None


def font_set_style_filenames(font_set: str | None) -> dict[str, str]:
    """UI 편집기(`/api/fonts`)용 style -> 파일명 매핑."""
    set_id = normalize_font_set_id(font_set)
    return {style: font_path_for_set_style(set_id, style).name for style in UI_STYLE_IDS}


def font_set_bold_style_filenames(font_set: str | None) -> dict[str, str]:
    """UI 편집기(`/api/fonts`)용 style -> B(굵게) ON 시 실제 교체되는 폰트 파일명 매핑."""
    set_id = normalize_font_set_id(font_set)
    result: dict[str, str] = {}
    for style in UI_STYLE_IDS:
        base = font_path_for_set_style(set_id, style)
        bold_path = true_bold_variant_for_path(base)
        if bold_path is not None:
            result[style] = bold_path.name
    return result


def list_font_set_metadata() -> list[dict[str, Any]]:
    """프론트엔드 드롭다운 및 편집기용 폰트 세트 메타데이터 목록."""
    items: list[dict[str, Any]] = []
    for set_id, spec in FONT_SETS.items():
        items.append({
            "id": set_id,
            "label": spec["label"],
            "note": spec["note"],
            "default_font": str(font_path_for_set_style(set_id, "normal")),
            "styles": font_set_style_filenames(set_id),
            "bold_styles": font_set_bold_style_filenames(set_id),
        })
    return items


@lru_cache(maxsize=256)
def _cached_visual_scale(resolved_path: str) -> float:
    path = Path(resolved_path)
    if not path.is_file():
        return 1.0
    try:
        font = ImageFont.truetype(str(path), _VISUAL_PROBE_SIZE)
    except Exception:
        return 1.0
    # 손글씨 폰트의 기준선 흔들림에 영향을 받지 않도록 문자열 합집합이 아니라 글자별 높이 중앙값을 쓴다.
    height = 0.0
    for probe in (_VISUAL_PROBE_TEXT, _VISUAL_FALLBACK_TEXT):
        char_heights: list[int] = []
        for ch in probe:
            try:
                box = font.getbbox(ch)
                h = int(box[3] - box[1])
                if h > 0:
                    char_heights.append(h)
            except Exception:
                continue
        if char_heights:
            height = float(statistics.median(char_heights))
            break
    if height <= 0:
        return 1.0
    raw_scale = _VISUAL_REFERENCE_HEIGHT / height
    return round(max(_VISUAL_SCALE_MIN, min(_VISUAL_SCALE_MAX, raw_scale)), 4)


def visual_scale_for_font(font_path: Path | str | None) -> float:
    """논리 font_size에 곱해 폰트별 한글 시각 높이를 Freesentation 기준으로 맞추는 배율."""
    if not font_path:
        return 1.0
    try:
        key = str(Path(font_path).resolve())
    except OSError:
        key = str(font_path)
    return _cached_visual_scale(key)


def scaled_truetype_size(font_path: Path | str | None, logical_size: int | float) -> int:
    """논리 font_size를 해당 폰트의 실제 truetype 픽셀 크기로 변환한다."""
    scale = visual_scale_for_font(font_path)
    return max(6, int(round(float(logical_size) * scale)))
