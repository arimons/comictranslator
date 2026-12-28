import assert from "node:assert/strict";
import test from "node:test";
import { areaAt, newSfxArea, patchArea, toRequestAreas } from "../../frontend/src/sfxAreas.js";

const areas = [newSfxArea("a", [0, 0, 100, 100]), newSfxArea("b", [40, 40, 20, 20]), newSfxArea("c", [200, 0, 10.4, 10.6])];

test("글을 고치면 그 효과음만 바뀌고 위치와 글이 한 묶음으로 나간다", () => {
  const next = patchArea(areas, "b", { korean: " 쾅 " });
  assert.deepEqual(toRequestAreas(next).map((a) => [a.rect, a.korean]), [[[0, 0, 100, 100], ""], [[40, 40, 20, 20], "쾅"], [[200, 0, 10, 11], ""]]);
  // 앞 항목을 빼도 남은 짝은 그대로다
  assert.equal(toRequestAreas(next.filter((a) => a.id !== "a"))[0].korean, "쾅");
});

test("겹친 곳을 클릭하면 작은 사각형을 고르고 빈 곳은 아무것도 고르지 않는다", () => {
  assert.equal(areaAt(areas, 50, 50).id, "b");
  assert.equal(areaAt(areas, 10, 10).id, "a");
  assert.equal(areaAt(areas, 150, 150), null);
});
