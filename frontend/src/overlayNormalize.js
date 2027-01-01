// 글자 입히기(overlay) 수동값을 저장 가능한 범위로 정리하는 순수 함수.
// App.jsx에서 그대로 옮겼고 proof/src/test_overlay_normalize.mjs가 검사한다.
import { OVERLAY_MIN_RECT_SIZE } from "./lib.js";
import { normalizeSpans } from "./textSpans.js";

export function normalizedFontSizeDelta(value) {
  const parsed = Number(value || 0);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(-30, Math.min(30, Math.round(parsed)));
}

export function normalizedFontSize(value) {
  const parsed = Number(value || 0);
  if (!Number.isFinite(parsed)) return 0;
  return Math.max(8, Math.min(400, Math.round(parsed))); // px. 고해상도(세로 4000px대) 페이지까지 받는다
}

export function normalizedFontWeight(value) {
  const parsed = Number(value || 0);
  if (!Number.isFinite(parsed) || parsed <= 0) return 0;
  return Math.max(100, Math.min(1000, Math.round(parsed / 50) * 50));
}

export function normalizedStrokeWidth(value) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return null;
  return Math.max(0, Math.min(30, Math.round(parsed))); // px
}

export function normalizeOverlayRegionOverride(value) {
  if (!value || typeof value !== "object") return {};
  const next = { ...value };
  if ("safe_text_rect" in next) {
    const rect = Array.isArray(next.safe_text_rect)
      ? next.safe_text_rect.slice(0, 4).map((item) => Math.round(Number(item) || 0))
      : null;
    if (rect && rect.length === 4 && rect[2] >= OVERLAY_MIN_RECT_SIZE && rect[3] >= OVERLAY_MIN_RECT_SIZE) {
      next.safe_text_rect = rect;
    } else {
      delete next.safe_text_rect;
    }
  }
  if ("font_size" in next) {
    const fontSize = normalizedFontSize(next.font_size);
    if (fontSize) next.font_size = fontSize;
    else delete next.font_size;
    delete next.font_size_delta;
  }
  if ("font_size_delta" in next) {
    const delta = normalizedFontSizeDelta(next.font_size_delta);
    if (delta) next.font_size_delta = delta;
    else delete next.font_size_delta;
  }
  if ("rotation_deg" in next) {
    const angle = Number(next.rotation_deg || 0);
    if (Number.isFinite(angle) && Math.abs(angle) > 0.1) {
      next.rotation_deg = Math.max(-45, Math.min(45, Math.round(angle)));
    } else {
      delete next.rotation_deg;
    }
  }
  if ("font_weight" in next) {
    const fontWeight = normalizedFontWeight(next.font_weight);
    if (fontWeight) next.font_weight = fontWeight;
    else delete next.font_weight;
  }
  ["font_color", "stroke_color"].forEach((key) => {
    if (key in next && !/^#[0-9a-fA-F]{6}$/.test(String(next[key] || ""))) delete next[key];
  });
  if ("stroke_width" in next) {
    const strokeWidth = normalizedStrokeWidth(next.stroke_width);
    if (strokeWidth !== null) next.stroke_width = strokeWidth;
    else delete next.stroke_width;
  }
  if ("text_tremble" in next) {
    const tremble = Number(next.text_tremble || 0);
    if (Number.isFinite(tremble) && tremble > 0.01) {
      next.text_tremble = Math.max(0.05, Math.min(1.5, Math.round(tremble * 100) / 100));
    } else {
      delete next.text_tremble;
    }
  }
  if ("char_size_jitter" in next) {
    const jitter = Number(next.char_size_jitter || 0);
    if (Number.isFinite(jitter) && jitter > 0.01) {
      next.char_size_jitter = Math.max(0.05, Math.min(0.35, Math.round(jitter * 100) / 100));
    } else {
      delete next.char_size_jitter;
    }
  }
  // false는 "자동으로 켜진 B를 껐다"는 뜻이라 남긴다. 글꼴을 직접 골랐으면 자동 B가 없으므로 지운다.
  if ("font_bold" in next && (typeof next.font_bold !== "boolean" || (!next.font_bold && next.font_style))) {
    delete next.font_bold;
  }
  if ("font_italic" in next && next.font_italic !== true) {
    delete next.font_italic;
  }
  if ("restore_original" in next && next.restore_original !== true) {
    delete next.restore_original;
  }
  if ("segment_mode" in next && !["merge", "split"].includes(next.segment_mode)) {
    delete next.segment_mode;
  }
  if ("text_align" in next && !["left", "center", "right"].includes(next.text_align)) {
    delete next.text_align;
  }
  if (next.font_style !== "etc") {
    delete next.font_weight;
  }
  if ("text_spans" in next) {
    // 부분 스타일은 직접 고친 글의 위치를 가리키므로 그 글이 없으면 뜻이 없다.
    const spans = typeof next.text_override === "string" ? normalizeSpans(next.text_spans, next.text_override.length) : [];
    if (spans.length) next.text_spans = spans;
    else delete next.text_spans;
  }
  return next;
}

export function normalizeOverlayGuidance(value) {
  const regions = value?.regions && typeof value.regions === "object" ? value.regions : {};
  const eraserRects = Array.isArray(value?.eraser_rects)
    ? value.eraser_rects
      .filter((rect) => Array.isArray(rect) && rect.length >= 4)
      .map((rect) => rect.slice(0, 4).map((next) => Math.round(Number(next) || 0)))
      .filter((rect) => rect[2] >= 4 && rect[3] >= 4)
    : [];
  return {
    ...(value || {}),
    eraser_rects: eraserRects,
    regions: Object.fromEntries(
      Object.entries(regions).map(([key, region]) => [key, normalizeOverlayRegionOverride(region)])
    ),
  };
}

// 글자 입히기 박스 사각형(이미지 좌표)을 이미지 안으로 자른다.
export function clampRect(rect, img) {
  const x1 = Math.max(0, Math.min(img.width, rect[0]));
  const y1 = Math.max(0, Math.min(img.height, rect[1]));
  const x2 = Math.max(0, Math.min(img.width, rect[0] + rect[2]));
  const y2 = Math.max(0, Math.min(img.height, rect[1] + rect[3]));
  const left = Math.round(Math.min(x1, x2));
  const top = Math.round(Math.min(y1, y2));
  return [
    left,
    top,
    Math.round(Math.abs(x2 - x1)),
    Math.round(Math.abs(y2 - y1)),
  ];
}

export function clampMovedRect(rect, img) {
  const w = Math.min(Math.max(0, rect[2]), img.width);
  const h = Math.min(Math.max(0, rect[3]), img.height);
  const x = Math.min(Math.max(0, rect[0]), Math.max(0, img.width - w));
  const y = Math.min(Math.max(0, rect[1]), Math.max(0, img.height - h));
  return [Math.round(x), Math.round(y), Math.round(w), Math.round(h)];
}

// 너무 작게 줄이면 원래 크기로 되돌리지 않고 최소 크기에서 멈춘다. 끌지 않은 쪽 변은 제자리에 둔다.
export function clampEditableRect(rect, img, startRect = null, handle = null) {
  if (!rect || !img) return null;
  const normalized = clampRect(rect, img);
  if (normalized[2] >= OVERLAY_MIN_RECT_SIZE && normalized[3] >= OVERLAY_MIN_RECT_SIZE) return normalized;
  const w = Math.min(Math.max(OVERLAY_MIN_RECT_SIZE, normalized[2]), img.width);
  const h = Math.min(Math.max(OVERLAY_MIN_RECT_SIZE, normalized[3]), img.height);
  let [x, y] = normalized;
  if (startRect && handle) {
    if (handle.includes("w")) x = startRect[0] + startRect[2] - w;
    else if (handle.includes("e")) x = startRect[0];
    if (handle.includes("n")) y = startRect[1] + startRect[3] - h;
    else if (handle.includes("s")) y = startRect[1];
  }
  return clampMovedRect([x, y, w, h], img);
}
