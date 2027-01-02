"""글자 입히기에서 글을 고치는 동안, 고치는 박스 하나만 최종 렌더러로 그려 보여 준다(파일 저장·AI 호출 없음).

브라우저가 흉내 낸 글자는 말줄임표·외곽선·회전처럼 렌더러가 따로 처리하는 모양이 완성본과 다르다.
그래서 render_text_overlay의 배치·그리기 함수를 그대로 불러 투명 PNG와 커서 자리를 돌려준다.

서버와 따로 도는 상주 프로세스에서 그린다. 렌더러는 해상도 배율 같은 전역값을 써서 한 번에 한 장만 그릴 수 있는데,
자동 저장이 쪽 전체를 그리는 동안(200-400ms) 입력이 멈추면 안 되기 때문이다. 통신 방식은 lama_worker와 같다.
"""
from __future__ import annotations

import io
import math
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageDraw

from pipeline import render_text_overlay as rto
from pipeline.lama_worker import LamaWorkerClient, _read_frame, _write_frame

_FILE_CACHE_MAX = 12
_file_cache: dict[str, tuple[int, Any]] = {}


def _cached(path: Path, load: Any) -> Any:
    """파일이 그대로면 다시 읽지 않는다."""
    stamp = path.stat().st_mtime_ns
    key = str(path)
    hit = _file_cache.pop(key, None)
    value = hit[1] if hit is not None and hit[0] == stamp else load(path)
    _file_cache[key] = (stamp, value)
    while len(_file_cache) > _FILE_CACHE_MAX:
        _file_cache.pop(next(iter(_file_cache)))
    return value


def _matches(cluster: dict, key: str, flood_info: dict) -> bool:
    if key in {rto.overlay_ref_key_for_cluster(cluster), cluster.get("overlay_ref") if cluster.get("overlay_free_box") else None}:
        return True
    return ":" not in key.split("#")[0] and rto.overlay_key_for_cluster(cluster, flood_info) == key


def _split_parent(cluster: dict, region_info_by_ref: dict | None, flood_info: dict) -> tuple | None:
    """같은 말풍선에서 갈라진 형제를 묶는 값. 형제는 서로의 자리를 피하므로 함께 배치해야 한다."""
    region = (region_info_by_ref or {}).get(str(cluster.get("overlay_ref") or "")) or {}
    parents = [region.get("split_parent_rect")] + [
        flood_info.get(int(aid), {}).get("split_parent_rect") for aid in cluster.get("matched_cluster", [])
    ]
    return next((tuple(int(v) for v in rect[:4]) for rect in parents if rect and len(rect) >= 4), None)


