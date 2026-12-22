import { useEffect, useMemo, useState } from "react";
import { api } from "./lib.js";
import { matchScore, normalizeReading } from "./sfxReference.js";

// 효과음 다시 그리기 확인 창 오른쪽의 대응표(참조용). 자동으로 넣지 않고, 사용자가 고른 한국어만 입력칸에 채운다(onPick).
// 선택한 영역의 원문(query)과 맞는 읽기를 위로 올리고, 읽기·한국어·뜻으로 찾을 수 있다.
export default function SfxReferencePanel({ query = "", selectedText = "", onPick }) {
  const [entries, setEntries] = useState(null);
  const [search, setSearch] = useState("");

  useEffect(() => {
    let cancelled = false;
    api("/api/sfx/presets").then((data) => { if (!cancelled) setEntries(data.entries || []); }).catch(() => { if (!cancelled) setEntries([]); });
    return () => { cancelled = true; };
  }, []);

  const { matched, rest } = useMemo(() => {
    const list = entries || [];
    const term = search.trim();
    const termKey = normalizeReading(term);
    const filtered = term
      ? list.filter((entry) => entry.reading.includes(termKey) || entry.items.some((item) => item.text.includes(term) || item.note.includes(term)))
      : list;
    const scored = filtered.map((entry) => ({ entry, score: matchScore(entry.reading, query) }));
    return {
      matched: scored.filter((row) => row.score > 0).sort((a, b) => b.score - a.score).map((row) => row.entry),
      rest: scored.filter((row) => row.score === 0).map((row) => row.entry),
    };
  }, [entries, search, query]);

  const row = (entry, highlight) => (
    <div key={entry.reading} className={`sfx-ref-row${highlight ? " matched" : ""}`}>
      <span className="sfx-ref-reading">{entry.reading}</span>
      <span className="sfx-ref-items">
        {entry.items.map((item) => (
          <button type="button" key={item.text} className={`sfx-ref-chip${selectedText === item.text ? " active" : ""}`}
            title={`${item.note} · 누르면 그릴 한국어에 채웁니다`} onClick={() => onPick?.(item)}>
            {item.text}<small>{item.note}</small>
          </button>
        ))}
      </span>
    </div>
  );

  const shownQuery = String(query || "").trim().slice(0, 30);
  return (
    <section className="sfx-ref" aria-label="효과음 대응표">
      <div className="sfx-ref-head">
        <strong>효과음 대응표</strong>
        <small>참조용 · 누르면 입력칸에 채움</small>
      </div>
      <input type="search" className="sfx-ref-search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="읽기·한국어·뜻으로 찾기 (예: ギン, 쾅, 금속)" />
      {entries == null ? <p className="hint">불러오는 중…</p> : null}
      {shownQuery ? <p className="hint">원문 「{shownQuery}」{matched.length ? "과 맞는 항목을 위에 올렸습니다." : "과 맞는 항목이 없습니다. 검색하거나 직접 입력하세요."}</p> : null}
      <div className="sfx-ref-list">
        {matched.map((entry) => row(entry, true))}
        {rest.map((entry) => row(entry, false))}
        {entries && !matched.length && !rest.length ? <p className="hint">찾는 항목이 없습니다.</p> : null}
      </div>
    </section>
  );
}
