import { useEffect, useState } from "react";
import { routeInfo } from "../imageRoutes.js";

// 내보내기 탭의 이미지 생성(AI Recovery) 설정, 생성 후보 선택, 미리보기 페이지, 내보내기 로그.
// App.jsx에서 그대로 옮겼다. 편집기의 AI로 통번역도 이 설정(모델·품질 등)을 따른다.
// 제공자 맞춤 effect는 원래 App의 시작 effect 뒤에 있었으나, 이 값들을 읽는 다른 effect가 없어 훅 자리에서 돌아도 결과가 같다.
export default function useExportSettings({ ocrProvider, effectiveOcrModel, imageCatalog, imageRoutes }) {
  const [exportLog, setExportLog] = useState("");
  // 통번역 이미지 모델은 프로젝트 설정의 통번역 경로를 따른다. 목록을 아직 못 받았으면 비워 보내 서버가 정하게 한다.
  const exportImageModel = routeInfo(imageCatalog, imageRoutes, "translate")?.model || "";
  const [exportTextModel, setExportTextModel] = useState("gpt-6.1-terra");
  const [exportImageQuality, setExportImageQuality] = useState("medium");
  const [exportImageSize, setExportImageSize] = useState("match_input");
  const [exportOutputFormat, setExportOutputFormat] = useState("jpeg");
  const [exportOutputCompression, setExportOutputCompression] = useState(92);
  const [exportPromptGuide, setExportPromptGuide] = useState("");
  const [exportAnalyzeFirst, setExportAnalyzeFirst] = useState(true);
  const [exportGenerateIds, setExportGenerateIds] = useState([]);
  const [exportFocusedId, setExportFocusedId] = useState("");

  // 번역·배치 가이드는 OCR·번역 경로를 따른다(Gemini API·Vertex를 골랐으면 그 창구로 보낸다).
  useEffect(() => {
    setExportTextModel(ocrProvider === "gemini" || ocrProvider === "vertex" ? effectiveOcrModel : "gpt-6.1-terra");
  }, [ocrProvider, effectiveOcrModel]);

  function toggleExportGenerateId(imageId) {
    setExportGenerateIds((current) => (
      current.includes(imageId)
        ? current.filter((id) => id !== imageId)
        : [...current, imageId]
    ));
  }

  return {
    exportLog, setExportLog, exportImageModel, exportTextModel, setExportTextModel,
    exportImageQuality, setExportImageQuality, exportImageSize, setExportImageSize,
    exportOutputFormat, setExportOutputFormat, exportOutputCompression, setExportOutputCompression,
    exportPromptGuide, setExportPromptGuide, exportAnalyzeFirst, setExportAnalyzeFirst,
    exportGenerateIds, setExportGenerateIds, exportFocusedId, setExportFocusedId, toggleExportGenerateId,
  };
}
