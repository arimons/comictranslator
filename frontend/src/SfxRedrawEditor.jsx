import { useEffect, useRef, useState } from "react";
import { api } from "./lib.js";
import AreaPicker from "./AreaPicker.jsx";
import SfxReferencePanel from "./SfxReferencePanel.jsx";
import { MAX_SFX_AREAS, newSfxArea, patchArea } from "./sfxAreas.js";

// 효과음 다시 그리기 창의 본문: 왼쪽은 원본 쪽(드래그로 위치 지정), 오른쪽은 지정한 곳마다 '잘라낸 그림 → 그릴 한국어' 한 줄.
// onFinal이면 원본 대신 AI 통번역 이미지(최종 출력) 위에서 지정한다. children은 목록 아래에 두는 경로·시간·비용 안내다.
export default function SfxRedrawEditor({ sessionId, page, ocrModel, onFinal, areas, setAreas, children }) {
  const imageUrl = onFinal ? page.final_url : page.input_url;
  const [selectedId, setSelectedId] = useState(null);
  const [natural, setNatural] = useState(null);
  // 의성어 제안: 효과음 id별 { loading } | { candidates, meaning } | { error }
  const [suggests, setSuggests] = useState({});
  const inputRefs = useRef({});
  const selected = areas.find((area) => area.id === selectedId) || areas[areas.length - 1] || null;
  const update = (id, changes) => setAreas((current) => patchArea(current, id, changes));

  // 새로 그리거나 그림에서 고르면 바로 한국어를 칠 수 있게 그 칸으로 커서를 옮긴다.
  const [focusId, setFocusId] = useState(null);
  useEffect(() => {
    if (!focusId) return;
    inputRefs.current[focusId]?.focus();
    setFocusId(null);
  }, [focusId]);
  const select = (id) => { setSelectedId(id); setFocusId(id); };

  function add(rect) {
    const area = newSfxArea(crypto.randomUUID?.() || `sfx-${Date.now()}-${Math.random()}`, rect);
    setAreas((current) => [...current, area]);
    select(area.id);
  }

  async function askSuggest(area) {
    const put = (value) => setSuggests((current) => ({ ...current, [area.id]: value }));
    put({ loading: true });
    try {
      const result = await api("/api/restore/ai-erase/sfx-suggest", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: page.id, rects: [area.rect], target: onFinal ? "final" : "original", original: area.original.trim() || null, ocr_model: ocrModel || null }) });
      put(result);
      // 요청하는 동안 사용자가 적은 원문은 덮지 않는다
      if (result.reading) setAreas((current) => current.map((item) => (item.id === area.id && !item.original.trim() ? { ...item, original: result.reading } : item)));
    } catch (exc) {
      put({ error: String(exc.message || exc) });
    }
  }

  const pick = (area, item) => update(area.id, { korean: item.text, ...(item.layout ? { layout: item.layout } : {}) });

  return (
    <>
      <AreaPicker imageUrl={imageUrl} areas={areas} selectedId={selected?.id} maxCount={MAX_SFX_AREAS}
        onAdd={add} onSelect={select} onRemove={(id) => setAreas((current) => current.filter((area) => area.id !== id))} onNatural={setNatural} />
      <div className="sfx-redraw-side">
        {areas.length ? (
          <ol className="sfx-pair-list">
            {areas.map((area, index) => {
              const suggest = suggests[area.id];
              return (
                <li key={area.id} className={`sfx-pair${area.id === selected?.id ? " selected" : ""}`} onFocus={() => setSelectedId(area.id)}>
                  <button type="button" className="sfx-pair-crop" onClick={() => select(area.id)} aria-label={`${index + 1}번 효과음 고르기`}>
                    {natural ? <svg viewBox={area.rect.join(" ")} aria-hidden="true"><image href={imageUrl} width={natural.w} height={natural.h} /></svg> : null}
                    <span>{index + 1}</span>
                  </button>
                  <div className="sfx-pair-fields">
                    <div className="sfx-pair-main">
                      <input type="text" ref={(node) => { inputRefs.current[area.id] = node; }} value={area.korean} aria-label={`${index + 1}번 자리에 그릴 한국어`}
                        onChange={(event) => update(area.id, { korean: event.target.value })} placeholder="그릴 한국어 (예: 콰앙)" />
                      <button type="button" className="icon-button" aria-label={`${index + 1}번 빼기`} onClick={() => setAreas((current) => current.filter((item) => item.id !== area.id))}>×</button>
                    </div>
                    <div className="ai-erase-chips">
                      <button type="button" onClick={() => askSuggest(area)} disabled={suggest?.loading} title="이 효과음과 둘레 장면을 번역 모델에 보내 한국어 의성어를 추천받습니다(1센트 미만, 5초 안팎)">{suggest?.loading ? "장면 보는 중…" : "추천 받기"}</button>
                      {(suggest?.candidates || []).map((item) => (
                        <button type="button" key={item.text} className={area.korean === item.text ? "chip active" : "chip"} title={[item.note, item.layout].filter(Boolean).join(" · ")} onClick={() => pick(area, item)}>{item.text}</button>
                      ))}
                    </div>
                    {suggest?.meaning ? <small className="sfx-pair-note">{[suggest.reading, suggest.meaning].filter(Boolean).join(" · ")}</small> : null}
                    {suggest?.error ? <div className="restore-error">추천 실패: {suggest.error}</div> : null}
                    <details className="sfx-pair-more">
                      <summary>원문·배치 지시{area.original.trim() || area.layout.trim() ? ` · ${[area.original.trim(), area.layout.trim()].filter(Boolean).join(" / ")}` : ""}</summary>
                      <input type="text" value={area.original} aria-label={`${index + 1}번 일본어 원문`} onChange={(event) => update(area.id, { original: event.target.value })} placeholder="일본어 원문 (예: ギン)" />
                      <input type="text" value={area.layout} aria-label={`${index + 1}번 배치 지시`} onChange={(event) => update(area.id, { layout: event.target.value })} placeholder="배치 지시 (예: 받침 ㅇ을 아래로 떨어뜨려)" />
                    </details>
                  </div>
                </li>
              );
            })}
          </ol>
        ) : (
          <div className="sfx-pair-empty">
            <strong>{onFinal ? "고칠 곳을 드래그하세요" : "그림에서 효과음을 드래그하세요"}</strong>
            <span>감싼 곳이 여기에 나타나고, 옆 칸에 그 자리에 그릴 한국어를 적습니다.</span>
            {onFinal ? <span>감싼 사각형 안쪽만 바뀝니다. 옆 글자가 걸리지 않게 좁게 감싸세요.</span> : null}
            <span>「ド」와 「オ」처럼 떨어진 글자는 따로 감싸고 「두」, 「웅」으로 나눠 적으세요.</span>
          </div>
        )}
        {areas.length ? (
          <details className="sfx-ref-fold">
            <summary>대응표에서 찾기 · {areas.indexOf(selected) + 1}번에 넣기</summary>
            <SfxReferencePanel query={selected.original} selectedText={selected.korean} onPick={(item) => pick(selected, item)} />
          </details>
        ) : null}
        {children}
      </div>
    </>
  );
}
