// 편집 중 세로쓰기 커서·선택 좌표
import test from "node:test";
import assert from "node:assert/strict";
import { liveHorizontalGeometry, liveVerticalGeometry } from "../../frontend/src/liveText.js";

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

test("가로쓰기는 그려진 줄에 맞춰 고르고, 빈 줄은 건너뛴다", () => {
  // "가나\n\n다": 3번(빈 줄)과 4번(다 앞)이 같은 자리
  const row = liveHorizontalGeometry({ carets: [[10, 0, 20], [30, 0, 20], [50, 0, 20], [20, 25, 20], [20, 25, 20], [40, 25, 20]] }, { scale: 1, dx: 0, dy: 0 });
  assert.deepEqual(row.selectionRects(1, 5), [{ left: 30, top: 0, width: 20, height: 20 }, { left: 20, top: 25, width: 20, height: 20 }]);
  assert.equal(row.offsetAt(18, 40), 4);
  assert.equal(row.offsetVertical(1, 1), 5);
  assert.equal(row.offsetVertical(4, -1), 1);
  assert.equal(row.offsetVertical(0, -1), null);
});
