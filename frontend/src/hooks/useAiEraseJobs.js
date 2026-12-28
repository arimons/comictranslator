import { useEffect, useRef, useState } from "react";
import { api } from "../lib.js";
import { eraseSummary, isActiveErase, mergeServerJob, requestLabel } from "../aiEraseJobs.js";

const POLL_MS = 1500;
const MAX_POLL_FAILS = 5;

// AI 지우개·효과음 다시 그리기 작업 목록. 쪽·탭을 옮겨도 계속 지켜본다. 결과 적용은 서버가 끝나는 즉시 한다.
export default function useAiEraseJobs() {
  const [items, setItems] = useState([]);
  const itemsRef = useRef(items);
  const pollFails = useRef({});

  function change(fn) {
    itemsRef.current = fn(itemsRef.current);
    setItems(itemsRef.current);
  }
  const replace = (key, fn) => change((list) => list.map((item) => (item.key === key ? fn(item) : item)));

  // 서버로 보낸다. 요청 자체가 거절되면 그대로 throw해 부른 쪽이 이유를 보여 준다.
  async function start({ sid, id, name, request }) {
    const job = await api("/api/restore/ai-erase", { method: "POST", body: JSON.stringify(request) });
    change((list) => [...list, mergeServerJob({ key: job.job_id, sid, id, name, request, label: requestLabel(request), status: "queued", viewed: false, detail: "" }, job, Date.now())]);
  }

  async function poll(key) {
    try {
      const job = await api(`/api/restore/job/${key}`);
      pollFails.current[key] = 0;
      replace(key, (item) => (isActiveErase(item) ? mergeServerJob(item, job, Date.now()) : item));
    } catch (exc) {
      // 잠깐 끊긴 것은 넘기고, 서버에 작업이 없거나(재시작) 계속 실패할 때만 멈춘다.
      pollFails.current[key] = (pollFails.current[key] || 0) + 1;
      if (exc.status !== 404 && pollFails.current[key] < MAX_POLL_FAILS) return;
      replace(key, (item) => (isActiveErase(item) ? { ...item, status: "failed", detail: "서버에서 작업을 확인하지 못했습니다. 쪽을 다시 열어 결과가 적용됐는지 확인하세요." } : item));
    }
  }

  const activeKeys = items.filter(isActiveErase).map((item) => item.key).join(",");
  useEffect(() => {
    if (!activeKeys) return undefined;
    const timer = window.setInterval(() => activeKeys.split(",").forEach(poll), POLL_MS);
    return () => window.clearInterval(timer);
  }, [activeKeys]);

  return {
    items,
    summary: eraseSummary(items),
    start,
    markViewed: (key) => replace(key, (item) => ({ ...item, viewed: true })),
    remove: (key) => change((list) => list.filter((item) => item.key !== key)),
    clearFinished: () => change((list) => list.filter(isActiveErase)),
  };
}
