import { useEffect, useRef, useState } from "react";
import { api } from "./lib.js";
import SfxReferencePanel from "./SfxReferencePanel.jsx";
import AreaPicker from "./AreaPicker.jsx";
import EraseRegionPicker from "./EraseRegionPicker.jsx";
import { routeInfo, routeOptions, routeWarning } from "./imageRoutes.js";

// 분석 탭: LaMa·Telea 지우기 결과가 아쉬운 곳을 이미지 편집 모델로 다시 지운다.
// 영역(R)을 선택해 두었으면 그 영역 둘레만 보내 그 영역만 지우고(영역 모드), 아니면 페이지 전체를 보낸다.
// 결과는 끝나는 즉시 서버가 배경 복원 패치로 적용한다(영역·OCR은 그대로). 되돌리기로 기본 지우기 결과로 돌아간다.
const AI_ERASE_ENGINE = "ai-erase";

// 적용된 AI 지움 패치만 고르고 어느 쪽 것인지 표시해 둔다(쪽을 옮길 때 이전 쪽 목록을 바로 버리는 데 쓴다).
function tagPatches(patches, pageKey) {
  return (patches || []).filter((p) => p.engine === AI_ERASE_ENGINE).map((p) => ({ ...p, _pageKey: pageKey }));
}

function patchLabel(patch) {
  if (Array.isArray(patch.region_ids) && patch.region_ids.length > 1) return `영역 ${patch.region_ids.map((id) => `R${id}`).join("·")}`;
  if (patch.mode === "redraw") return `${patch.scope === "area" ? `지정 영역 ${patch.area_rects?.length || 1}곳` : `영역 R${patch.region_id}`} · 효과음 다시 그림${patch.redraw_text ? ` "${patch.redraw_text}"` : ""}`;
  if (patch.region_id != null) return `영역 R${patch.region_id}`;
  if (patch.scope === "regions") return patch.sfx_count > 0 ? `쪽 전체 · 대화 영역 + 효과음 ${patch.sfx_count}개` : "쪽 전체 · 대화 영역만";
  return "쪽 전체 · 모든 글자";
}

// 적용 목록 카드를 접어 둔 상태. 쪽을 옮겨도 유지되도록 브라우저에 한 번만 저장한다(쪽·프로젝트와 무관한 화면 환경설정).
const COLLAPSED_KEY = "ai-erase-card-collapsed";

function readCollapsed() {
  try { return window.localStorage.getItem(COLLAPSED_KEY) === "1"; } catch { return false; }
}

function writeCollapsed(value) {
  try { window.localStorage.setItem(COLLAPSED_KEY, value ? "1" : "0"); } catch { /* 저장소를 못 쓰면 이번 화면에서만 유지 */ }
}

function fmtUsage(meta) {
  const usage = meta?.usage || {};
  const sec = meta?.timing?.total_sec;
  const cost = usage.estimated_cost_usd;
  return [sec != null ? `${Number(sec).toFixed(0)}초` : null, cost != null ? `약 $${Number(cost).toFixed(3)}` : null].filter(Boolean).join(" · ");
}

