# 효과음 다시 그리기에 넣을 한국어 의성어 후보: 자주 쓰는 일본어 효과음 대응표 + 그림을 보고 비전 모델이 고르는 제안
"""효과음 의성어 후보.

1. 대응표(`PRESETS`): 자주 나오는 일본어 효과음과 한국어 관용 표기. 모델 호출 없이 바로 보여 준다.
   읽기는 가타카나로 맞추고 촉음·장음·문장부호를 빼서 비교한다(`normalize_reading`).
   OCR이 앞 글자만 읽는 경우가 있어(「ギン」을 「ギ」로) 앞부분 일치도 후보로 낸다.
2. 모델 제안(`suggest_with_model`): 효과음 크롭과 둘레 장면을 함께 보내, 장면에 맞는 의성어와
   원본 글자 배치를 따라 하는 배치 지시를 받는다. 예: 칼끼리 부딪히는 「キィン」 → 「채앵」, 받침 ㅇ을 아래로.
"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import Any

import cv2

# 일본어 효과음(가타카나, 촉음·장음 뺀 형태) → [(한국어, 쓰임)]
PRESETS: dict[str, list[tuple[str, str]]] = {
    "キン": [("챙", "칼·금속이 부딪히는 소리"), ("채앵", "길게 울리는 금속음"), ("깡", "단단한 금속음")],
    "キイン": [("채앵", "길게 울리는 금속음"), ("치잉", "날카로운 금속 울림")],
    "ギン": [("챙", "칼끼리 맞부딪힘"), ("채앵", "길게 울리는 금속음"), ("깡", "묵직한 금속음")],
    "カキン": [("카캉", "칼날이 튕기는 소리"), ("챙", "금속 충돌")],
    "ガキン": [("까강", "묵직한 금속 충돌"), ("콰앙", "세게 맞부딪힘")],
    "ギイン": [("끼잉", "칼날이 긁히며 울림"), ("채앵", "금속 울림")],
    "ドン": [("쾅", "크게 부딪히거나 터짐"), ("쿵", "무겁게 떨어짐")],
    "ドオ": [("두웅", "무겁게 나타남·위압감"), ("쿠웅", "크게 울리는 충격"), ("콰아", "거센 기세")],
    "ドカン": [("콰광", "폭발·큰 충격"), ("쾅", "큰 충격")],
    "ドカ": [("퍽", "몸으로 받는 충격"), ("콰직", "부서지는 충격")],
    "バン": [("탕", "총소리·문"), ("쾅", "세게 닫힘"), ("팡", "터지는 소리")],
    "バタン": [("쾅", "문이 닫힘"), ("털썩", "쓰러짐")],
    "ガタ": [("덜컹", "물건이 흔들림"), ("벌떡", "갑자기 일어남")],
    "ゴゴゴ": [("쿠구구", "위압감·진동"), ("우우웅", "낮은 울림")],
    "ドド": [("두두두", "달려옴·연속 충격")],
    "ドドド": [("두두두", "달려옴·연속 충격")],
    "ドキ": [("두근", "심장 박동")],
    "ドキドキ": [("두근두근", "설렘·긴장")],
    "ザ": [("척", "발을 내디딤"), ("슥", "가볍게 스침")],
    "ザク": [("서걱", "베는 소리"), ("푹", "찌름")],
    "ザワ": [("술렁", "분위기가 술렁임"), ("웅성", "사람들 소리")],
    "ザワザワ": [("웅성웅성", "사람들 소리"), ("술렁술렁", "분위기")],
    "ザア": [("쏴아", "비·물"), ("솨아", "바람·파도")],
    "ス": [("스윽", "조용히 움직임"), ("슥", "가볍게 움직임")],
    "シン": [("고요", "정적"), ("…", "말없는 정적")],
    "シュ": [("슉", "빠르게 지나감"), ("쉭", "바람 가르기")],
    "ヒュン": [("휙", "빠르게 날아감"), ("쉬익", "공기를 가름")],
    "ブン": [("붕", "휘두름"), ("휙", "빠른 휘두름")],
    "ピタ": [("딱", "멈춤"), ("뚝", "그침")],
    "ピカ": [("번쩍", "빛남")],
    "キラ": [("반짝", "빛남")],
    "キラキラ": [("반짝반짝", "빛남")],
    "ズキ": [("욱신", "통증")],
    "ゾク": [("오싹", "소름")],
    "ギュ": [("꽉", "세게 쥠·껴안음")],
    "パン": [("짝", "손뼉·뺨"), ("탁", "가볍게 침")],
    "パチ": [("탁", "작게 튐"), ("짝", "손뼉")],
    "バシ": [("팍", "세게 침"), ("짝", "때림")],
    "ゴ": [("퍽", "둔탁한 타격"), ("콱", "세게 박음")],
    "ゴクリ": [("꿀꺽", "침을 삼킴")],
    "ゴク": [("꿀꺽", "삼킴")],
    "ハ": [("헉", "놀람"), ("흠칫", "놀라 멈칫")],
    "ビク": [("움찔", "놀람"), ("흠칫", "놀라 멈칫")],
    "ドサ": [("털썩", "주저앉음·떨어짐")],
    "ガシャン": [("와장창", "깨짐"), ("쨍그랑", "유리가 깨짐")],
    "バキ": [("빠각", "부러짐"), ("우지끈", "크게 부러짐")],
    "ズドン": [("쿠웅", "무거운 충격"), ("쾅", "큰 충격")],
    "ポン": [("퐁", "가볍게 튐"), ("톡", "가볍게 두드림")],
    "ゴロゴロ": [("데굴데굴", "구름"), ("우르릉", "천둥")],
    "ワア": [("와아", "환호·놀람")],
    "ガヤガヤ": [("웅성웅성", "사람들 소리")],
    "ダ": [("탓", "박차고 뛰어감"), ("다다닥", "달림")],
    "タタ": [("타닷", "가볍게 달림")],
    "ボ": [("화륵", "불이 붙음"), ("펑", "터짐")],
    "ゴオ": [("화르륵", "불길"), ("콰아", "거센 바람·불")],
    "メラメラ": [("활활", "타오름")],
    "ギリ": [("빠득", "이를 갊·조임")],
    "ギリギリ": [("빠드득", "이를 갊·한계")],
    "ジ": [("빤히", "뚫어지게 봄"), ("지잉", "전기·기계음")],
    "チュ": [("쪽", "입맞춤")],
    "ペコ": [("꾸벅", "인사")],
    "フワ": [("둥실", "떠오름"), ("살랑", "가볍게 흔들림")],
    "ポロ": [("뚝", "눈물이 떨어짐"), ("주르륵", "흘러내림")],
    "グサ": [("푹", "찔림"), ("콕", "가볍게 찔림")],
    "ニコ": [("방긋", "미소"), ("생긋", "미소")],
}

# 작품 공통 효과음 어휘집: 사람이 확정한 번역만 쌓는다(scripts/sfx_screen.py --stage learn). 대응표보다 먼저 후보로 낸다.
LEXICON_PATH = Path(__file__).with_name("sfx_lexicon.json")

_STRIP = re.compile(r"[ッっーｰ〜~！!？?・･…\s　「」『』。、.,]")
_SMALL = str.maketrans("ァィゥェォャュョヮ", "アイウエオヤユヨワ")


def normalize_reading(reading: str) -> str:
    """히라가나를 가타카나로 바꾸고 작은 모음은 큰 글자로, 촉음·장음·부호는 뺀다."""
    katakana = "".join(chr(ord(ch) + 0x60) if "ぁ" <= ch <= "ゖ" else ch for ch in reading or "")
    return _STRIP.sub("", katakana).translate(_SMALL)


def load_lexicon() -> list[dict[str, Any]]:
    if not LEXICON_PATH.exists():
        return []
    return json.loads(LEXICON_PATH.read_text(encoding="utf-8"))["entries"]


def merge_lexicon(presets: dict[str, list[tuple[str, str]]], entries: list[dict[str, Any]]) -> None:
    """어휘집 항목을 같은 읽기의 후보 맨 앞에 넣는다. 많이 쓴 번역이 먼저이고, 같은 한국어는 어휘집 설명이 이긴다."""
    grouped: dict[str, list[tuple[str, str]]] = {}
    for entry in sorted(entries, key=lambda item: -len(item.get("seen") or [])):
        grouped.setdefault(normalize_reading(entry["reading"]), []).append((entry["korean"], entry.get("scene", "")))
    for key, items in grouped.items():
        known = {text for text, _note in items}
        presets[key] = items + [item for item in presets.get(key, []) if item[0] not in known]


merge_lexicon(PRESETS, load_lexicon())


def preset_matches(reading: str, limit: int = 6) -> list[dict[str, Any]]:
    """대응표 후보. 정확히 같은 읽기를 먼저, OCR이 앞부분만 읽었을 때를 위해 앞부분 일치를 뒤에 둔다."""
    key = normalize_reading(reading)
    if not key:
        return []
    exact = PRESETS.get(key, [])
    # 반복형(「ドキドキ」)은 한 번만 읽힌 것과도 맞춘다
    half = key[: len(key) // 2] if len(key) % 2 == 0 and key[: len(key) // 2] * 2 == key else ""
    found: list[dict[str, Any]] = [{"text": ko, "note": note, "source": "preset", "reading": key} for ko, note in exact]
    if half and half in PRESETS and not exact:
        found += [{"text": ko + ko, "note": note, "source": "preset", "reading": half * 2} for ko, note in PRESETS[half]]
    for name, items in PRESETS.items():
        if name != key and name.startswith(key):
            found += [{"text": ko, "note": f"{name}: {note}", "source": "preset_partial", "reading": name} for ko, note in items]
    seen: set[str] = set()
    unique = []
    for item in found:
        if item["text"] not in seen:
            seen.add(item["text"])
            unique.append(item)
    return unique[:limit]


SUGGEST_PROMPT = """You are localizing hand-drawn sound effects (onomatopoeia) in a Japanese manga into Korean.
Image 1 is the sound-effect lettering itself. Image 2 is the surrounding scene for context.
OCR read the lettering as: "{reading}" (it may be incomplete; read the lettering yourself from image 1).
{glossary}
1. Read the Japanese sound effect exactly as drawn (katakana/hiragana).
2. Decide what sound or feeling it expresses in this scene (e.g. two swords clashing, a heavy impact, a heartbeat).
3. Propose 4 Korean onomatopoeia candidates that a Korean manga translator would actually use for this scene,
   best first. Prefer common Korean comic conventions (e.g. sword clash: 챙, 채앵, 까강; impact: 쾅, 퍽).
