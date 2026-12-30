import { useEffect, useRef, useState } from "react";
import useDialogFocus from "./hooks/useDialogFocus.js";
import { apiStream, FONT_SCALE_PRESETS, FONT_STYLES } from "./lib.js";

const KIND_TEXT = {
  gothic: ["가는 고딕", "획이 가는 고딕입니다. 메신저나 화면 속 글에 많습니다."],
  gothic_medium: ["중간 굵기 고딕", "대사보다 조금 굵어 보이는 고딕입니다. 네모칸 독백이나 설명에 많습니다."],
  antique: ["대사체(앤틱)", "일본 만화의 말풍선 대사에 흔히 쓰는 글씨입니다."],
  mincho: ["명조", "가로획이 가는 글씨입니다. 말풍선 안의 속마음이나 회상, 인용에 많습니다."],
  heavy: ["굵은 글씨", "강조하거나 외치는 글입니다."],
  unknown: ["판정 못 함", "너무 짧거나 손글씨·장식 글씨라 확실하지 않은 글입니다."],
};
// 서버 source_font_match.py의 STYLE_CHOICES와 같다.
const STYLE_CHOICES = ["normal", "medium", "bold", "impact", "serif_bold", "gungseo", "handwritten"];

// 원본 서체를 종류별로 묶어 보여 주고, 묶음마다 한글 글꼴을 정하고, 원본 크기에 곱할 배율을 골라 프로젝트 전체에 적용한다.
export default function SourceFontDialog({ sessionId, projectPt, preset, onApply, onClose }) {
  const dialogRef = useDialogFocus(true);
  const [progress, setProgress] = useState({ done: 0, total: 0 });
  const [result, setResult] = useState(null);
  const [styles, setStyles] = useState({});
  const [sizes, setSizes] = useState(true);
  // "project"는 이미 정한 대표 글자 크기를 그대로 쓴다.
  const [scale, setScale] = useState(projectPt ? "project" : preset);
  const [error, setError] = useState("");
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    let complete = false;
    apiStream(`/api/session/${encodeURIComponent(sessionId)}/source-fonts`, { method: "POST" }, (event) => {
      if (!aliveRef.current) return;
      if (event.type === "start") setProgress({ done: 0, total: event.total });
      if (event.type === "progress") setProgress({ done: event.done, total: event.total });
      if (event.type === "complete") { complete = true; setStyles(event.styles); setSizes(event.sizes); setResult(event); }
    })
      .then(() => { if (aliveRef.current && !complete) setError("서버 연결이 끊겨 끝까지 읽지 못했습니다. 창을 다시 여세요."); })
      .catch((reason) => { if (aliveRef.current) setError(reason?.message || String(reason)); });
    return () => { aliveRef.current = false; };
  }, [sessionId]);

  const bodyPt = result?.body_pt || 0;
  function apply() {
    const sizing = !bodyPt ? {} : !sizes ? { source_sizes: false }
      : { source_sizes: true, ...(scale === "project" ? {} : { preset: scale, body_font_pt: 0 }) };
    onApply({ source_fonts: styles, ...sizing });
  }

  const groups = (result?.groups || []).filter((group) => group.count);
  return (
    <div className="ai-erase-backdrop font-candidates-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div ref={dialogRef} className="ai-erase-dialog wide font-candidates" role="dialog" aria-modal="true" aria-labelledby="source-font-title"
        onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
        <h2 id="source-font-title">원본 글꼴 맞추기</h2>
        <p>원본 글자의 서체와 굵기를 종류별로 묶었습니다. 종류마다 한글 글꼴을 정하면 프로젝트 전체에 적용합니다. 직접 고른 글꼴과 크기는 바뀌지 않으며 AI 비용이 들지 않습니다.</p>
        <div role="status">
          {!result && !error ? <>
            <progress className="redraw-progress" value={progress.done} max={progress.total || 1} aria-label="원본 서체 읽기 진행" />
            <p>{progress.total ? `${progress.done} / ${progress.total}쪽의 원본 서체를 읽었습니다.` : "번역한 쪽을 확인하고 있습니다."}</p>
          </> : null}
          {error ? <p className="ai-erase-note">{error}</p> : null}
          {result?.failed ? <p className="ai-erase-note">{result.failed}쪽은 서체를 읽지 못해 기존 글꼴로 둡니다.</p> : null}
          {result && !groups.length ? <p className="ai-erase-note">번역한 글이 없습니다.</p> : null}
        </div>
        {groups.length && bodyPt ? (
          <section className="source-font-size">
            <label><input type="checkbox" checked={sizes} onChange={(event) => setSizes(event.target.checked)} /> 글자 크기도 원본에 맞추기</label>
            <select aria-label="원본 크기에 곱할 배율" value={scale} disabled={!sizes} onChange={(event) => setScale(event.target.value)}>
              {projectPt ? <option value="project">대표 글자 크기 {projectPt}pt (원본의 {(projectPt / bodyPt).toFixed(2)}배)</option> : null}
              {FONT_SCALE_PRESETS.map((item) => <option key={item.id} value={item.id}>{item.label}{item.scale ? ` ${Math.round(bodyPt * item.scale)}pt (원본의 ${item.scale}배)` : ""}</option>)}
            </select>
            <p>원본의 보통 대사는 {Math.round(bodyPt)}pt입니다. 보통 대사는 고른 크기로 맞추고, 큰 외침은 원본 비율만큼 키웁니다.</p>
          </section>
        ) : null}
        {groups.map(({ kind, count, samples }) => (
          <section key={kind} className="source-font-group">
            <div>
              <h3>{KIND_TEXT[kind][0]} <small>{count}개</small></h3>
              <p>{KIND_TEXT[kind][1]}</p>
              <select aria-label={`${KIND_TEXT[kind][0]}에 쓸 글꼴`} value={styles[kind]} onChange={(event) => setStyles({ ...styles, [kind]: event.target.value })}>
                {kind === "unknown" ? <option value="auto">기존 자동 판정</option> : null}
                {STYLE_CHOICES.map((id) => <option key={id} value={id}>{id === "medium" ? "Medium (Normal에 B)" : FONT_STYLES.find((item) => item[0] === id)[2]}</option>)}
              </select>
            </div>
            <div className="source-font-samples">
              {samples.map((item, index) => <img key={index} src={item.image} alt={`${item.image_id}쪽 원본`} title={`${item.image_id}쪽`} />)}
            </div>
          </section>
        ))}
        <div className="ai-erase-actions">
          <button type="button" onClick={onClose}>닫기</button>
          <button type="button" className="primary" disabled={!groups.length} onClick={apply}>적용하고 전체 다시 그리기</button>
        </div>
      </div>
    </div>
  );
}
