// 전체 다시 그리기에서 실패한 쪽 모으기(frontend/src/redrawFailures.js) 검사
import test from "node:test";
import assert from "node:assert/strict";
import { collectRedrawFailure, redrawFailureLines } from "../../frontend/src/redrawFailures.js";

test("실패한 쪽만 모으고, 목록이 있으면 쪽 번호를 붙인다", () => {
  const failures = [];
  [
    { type: "start", total: 2 },
    { type: "progress", image_id: "a", status: "done" },
    { type: "progress", image_id: "b", status: "failed: 파일이 없습니다" },
    { type: "complete", failed: 1 },
  ].forEach((event) => collectRedrawFailure(failures, event));
  assert.deepEqual(failures, [{ id: "b", reason: "파일이 없습니다" }]);
  assert.deepEqual(redrawFailureLines(failures, [{ id: "a" }, { id: "b" }]), ["2쪽 b: 파일이 없습니다"]);
  assert.deepEqual(redrawFailureLines(failures), ["b: 파일이 없습니다"]);
});
