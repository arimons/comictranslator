import ImageRouteSettings from "./ImageRouteSettings.jsx";
import OcrModelSelect, { ROUTE_NAMES } from "./OcrModelSelect.jsx";
import useDialogFocus from "./hooks/useDialogFocus.js";

// 편집기 상단의 "AI 설정": 이 프로젝트의 작업마다 어떤 AI로 연결돼 있는지 한곳에서 보고 바꾼다.
export default function ProjectSettingsDialog({ open, onClose, projectName, ocrModels, ocrModel, ocrKeyReady, ocrBusy, onChangeOcrModel, imageCatalog, imageRoutes, onChangeImageRoute }) {
  const dialogRef = useDialogFocus(open);
  if (!open) return null;
  const model = ocrModels.find((item) => item.id === ocrModel);
  return (
    <div className="ai-erase-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div ref={dialogRef} className="ai-erase-dialog" role="dialog" aria-modal="true" aria-labelledby="project-settings-title"
        onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
        <h2 id="project-settings-title">프로젝트 AI 설정</h2>
        <p>{projectName || "이 프로젝트"}에만 저장되고, 다음 작업부터 적용됩니다. 이미 만든 결과는 바뀌지 않습니다.</p>
        <div className="image-routes">
          <div className="image-route">
            <label htmlFor="project-ocr-model">글자인식·번역</label>
            <OcrModelSelect id="project-ocr-model" models={ocrModels} value={ocrModel} keyReady={ocrKeyReady} disabled={ocrBusy} onChange={onChangeOcrModel} />
            <small>{ROUTE_NAMES[model?.provider] || "OpenAI"} 경로{model?.note ? ` · ${model.note}` : ""}</small>
            {ocrBusy ? <small>번역 작업이 끝나면 바꿀 수 있습니다.</small> : null}
          </div>
        </div>
        <ImageRouteSettings catalog={imageCatalog} routes={imageRoutes} onChange={onChangeImageRoute} />
        <div className="ai-erase-actions"><button type="button" className="primary" onClick={onClose}>닫기</button></div>
      </div>
    </div>
  );
}