def _draw_layer(item: tuple, override: dict, background: np.ndarray, font_path: Path) -> tuple[Image.Image, int, int, dict]:
    """조각 하나를 투명 배경에 그린다. (RGBA, 쪽에서의 x, y, 렌더러의 그리기 기록)"""
    cluster, text, bbox, _source, layout, _lines, cluster_font, *_ = item
    page_h, page_w = background.shape[:2]
    is_unboxed = cluster.get("location") == "unboxed"
    stroke = rto.apply_draw_stroke(override, cluster, background, layout, bbox, cluster_font, is_unboxed)
    fill = rto.overlay_override_font_color(override, (0, 0, 0))
    rotation = rto.overlay_override_rotation_deg(override)
    tremble = rto.overlay_override_text_tremble(override)
    italic = rto.overlay_override_font_italic(override)
    _, faux_bold = rto.resolve_overlay_font(override, font_path, cluster)
    rich = rto.overlay_rich_lines(override, layout, font_path, cluster, fill)
    # 쪽 전체 대신 글이 닿을 수 있는 범위만 그린다. 렌더러가 확대해 그리는 범위(글자 크기 2.5배)보다 넉넉히 잡는다.
    ix, iy, iw, ih = layout.inner_rect
    scale = max((run.font_size for line in rich or [] for run in line), default=layout.font_size) / layout.font_size
    text_w, text_h = layout.measured_width * scale, max(layout.measured_height, layout.line_height * len(layout.lines)) * scale
    pad = max(48, int(layout.font_size * 2.5 * scale) + stroke * 4) + 16
    boxes = [
        (bbox[0], bbox[1], bbox[0] + bbox[2], bbox[1] + bbox[3]), (ix, iy, ix + iw, iy + ih),
        (ix + (iw - text_w) / 2, iy + (ih - text_h) / 2, ix + (iw + text_w) / 2, iy + (ih + text_h) / 2),
        (ix, iy, ix + text_w, iy + ih), (ix + iw - text_w, iy, ix + iw, iy + ih),
    ]
    x0, y0 = min(b[0] for b in boxes) - pad, min(b[1] for b in boxes) - pad
    x1, y1 = max(b[2] for b in boxes) + pad, max(b[3] for b in boxes) + pad
    if rotation:
        cx, cy = bbox[0] + bbox[2] / 2, bbox[1] + bbox[3] / 2
        reach = max(math.hypot(x - cx, y - cy) for x in (x0, x1) for y in (y0, y1))
        x0, y0, x1, y1 = cx - reach, cy - reach, cx + reach, cy + reach
    # 시작점은 짝수로 맞춘다. 홀수만큼 밀리면 .5 반올림이 반대로 되어 대시 같은 선이 완성본과 1px 어긋난다.
    x0, y0 = max(0, math.floor(x0)) // 2 * 2, max(0, math.floor(y0)) // 2 * 2
    size = (max(1, min(page_w, math.ceil(x1)) - x0), max(1, min(page_h, math.ceil(y1)) - y0))
    shifted = rto.replace(layout, inner_rect=(ix - x0, iy - y0, iw, ih))
    kwargs = dict(
        is_unboxed=is_unboxed, text_fill=fill, text_stroke_width=stroke,
        text_stroke_fill=rto.overlay_override_stroke_color(override, (255, 255, 255)),
        rotation_deg=rotation, font_weight=rto.overlay_override_font_weight(override),
        text_align=rto.overlay_override_text_align(override), text_tremble=tremble,
        char_size_jitter=rto.overlay_override_char_size_jitter(override), faux_bold=faux_bold, font_italic=italic, rich_lines=rich,
    )

    record: dict[str, Any] = {}

    def draw(mode: str, color: tuple) -> Image.Image:
        record.clear()
        page = Image.new(mode, size, color)
        return rto.draw_text_block_pil(page, text, [bbox[0] - x0, bbox[1] - y0, *bbox[2:4]], cluster_font, layout=shifted, draw_record=record, **kwargs)[0]

    if faux_bold or rich or stroke >= 2 or tremble or rotation or italic:
        layer = draw("RGBA", (0, 0, 0, 0))
    else:
        # 바탕에 바로 그리는 경로는 투명 바탕에서 가장자리 색이 달라진다. 검은·흰 바탕에 그린 차이로 불투명도를 구한다.
        on_black, on_white = draw("RGB", (0, 0, 0)), draw("RGB", (255, 255, 255))
        black = np.asarray(on_black, dtype=np.float32)
        alpha = 255.0 - np.asarray(ImageChops.subtract(on_white, on_black), dtype=np.float32).max(axis=2)
        color = np.where(alpha[..., None] > 0, black * 255.0 / np.maximum(alpha[..., None], 1.0), 0)
        layer = Image.fromarray(np.dstack([np.clip(color + 0.5, 0, 255), alpha]).astype(np.uint8), "RGBA")
    # 가로쓰기 커서 자리. 자간 등 그릴 때의 상태가 남아 있는 동안 렌더러와 같은 함수로 잰다.
    weight, _ = rto._bold_rendering(cluster_font, layout.font_size, kwargs["font_weight"], bool(faux_bold))
    for index, line in enumerate(record.get("lines", [])):
        runs = [(run.text, rto.load_font(run.font_path, run.font_size, rto._bold_rendering(run.font_path, run.font_size, run.font_weight, run.faux_bold)[0]))
                for run in rich[index]] if rich else [(line["text"], rto.load_font(cluster_font, layout.font_size, weight))]
        line["stops"] = _char_stops(runs, line["x"])
    return layer, x0, y0, record


