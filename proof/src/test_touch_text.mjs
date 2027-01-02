// 터치 글자 선택(frontend/src/touchText.js) 검사: 이어 누르기, 손잡이, 메뉴 자리, 자르기·붙여넣기
import test from "node:test";
import assert from "node:assert/strict";
import { copySelection, dragAnchor, insertText, pasteText, placeEditMenu, tapCount, visibleTextBounds } from "../../frontend/src/touchText.js";
import { liveHorizontalGeometry, liveVerticalGeometry } from "../../frontend/src/liveText.js";

const view = { scale: 1, dx: 0, dy: 0 };
// "HR\n자기": 글자 폭 50, 줄 높이 60
const across = liveHorizontalGeometry({ carets: [[0, 0, 60], [50, 0, 60], [100, 0, 60], [0, 80, 60], [50, 80, 60], [100, 80, 60]] }, view);

test("같은 자리를 빠르게 이어 누른 것만 센다", () => {
  const first = { at: 0, x: 10, y: 10, count: 1 };
  assert.equal(tapCount(null, first), 1);
  assert.equal(tapCount(first, { at: 200, x: 12, y: 10 }), 2);
  assert.equal(tapCount({ ...first, count: 2 }, { at: 200, x: 12, y: 10 }), 3);
  assert.equal(tapCount({ ...first, count: 3 }, { at: 200, x: 12, y: 10 }), 1);
  assert.equal(tapCount(first, { at: 900, x: 12, y: 10 }), 1);
  assert.equal(tapCount(first, { at: 200, x: 90, y: 10 }), 1);
});

test("손잡이를 잡은 순간에는 선택이 그대로이고, 반대쪽 끝이 고정된다", () => {
  const picked = { start: 3, end: 5 };
  const head = dragAnchor(picked, across, { x: 4, y: 78 });
  assert.equal(head.anchor, 5);
  assert.equal(across.offsetAt(4 + head.dx, 78 + head.dy), 3);
  const tail = dragAnchor(picked, across, { x: 104, y: 145 });
  assert.equal(tail.anchor, 3);
  assert.equal(across.offsetAt(104 + tail.dx, 145 + tail.dy), 5);
  assert.equal(dragAnchor(picked, across, { x: 50, y: 20 }), null);
  assert.equal(dragAnchor({ start: 3, end: 3 }, across, { x: 0, y: 80 }), null);
  const down = liveVerticalGeometry({ font_size: 40, carets: [[100, 0], [100, 40], [100, 80]] }, view, 40);
  const end = dragAnchor({ start: 0, end: 1 }, down, { x: 122, y: 42 });
  assert.equal(end.anchor, 0);
  assert.equal(down.offsetAt(122 + end.dx, 42 + end.dy), 1);
});

test("누름을 받는 판은 보이는 글자를 모두 덮는다", () => {
  assert.deepEqual(visibleTextBounds(across, 5, 10), { left: -10, top: -10, right: 110, bottom: 150 });
});

test("편집 메뉴는 글을 가리지 않는 빈자리에 놓는다", () => {
  const base = { pick: [400, 300, 500, 340], box: [380, 200, 520, 500], size: [200, 46], area: [1000, 900], gap: 20 };
  assert.deepEqual(placeEditMenu(base), { left: 540, top: 297 });
  assert.equal(placeEditMenu({ ...base, blocks: [[530, 100, 800, 600]] }).left, 160);
  assert.deepEqual(placeEditMenu({ ...base, blocks: [[530, 100, 800, 500], [0, 0, 300, 900]] }), { left: 350, top: 520 });
  const cramped = placeEditMenu({ ...base, box: [0, 0, 1000, 900] });
  assert.deepEqual(cramped, { left: 350, top: 364 });
});

test("잘라내고 붙여넣는다: 클립보드를 읽을 수 없는 주소에서는 앱에서 자른 글을 쓴다", async () => {
  let inputs = 0;
  const field = {
    value: "HR\n자기", selectionStart: 3, selectionEnd: 5,
    setRangeText(text, start, end) { this.value = this.value.slice(0, start) + text + this.value.slice(end); this.selectionStart = this.selectionEnd = start + text.length; },
    dispatchEvent() { inputs += 1; },
  };
  const doc = { execCommand: () => false };
  copySelection(field, doc, {});
  insertText(field, "", doc);
  assert.equal(field.value, "HR\n");
  assert.equal(await pasteText(field, doc, {}), "");
  assert.equal(field.value, "HR\n자기");
  assert.equal(inputs, 2);
  assert.equal(await pasteText(field, doc, { clipboard: { readText: async () => "A\r\nB" } }), "");
  assert.equal(field.value, "HR\n자기A\nB");
  assert.match(await pasteText(field, doc, { clipboard: { readText: async () => { throw new Error("거절"); } } }), /취소/);
});
