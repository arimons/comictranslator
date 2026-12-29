import test from "node:test";
import assert from "node:assert/strict";
import { placeQuickBar, rotatedBounds } from "../../frontend/src/quickBarPlace.js";

const base = { size: [300, 52], area: [900, 900], gaps: { top: 48, bottom: 18, side: 18 } };
const hit = (spot, [x, y, w, h]) => spot.left < x + w && spot.left + 300 > x && spot.top < y + h && spot.top + 52 > y;

test("자리가 있으면 박스 오른쪽 가운데에 놓는다", () => {
  assert.deepEqual(placeQuickBar({ ...base, box: [100, 400, 100, 100] }), { left: 218, top: 424 });
});

test("오른쪽이 좁으면 왼쪽, 양옆이 좁으면 아래로 간다", () => {
  assert.equal(placeQuickBar({ ...base, box: [700, 400, 150, 100] }).left, 700 - 18 - 300);
  assert.equal(placeQuickBar({ ...base, box: [250, 300, 400, 100] }).top, 418);
});

test("맨 아래 박스면 위로 가고 회전 손잡이를 비켜 간다", () => {
  assert.equal(placeQuickBar({ ...base, box: [250, 800, 400, 90] }).top, 800 - 48 - 52);
});

test("원문 조각과 다른 대사 박스를 피한다", () => {
  const box = [300, 400, 100, 100];
  const peek = [410, 400, 100, 100];
  const other = [280, 510, 200, 80];
  const spot = placeQuickBar({ ...base, box, blocks: [peek], others: [other] });
  for (const rect of [box, peek, other]) assert.equal(hit(spot, rect), false);
});

test("박스가 화면을 채워도 화면 안에 놓는다", () => {
  const spot = placeQuickBar({ ...base, box: [-50, -50, 1000, 1000] });
  assert.ok(spot.left >= 6 && spot.top >= 6 && spot.left + 300 <= 894 && spot.top + 52 <= 894);
});

test("기울인 박스는 감싸는 사각형으로 넓어진다", () => {
  assert.deepEqual(rotatedBounds([0, 0, 100, 40], 90).map(Math.round), [30, -30, 40, 100]);
  assert.deepEqual(rotatedBounds([1, 2, 3, 4]), [1, 2, 3, 4]);
});
