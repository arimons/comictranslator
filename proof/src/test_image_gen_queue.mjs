import assert from "node:assert/strict";
import { loadFrontendModule } from "./frontend_module_loader.mjs";

const { enqueueGen, nextGenItem, genSummary } = await loadFrontendModule("frontend/src/imageGenQueue.js");
const item = (id, status = "queued", request = { force: true }, sid = "s") => ({ key: id, sid, id, status, request });

// 만드는 중에 넣은 페이지는 대기열 끝에 붙는다. 두 장까지는 함께 만들고, 셋째부터는 자리가 날 때까지 기다린다
const { queue, added } = enqueueGen([item("4", "running")], [item("5"), item("6")]);
assert.deepEqual(added.map((x) => x.id), ["5", "6"]);
assert.equal(nextGenItem(queue).id, "5");
queue[1].status = "running";
assert.equal(nextGenItem(queue), null);
queue[0].status = "failed";
assert.equal(nextGenItem(queue).id, "6");
assert.equal(nextGenItem([item("1", "done")]), null);

// 대기·진행 중인 같은 페이지는 두 번 넣지 않고, 끝난 페이지는 새 요청으로 바꾼다
assert.equal(enqueueGen([item("4", "running"), item("5")], [item("4"), item("5")]).added.length, 0);
const redo = enqueueGen([item("4", "done")], [item("4")]);
assert.deepEqual(redo.queue.map((x) => x.status), ["queued"]);
// 다른 프로젝트의 같은 번호 페이지는 다른 페이지다
assert.equal(enqueueGen([item("4", "running")], [item("4", "queued", {}, "other")]).added.length, 1);

const sum = genSummary([item("1", "done"), { ...item("2", "done"), viewed: true }, item("3", "failed")]);
assert.equal(sum.active, false);
assert.deepEqual(sum.unviewed.map((x) => x.id), ["1"]);
console.log("통번역 대기열: 추가·중복·순서·동시 두 장 제한·요약 통과");
