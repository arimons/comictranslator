import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import useDialogFocus from "./hooks/useDialogFocus.js";
import ImageRouteSettings from "./ImageRouteSettings.jsx";

const ROUTE_NAMES = { openai: "OpenAI", gemini: "Gemini API", vertex: "Vertex" };

// 상단 칩에서 여는 공용 번역·작업 드로어.
// 기본은 오른쪽 슬라이드 드로어(460px), '넓게 보기'를 누르면 4단 큐 보드로 펼쳐져 대량 작업을 한눈에 본다.
export default function OcrJobsDrawer({
  open,
  wide,
  onClose,
  onToggleWide,
  ocrProvider,
  ocrModels,
  effectiveOcrModel,
  ocrKeyReady,
  onUpdateOcrModel,
  imageCatalog,
  imageRoutes,
  onChangeImageRoute,
  extraPrompt,
  onUpdateExtraPrompt,
  analyzeWorkers,
  onChangeAnalyzeWorkers,
  selected,
  ocrBusy,
  ocrLog,
  status,
  prefetchingName,
  bgOcr,
  genSummary,
  ocrReadyImages,
  ocrUnanalyzedImages,
  ocrQueueImages,
  ocrInProgressImages,
  successImages,
  ocrNeedsAttentionImages,
  renderOcrImageButton,
  forceDropLabel,
  images,
  selectImage,
  runFinalStream,
  retranslatePage,
  retryFailedOcr,
  cancelBackgroundOcr,
  runUnfinishedOcr,
  tokenTag,
}) {
  const [queueTab, setQueueTab] = useState("ready");
  const drawerRef = useDialogFocus(open);

  // 드로어를 열 때 진행 중이거나 실패가 있으면 해당 탭을 먼저 보여 준다.
  useEffect(() => {
    if (!open) return;
    if (ocrInProgressImages.length > 0) setQueueTab("progress");
    else if (ocrNeedsAttentionImages.length > 0) setQueueTab("attention");
    else if (ocrQueueImages.length > 0) setQueueTab("ready");
    else setQueueTab("success");
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => {
      const isToggleKey = event.altKey && !event.ctrlKey && !event.metaKey && (event.code === "Digit4" || event.code === "Numpad4");
      if (event.key === "Escape" || isToggleKey) {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [open, onClose]);

  if (!open) return null;

  const modelLabel = (ocrModels.find((model) => model.id === effectiveOcrModel)?.label || effectiveOcrModel || "기본 모델").replace(/\s*\(.*\)$/, "");
  const routeName = ROUTE_NAMES[ocrProvider] || "OpenAI";
  const hasLiveJobs = Boolean(bgOcr?.running || prefetchingName || genSummary?.active);

  const dropHandlers = {
    onDragOver: (event) => {
      if (ocrBusy) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
    },
    onDrop: (event) => {
      event.preventDefault();
      if (ocrBusy) return;
      const imageId = event.dataTransfer.getData("text/plain");
      const image = images.find((item) => item.id === imageId);
      // 같은 목록 안에서 잘못 끌어다 놓은 것은 무시한다.
      if (!image?.indexed_sheet_url || ocrReadyImages.some((item) => item.id === image.id)) return;
      selectImage(image);
      retranslatePage(image);
    },
  };

  const tabItems = [
    { id: "ready", label: "대기", count: `${ocrReadyImages.length}${ocrUnanalyzedImages.length ? `+${ocrUnanalyzedImages.length}` : ""}`, list: ocrQueueImages, empty: "대기 파일 없음", cls: "ready", droppable: true },
    { id: "progress", label: "진행 중", count: String(ocrInProgressImages.length), list: ocrInProgressImages, empty: "진행 중인 파일 없음", cls: "progress" },
    { id: "success", label: "완료", count: String(successImages.length), list: successImages, empty: "완료 파일 없음", cls: "success" },
    { id: "attention", label: "재시도", count: String(ocrNeedsAttentionImages.length), list: ocrNeedsAttentionImages, empty: "OCR·번역 실패 없음", cls: "attention" },
  ];
  const currentTab = tabItems.find((item) => item.id === queueTab) || tabItems[0];

  return createPortal(
    <div className="jobs-drawer-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <aside ref={drawerRef} className={`jobs-drawer${wide ? " wide" : ""}`} role="dialog" aria-modal="true" aria-label="번역·작업 드로어">
        <header className="jobs-drawer-head">
          <div className="jobs-drawer-title">
            <h2>번역 · 작업</h2>
            <span>{routeName} · {modelLabel}</span>
          </div>
          <div className="jobs-drawer-head-actions">
            <button type="button" onClick={onToggleWide} title={wide ? "오른쪽 좁은 드로어로 전환" : "4단 큐 보드로 넓게 보기"}>
              {wide ? "좁게 보기" : "넓게 보기"}
            </button>
            <button type="button" className="icon-button" onClick={onClose} aria-label="번역·작업 드로어 닫기" title="닫기 (Esc)">×</button>
          </div>
        </header>

        {hasLiveJobs ? (
          <div className="jobs-drawer-live" role="status">
            {bgOcr?.running ? <span className="live-pill ocr">백그라운드 번역 {bgOcr.done}/{bgOcr.total}{bgOcr.failed ? ` (실패 ${bgOcr.failed})` : ""}</span> : null}
            {bgOcr?.running ? <button type="button" onClick={cancelBackgroundOcr} disabled={bgOcr.cancelling} title="아직 시작하지 않은 페이지만 멈춥니다. 이미 시작한 페이지는 끝까지 처리합니다.">{bgOcr.cancelling ? "멈추는 중…" : "남은 페이지 중단"}</button> : null}
            {prefetchingName ? <span className="live-pill prefetch">미리 분석 중: {prefetchingName}</span> : null}
            {genSummary?.active ? <span className="live-pill gen">AI 통번역 중 {genSummary.running}장{genSummary.queued ? ` · 대기 ${genSummary.queued}장` : ""}</span> : null}
          </div>
        ) : null}

        <div className="jobs-drawer-actions">
          <div className="jobs-drawer-btn-grid">
            <button className="primary" onClick={runUnfinishedOcr} disabled={ocrBusy || !ocrReadyImages.length} title="이미 결과가 있는 페이지는 건너뛰고 미완료 페이지만 실행합니다. 페이지마다 LLM 호출 비용이 발생합니다.">
              미완료 {ocrReadyImages.length}장 번역{tokenTag}
            </button>
            <button className="danger" onClick={retryFailedOcr} disabled={ocrBusy || !ocrNeedsAttentionImages.length} title="실패한 페이지만 다시 실행합니다. LLM 호출 비용이 발생합니다.">
              실패 {ocrNeedsAttentionImages.length}장 다시 시도{tokenTag}
            </button>
            <button onClick={() => selected && runFinalStream(selected.id)} disabled={ocrBusy || !selected || selected.processing_excluded || !selected.indexed_sheet_url} title="현재 페이지의 글자인식·번역을 실행합니다. LLM 호출 비용이 발생합니다.">
              이 페이지 번역{tokenTag}
            </button>
            <button onClick={() => selected && retranslatePage(selected)} disabled={ocrBusy || !selected || selected.processing_excluded || !selected.indexed_sheet_url} title="현재 페이지의 기존 글자인식·번역 결과를 무시하고 다시 실행합니다. LLM 호출 비용이 발생합니다.">
              이 페이지 다시 번역{tokenTag}
            </button>
          </div>
          <label className="jobs-drawer-workers">
            <span>동시 작업</span>
            <input
              type="number"
              min="1"
              max="12"
              value={analyzeWorkers}
              onChange={(event) => onChangeAnalyzeWorkers(Math.max(1, Math.min(12, Number(event.target.value) || 1)))}
            />
          </label>
        </div>

        <details className="jobs-drawer-prompt" open={wide}>
          <summary>
            모델 · 추가 번역 프롬프트
            {extraPrompt?.trim() ? <span className="jobs-prompt-badge">프롬프트 있음</span> : null}
          </summary>
          <div className="jobs-drawer-prompt-body">
            <label className="ocr-model-field">
              글자인식·번역 모델
              <select
                value={effectiveOcrModel}
                onChange={(event) => onUpdateOcrModel(event.target.value)}
                disabled={ocrBusy || !ocrModels.length}
                title={ocrModels.find((model) => model.id === effectiveOcrModel)?.note || undefined}
              >
                {["openai", "gemini", "vertex"].map((provider) => {
                  const group = ocrModels.filter((model) => model.provider === provider);
                  return group.length ? (
                    <optgroup key={provider} label={`${ROUTE_NAMES[provider]}${ocrKeyReady[provider] === false ? " · 키 없음" : ""}`}>
                      {group.map((model) => (
                        <option key={model.id} value={model.id} title={model.note || undefined}>
                          {model.label || model.id}
                        </option>
                      ))}
                    </optgroup>
                  ) : null;
                })}
              </select>
            </label>
            <label className="jobs-drawer-textarea-label">
              추가 번역 프롬프트
              <textarea
                value={extraPrompt}
                onChange={(event) => onUpdateExtraPrompt(event.target.value)}
                placeholder="번역 톤, 고유명사, 말투, 문맥 힌트를 적어두면 OCR/번역 요청에 함께 전달됩니다."
              />
            </label>
          </div>
        </details>

        {imageCatalog ? (
          <details className="jobs-drawer-prompt">
            <summary>이미지 AI 경로 · 통번역 · 지우개</summary>
            <ImageRouteSettings catalog={imageCatalog} routes={imageRoutes} onChange={onChangeImageRoute} />
          </details>
        ) : null}

        {wide ? (
          <div className="jobs-drawer-board">
            <div className="ocr-queue-sections">
              {tabItems.map((group) => (
                <section key={group.id} className={`ocr-queue-group ${group.cls}`}>
                  <div className="ocr-queue-head">
                    <strong>{group.label}</strong>
                    <span>{group.count}</span>
                  </div>
                  <div
                    className={`image-status-list large${group.droppable ? " ocr-drop-zone" : ""}`}
                    title={group.droppable ? forceDropLabel : undefined}
                    {...(group.droppable ? dropHandlers : {})}
                  >
                    {group.list.length ? group.list.map(renderOcrImageButton) : <div className="empty compact-empty">{group.empty}</div>}
                  </div>
                </section>
              ))}
            </div>
          </div>
        ) : (
          <div className="jobs-drawer-compact-queue">
            <div className="jobs-queue-tabs" role="tablist" aria-label="작업 상태 필터">
              {tabItems.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={queueTab === tab.id}
                  className={`${queueTab === tab.id ? "active" : ""} ${tab.cls}`}
                  onClick={() => setQueueTab(tab.id)}
                >
                  <span>{tab.label}</span>
                  <strong>{tab.count}</strong>
                </button>
              ))}
            </div>
            <div
              className={`image-status-list large jobs-drawer-list${currentTab.droppable ? " ocr-drop-zone" : ""}`}
              title={currentTab.droppable ? forceDropLabel : undefined}
              {...(currentTab.droppable ? dropHandlers : {})}
            >
              {currentTab.list.length ? currentTab.list.map(renderOcrImageButton) : <div className="empty compact-empty">{currentTab.empty}</div>}
            </div>
          </div>
        )}

        <details className="jobs-drawer-log" open={ocrBusy}>
          <summary>작업 기록 <span>{ocrBusy ? "실행 중" : "대기"}</span></summary>
          <div className="log side-log">{ocrLog || status || "대기 중"}</div>
        </details>
      </aside>
    </div>,
    document.body,
  );
}
