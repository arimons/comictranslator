// 편집 중 세로쓰기 커서·선택 좌표
import test from "node:test";
import assert from "node:assert/strict";
import { liveVerticalGeometry } from "../../frontend/src/liveText.js";

// 오른쪽 열 두 글자, 왼쪽 열 한 글자
const live = { font_size: 20, carets: [[100, 10], [100, 30], [100, 50], [70, 20], [70, 40]] };
const geo = liveVerticalGeometry(live, { scale: 2, dx: 5, dy: 3 }, 20);

test("커서는 배율과 자리를 옮긴 가로 막대다", () => {
  assert.deepEqual(geo.caretAt(1), { left: 185, top: 63, width: 40 });
  assert.deepEqual(geo.caretAt(99), geo.caretAt(4));
});

test("누른 곳은 가까운 열에서 먼저 고른다", () => {
  assert.equal(geo.offsetAt(205, 60), 1);
  assert.equal(geo.offsetAt(145, 85), 4);
});

test("선택 칸은 열을 건너뛰어 잇지 않는다", () => {
  const rects = geo.selectionRects(1, 4);
  assert.deepEqual(rects.map((r) => [r.left, r.top, r.height]), [[185, 63, 40], [125, 43, 40]]);
});
