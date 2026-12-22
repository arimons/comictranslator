import { useEffect, useRef, useState } from "react";
import { apiStream } from "../lib.js";
import { enqueueGen, genSummary, nextGenItem } from "../imageGenQueue.js";

let nextKey = 1;

// AI 통번역 대기열. 만드는 중에도 다른 페이지를 더 넣을 수 있고, 한 번에 두 장까지 차례로 서버에 보낸다.
// 서버로 보낸 페이지는 브라우저를 닫아도 끝까지 만들어지지만, 아직 보내지 않은 대기 항목은 새로고침하면 사라진다.
export default function useImageGenQueue({ onPageDone, onLog }) {
  const [queue, setQueue] = useState([]);
  const queueRef = useRef(queue);
  const callbacks = useRef({});
  callbacks.current = { onPageDone, onLog };

  function change(fn) {
    queueRef.current = fn(queueRef.current);
    setQueue(queueRef.current);
  }
  const patch = (key, value) => change((items) => items.map((item) => (item.key === key ? { ...item, ...value } : item)));

  async function send(item) {
    const settle = (value) => {
      // 한 번 끝난 항목은 뒤늦은 이벤트로 바꾸지 않는다.
      if (queueRef.current.some((row) => row.key === item.key && row.status === "running")) patch(item.key, { ...value, finishedAt: Date.now() });
    };
    let reason = "";
    patch(item.key, { status: "running", startedAt: Date.now(), detail: "모델 응답 대기" });
    try {
      await apiStream("/api/export/generate-missing/stream", {
        method: "POST",
        body: JSON.stringify({ ...item.request, session_id: item.sid, image_ids: [item.id], max_workers: 1 }),
      }, (event) => {
        if (event.message) callbacks.current.onLog?.(event.message);
        if (event.type === "error") reason = event.message;
        if (event.type === "log" && event.image_id) {
          patch(item.key, { detail: String(event.message || "").replace(/^\[[^\]]+\]\s*/, "").slice(0, 160) });
        }
        if (event.type === "image_status") {
          settle({ status: event.status, detail: event.detail || "" });
          if (event.status === "done") callbacks.current.onPageDone?.(item.sid, event.image_id, event.image);
        }
      });
    } catch (err) {
      reason = String(err?.message || err);
    }
    settle({ status: "failed", detail: reason || "서버 연결이 끊겨 결과를 확인하지 못했습니다" });
  }

  // 자리가 나면 다음 항목을 보낸다. 보낼 때마다 queue가 바뀌어 다시 돌므로 한 번에 하나씩이면 된다.
  useEffect(() => {
    const item = nextGenItem(queueRef.current);
    if (item) send(item);
  }, [queue]);

  // 아직 서버로 보내지 않은 항목이 있을 때만 새로고침·닫기를 한 번 막는다.
  const waiting = queue.some((item) => item.status === "queued");
  useEffect(() => {
    if (!waiting) return undefined;
    const warn = (event) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [waiting]);

  return {
    queue,
    summary: genSummary(queue),
    enqueue(items) {
      const result = enqueueGen(queueRef.current, items.map((item) => ({ ...item, key: nextKey++, status: "queued", detail: "", viewed: false })));
      change(() => result.queue);
      return result.added;
    },
    cancel: (key) => change((items) => items.filter((item) => item.key !== key || item.status !== "queued")),
    markViewed: (key) => patch(key, { viewed: true }),
    clearFinished: () => change((items) => items.filter((item) => item.status === "queued" || item.status === "running")),
  };
}