def _char_stops(runs: list[tuple[str, Any]], x: float) -> list[float]:
    """줄의 글자 사이마다 x 좌표(글자 수 + 1개)."""
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    stops = [x]
    for text, font in runs:
        start = stops[-1]
        # 점 묶음과 앞뒤 대시는 여러 글자를 한 모양으로 그리므로 앞에서부터 이어 잰다.
        joined = rto.has_dot_ellipsis_run(text) or rto.decorative_line_text_width(draw, font, text, vertical_dot_run=False) is not None
        for index, char in enumerate(text):
            if joined:
                stops.append(max(stops[-1], start + rto._run_advance(draw, font, text[:index + 1])))
            else:
                stops.append(stops[-1] + rto._run_advance(draw, font, char))
    return stops


def horizontal_carets(text: str, lines: list[dict], line_height: float, height: float, anchor_x: float) -> list[list[float]] | None:
    """가로쓰기에서 글자 자리마다(UTF-16) 커서의 [x, 위쪽 y, 높이].

    렌더러가 빈 줄도 그렸으면(layout_with_blank_lines) 그 줄 자리에 커서를 둔다. 빈 줄을 빼고 그린 예전 글과 자동 배치에서는 줄 수가 다르므로, 줄 번호가 아니라 공백을 뺀 글자 순서로 맞춘다.
    글자 수가 다르면 None을 돌려준다(편집기가 직접 계산한다).
    """
    # 그린 글자마다 [왼쪽 자리, 오른쪽 자리]
    spots: list[tuple[list[float], list[float]]] = []
    for line in lines:
        top, tall = line.get("top", line["y"]), line.get("h", height)
        for index, char in enumerate(line["text"]):
            if not char.isspace():
                spots.append(([line["stops"][index], top, tall], [line["stops"][index + 1], top, tall]))
    if not spots or len(spots) != sum(not char.isspace() for char in text):
        return None
    carets: list[list[float]] = []
    done = blanks = 0
    rows = text.split("\n")
    drawn_rows = [row.strip() for row in rows] == [line["text"].strip() for line in lines]
    for number, row in enumerate(rows):
        # 렌더러가 줄 앞 공백도 그렸으면 공백마다 커서가 움직인다.
        drawn_text = lines[number]["text"] if drawn_rows else ""
        indent = len(drawn_text) - len(drawn_text.lstrip())
        filled = sum(not char.isspace() for char in row)
        seen = 0
        for offset in range(len(row) + 1):
            if offset and not row[offset - 1].isspace():
                seen += 1
            if not filled and drawn_rows:
                place = [lines[number]["stops"][0], lines[number].get("top", lines[number]["y"]), height]
            elif not filled:
                # 가운데 빈 줄은 그려지지 않아 다음 글자 앞에, 글 끝의 새 줄은 마지막 줄 아래에 둔다.
                last = lines[-1]
                place = spots[done][0] if done < len(spots) else [anchor_x, last.get("top", last["y"]) + line_height * (blanks + 1), height]
            elif offset < indent:
                place = [lines[number]["stops"][offset], *spots[done][0][1:]]
            elif seen < filled and (seen == 0 or not row[offset].isspace()):
                place = spots[done + seen][0]
            else:
                place = spots[done + seen - 1][1]
            carets.extend([[round(value, 2) for value in place]] * (1 if offset == 0 else len(row[offset - 1].encode("utf-16-le")) // 2))
        done += filled
        blanks = blanks + 1 if not filled and done == len(spots) else 0
    return carets


def vertical_carets(text: str, lines: list[dict], font_size: int, center: tuple[float, float]) -> list[list[float]]:
    """세로쓰기에서 글자 자리마다(브라우저와 같은 UTF-16 단위) 커서가 놓일 [열 가운데 x, y].

    lines는 렌더러가 그린 글자 기록이다. 글의 줄 하나가 열 하나이고, 점·부호만 있는 줄은 앞 열에 이어진다.
    """
    columns: dict[int, list[dict]] = {}
    for line in lines:
        columns.setdefault(int(line.get("column") or 0), []).append(line)
    step = font_size * 0.94
    centers = {index: float(np.median([unit["x"] + unit["w"] / 2 for unit in units])) for index, units in columns.items()}
    top = min((line["y"] for line in lines), default=center[1] - font_size / 2)
    pitch = abs(centers[0] - centers[1]) if 0 in centers and 1 in centers else font_size * (1 + rto.VERTICAL_COLUMN_GAP_RATIO)

    def below(unit: dict) -> float:
        return unit["y"] + (font_size * 0.34 if rto.is_synthetic_vertical_dot(str(unit["text"])) else step)

    def spot(column: int, index: int, after_space: bool) -> list[float]:
        units = columns.get(column)
        if not units:  # 아직 글자가 없는 새 열
            last = max(centers, default=None)
            return [round(center[0] if last is None else centers[last] - pitch * (column - last), 2), round(top, 2)]
        if after_space and index < len(units):
            index += 1  # 띄어쓰기도 한 칸으로 기록된다
        if index < len(units) and str(units[index]["text"]).strip():
            y = units[index]["y"]
        elif index == 0:
            y = units[0]["y"]
        else:
            y = below(units[min(index, len(units)) - 1]) + (step / 2 if after_space else 0.0)
        return [round(centers[column], 2), round(y, 2)]

    single_column = rto.vertical_text_columns(text) is None
    carets: list[list[float]] = []
    column = -1
    placed: list[str] = []  # 지금 열에 앞줄까지 놓인 칸
    for line in text.split("\n"):
        compact = re.sub(r"\s+", "", line)
        joins = column >= 0 and (single_column or rto._LEGACY_VERTICAL_ROW_RE.fullmatch(compact))
        if compact and not joins:
            column, placed = column + 1, []
        for offset in range(len(line) + 1):
            typed = rto.vertical_units(line[:offset])
            count = len(rto.join_vertical_marks(placed + typed))
            after_space = bool(typed) and line[offset - 1].isspace()
            place = spot(column, count, after_space) if compact else spot(column + 1, 0, False)
            carets.extend([place] * (1 if offset == 0 else len(line[offset - 1].encode("utf-16-le")) // 2))
        if compact:
            placed = rto.join_vertical_marks(placed + rto.vertical_units(line))
    return carets


def render(job: dict[str, Any]) -> dict[str, Any]:
    """job의 수동값으로 key 박스를 그린다. 그릴 글이 없으면 image가 None이다."""
    masked, regions_json = Path(job["background"]), Path(job["regions_json"])
    background = _cached(masked, lambda path: cv2.imread(str(path)))
    if background is None:
        raise FileNotFoundError(f"이미지 로드 실패: {masked}")
    empty = {"image": None, "rect": None, "carets": None}
    key, guidance = str(job["key"]), job["overlay_guidance"]
    erasers = rto.overlay_eraser_rects(guidance)
    if erasers:
        background = background.copy()
        rto.apply_overlay_eraser_rects(background, erasers)
    font_path = Path(job["font_path"])
    with rto._RENDER_LOCK:
        try:
            rto._GLOBAL_TRACKING_OFFSET = int(job.get("tracking_offset") or 0)
            rto.set_page_scale(background.shape[0])
            rto.set_active_font_set(job.get("font_set"))
            clusters = rto.load_clusters(Path(job["integrated_json"]))
            manual = rto.load_overlay_guidance(rto._manual_guidance_path_for(regions_json, None))
            context = rto.build_ref_context(clusters, regions_json, guidance, True, True, manual, rto._load_raw_text_groups(regions_json))
            by_ref = None
            if context is not None:
                clusters, guidance, by_ref = context["clusters"], context["overlay_guidance"], context["region_info_by_ref"]
            flood_info = rto.build_flood_info_from_regions_json(regions_json)
            rto.attach_source_font_sizes(flood_info, regions_json, job.get("source_font_scale"), clusters, job.get("body_font_pt"))
            overrides = rto.overlay_region_overrides(guidance or {})

            def only(items: list[dict]) -> list[dict]:
                target = next((c for c in items if _matches(c, key, flood_info)), None)
                override = rto.overlay_override_for_cluster(target, flood_info, overrides) if target is not None else {}
                # 크기가 정해진 글은 다른 대사와 무관하게 배치된다. 자동 크기는 쪽 전체를 봐야 할 수 있어 거르지 않는다.
                if target is None or not override.get("font_size"):
                    return items
                parent = _split_parent(target, by_ref, flood_info)
                return [c for c in items if c is target or (parent and _split_parent(c, by_ref, flood_info) == parent)]

            shared_groups = rto.build_shared_flood_groups_from_regions_json(regions_json)
            rto.attach_text_group_lines(clusters, shared_groups, flood_info, rto._load_raw_text_groups(regions_json), guidance)
            prepared = rto.prepare_page_layouts(
                background, clusters, shared_groups=shared_groups,
                flood_info_by_anchor=flood_info, split_region_by_anchor={},
                region_info_by_id=rto.build_region_info_by_id_from_regions_json(regions_json), font_path=font_path,
                overlay_guidance=guidance, region_info_by_ref=by_ref, body_font_pt=job.get("body_font_pt"), only=only,
            )
            item = next((entry for entry in prepared if _matches(entry[0], key, flood_info) and entry[4] is not None), None)
            if item is None:
                return empty
            override = rto.overlay_override_for_cluster(item[0], flood_info, overrides)
            if rto.overlay_override_restores_original(override):
                return empty
            layer, x0, y0, record = _draw_layer(item, override, background, font_path)
        finally:
            rto.set_page_scale(None)
            rto.set_stroke_tracking(0)
            rto.set_active_font_set(rto.DEFAULT_FONT_SET)
    bbox, layout = item[2], item[4]
    result: dict[str, Any] = {
        **empty, "font_size": int(layout.font_size),
        "center": [bbox[0] + bbox[2] / 2, bbox[1] + bbox[3] / 2], "rotation": record.get("rotation_deg", 0.0),
    }
    ix, iy, iw, ih = layout.inner_rect
    draft = str(job.get("text") or "")
    lines = [
        {**line, "x": line["x"] + x0, "y": line["y"] + y0, "stops": [x + x0 for x in line["stops"]], **({"top": line["top"] + y0} if "top" in line else {})}
        for line in record.get("lines", [])
    ]
    if job.get("vertical"):
        result["carets"] = vertical_carets(draft, lines, int(layout.font_size), (ix + iw / 2, iy + ih / 2))
    elif lines:
        anchor = {"left": ix, "right": ix + iw}.get(record["text_align"], ix + iw / 2)
        result["carets"] = horizontal_carets(draft, lines, record["line_height"], record["ascent"] + record["descent"], anchor)
    bounds = layer.getchannel("A").getbbox()
    if bounds:
        buffer = io.BytesIO()
        layer.crop(bounds).save(buffer, "PNG", compress_level=1)
        result["image"] = buffer.getvalue()
        result["rect"] = [x0 + bounds[0], y0 + bounds[1], bounds[2] - bounds[0], bounds[3] - bounds[1]]
    return result


class LiveTextClient(LamaWorkerClient):
    """그리기 프로세스 대리 객체. 띄우고 끝내는 방식은 LaMa 작업 프로세스와 같고, 모델은 올리지 않는다."""

    label = "live-text"

    def __init__(self) -> None:
        super().__init__(command=[sys.executable, "-m", "pipeline.live_text"])

    def __call__(self, job: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            proc = self._ensure_started()
            try:
                _write_frame(proc.stdin, ("run", job))
                kind, payload = _read_frame(proc.stdout)
            except Exception as exc:
                self._stop_locked("작업 프로세스 오류")
                raise RuntimeError(f"편집 글자를 그리는 프로세스가 응답하지 않습니다: {exc}") from exc
            finally:
                self._last_used = time.monotonic()
        if kind == "err":
            raise RuntimeError(f"편집 글자 그리기 실패: {payload}")
        return payload


_client: LiveTextClient | None = None
_client_lock = threading.Lock()


def shared_client() -> LiveTextClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = LiveTextClient()
        return _client


def _serve() -> None:
    channel_in, channel_out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr  # 라이브러리 print가 통신 채널을 더럽히지 않게 한다
    from pipeline.logging_setup import configure_logging

    configure_logging(stdout=sys.stderr, stderr=sys.stderr)
    while True:
        try:
            message = _read_frame(channel_in)
        except EOFError:
            return
        if message[0] == "quit":
            return
        try:
            _write_frame(channel_out, ("ok", render(message[1])))
        except Exception as exc:  # noqa: BLE001 - 실패는 호출한 쪽에 돌려준다
            _write_frame(channel_out, ("err", f"{type(exc).__name__}: {exc}"))


if __name__ == "__main__":
    _serve()