export default function AiErasePanel({ sessionId, page, region, pageRegions = [], disabled, onCandidate, onApplied, onPatches, onSfxFound, setStatus, ocrModel, imageCatalog, imageRoutes, confirmOpen, confirmMode = "erase", onConfirmClose, onRequestConfirm }) {
  const [job, setJob] = useState(null);
  const [applied, setApplied] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // 카드의 X로 접어 둔 상태. 쪽을 옮겨도 접힌 채 두고 작은 칩으로 다시 펼칠 수 있다. 작업 중·후보 준비·오류일 때는 접어 두었어도 카드가 보인다.
  const [collapsed, setCollapsedState] = useState(readCollapsed);
  const setCollapsed = (value) => { setCollapsedState(value); writeCollapsed(value); };
  // 쪽 전체 모드에서 지울 범위: regions_sfx=대화 영역 + 효과음 찾기(효과음 위치도 함께 찾아 지우고 영역 후보로 추가),
  // regions=영역(R) 안의 글자만(효과음 등은 원본 유지), page=쪽 전체 글자
  const [scope, setScope] = useState("regions_sfx");
  // 영역 모드에서 함께 지울 영역(R 번호). 고른 영역들을 모두 감싸는 크롭 하나로 한 번에 보낸다.
  const [extraIds, setExtraIds] = useState([]);
  // 영역 모드의 작업: erase=글자 지우기, redraw=효과음을 한국어로 다시 그리기. 그릴 글은 비우면 번역문을 쓴다.
  const [mode, setMode] = useState("erase");
  const [redrawText, setRedrawText] = useState("");
  const [redrawLayout, setRedrawLayout] = useState("");
  // 의성어 제안: 모델이 장면을 보고 고른 후보(배치 지시 포함). 대응표 후보는 비용 추정 응답(estimate.presets)으로 바로 온다.
  const [suggest, setSuggest] = useState(null);
  // 다시 그리기 위치: 쪽 위에 직접 그린 사각형들({ rect: [x, y, w, h], text?: 효과음 찾기가 읽은 글 }). 효과음은 영역 R로 잘 잡히지 않는다.
  const [areas, setAreas] = useState([]);
  const [origText, setOrigText] = useState("");
  const [locating, setLocating] = useState(false);
  // 이번 한 번만 다른 경로로 보낼 때 고른다. 빈 값은 프로젝트 설정이고, 창을 열 때마다 되돌아간다.
  const [engine, setEngine] = useState("");
  useEffect(() => { setExtraIds([]); setMode("erase"); setRedrawText(""); setRedrawLayout(""); setSuggest(null); setAreas([]); setOrigText(""); }, [region?.id, page?.id]);
  // 확인 창은 연 곳에 맞는 작업으로 시작한다(지우기 줄의 AI=지우기, 효과음 줄·AI 도구=다시 그리기). 창 안에서 바꿀 수 있다.
  // 영역을 골라 둔 채 다시 그리기로 열면 그 영역 사각형을 첫 지정으로 넣어 둔다(지우고 다시 그릴 수 있다).
  useEffect(() => {
    if (!confirmOpen) return;
    const next = confirmMode === "redraw" ? "redraw" : "erase";
    setMode(next);
    setEngine("");
    if (next === "redraw" && region?.rect) setAreas((current) => (current.length ? current : [{ rect: region.rect.map(Math.round) }]));
  }, [confirmOpen, confirmMode]);
  const redrawing = mode === "redraw";
  const imageJob = redrawing ? "redraw" : "erase";
  const pickedRoutes = engine ? { [imageJob]: engine } : imageRoutes;
  const pickedRoute = routeInfo(imageCatalog, pickedRoutes, imageJob);
  const pickedModel = pickedRoute?.model || "";
  const areaKey = areas.map((a) => a.rect.join(",")).join("|");
  const pageKey = page ? `${sessionId}:${page.id}` : "";

  // 적용된 AI 지움 목록을 화면의 영역 정보 패널이 볼 수 있게 알린다(영역 옵션의 "AI" 선택 상태 표시용).
  useEffect(() => { onPatches?.(applied); }, [applied]);

  // 페이지가 바뀌면 후보를 비우고, 이미 적용된 AI 지움 패치가 있는지 확인한다.
  useEffect(() => {
    setJob(null);
    setError("");
    onCandidate?.(null);
    // 다른 쪽의 적용 목록이 새 쪽 화면에 잠깐 표시되지 않도록 먼저 비운다.
    if (applied.some((p) => p._pageKey !== pageKey)) setApplied([]);
    if (!sessionId || !page?.id || !page.restore_patch_count) {
      setApplied([]);
      return undefined;
    }
    let cancelled = false;
    api(`/api/restore/info?session_id=${encodeURIComponent(sessionId)}&image_id=${encodeURIComponent(page.id)}`)
      .then((info) => { if (!cancelled) setApplied(tagPatches(info.patches, pageKey)); })
      .catch(() => { if (!cancelled) setApplied([]); });
    return () => { cancelled = true; };
  }, [pageKey, page?.restore_patch_count]);

  // 진행 중인 작업 상태를 가져온다. 화면은 멈추지 않는다.
  const running = job && (job.status === "queued" || job.status === "running");
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(async () => {
      try {
        const next = await api(`/api/restore/job/${job.job_id}`);
        setJob(next);
        if (next.status === "done") {
          // 서버가 끝나는 즉시 적용까지 한다(쪽·탭을 옮겨도 결과가 버려지지 않게). 화면은 적용 결과만 반영한다.
          if (next.applied) {
            setJob(null);
            onCandidate?.(null);
            finishApplied(next, next.applied);
          } else {
            // 예전 서버(자동 적용 전)와의 호환: 후보로 띄우고 적용 버튼을 보인다.
            onCandidate?.(next.result?.crop_after_url || null, next.meta?.context_rect ? { rect: next.meta.context_rect, regionId: next.meta?.region_id ?? null } : null);
            setStatus?.(`AI 글자 지우기 후보가 준비됐습니다 (${fmtUsage(next.meta)}). 미리보기에서 확인 후 적용하세요.`);
          }
        } else if (next.status === "error") {
          setError(next.error || "실패했습니다");
        }
      } catch (exc) {
        setError(String(exc.message || exc));
      }
    }, 1500);
    return () => clearInterval(timer);
  }, [job?.job_id, running]);

  async function start() {
    setError("");
    try {
      const regionId = region?.id ?? null;
      const extra = regionId != null && !redrawing ? extraIds.filter((id) => id !== regionId) : [];
      // 다시 그리기는 직접 그린 사각형으로 보낸다. 영역 번호는 원문·번역문을 가져오는 데만 쓴다.
      const body = redrawing
        ? { session_id: sessionId, image_id: page.id, ocr_model: ocrModel || null, region_id: regionId, mode: "redraw", rects: areas.map((a) => a.rect), redraw_original: origText.trim() || null, redraw_text: redrawText.trim() || null, redraw_layout: redrawLayout.trim() || null, engine: engine || null }
        : { session_id: sessionId, image_id: page.id, ocr_model: ocrModel || null, region_id: regionId, extra_region_ids: extra, scope: regionId == null ? (scope === "regions_sfx" ? "regions" : scope) : "page", include_sfx: regionId == null && scope === "regions_sfx", mode: "erase", engine: engine || null };
      const started = await api("/api/restore/ai-erase", { method: "POST", body: JSON.stringify(body) });
      setJob(started);
      onCandidate?.(null);
      const ids = [regionId, ...extra].map((id) => `R${id}`).join("·");
      setStatus?.(redrawing ? `지정한 ${areas.length}곳의 효과음을 한국어로 다시 그립니다. 30초 안팎 걸립니다.` : regionId != null ? `${ids} 영역을 AI로 지웁니다. 20초 안팎 걸립니다.` : "AI 글자 지우기를 시작했습니다. 20초 안팎 걸립니다.");
    } catch (exc) {
      setError(String(exc.message || exc));
    }
  }

  // 적용이 끝난 AI 지움을 화면에 반영하고 알린다. 자동 적용(작업 완료)과 예전 적용 버튼이 함께 쓴다.
  function finishApplied(doneJob, info) {
    setApplied(tagPatches(info.patches, pageKey));
    const target = doneJob.meta?.mode === "redraw" ? `${doneJob.meta.scope === "area" ? "지정한 곳의" : `R${doneJob.meta.region_id}`} 효과음을 한국어로 다시 그려` : doneJob.meta?.region_id != null ? `R${doneJob.meta.region_id} 영역의 AI 지움을` : "AI로 지운 배경을";
    const redrawNote = doneJob.meta?.mode === "redraw" ? " 그 자리에 번역 글자가 겹쳐 보이면 글자 입히기에서 해당 영역의 글을 비우세요." : "";
    const rerenderNote = {
      rendered: "마스크와 최종 출력에 바로 반영했습니다.",
      kept_ai_translation: "마스크에 반영했습니다. 최종 출력은 AI 통번역 결과라 그대로 두었습니다.",
      no_final: "마스크에 반영했습니다. 아직 번역 전이라 최종 출력은 번역할 때 함께 만들어집니다.",
      failed: "마스크에는 반영했지만 최종 출력을 다시 그리지 못했습니다. 글자 입히기에서 다시 렌더하세요.",
    }[info.final_rerender] || "마스크에 반영했습니다.";
    const sfxNote = doneJob.meta?.sfx_error ? ` 효과음 찾기는 실패했습니다(${doneJob.meta.sfx_error}).` : doneJob.meta?.sfx_count ? ` 효과음 ${doneJob.meta.sfx_count}개를 찾아 함께 지웠습니다.` : "";
    setStatus?.(`${target} 적용했습니다 (${fmtUsage(doneJob.meta)}). ${rerenderNote}${sfxNote}${redrawNote} 비교 미리보기에서 결과를 확인하세요. 부족하면 다시 시도할 수 있습니다.`);
    // 결과를 바로 확인하도록 비교 미리보기에 띄울 내용을 함께 넘긴다.
    onApplied?.({ patchId: doneJob.job_id, label: patchLabel(doneJob.meta || {}), usage: fmtUsage(doneJob.meta), note: rerenderNote });
    // 함께 찾은 효과음은 텍스트 기반 영역 후보로 가이드에 추가한다(변경사항 적용을 눌러야 영역이 만들어진다).
    if (doneJob.meta?.sfx_items?.length) onSfxFound?.(doneJob.meta.sfx_items);
  }

  async function apply() {
    if (!job || job.status !== "done") return;
    setBusy(true);
    try {
      let info = await api("/api/restore/accept", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: page.id, job_id: job.job_id }) });
      // 쪽 전체 패치는 하나만 둔다. 쪽 전체 결과를 적용할 때만 이전 쪽 전체 패치를 교체한다.
      // 영역 패치는 서버가 같은 영역 것만 교체하므로 다른 영역·쪽 전체 패치는 건드리지 않는다.
      if (job.meta?.region_id == null && job.meta?.scope !== "area") {
        for (const old of (info.patches || []).filter((p) => p.engine === AI_ERASE_ENGINE && p.id !== job.job_id && p.region_id == null && p.scope !== "area")) {
          info = await api("/api/restore/patch/remove", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: page.id, patch_id: old.id }) });
        }
      }
      setJob(null);
      onCandidate?.(null);
      finishApplied(job, info);
    } catch (exc) {
      setError(String(exc.message || exc));
    } finally {
      setBusy(false);
    }
  }

  function discard() {
    setJob(null);
    onCandidate?.(null);
    setStatus?.("AI 지움 후보를 버렸습니다.");
  }

  async function remove(patchId) {
    setBusy(true);
    try {
      const info = await api("/api/restore/patch/remove", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: page.id, patch_id: patchId }) });
      setApplied(tagPatches(info.patches, pageKey));
      setStatus?.("AI 지움을 되돌렸습니다. 기본 지우기 결과로 돌아갑니다.");
      onApplied?.();
    } catch (exc) {
      setError(String(exc.message || exc));
    } finally {
      setBusy(false);
    }
  }

  // 확인 창이 열려 있는 동안 보낼 크롭 크기로 비용을 추정한다(함께 지울 영역을 바꿀 때마다 다시). 모델 호출은 없다.
  const [estimate, setEstimate] = useState(null);
  const extraKey = extraIds.join(",");
  // 묶을 영역이 바뀌면 이전 제안은 다른 효과음 기준이라 비운다.
  useEffect(() => { setSuggest(null); }, [extraKey, areaKey]);
  useEffect(() => {
    if (!confirmOpen || !sessionId || !page?.id) return undefined;
    let cancelled = false;
    setEstimate((current) => (current ? { ...current, loading: true } : { loading: true }));
    const regionId = region?.id ?? null;
    const body = redrawing
      ? { session_id: sessionId, image_id: page.id, ocr_model: ocrModel || null, region_id: regionId, mode: "redraw", rects: areas.map((a) => a.rect), redraw_original: origText.trim() || null, engine: engine || null }
      : { session_id: sessionId, image_id: page.id, ocr_model: ocrModel || null, region_id: regionId, extra_region_ids: regionId != null ? extraIds : [], mode: "erase", engine: engine || null };
    api("/api/restore/ai-erase/estimate", { method: "POST", body: JSON.stringify(body) })
      .then((result) => { if (!cancelled) setEstimate(result); })
      .catch(() => { if (!cancelled) setEstimate({ failed: true }); });
    return () => { cancelled = true; };
  }, [confirmOpen, sessionId, page?.id, region?.id, extraKey, ocrModel, redrawing, engine, imageRoutes, areaKey, origText]);

  function costText() {
    const fallback = region ? "한 영역에 약 2센트" : "한 장에 약 3~5센트";
    if (estimate?.plan_usage) return "API 비용 없음 (ChatGPT 요금제 사용량에서 차감)";
    if (!estimate || (estimate.loading && estimate.estimated_cost_usd == null)) return "추정 중…";
    if (estimate.failed || estimate.estimated_cost_usd == null) return `${fallback} (이 모델의 지난 기록이 부족해 크기별로 추정하지 못했습니다)`;
    const cents = (usd) => (usd * 100).toFixed(1);
    const size = Array.isArray(estimate.crop_size) ? ` · 크롭 ${estimate.crop_size[0]}×${estimate.crop_size[1]}` : "";
    const basis = estimate.samples ? `지난 ${Number(estimate.samples).toLocaleString()}건 기준` : "실측 장당 값 기준";
    return `약 ${cents(estimate.estimated_cost_usd)}센트 (${cents(estimate.low_usd)}-${cents(estimate.high_usd)})${size} · ${basis}`;
  }

  // 확인 창: 비용이 드는 작업이라 한 번 더 묻는다. 기본 포커스는 취소에 둔다.
  const cancelRef = useRef(null);
  useEffect(() => {
    if (!confirmOpen) return undefined;
    cancelRef.current?.focus();
    const onKey = (event) => { if (event.key === "Escape") { event.stopPropagation(); onConfirmClose?.(); } };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [confirmOpen]);

  async function askSuggest() {
    setSuggest({ loading: true });
    try {
      const result = await api("/api/restore/ai-erase/sfx-suggest", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: page.id, region_id: region?.id ?? null, rects: areas.map((a) => a.rect), original: origText.trim() || null, ocr_model: ocrModel || null }) });
      setSuggest(result);
      if (result.reading && !origText.trim()) setOrigText(result.reading);
    } catch (exc) {
      setSuggest({ error: String(exc.message || exc) });
    }
  }

  // 효과음 위치 자동 찾기: 쪽에서 효과음 후보 위치와 읽기를 받아 사각형으로 채운다(모델 호출 1회, 센트 미만).
  async function locateAreas() {
    setLocating(true);
    try {
      const result = await api("/api/sfx/locate", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: page.id, ocr_model: ocrModel || null }) });
      const found = (result.items || []).map((item) => ({ rect: item.rect.map(Math.round), text: item.text || "" }));
      if (!found.length) setStatus?.("찾은 효과음이 없습니다. 직접 사각형을 그려 지정하세요.");
      setAreas((current) => [...current, ...found]);
      if (!origText.trim()) setOrigText(found.map((a) => a.text).filter(Boolean).join(""));
    } catch (exc) {
      setStatus?.(`효과음 위치 찾기 실패: ${exc.message || exc}`);
    } finally {
      setLocating(false);
    }
  }

  function pickCandidate(item) {
    setRedrawText(item.text);
    if (item.layout) setRedrawLayout(item.layout);
  }

  async function confirmStart() {
    onConfirmClose?.();
    await start();
  }

  if (!page) return null;
  // 함께 지울 후보: 선택 영역에서 가까운 순으로 8개(사각형 사이 거리 기준).
  const gapBetween = (a, b) => {
    const dx = Math.max(0, Math.max(a[0], b[0]) - Math.min(a[0] + a[2], b[0] + b[2]));
    const dy = Math.max(0, Math.max(a[1], b[1]) - Math.min(a[1] + a[3], b[1] + b[3]));
    return Math.hypot(dx, dy);
  };
  const nearbyRegions = region?.rect
    ? pageRegions.filter((item) => item.id !== region.id).map((item) => ({ ...item, gap: gapBetween(region.rect, item.rect) })).sort((a, b) => a.gap - b.gap).slice(0, 8)
    : [];
  const toggleExtra = (id) => setExtraIds((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));
  // 영역 지우기 창은 왼쪽에 본문 그림을 띄운다
  const picking = Boolean(region?.rect && !redrawing);
  const done = job?.status === "done";
  // 대기 상태에서는 아무것도 그리지 않는다. 시작은 도구 모음의 AI 지우개에서 한다.
  const showCard = Boolean(running || done || error || (applied.length && !collapsed));
  const showChip = Boolean(!showCard && applied.length && collapsed);
  return (
    <>
      {showCard ? (
        <div className="section compact-section ai-erase-section">
          <div className="ai-erase-head">
            <h2>AI 글자 지우기</h2>
            {!running && !done ? <button className="icon-button ai-erase-close" onClick={() => { setError(""); setCollapsed(true); }} aria-label="이 카드 접기" title="카드를 작은 칩으로 접습니다. 쪽을 옮겨도 접힌 채로 있고, 칩을 누르면 다시 펼칩니다(적용된 AI 지움은 그대로 유지됩니다)">×</button> : null}
          </div>
          {running ? <p className="hint">지우는 중… 20초 안팎 걸립니다.</p> : null}
          {applied.map((patch) => (
            <div className="ai-erase-applied" key={patch.id}>
              <span>{patchLabel(patch)} 적용됨{patch.accepted_at ? ` · ${patch.accepted_at.replace("T", " ").slice(5, 16)}` : ""}</span>
              <button className="danger" onClick={() => remove(patch.id)} disabled={busy || running}
                title="이 AI 지움을 취소하고 기본 지우기 결과(LaMa 등)로 되돌립니다">되돌리기</button>
            </div>
          ))}
          {done ? (
            <>
              <p className="hint">후보: {fmtUsage(job.meta)} · 비교 미리보기 "마스크"의 AI 후보 화면에서 주황색으로 표시한 곳을 확인하세요.</p>
              <div className="side-action-grid">
                <button className="primary" onClick={apply} disabled={busy}>적용</button>
                <button onClick={discard} disabled={busy}>버리기</button>
              </div>
            </>
          ) : null}
          {error ? <div className="restore-error">{error}</div> : null}
        </div>
      ) : null}
      {showChip ? (
        <button className="ai-erase-chip" onClick={() => setCollapsed(false)} title="적용된 AI 지움 목록을 펼칩니다">AI 지움 {applied.length}건</button>
      ) : null}
      {confirmOpen ? (
        <div className="ai-erase-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onConfirmClose?.(); }}>
          <div className={`ai-erase-dialog${redrawing ? " xwide" : picking ? " wide" : ""}`} role="dialog" aria-modal="true" aria-labelledby="ai-erase-title">
            <h2 id="ai-erase-title">{redrawing ? "효과음을 한국어로 다시 그릴까요?" : region ? `${[region.id, ...extraIds].map((id) => `R${id}`).join("·")} 영역을 AI로 지울까요?` : "AI로 글자를 지울까요?"}</h2>
            <div className={redrawing || picking ? "ai-erase-columns" : undefined}>
            {picking ? <EraseRegionPicker imageUrl={page.input_url} region={region} nearby={nearbyRegions} extraIds={extraIds} onToggle={toggleExtra} /> : null}
            {redrawing ? (
              <div className="ai-erase-area">
                <AreaPicker imageUrl={page?.input_url} areas={areas} onChange={setAreas} />
                <div className="ai-erase-chips">
                  <button type="button" onClick={locateAreas} disabled={locating}>{locating ? "찾는 중…" : "효과음 위치 자동 찾기"}</button>
                  <small>모델이 찾은 후보 사각형을 더합니다(센트 미만). 맞지 않으면 ×로 빼고 직접 그리세요.</small>
                </div>
              </div>
            ) : null}
            <div className="ai-erase-main">
            {region && confirmMode !== "redraw" ? (
              <fieldset className="ai-erase-scope">
                <legend>작업</legend>
                <label><input type="radio" name="ai-erase-mode" checked={mode === "erase"} onChange={() => setMode("erase")} /> 글자 지우기 <small>글자를 지운 배경을 받아 글자 획 주변에만 합성합니다. 번역은 글자 입히기에서 얹습니다.</small></label>
                <label><input type="radio" name="ai-erase-mode" checked={mode === "redraw"} onChange={() => setMode("redraw")} /> 효과음 다시 그리기 <small>그림 위 효과음을 같은 화풍의 한국어로 다시 그립니다. 위치는 쪽 위에 직접 사각형으로 지정합니다(이 영역 사각형을 처음 값으로 넣어 둡니다).</small></label>
              </fieldset>
            ) : null}
            {redrawing ? (
              <label className="ai-erase-redraw-text">
                <span>일본어 원문 (선택) <small>효과음 읽기. 비우면 영역 OCR 원문을 씁니다. 대응표 검색과 제안에 쓰입니다.</small></span>
                <input type="text" value={origText} onChange={(event) => setOrigText(event.target.value)} placeholder={estimate?.original ? `비우면 "${estimate.original.replace(/\n/g, " ")}"` : "예: ギン"} />
              </label>
            ) : null}
            {redrawing ? (
              <label className="ai-erase-redraw-text">
                <span>그릴 한국어 <small>직접 입력하거나 오른쪽 대응표·제안에서 고르세요. 이 글이 그대로 이미지 모델 지시에 들어갑니다.</small></span>
                <input type="text" value={redrawText} onChange={(event) => setRedrawText(event.target.value)}
                  placeholder={estimate?.korean ? `비우면 번역문 "${estimate.korean.replace(/\n/g, " ")}"` : "비우면 모델이 원문을 한국어 의성어로 옮깁니다"} />
              </label>
            ) : null}
            {redrawing ? (
              <div className="ai-erase-suggest">
                <div className="ai-erase-chips">
                  <button type="button" onClick={askSuggest} disabled={suggest?.loading || !areas.length}>{suggest?.loading ? "장면 보는 중…" : suggest?.candidates ? "다시 제안 받기" : "의성어 제안 받기"}</button>
                  <small>효과음과 둘레 장면을 번역 모델에 보내 한국어 의성어와 배치를 제안받습니다(1센트 미만, 5초 안팎).</small>
                </div>
                {suggest?.reading || suggest?.meaning ? <p className="hint">읽기 {suggest.reading || "-"}{suggest.meaning ? ` · ${suggest.meaning}` : ""}</p> : null}
                {suggest?.candidates?.length ? (
                  <div className="ai-erase-chips">
                    <span>제안</span>
                    {suggest.candidates.map((item) => (
                      <button type="button" key={`m-${item.text}`} className={redrawText === item.text ? "chip active" : "chip"} title={[item.note, item.layout].filter(Boolean).join(" · ")} onClick={() => pickCandidate(item)}>{item.text}</button>
                    ))}
                  </div>
                ) : null}
                {suggest?.error ? <div className="restore-error">제안 실패: {suggest.error}</div> : null}
                <label className="ai-erase-redraw-text">
                  <span>배치 지시 (선택)</span>
                  <input type="text" value={redrawLayout} onChange={(event) => setRedrawLayout(event.target.value)} placeholder="예: 채를 크게, 받침 ㅇ을 원본 ン 자리 아래로 떨어뜨려" />
                </label>
              </div>
            ) : null}
            <p>{redrawing
              ? "지정한 사각형 둘레만 이미지 모델로 보내 일본어 효과음을 지우고 한국어를 같은 자리에 그리게 합니다. 글자가 틀리면 경로를 바꿔 다시 그려 보세요."
              : region
              ? "마스크 결과가 아쉬운 영역에만 쓰세요. 선택한 영역 둘레만 이미지 모델로 보내 글자를 지운 배경을 받고, 글자 획 주변에만 합성합니다. 고르지 않은 영역은 바꾸지 않습니다."
              : "마스크 결과가 아쉬운 페이지에만 쓰세요. 원본 페이지를 이미지 모델로 보내 글자를 지운 배경을 받습니다. 영역과 OCR은 그대로이고, 번역은 글자 입히기에서 얹습니다."}</p>
            <dl className="ai-erase-facts">
              <div><dt>경로</dt><dd>
                <select value={engine} onChange={(event) => setEngine(event.target.value)} aria-label="이미지 경로">
                  <option value="">프로젝트 설정 · {routeInfo(imageCatalog, imageRoutes, imageJob)?.label || "기본"}</option>
                  {routeOptions(imageCatalog, imageJob).map((item) => <option key={item.id} value={item.id}>이번만 · {item.label}</option>)}
                </select>
                {pickedRoute ? <small> {pickedRoute.billing}</small> : null}
                {routeWarning(imageCatalog, pickedRoutes, imageJob) ? <small className="image-route-warn"> {routeWarning(imageCatalog, pickedRoutes, imageJob)}</small> : null}
              </dd></div>
              <div><dt>시간</dt><dd>{pickedModel.startsWith("codex:") ? "30-70초" : redrawing ? "30초 안팎" : "20초 안팎"}</dd></div>
              <div><dt>비용</dt><dd>{costText()} {estimate?.plan_usage ? null : <small>외부 API 요금이 발생합니다</small>}</dd></div>
            </dl>
            {region && nearbyRegions.length && !redrawing ? (
              <fieldset className="ai-erase-extra">
                <legend>함께 지울 영역</legend>
                <p className="hint">고른 영역까지 모두 감싸는 크롭 하나로 한 번에 보냅니다. 각 영역 안의 글자 획만 합성하고, 영역 사이 그림은 그대로 둡니다. 크롭이 커질수록 비용이 조금 늘 수 있습니다.</p>
                <div className="ai-erase-extra-list">
                  {nearbyRegions.map((item) => (
                    <label key={item.id} className="check">
                      <input type="checkbox" checked={extraIds.includes(item.id)} onChange={() => toggleExtra(item.id)} />
                      R{item.id}
                    </label>
                  ))}
                </div>
              </fieldset>
            ) : null}
            {!region && !redrawing ? (
              <fieldset className="ai-erase-scope">
                <legend>지울 범위</legend>
                <label><input type="radio" name="ai-erase-scope" checked={scope === "regions_sfx"} onChange={() => setScope("regions_sfx")} /> 대화 영역 + 효과음 <small>대화 영역을 지우고, 같은 요청에서 그림 위 효과음의 위치도 찾아 함께 지웁니다. 찾은 효과음은 영역 후보로 추가되어 글자 입히기에서 번역을 올릴 수 있습니다. 위치 찾기에 모델 호출이 한 번 더 듭니다(센트 미만).</small></label>
                <label><input type="radio" name="ai-erase-scope" checked={scope === "regions"} onChange={() => setScope("regions")} /> 대화 영역만 <small>영역(R) 안의 글자만 지웁니다. 영역 밖의 효과음·그림 속 글자는 원본 그대로 둡니다.</small></label>
                <label><input type="radio" name="ai-erase-scope" checked={scope === "page"} onChange={() => setScope("page")} /> 쪽 전체 글자 <small>대사·설명글·후리가나 등 글자를 모델이 알아서 지웁니다. 그림 위 효과음은 그림으로 보고 남기는 경우가 많습니다.</small></label>
              </fieldset>
            ) : null}
            {!redrawing && applied.some((p) => p.scope !== "area" && (region ? p.region_id === region.id : p.region_id == null)) ? <p className="ai-erase-note">{region ? "이 영역에 이미 적용된 AI 지움이 있습니다. 새 결과를 적용하면 교체됩니다." : "이미 적용된 쪽 전체 AI 지움이 있습니다. 새 결과를 적용하면 교체됩니다."}</p> : null}
            </div>
            {redrawing ? (
              <aside className="ai-erase-ref">
                <SfxReferencePanel embedded query={origText || suggest?.reading || estimate?.original || areas.map((a) => a.text || "").join("")} selectedText={redrawText} onPick={pickCandidate} />
              </aside>
            ) : null}
            </div>
            <div className="ai-erase-actions">
              <button ref={cancelRef} onClick={() => onConfirmClose?.()}>취소</button>
              <button className="primary" onClick={confirmStart} disabled={disabled || running || busy || (redrawing && !areas.length)}>{redrawing ? (areas.length ? `지정한 ${areas.length}곳 효과음 다시 그리기` : "효과음 위치를 먼저 그리세요") : region ? (extraIds.length ? `${[region.id, ...extraIds].map((id) => `R${id}`).join("·")} 한 번에 AI로 지우기` : `R${region.id}만 AI로 지우기`) : "AI로 글자 지우기"}</button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
