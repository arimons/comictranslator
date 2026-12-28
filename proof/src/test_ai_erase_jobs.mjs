import assert from "node:assert/strict";
import test from "node:test";
import { eraseSummary, finishedTexts, mergeServerJob, requestLabel } from "../../frontend/src/aiEraseJobs.js";

test("보낸 요청마다 무엇을 하는 작업인지 이름이 붙는다", () => {
  assert.equal(requestLabel({ mode: "redraw", areas: [{ korean: "두" }, { korean: "" }, { korean: "웅" }] }), '효과음 3곳 다시 그리기 "두·웅"');
  assert.equal(requestLabel({ mode: "erase", region_id: 3, extra_region_ids: [4] }), "R3·R4 글자 지우기");
  assert.equal(requestLabel({ mode: "erase", region_id: null, scope: "regions", include_sfx: true }), "대화 영역·효과음 지우기");
  assert.equal(requestLabel({ mode: "erase", region_id: null, scope: "page" }), "쪽 전체 글자 지우기");
});

test("대기에서 시작한 순간부터 시간을 재고, 걸린 시간은 서버 시각으로 계산한다", () => {
  const queued = { key: "j", status: "queued", detail: "" };
  const running = mergeServerJob(queued, { status: "running", started_at: 100 }, 5000);
  assert.equal(running.startedAt, 5000);
  assert.equal(mergeServerJob(running, { status: "running", started_at: 100 }, 9000).startedAt, 5000);
  const done = mergeServerJob(running, { status: "done", started_at: 100, finished_at: 135 }, 9000);
  assert.equal(done.tookMs, 35000);
  const failed = mergeServerJob(running, { status: "error", error: "한도 초과" }, 9000);
  assert.deepEqual([failed.status, failed.detail], ["failed", "한도 초과"]);
  assert.deepEqual(eraseSummary([queued, done, failed]), { total: 3, running: 0, done: 1, failed: 1, active: true });
});

test("완료 문구는 되돌리기에 쓸 작업 id와 최종 출력 반영 여부를 담는다", () => {
  const { review, status } = finishedTexts({ job_id: "j1", meta: { mode: "redraw", scope: "area", area_rects: [[0, 0, 1, 1], [2, 2, 1, 1]], redraw_text: "두·웅", timing: { total_sec: 35.4 }, usage: { estimated_cost_usd: 0.0743 } }, applied: { final_rerender: "no_final" } });
  assert.equal(review.patchId, "j1");
  assert.equal(review.label, '효과음 2곳 다시 그림 "두·웅"');
  assert.match(status, /35초/);
  assert.match(status, /번역 전/);
});

test("통번역 이미지에서 다시 그린 작업은 최종 출력에서 보고 되돌리게 알린다", () => {
  assert.equal(requestLabel({ mode: "redraw", target: "final", areas: [{ korean: "고오" }] }), '통번역 이미지 1곳 다시 그리기 "고오"');
  const { review, status } = finishedTexts({ job_id: "j2", meta: { mode: "redraw", scope: "area", target: "final", area_rects: [[0, 0, 1, 1]], redraw_text: "고오" }, applied: { final_rerender: "final_edited" } });
  assert.deepEqual([review.patchId, review.target, review.label], ["j2", "final", '통번역 이미지 다시 그림 "고오"']);
  assert.match(status, /최종 출력/);
  assert.doesNotMatch(status, /마스크/);
});
