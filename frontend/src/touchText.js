// 터치 글자 선택(TouchTextSelect.jsx)의 계산과 클립보드 처리.

// 이어 누른 횟수. 같은 자리를 빠르게 누르면 2(낱말), 3(줄)으로 는다.
export function tapCount(last, tap) {
  if (!last || tap.at - last.at > 400 || Math.hypot(tap.x - last.x, tap.y - last.y) > 24) return 1;
  return last.count >= 3 ? 1 : last.count + 1;
}

// 고른 글자의 양 끝(손잡이) 근처를 눌렀으면 반대쪽 끝을 고정하고 그 끝만 옮긴다.
// dx·dy는 누른 자리에서 글자 가운데까지의 차이라, 손잡이를 잡은 순간 선택이 튀지 않는다.
export function dragAnchor(caret, geo, point, reach = 26) {
  if (!(caret.start < caret.end)) return null;
  const rects = geo.selectionRects(caret.start, caret.end);
  if (!rects.length) return null;
  const first = rects[0];
  const last = rects[rects.length - 1];
  const inner = (rect) => Math.min(rect.width, rect.height) / 4;
  const ends = [
    { anchor: caret.end, x: first.left, y: first.top, to: geo.caretAt(caret.start), inset: inner(first) },
    { anchor: caret.start, x: last.left + last.width, y: last.top + last.height, to: geo.caretAt(caret.end), inset: -inner(last), rect: last },
  ].map((end) => ({ ...end, distance: Math.hypot(end.x - point.x, end.y - point.y) })).sort((a, b) => a.distance - b.distance);
  const near = ends[0];
  if (near.distance > reach) return null;
  // 세로쓰기 자리에는 높이 대신 열 너비(width)가 있다.
  const vertical = near.to?.height == null;
  const target = near.rect
    ? vertical ? { x: near.x - near.rect.width / 2, y: near.y } : { x: near.x, y: near.y - near.rect.height / 2 }
    : vertical ? { x: near.x + first.width / 2, y: near.y } : { x: near.x, y: near.y + first.height / 2 };
  return { anchor: near.anchor, dx: target.x - point.x, dy: target.y - point.y };
}

// 보이는 글자가 차지하는 네모(편집 상자 좌표)
export function visibleTextBounds(geo, length, pad = 0) {
  const bounds = { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity };
  for (let i = 0; i <= length; i += 1) {
    const caret = geo.caretAt(i);
    if (!caret) continue;
    bounds.left = Math.min(bounds.left, caret.left - pad);
    bounds.top = Math.min(bounds.top, caret.top - pad);
    bounds.right = Math.max(bounds.right, caret.left + (caret.width || 0) + pad);
    bounds.bottom = Math.max(bounds.bottom, caret.top + (caret.height || 0) + pad);
  }
  return bounds;
}

// 편집 메뉴 자리. 다음에 누를 글자를 가리지 않게 박스 오른쪽, 왼쪽, 아래, 위 순서로 빈자리를 찾고,
// 없으면 고른 글자 바로 아래나 위에 둔다. pick·box·blocks는 [왼쪽, 위, 오른쪽, 아래]이다.
export function placeEditMenu({ pick, box, size: [width, height], area: [areaWidth, areaHeight], blocks = [], gap = 24 }) {
  const clamp = (value, max) => Math.max(6, Math.min(value, max));
  const x = clamp((pick[0] + pick[2] - width) / 2, areaWidth - width - 6);
  const y = clamp((pick[1] + pick[3] - height) / 2, areaHeight - height - 6);
  const spots = [[box[2] + gap, y], [box[0] - gap - width, y], [x, box[3] + gap], [x, box[1] - gap - height], [x, pick[3] + 24], [x, pick[1] - 24 - height]];
  const fits = ([left, top]) => left >= 6 && top >= 6 && left + width <= areaWidth - 6 && top + height <= areaHeight - 6
    && blocks.every((block) => left >= block[2] || left + width <= block[0] || top >= block[3] || top + height <= block[1]);
  const [left, top] = spots.find(fits) || [x, clamp(pick[3] + 24, areaHeight - height - 6)];
  return { left, top };
}

// 앱에서 마지막으로 자르거나 복사한 글. 브라우저가 클립보드 읽기를 지원하지 않는 주소(http)에서 쓴다.
let appClip = "";

// 고른 자리를 text로 바꾼다. 입력 이벤트가 나가므로 부분 스타일·저장은 직접 입력한 것과 같다.
export function insertText(el, text, doc = document) {
  const before = el.value;
  const { selectionStart: start, selectionEnd: end } = el;
  doc.execCommand?.(text ? "insertText" : "delete", false, text);
  if (el.value !== before || (start === end && !text)) return;
  el.setRangeText(text, start, end, "end");
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

export function copySelection(el, doc = document, nav = navigator) {
  appClip = el.value.slice(el.selectionStart, el.selectionEnd);
  if (!doc.execCommand?.("copy")) nav.clipboard?.writeText?.(appClip)?.catch(() => {});
}

// 붙여넣고, 못 했으면 이유를 돌려준다.
export async function pasteText(el, doc = document, nav = navigator) {
  let text = appClip;
  if (nav.clipboard?.readText) {
    try { text = await nav.clipboard.readText(); } catch (_error) { return "붙여넣기가 취소되었거나 허용되지 않았습니다"; }
  }
  if (!text) return "붙여넣을 글자가 없습니다";
  insertText(el, text.replace(/\r\n?/g, "\n"), doc);
  return "";
}
