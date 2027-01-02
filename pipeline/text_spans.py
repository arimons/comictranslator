"""한 박스 안에서 글자마다 다른 글꼴·크기·굵기·글자색(부분 스타일)을 읽는 순수 함수.

저장 형식은 영역 수동값의 `text_spans`이다: [{"start", "end", "font_style"?, "font_scale"?, "font_bold"?, "font_color"?, "text_align"?}].
start·end는 `text_override` 안의 위치이고, 편집기(JavaScript)와 같게 UTF-16 단위로 센다.
text_align은 줄 단위 값이라 줄 첫 글자의 것을 쓴다.
font_scale은 박스 글자 크기에 대한 배율이라 박스 크기나 해상도가 바뀌어도 강조 비율이 유지된다.
"""
from __future__ import annotations

import math
import re

# 줄 사이 거리에서 기준선 위쪽이 차지하는 몫. 편집기(frontend/src/textSpans.js)와 같은 값이어야 한다.
RICH_ASCENT_SHARE = 0.8
FONT_SCALE_MIN = 0.2
FONT_SCALE_MAX = 6.0

_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def clean_span_style(span: dict) -> dict:
    """구간 하나에서 쓸 수 있는 스타일 값만 남긴다."""
    style: dict = {}
    font_style = span.get("font_style")
    if isinstance(font_style, str) and font_style and font_style != "etc":
        style["font_style"] = font_style
    try:
        scale = float(span.get("font_scale") or 0)
    except (TypeError, ValueError):
        scale = 0.0
    if math.isfinite(scale) and scale > 0 and abs(scale - 1.0) > 1e-4:
        style["font_scale"] = max(FONT_SCALE_MIN, min(FONT_SCALE_MAX, scale))
    if isinstance(span.get("font_bold"), bool):
        style["font_bold"] = span["font_bold"]
    color = span.get("font_color")
    if isinstance(color, str) and _HEX_COLOR.match(color):
        style["font_color"] = color
    if span.get("text_align") in ("left", "center", "right"):
        style["text_align"] = span["text_align"]
    return style


def char_styles(text: str, spans: object) -> list[dict] | None:
    """text의 글자(코드 포인트)마다 스타일. 쓸 구간이 없으면 None."""
    if not isinstance(spans, list) or not text:
        return None
    styles: list[dict] = [{} for _ in text]
    offsets: list[int] = []
    position = 0
    for ch in text:
        offsets.append(position)
        position += 2 if ord(ch) > 0xFFFF else 1
    used = False
    for span in spans:
        if not isinstance(span, dict):
            continue
        try:
            start, end = int(span.get("start")), int(span.get("end"))
        except (TypeError, ValueError):
            continue
        style = clean_span_style(span)
        if not style:
            continue
        for index, offset in enumerate(offsets):
            if start <= offset < end:
                styles[index] = {**styles[index], **style}
                used = used or not text[index].isspace()
    return styles if used else None


def styled_runs_for_lines(text: str, spans: object, lines: list[str]) -> list[list[tuple[str, dict]]] | None:
    """렌더러가 정한 줄(lines)을 같은 스타일끼리 끊는다. 글자가 원문과 다르면 None(부분 스타일을 쓰지 않는다).

    줄은 앞뒤 공백과 빈 줄이 빠져 있을 수 있고 다시 나뉘었을 수도 있어, 공백이 아닌 글자의 순서로 맞춘다.
    """
    styles = char_styles(text, spans)
    if styles is None:
        return None
    cursor = 0
    result: list[list[tuple[str, dict]]] = []
    for line in lines:
        runs: list[tuple[str, dict]] = []
        for ch in line:
            if ch.isspace():
                if cursor < len(text) and text[cursor] == ch:
                    style = styles[cursor]
                    cursor += 1
                else:
                    # 줄 앞 공백은 뒤따르는 글자의 스타일을 따른다.
                    ahead = next((i for i in range(cursor, len(text)) if not text[i].isspace()), None)
                    style = runs[-1][1] if runs else styles[ahead] if ahead is not None else {}
            else:
                while cursor < len(text) and text[cursor].isspace():
                    cursor += 1
                if cursor >= len(text) or text[cursor] != ch:
                    return None
                style = styles[cursor]
                cursor += 1
            if runs and runs[-1][1] == style:
                runs[-1] = (runs[-1][0] + ch, style)
            else:
                runs.append((ch, style))
        result.append(runs)
    return result


def baseline_offsets(line_height: float, factors: list[float]) -> list[float]:
    """첫 줄 기준선에서 각 줄 기준선까지의 거리. 줄마다 가장 큰 글자의 배율(factors)만큼 자리를 준다."""
    offsets = [0.0] if factors else []
    for previous, current in zip(factors, factors[1:]):
        offsets.append(offsets[-1] + line_height * (RICH_ASCENT_SHARE * current + (1.0 - RICH_ASCENT_SHARE) * previous))
    return offsets
