import { useEffect, useState } from "react";
import useDialogFocus from "./hooks/useDialogFocus.js";
import { FONT_SCALE_PRESETS } from "./lib.js";
import { redrawFailureLines } from "./redrawFailures.js";

// 홈의 프로젝트 메뉴 "전체 다시 그리기": 편집기를 열지 않고 고른 폰트 세트·글자 크기로 그려 둔 쪽을 모두 다시 그린다.
// 진행 상태는 App이 들고 있어, 창을 닫거나 다른 프로젝트를 열어도 이어진다.
export default function ProjectRedrawDialog({ job, title, fontSets, onStart, onClose }) {
  const dialogRef = useDialogFocus(true);
  const { recent, running, total, done, result, failures = [], error } = job;
  const [fontSet, setFontSet] = useState(recent.font_set);
  const [preset, setPreset] = useState(recent.font_scale_preset);
  const drawn = recent.final_count ?? 0;
  const finished = Boolean(result);
  // 누른 시작 버튼이 비활성화되거나 사라지면 초점을 잃어 Esc가 듣지 않으므로 창으로 돌려준다.
  useEffect(() => { if (running || finished) dialogRef.current?.focus({ preventScroll: true }); }, [running, finished, dialogRef]);
  return (
    <div className="ai-erase-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div ref={dialogRef} className="ai-erase-dialog" role="dialog" aria-modal="true" aria-labelledby="project-redraw-title"
        onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
        <h2 id="project-redraw-title">전체 다시 그리기</h2>
        <p><strong>{title}</strong>의 결과 이미지({drawn}장)를 고른 설정으로 다시 그립니다. 번역은 다시 하지 않으며 AI 비용이 들지 않습니다.</p>
        <div className="image-routes">
          <div className="image-route">
            <label htmlFor="redraw-font-set">폰트 세트</label>
            <select id="redraw-font-set" value={fontSet} disabled={running || finished} onChange={(event) => setFontSet(event.target.value)}>
              {fontSets.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
            <small>{fontSets.find((item) => item.id === fontSet)?.note}</small>
          </div>
          <div className="image-route">
            <label htmlFor="redraw-font-scale">글자 크기</label>
            <select id="redraw-font-scale" value={preset} disabled={running || finished} onChange={(event) => setPreset(event.target.value)}>
              {FONT_SCALE_PRESETS.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
            <small>{FONT_SCALE_PRESETS.find((item) => item.id === preset)?.note}</small>
          </div>
        </div>
        <p>직접 고친 글과 크기·위치는 그대로 두고, AI 통번역으로 만든 쪽, 처리에서 제외한 쪽, 글자가 없는 쪽은 건너뜁니다.</p>
        <div role="status">
          {running ? <>
            <progress className="redraw-progress" value={done} max={total || 1} aria-label="다시 그리기 진행" />
            <p>{total ? `${done} / ${total}장을 다시 그렸습니다.` : "다시 그릴 쪽을 확인하고 있습니다."} 창을 닫아도 이어지지만, 브라우저 탭을 닫거나 새로고침하면 멈춥니다.</p>
          </> : null}
          {finished ? <p>{result.rendered}장을 다시 그렸습니다.{result.failed ? ` ${result.failed}장은 실패해 이전 그림이 남아 있습니다.` : ""}{result.skipped_ai ? ` AI 통번역 ${result.skipped_ai}장은 건너뛰었습니다.` : ""}{result.skipped_missing ? ` ${result.skipped_missing}장은 번역이나 글자를 지운 배경 파일이 없어 그대로 두었습니다.` : ""}</p> : null}
          {finished && failures.length ? <ul>{redrawFailureLines(failures).map((line) => <li key={line}>{line}</li>)}</ul> : null}
          {error ? <p className="ai-erase-note">{error}</p> : null}
          {!drawn ? <p className="ai-erase-note">아직 그린 결과 이미지가 없습니다.</p> : null}
        </div>
        <div className="ai-erase-actions">
          <button type="button" className={finished ? "primary" : ""} onClick={onClose}>{running ? "창 닫기" : finished ? "닫기" : "취소"}</button>
          {finished ? null : <button type="button" className="primary" disabled={running || !drawn}
            onClick={() => onStart(recent, { font_set: fontSet, preset })}>{running ? "다시 그리는 중…" : "전체 다시 그리기"}</button>}
        </div>
      </div>
    </div>
  );
}
