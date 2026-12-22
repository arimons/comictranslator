import { useEffect, useMemo, useState } from "react";
import { api } from "./lib.js";
import { matchScore, normalizeReading } from "./sfxReference.js";

// 오른쪽 패널의 효과음 대응표(참조용). 번역이나 다시 그리기에 자동으로 넣지 않고, 어떤 의성어로 바꿀지 고민할 때 본다.
// 선택한 영역의 원문(query)과 맞는 항목을 위로 올리고, 한국어를 누르면 클립보드에 복사한다.
const OPEN_KEY = "sfx-reference-open";

function readOpen() {
  try { return window.localStorage.getItem(OPEN_KEY) !== "0"; } catch { return true; }
}

export default function SfxReferencePanel({ query = "", setStatus }) {
  const [entries, setEntries] = useState(null);
  const [open, setOpenState] = useState(readOpen);
  const [search, setSearch] = useState("");
  const setOpen = (value) => { setOpenState(value); try { window.localStorage.setItem(OPEN_KEY, value ? "1" : "0"); } catch { /* 이번 화면에서만 유지 */ } };

  useEffect(() => {
    if (!open || entries) return undefined;
    let cancelled = false;
    api("/api/sfx/presets").then((data) => { if (!cancelled) setEntries(data.entries || []); }).catch(() => { if (!cancelled) setEntries([]); });
    return () => { cancelled = true; };
  }, [open, entries]);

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

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      setStatus?.(`「${text}」를 복사했습니다.`);
    } catch {
      setStatus?.(`복사하지 못했습니다. 「${text}」를 직접 입력하세요.`);
    }
  }

  const row = (entry, highlight) => (
    <div key={entry.reading} className={`sfx-ref-row${highlight ? " matched" : ""}`}>
      <span className="sfx-ref-reading">{entry.reading}</span>
      <span className="sfx-ref-items">
        {entry.items.map((item) => (
          <button type="button" key={item.text} className="sfx-ref-chip" title={`${item.note} · 누르면 복사`} onClick={() => copy(item.text)}>
            {item.text}<small>{item.note}</small>
          </button>
        ))}
      </span>
    </div>
  );

  const shownQuery = String(query || "").trim().slice(0, 30);
  return (
    <section className="section compact-section sfx-ref" aria-label="효과음 대응표">
      <button type="button" className="sfx-ref-head" onClick={() => setOpen(!open)} aria-expanded={open}>
        <strong>효과음 대응표</strong>
        <small>참조용 · 자동 적용 안 함</small>
        <span aria-hidden="true">{open ? "▾" : "▸"}</span>
      </button>
      {open ? (
        <>
          <input type="search" className="sfx-ref-search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="일본어 읽기·한국어·뜻으로 찾기 (예: ギン, 쾅, 금속)" />
          {entries == null ? <p className="hint">불러오는 중…</p> : null}
          {shownQuery ? (
            <p className="hint">선택 영역 원문 「{shownQuery}」{matched.length ? "과 맞는 항목을 위에 올렸습니다." : "과 맞는 항목이 없습니다."}</p>
          ) : null}
          <div className="sfx-ref-list">
            {matched.map((entry) => row(entry, true))}
            {rest.map((entry) => row(entry, false))}
            {entries && !matched.length && !rest.length ? <p className="hint">찾는 항목이 없습니다.</p> : null}
          </div>
        </>
      ) : null}
    </section>
  );
}