4. For each candidate, give a short layout instruction in Korean for redrawing it so it follows the original lettering's
   arrangement (e.g. if the original is 「ギ」 with 「ン」 drawn far below, place the final ㅇ separately below:
   "채를 크게, 받침 ㅇ을 원본 ン 자리 아래로 떨어뜨려 배치").

Return JSON only:
{{"reading": "<Japanese reading>", "meaning": "<what the sound expresses, in Korean>",
  "candidates": [{{"text": "<Korean>", "note": "<why, in Korean, short>", "layout": "<layout instruction in Korean>"}}]}}"""


def _crops(page: Any, rect: list[int]) -> tuple[Any, Any]:
    """효과음 크롭(조금 넓혀서)과 둘레 장면(영역의 세 배쯤) 크롭."""
    h, w = page.shape[:2]
    x, y, rw, rh = rect

    def grab(scale: float, min_pad: int) -> Any:
        px, py = max(min_pad, int(rw * scale)), max(min_pad, int(rh * scale))
        x1, y1, x2, y2 = max(0, x - px), max(0, y - py), min(w, x + rw + px), min(h, y + rh + py)
        return page[y1:y2, x1:x2]

    return grab(0.1, 12), grab(1.0, 200)


def suggest_with_model(image_path: str, rect: list[int], reading: str, model_name: str | None, glossary_prompt: str = "") -> dict[str, Any]:
    """비전 모델이 장면을 보고 고른 의성어 후보와 배치 지시."""
    from pipeline.gemini_ocr_translate_v5 import MODEL_NAME, _run_model_json

    page = cv2.imread(str(image_path))
    if page is None:
        raise ValueError(f"이미지를 읽을 수 없습니다: {image_path}")
    sfx, scene = _crops(page, rect)
    glossary = f"Work glossary (reference only):\n{glossary_prompt.strip()}\n" if glossary_prompt.strip() else ""
    prompt = SUGGEST_PROMPT.format(reading=reading or "(unknown)", glossary=glossary)
    model = model_name or MODEL_NAME
    with tempfile.TemporaryDirectory() as tmp:
        paths = [str(Path(tmp) / "sfx.png"), str(Path(tmp) / "scene.jpg")]
        cv2.imwrite(paths[0], sfx)
        cv2.imwrite(paths[1], scene, [cv2.IMWRITE_JPEG_QUALITY, 88])
        data, elapsed = _run_model_json(paths, prompt, 0.4, model)
    data = data if isinstance(data, dict) else {}
    candidates = []
    for item in data.get("candidates") or []:
        if isinstance(item, dict) and str(item.get("text") or "").strip():
            candidates.append({
                "text": str(item["text"]).strip(),
                "note": str(item.get("note") or "").strip(),
                "layout": str(item.get("layout") or "").strip(),
                "source": "model",
            })
    return {
        "model": model,
        "elapsed_sec": round(elapsed, 1),
        "reading": str(data.get("reading") or "").strip(),
        "meaning": str(data.get("meaning") or "").strip(),
        "candidates": candidates[:6],
    }
