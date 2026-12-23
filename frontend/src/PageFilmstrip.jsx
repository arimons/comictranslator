import { useEffect, useMemo, useRef, useState } from "react";
import { isImageGenerationFallback } from "./ocrStatus.js";

const FILTERS = [
  ["all", "전체"],
  ["unanalyzed", "분석 전"],
  ["ready", "번역 대기"],
  ["done", "완료"],
  ["failed", "실패"],
  ["ask", "질문"],
  ["excluded", "제외"],
];

function pageBadge(img, state, hasAsk, manualReviewed) {
  if (img.processing_excluded) return { cls: "excluded", label: "제외" };
  if (state === "failed") return { cls: "failed", label: "실패" };
  if (state === "running" || state === "queued") return { cls: "running", label: state === "running" ? "진행" : "대기" };
  if (hasAsk) return { cls: "ask", label: "질문" };
  if (isImageGenerationFallback(img) && img.final_url) return { cls: "ai", label: "AI" };
  if (manualReviewed) return { cls: "reviewed", label: "검토✓" };
  if (img.final_url) return { cls: "done", label: "완료" };
  if (img.indexed_sheet_url) return { cls: "ready", label: "번역전" };
  return { cls: "unanalyzed", label: "분석전" };
}

export default function PageFilmstrip({
  images,
  selectedId,
  ocrStateForImage,
  askPageIds,
  manualReviewedIds,
  onSelect,
  onClose,
}) {
  const [filter, setFilter] = useState("all");
  const activeRef = useRef(null);

  const items = useMemo(() => images.map((img, index) => {
    const state = ocrStateForImage(img);
    const hasAsk = Boolean(askPageIds?.has(img.id));
    const manualReviewed = Boolean(manualReviewedIds?.has(img.id) || img.manual_reviewed);
    return {
      img,
      index,
      state,
      hasAsk,
      manualReviewed,
      badge: pageBadge(img, state, hasAsk, manualReviewed),
    };
  }), [images, ocrStateForImage, askPageIds, manualReviewedIds]);

  const counts = useMemo(() => {
    const c = { all: items.length, unanalyzed: 0, ready: 0, done: 0, failed: 0, ask: 0, excluded: 0 };
    items.forEach(({ img, state, hasAsk }) => {
      if (img.processing_excluded) { c.excluded += 1; return; }
      if (state === "failed") c.failed += 1;
      if (hasAsk) c.ask += 1;
      if (img.final_url) c.done += 1;
      else if (img.indexed_sheet_url) c.ready += 1;
      else c.unanalyzed += 1;
    });
    return c;
  }, [items]);

  const visible = useMemo(() => items.filter(({ img, state, hasAsk }) => {
    if (filter === "all") return true;
    if (filter === "excluded") return Boolean(img.processing_excluded);
    if (img.processing_excluded) return false;
    if (filter === "failed") return state === "failed";
    if (filter === "ask") return hasAsk;
    if (filter === "done") return Boolean(img.final_url);
    if (filter === "ready") return Boolean(img.indexed_sheet_url) && !img.final_url;
    if (filter === "unanalyzed") return !img.indexed_sheet_url && !img.final_url;
    return true;
  }), [items, filter]);

  useEffect(() => {
    activeRef.current?.scrollIntoView({ behavior: "smooth", inline: "nearest", block: "nearest" });
  }, [selectedId, filter]);

  return (
    <section className="page-filmstrip" aria-label="페이지 썸네일 필름스트립">
      <div className="filmstrip-bar">
        <div className="filmstrip-filters" role="group" aria-label="페이지 상태 필터">
          {FILTERS.map(([id, label]) => {
            const count = counts[id] || 0;
            if (id !== "all" && count === 0 && filter !== id) return null;
            return (
              <button
                key={id}
                type="button"
                className={`filmstrip-filter${filter === id ? " active" : ""}${id === "failed" && count ? " has-warn" : ""}${id === "ask" && count ? " has-ask" : ""}`}
                onClick={() => setFilter(id)}
              >
                {label} <span>{count}</span>
              </button>
            );
          })}
        </div>
        <button type="button" className="icon-button filmstrip-close" onClick={onClose} aria-label="페이지 필름스트립 닫기" title="필름스트립 접기">×</button>
      </div>
      <div className="filmstrip-track" role="listbox" aria-label="페이지 목록">
        {visible.length ? visible.map(({ img, index, badge }) => {
          const active = img.id === selectedId;
          return (
            <button
              key={img.id}
              ref={active ? activeRef : null}
              type="button"
              role="option"
              aria-selected={active}
              className={`filmstrip-item${active ? " active" : ""}${img.processing_excluded ? " excluded" : ""}`}
              onClick={() => onSelect(img)}
              title={`${index + 1}. ${img.name || img.id} · ${badge.label}`}
            >
              <div className="filmstrip-thumb">
                {img.input_url ? <img src={img.input_url} alt="" loading="lazy" /> : <div className="filmstrip-thumb-empty" />}
                <span className="filmstrip-num">{index + 1}</span>
                <span className={`filmstrip-badge ${badge.cls}`}>{badge.label}</span>
              </div>
              <span className="filmstrip-name">{img.name || img.id}</span>
            </button>
          );
        }) : <div className="filmstrip-empty">조건에 맞는 페이지가 없습니다.</div>}
      </div>
    </section>
  );
}
