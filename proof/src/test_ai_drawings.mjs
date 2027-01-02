import test from "node:test";
import assert from "node:assert/strict";
import { aiDrawings, drawingUndoFirst } from "../../frontend/src/aiDrawings.js";

test("파란 박스로 고르는 그림만 모은다", () => {
  const patches = [
    { id: "sfx", engine: "ai-erase", scope: "area", rect: [0, 0, 900, 900], area_rects: [[1, 2, 3, 4]], redraw_text: "쿵" },
    { id: "erased", engine: "ai-erase", rect: [0, 0, 900, 900], region_rect: [5, 6, 7, 8], redraw_text: "" },
    { id: "batch", engine: "ai-erase", rect: [0, 0, 900, 900] },
    { id: "mark", job_id: "1_ai-erase_sitemark", engine: "ai-erase", rect: [1, 1, 2, 2], region_rect: [1, 1, 2, 2] },
    { id: "dots", engine: "dot-fill", rect: [1, 1, 2, 2] },
    { id: "off", engine: "ai-erase", scope: "area", area_rects: [[1, 2, 3, 4]], redraw_text: "쿵", enabled: false },
  ];
  assert.deepEqual(aiDrawings(patches), [{ id: "sfx", rect: [1, 2, 3, 4], text: "쿵" }, { id: "erased", rect: [5, 6, 7, 8], text: "" }]);
});

test("나중에 지운 것을 먼저 되돌린다", () => {
  const drawing = { imageId: "a", at: 10 };
  assert.equal(drawingUndoFirst(drawing, null, "a"), true);
  assert.equal(drawingUndoFirst(drawing, { imageId: "a", at: 20 }, "a"), false);
  assert.equal(drawingUndoFirst(drawing, { imageId: "b", at: 20 }, "a"), true);
  assert.equal(drawingUndoFirst(drawing, null, "b"), false);
  assert.equal(drawingUndoFirst(undefined, null, "a"), false);
});
