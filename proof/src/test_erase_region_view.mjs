import test from "node:test";
import assert from "node:assert/strict";
import { eraseRegionView } from "../../frontend/src/eraseRegionView.js";

const page = { width: 1000, height: 2000, rect: [400, 400, 100, 200] };
const near = { id: 2, rect: [550, 420, 100, 100], gap: 50 };
const far = { id: 3, rect: [100, 1700, 100, 100], gap: 1100 };

test("가까운 영역은 담고 먼 영역은 뺀다", () => {
  assert.deepEqual(eraseRegionView({ ...page, nearby: [near, far], extraIds: [] }), [360, 360, 330, 280]);
});

test("고른 영역은 멀어도 담는다", () => {
  const [x, y, w, h] = eraseRegionView({ ...page, nearby: [near, far], extraIds: [3] });
  assert.ok(x <= 100 && y <= 400 && x + w >= 650 && y + h >= 1800);
});

test("가까운 영역이 없어도 가장 가까운 하나는 보여 준다", () => {
  const [, y, , h] = eraseRegionView({ ...page, nearby: [far], extraIds: [] });
  assert.ok(y + h >= 1800);
});

test("쪽 밖으로 나가지 않고, 쪽 전체 보기는 전체를 돌려준다", () => {
  assert.deepEqual(eraseRegionView({ width: 500, height: 500, rect: [0, 0, 500, 100], nearby: [], extraIds: [] }), [0, 0, 500, 120]);
  assert.deepEqual(eraseRegionView({ ...page, nearby: [near], extraIds: [], whole: true }), [0, 0, 1000, 2000]);
});
