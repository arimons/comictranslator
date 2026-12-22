// AI 통번역(이미지 생성) 대기열의 순수 계산. 다른 모듈을 import하지 않으며 proof/src/test_image_gen_queue.mjs가 검사한다.
// 항목: { key, sid, id(페이지), name, status: queued|running|done|skipped|failed, viewed, request(서버 요청 설정), ... }

// 동시에 만드는 페이지 수. 이미지 모델은 몰아서 보내면 429(요청 한도)가 자주 나서 2장까지만 함께 만들고 나머지는 줄을 세운다.
// 429가 나면 서버가 기다렸다가 다시 보낸다(pipeline/openai_image_redraw.py).
export const MAX_GEN_PAGES = 2;

export const isActiveGen = (item) => item.status === "queued" || item.status === "running";

// 이미 대기 중이거나 만드는 중인 페이지는 다시 넣지 않는다. 끝난 같은 페이지 항목은 새 요청으로 바꾼다.
export function enqueueGen(queue, items) {
  const samePage = (a, b) => a.sid === b.sid && a.id === b.id;
  const added = items.filter((item) => !queue.some((old) => isActiveGen(old) && samePage(old, item)));
  const kept = queue.filter((old) => isActiveGen(old) || !added.some((item) => samePage(old, item)));
  return { queue: [...kept, ...added], added };
}

// 지금 서버로 보낼 다음 항목. 의뢰한 순서를 지키고, 자리가 없으면 null.
export function nextGenItem(queue) {
  if (queue.filter((item) => item.status === "running").length >= MAX_GEN_PAGES) return null;
  return queue.find((item) => item.status === "queued") || null;
}

export function genSummary(queue) {
  const count = (status) => queue.filter((item) => item.status === status).length;
  return {
    total: queue.length, queued: count("queued"), running: count("running"), done: count("done"), failed: count("failed"), skipped: count("skipped"),
    active: queue.some(isActiveGen),
    unviewed: queue.filter((item) => item.status === "done" && !item.viewed),
  };
}
