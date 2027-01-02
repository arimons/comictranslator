// 한 박스 안에서 글자마다 다른 글꼴·크기·굵기·글자색(부분 스타일) 계산. DOM을 쓰지 않는 순수 함수다.
// 저장 형식은 영역 수동값의 text_spans: [{ start, end, font_style?, font_scale?, font_bold?, font_color?, text_align? }].
// start·end는 text_override 안의 위치(UTF-16)이고, 렌더러(pipeline/text_spans.py)가 같은 값을 읽는다.

const SPAN_KEYS = ["font_style", "font_scale", "font_bold", "font_color", "text_align"]; // text_align은 줄 단위(줄 첫 글자의 값)
// 줄 사이 거리에서 기준선 위쪽이 차지하는 몫. 렌더러 RICH_ASCENT_SHARE와 같아야 한다.
const RICH_ASCENT_SHARE = 0.8;

function cleanStyle(style) {
  const next = {};
  if (typeof style?.font_style === "string" && style.font_style && style.font_style !== "etc") next.font_style = style.font_style;
  const scale = Number(style?.font_scale);
  if (Number.isFinite(scale) && scale > 0 && Math.abs(scale - 1) > 1e-4) next.font_scale = Math.max(0.2, Math.min(6, Math.round(scale * 10000) / 10000));
  if (typeof style?.font_bold === "boolean") next.font_bold = style.font_bold;
  if (/^#[0-9a-f]{6}$/i.test(String(style?.font_color || ""))) next.font_color = style.font_color;
  if (["left", "center", "right"].includes(style?.text_align)) next.text_align = style.text_align;
  return next;
}

function sameStyle(a, b) {
  return SPAN_KEYS.every((key) => a?.[key] === b?.[key]);
}

// 글자(UTF-16 단위)마다의 스타일 목록
export function stylesFromSpans(spans, length) {
  const styles = Array.from({ length }, () => ({}));
  (Array.isArray(spans) ? spans : []).forEach((span) => {
    const style = cleanStyle(span);
    const start = Math.max(0, Math.trunc(Number(span?.start)) || 0);
    const end = Math.min(length, Math.trunc(Number(span?.end)) || 0);
    for (let i = start; i < end; i += 1) styles[i] = { ...styles[i], ...style };
  });
  return styles;
}

function spansFromStyles(styles) {
  const spans = [];
  styles.forEach((style, index) => {
    if (!Object.keys(style).length) return;
    const last = spans[spans.length - 1];
    if (last && last.end === index && sameStyle(last, style)) last.end = index + 1;
    else spans.push({ start: index, end: index + 1, ...style });
  });
  return spans;
}

export function normalizeSpans(spans, length) {
  return spansFromStyles(stylesFromSpans(spans, length));
}

// 고른 범위에 스타일을 얹는다. 값이 null이면 그 항목을 지워 박스 스타일로 되돌린다.
export function applySpanStyle(spans, length, start, end, patch) {
  return spansFromStyles(stylesFromSpans(spans, length).map((style, index) => (
    index >= start && index < end ? cleanStyle({ ...style, ...patch }) : style
  )));
}

// 고른 범위가 걸친 줄 전체(정렬은 줄 단위로 적용한다)
export function lineRangeAt(text, start, end) {
  const last = end > start && text[end - 1] === "\n" ? end - 1 : end;
  const next = text.indexOf("\n", last);
  return [text.lastIndexOf("\n", start - 1) + 1, next < 0 ? text.length : next];
}

// 글이 바뀌면 스타일이 원래 글자를 따라가게 옮긴다. caret은 입력 뒤 커서 위치로, 같은 글자가 이어질 때 넣은 자리를 가린다.
// 새로 넣은 글자는 바꿔 쓴 글자나 바로 앞 글자의 스타일을 잇는다(줄 맨 앞이면 뒤 글자).
export function shiftSpans(spans, before, after, caret = null) {
  if (!Array.isArray(spans) || !spans.length) return [];
  if (before === after) return normalizeSpans(spans, after.length);
  const shorter = Math.min(before.length, after.length);
  let suffix = 0;
  const suffixLimit = caret == null ? shorter : Math.min(shorter, Math.max(0, after.length - caret));
  while (suffix < suffixLimit && before[before.length - 1 - suffix] === after[after.length - 1 - suffix]) suffix += 1;
  let prefix = 0;
  while (prefix < shorter - suffix && before[prefix] === after[prefix]) prefix += 1;
  const styles = stylesFromSpans(spans, before.length);
  const removed = before.length - suffix - prefix;
  let inherited = {};
  if (removed > 0) inherited = styles[prefix];
  else if (prefix > 0 && before[prefix - 1] !== "\n") inherited = styles[prefix - 1];
  else if (prefix < before.length) inherited = styles[prefix];
  const inserted = Array.from({ length: after.length - suffix - prefix }, () => ({ ...inherited }));
  return spansFromStyles([...styles.slice(0, prefix), ...inserted, ...styles.slice(before.length - suffix)]);
}

// 줄마다 같은 스타일끼리 끊는다: [[{ start, text, style }]]
export function lineRuns(text, spans) {
  const styles = stylesFromSpans(spans, text.length);
  let offset = 0;
  return text.split("\n").map((line) => {
    const runs = [];
    for (let i = 0; i < line.length; i += 1) {
      const last = runs[runs.length - 1];
      const style = styles[offset + i];
      if (last && sameStyle(last.style, style)) last.text += line[i];
      else runs.push({ start: offset + i, text: line[i], style });
    }
    const entry = { start: offset, end: offset + line.length, runs };
    offset += line.length + 1;
    return entry;
  });
}

// 부분 스타일이 있는 가로쓰기 글의 배치(화면 px). 렌더러와 같이 줄 안의 기준선을 맞추고, 줄 자리는 가장 큰 글자를 따른다.
// fontFor(style)는 { css, sizeRatio, tracking, ... }, measure(css, tracking, text)는
// { width, inkTop, inkBottom, ascent, descent }(기준선 기준, 위쪽이 양수)를 돌려준다.
// anchors는 정렬마다의 기준 x({ left, center, right }), centerY는 글자 잉크의 세로 가운데다.
export function layoutRichText({ text, spans, lineHeight, align, anchors, centerY, fontFor, measure }) {
  const baseFont = fontFor({});
  const base = measure(baseFont.css, baseFont.tracking, "가");
  const lines = lineRuns(text, spans).map((line) => {
    let x = 0;
    const runs = line.runs.map((run) => {
      const font = fontFor(run.style);
      const m = measure(font.css, font.tracking, run.text);
      const placed = { ...run, font, x, width: m.width, metrics: m };
      x += m.width;
      return placed;
    });
    return { ...line, runs, width: x, factor: runs.length ? Math.max(...runs.map((run) => run.font.sizeRatio)) : 1 };
  });
  let baseline = 0;
  let top = Infinity;
  let bottom = -Infinity;
  lines.forEach((line, index) => {
    if (index) baseline += lineHeight * (RICH_ASCENT_SHARE * line.factor + (1 - RICH_ASCENT_SHARE) * lines[index - 1].factor);
    line.baseline = baseline;
    line.runs.forEach((run) => {
      if (!run.text.trim()) return;
      top = Math.min(top, baseline - run.metrics.inkTop);
      bottom = Math.max(bottom, baseline + run.metrics.inkBottom);
    });
  });
  if (!Number.isFinite(top)) {
    top = -base.ascent;
    bottom = baseline + base.descent;
  }
  const shift = centerY - (top + bottom) / 2;
  lines.forEach((line) => {
    line.baseline += shift;
    const lineAlign = line.runs[0]?.style.text_align || align;
    line.x = anchors[lineAlign] - (lineAlign === "left" ? 0 : lineAlign === "right" ? line.width : line.width / 2);
    line.ascent = Math.max(base.ascent * (line.runs.length ? 0 : 1), ...line.runs.map((run) => run.metrics.ascent));
    line.descent = Math.max(base.descent * (line.runs.length ? 0 : 1), ...line.runs.map((run) => run.metrics.descent));
  });
  const lineIndexAt = (offset) => {
    const index = lines.findIndex((line) => offset <= line.end);
    return index < 0 ? lines.length - 1 : index;
  };
  const runWidth = (run, count) => (count > 0 ? measure(run.font.css, run.font.tracking, run.text.slice(0, count)).width : 0);
  const caretAt = (offset) => {
    const line = lines[lineIndexAt(offset)];
    // 두 묶음 사이의 커서는 앞 글자 쪽 크기를 따른다(이어 쓰면 앞 글자의 스타일을 잇는다).
    const run = line.runs.find((item) => offset <= item.start + item.text.length && offset > item.start) || line.runs[0];
    const metrics = run?.metrics || base;
    const x = run ? line.x + run.x + runWidth(run, offset - run.start) : line.x;
    return { left: x, top: line.baseline - metrics.ascent, height: metrics.ascent + metrics.descent };
  };
  const offsetInLine = (line, x) => {
    let best = line.start;
    let distance = Math.abs(x - line.x);
    line.runs.forEach((run) => {
      for (let count = 1; count <= run.text.length; count += 1) {
        // 이모지처럼 두 자리로 저장되는 글자 가운데에는 커서를 두지 않는다.
        if (/[\uDC00-\uDFFF]/.test(run.text[count] || "")) continue;
        const gap = Math.abs(x - (line.x + run.x + runWidth(run, count)));
        if (gap < distance) {
          distance = gap;
          best = run.start + count;
        }
      }
    });
    return best;
  };
  const offsetAt = (x, y) => {
    let index = lines.findIndex((line) => y < line.baseline + line.descent);
    if (index < 0) index = lines.length - 1;
    return offsetInLine(lines[index], x);
  };
  // 위아래 화살표: 같은 x의 윗줄·아랫줄 자리. 갈 줄이 없으면 null.
  const offsetVertical = (offset, direction) => {
    const line = lines[lineIndexAt(offset) + direction];
    return line ? offsetInLine(line, caretAt(offset).left) : null;
  };
  const bounds = {
    left: Math.min(...lines.map((line) => line.x)),
    right: Math.max(...lines.map((line) => line.x + line.width)),
    top: Math.min(...lines.map((line) => line.baseline - line.ascent)),
    bottom: Math.max(...lines.map((line) => line.baseline + line.descent)),
  };
  return { lines, bounds, caretAt, offsetAt, offsetVertical };
}

// 고른 범위를 줄마다 한 칸씩 칠할 사각형. caretAt만 있으면 부분 스타일이 없는 편집기에서도 쓴다.
export function selectionRects(text, start, end, caretAt) {
  const rects = [];
  let offset = 0;
  text.split("\n").forEach((line) => {
    const from = Math.max(start, offset);
    const to = Math.min(end, offset + line.length);
    if (from < to) {
      let left = Infinity;
      let right = -Infinity;
      let top = Infinity;
      let bottom = -Infinity;
      for (let i = from; i <= to; i += 1) {
        const caret = caretAt(i);
        if (!caret) return;
        left = Math.min(left, caret.left);
        right = Math.max(right, caret.left);
        if (i > from) {
          top = Math.min(top, caret.top);
          bottom = Math.max(bottom, caret.top + caret.height);
        }
      }
      rects.push({ left, top, width: right - left, height: bottom - top });
    }
    offset += line.length + 1;
  });
  return rects;
}

// 더블클릭으로 고를 낱말 범위
export function wordRangeAt(text, offset) {
  const isWord = (ch) => Boolean(ch) && !/\s/.test(ch);
  let start = offset;
  let end = offset;
  while (isWord(text[start - 1])) start -= 1;
  while (isWord(text[end])) end += 1;
  return [start, end];
}
