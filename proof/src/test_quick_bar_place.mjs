import test from "node:test";
import assert from "node:assert/strict";
import { placeFocusPanel, placeQuickBar, placeSideToolbar, rotatedBounds } from "../../frontend/src/quickBarPlace.js";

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

test("주변이 다른 대사로 둘러싸여도 화면 맨 아래로 떨어지지 않고 박스 곁에 붙는다", () => {
  const box = [350, 300, 120, 100];
  const others = [[480, 280, 400, 140], [10, 280, 330, 140], [250, 410, 400, 90], [250, 190, 400, 90]];
  const spot = placeQuickBar({ ...base, box, others });
  assert.equal(hit(spot, box), false);
  assert.ok(Math.max(spot.top - 400, 300 - (spot.top + 52), spot.left - 470, 350 - (spot.left + 300)) <= 48, JSON.stringify(spot));
});

test("임의 배치에서도 곁에 자리가 있으면 늘 박스에 붙고 박스를 가리지 않는다", () => {
  let seed = 7;
  const rand = (lo, hi) => { seed = (seed * 16807) % 2147483647; return lo + (seed % 10000) / 10000 * (hi - lo); };
  for (let i = 0; i < 3000; i += 1) {
    const make = () => { const w = rand(40, 260); const h = rand(40, 260); return [rand(0, 900 - w), rand(0, 900 - h), w, h]; };
    const box = make();
    const spot = placeQuickBar({ ...base, box, others: Array.from({ length: 12 }, make), blocks: [[0, 0, 60, 230], [690, 840, 200, 50]] });
    assert.equal(hit(spot, box), false);
    const gap = Math.max(spot.top - (box[1] + box[3]), box[1] - (spot.top + 52), spot.left - (box[0] + box[2]), box[0] - (spot.left + 300));
    assert.ok(gap <= 49, `${i}: ${gap} ${JSON.stringify({ box, spot })}`);
  }
});

test("세로쓰기 툴바는 오른쪽, 모자라면 왼쪽, 둘 다 좁으면 옆에 두지 않는다", () => {
  const side = { width: 248, area: [56, 1000], gap: 16 };
  assert.deepEqual(placeSideToolbar({ ...side, box: [300, 500] }), { side: "right", left: 516 });
  assert.deepEqual(placeSideToolbar({ ...side, box: [600, 900] }), { side: "left", left: 336 });
  assert.equal(placeSideToolbar({ ...side, box: [200, 900] }), null);
});

test("세로쓰기 글이 박스보다 넓으면 툴바가 글을 비켜 가되 화면을 벗어나지 않는다", () => {
  const side = { width: 248, area: [56, 1000], gap: 16, box: [300, 500] };
  assert.equal(placeSideToolbar({ ...side, text: [250, 560] }).left, 576);
  assert.equal(placeSideToolbar({ ...side, text: [100, 900] }).left, 752);
});

// 1512px 맥북에서 원본 칸과 패널을 접었을 때의 캔버스 크기
const focus = { page: [492, 13, 453, 645], area: [1438, 672], width: 340, height: 400, insetLeft: 50, insetBottom: 52 };

test("집중 배치의 도구 창은 박스와 가까운 쪽 여백에 놓여 만화를 가리지 않는다", () => {
  const right = placeFocusPanel({ ...focus, box: [760, 480, 50, 100] });
  assert.equal(right.side, "right");
  assert.ok(right.left >= 492 + 453);
  assert.ok(right.left + right.sourceWidth + 340 <= 1438);
  const left = placeFocusPanel({ ...focus, box: [560, 300, 50, 100] });
  assert.equal(left.side, "left");
  assert.ok(left.left + 340 <= 492);
  assert.ok(left.left - left.sourceWidth >= 50);
});

test("도구 창은 위아래로 화면을 벗어나지 않는다", () => {
  assert.equal(placeFocusPanel({ ...focus, box: [760, 0, 50, 40] }).top, 6);
  assert.equal(placeFocusPanel({ ...focus, box: [760, 620, 50, 40] }).top, 672 - 400 - 52);
});

test("여백이 없으면 박스 반대편 화면 끝에 놓는다", () => {
  const wide = { ...focus, page: [100, 13, 1200, 645] };
  assert.equal(placeFocusPanel({ ...wide, box: [200, 300, 50, 100] }).left, 1438 - 6 - 340);
  assert.equal(placeFocusPanel({ ...wide, box: [1200, 300, 50, 100] }).left, 50);
});
