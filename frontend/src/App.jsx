import LiveNumberInput from "./LiveNumberInput.jsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { TOUCH_UI } from "./touch.js";
import { aiDrawings, drawingUndoFirst, isSelectableDrawing, patchMarkRect } from "./aiDrawings.js";
import { collectRedrawFailure, redrawFailureLines } from "./redrawFailures.js";
import { TouchBarLeft, TouchBarRight } from "./TouchBar.jsx";
import EditorCanvas from "./EditorCanvas.jsx";
import OverlayCanvas, { ALIGN_OPTIONS, AlignIcon, WritingIcon } from "./OverlayCanvas.jsx";
import OriginalFocusPane from "./OriginalFocusPane.jsx";
import { TEXT_BASED, isPreserveOriginal, regionProcessingBasis, regionDetectionLabel, regionBindingKey } from "./regionTypes.js";
import ShortcutHelp from "./ShortcutHelp.jsx";
import FontCandidateDialog from "./FontCandidateDialog.jsx";
import SourceFontDialog from "./SourceFontDialog.jsx";
import SourceLinks from "./SourceLinks.jsx";
import PageJump from "./PageJump.jsx";
import PageFilmstrip from "./PageFilmstrip.jsx";
import StartScreen from "./StartScreen.jsx";
import ImagePreview from "./ImagePreview.jsx";
import GuidanceToolIcon from "./GuidanceToolIcon.jsx";
import OcrBatchPrompt, { LastPagePrompt } from "./OcrBatchPrompt.jsx";
import AiEraseProgress from "./AiEraseProgress.jsx";
import ImageGenProgress from "./ImageGenProgress.jsx";
import { finishedTexts, isActiveErase } from "./aiEraseJobs.js";
import useImageGenQueue from "./hooks/useImageGenQueue.js";
import ImageGenerationPanel from "./ImageGenerationPanel.jsx";
import { effectiveRoute, routeInfo, routeOptions, routeWarning } from "./imageRoutes.js";
import AiErasePanel from "./AiErasePanel.jsx";
import ServerStatus from "./ServerStatus.jsx";
import PagePreparation from "./PagePreparation.jsx";
import GlossaryPanel from "./GlossaryPanel.jsx";
import SpeakerPicker from "./SpeakerPicker.jsx";
import DialogueList, { dialogueFilterMatches } from "./DialogueList.jsx";
import DialogueDock from "./DialogueDock.jsx";
import FloatingPanel from "./FloatingPanel.jsx";
import OcrJobsDrawer from "./OcrJobsDrawer.jsx";
import ProjectSettingsDialog from "./ProjectSettingsDialog.jsx";
import { ROUTE_NAMES } from "./OcrModelSelect.jsx";
import TaskProgressModal from "./TaskProgressModal.jsx";
import PageCropModal from "./PageCropModal.jsx";
import { KEYMAP, eventMatches, entryInContext, entryVisibleOnPlatform, shortcutFor, shortcutById } from "./keymap.js";
import {
  TOOL_LABELS,
  overlayRegionColor,
  imageGroups,
  tgId,
  OVERLAY_MIN_RECT_SIZE,
  isOverlayItemHidden,
  WORKFLOW_TABS,
  FONT_STYLES,
  FONT_STYLE_IDS,
  ETC_DEFAULT_FONT_NAME,
  api,
  apiStream,
  defaultGuidance,
  defaultOverlayGuidance,
  cloneJson,
  regionId,
  overlayItemKey,
  overlayItemLabel,
  guidanceEdgeNotices,
  overlayControlItems,
  canRenderOverlayImage,
  imageSummaryOf,
  overlayGuidancePayload,
  baseRegionText,
  regionCluster,
  inferredRegionFontStyle,
  inferredRegionBold,
  regionBoldOn,
  boldPatch,
  overlayWritingModeChoice,
  overlayLayoutEntry,
  overlayItemFontSize,
  overlayRegionValue,
  overlayRegionBaseKey,
  readSessionSettings,
  readLastOcrModel,
  writeLastOcrModel,
  writeSessionSettings,
  removeSessionSettings,
  imageRegions,
  pinAutoLayoutOnFirstEdit,
  patchTargetsRegion,
  FONT_SCALE_PRESETS,
  DEFAULT_FONT_SCALE_PRESET,
  FONT_SET_PRESETS,
  DEFAULT_FONT_SET,
  pxToPt,
  ptToPx,
  strokePxToPt,
  strokePtToPx,
  stepFontPx,
  sourceRatioText,
  fontInputPx,
  strokeInputPx,
  isFreeBoxKey,
  overlayEraserRects,
} from "./lib.js";
import { recordTargetsRegion, regionIsExcluded } from "./regionExclusion.js";
import { readStored, writeStored } from "./storage.js";
import { normalizedFontSize, normalizeOverlayRegionOverride, normalizeOverlayGuidance } from "./overlayNormalize.js";
import { ENGINE_NAMES, guidanceEquals, guidanceHistoryItems as buildGuidanceHistoryItems, stripGuidanceHistoryItem } from "./guidanceHistory.js";
import { ocrStateForImage as ocrStateOf, ocrDetailForImage as ocrDetailOf, ocrProgressForImage, isAiTranslatedFinal, isImageGenerationFallback } from "./ocrStatus.js";
import { emptyOverlayHistory, recordOverlayHistory as recordOverlayHistoryEntry, takeOverlayHistoryStep } from "./overlayHistory.js";
import useRecentSessions from "./hooks/useRecentSessions.js";
import useAiEraseJobs from "./hooks/useAiEraseJobs.js";
import useBusyTasks from "./hooks/useBusyTasks.js";
import useAutoAnalysis from "./hooks/useAutoAnalysis.js";
import { PREFETCH_LOOKAHEAD } from "./prefetchPlan.js";
import useWorkspaceResume from "./hooks/useWorkspaceResume.js";
import useExportSettings from "./hooks/useExportSettings.js";
import useTopbarMenu from "./hooks/useTopbarMenu.js";
import useGlobalKeyboard, { useShortcutToast } from "./hooks/useGlobalKeyboard.js";
import useReviewProgress from "./hooks/useReviewProgress.js";
import useSpeakerNotes from "./hooks/useSpeakerNotes.js";
import DialogHost from "./DialogHost.jsx";
import { askChoice, askConfirm, askText } from "./dialogs.js";
import { finishProject, sizeLabel } from "./finishProject.js";

// 상태 메시지가 실패/오류 성격인지 판정해 지속 오류 배너에 노출한다.
const ERROR_STATUS_RE = /(실패|오류|에러|못했습니다|불러오지 못|중단됐|HTTP\s*[45]\d\d|Failed to fetch|Internal Server Error)/i;
// "실패 0개"처럼 문제가 없었다는 집계 문구는 오류로 보지 않는다.
const isErrorStatus = (text) => ERROR_STATUS_RE.test(String(text || "").replace(/(실패|오류)\s*:?\s*0(?!\d)/g, ""));


// OCR·번역 AI 경로 이름(홈 화면·편집기 공용)
// 모델(LLM·이미지 모델)을 호출해 토큰을 쓰는 동작의 표시. '유료'보다 무엇에 비용이 드는지가 보이게 토큰으로 적고, 같은 기준으로 모든 AI 호출 버튼에 붙인다.
const TOKEN_TAG = <span className="paid-tag" title="모델을 호출해 토큰(API 비용)을 사용합니다">토큰</span>;
// 텍스트 기반 영역의 지우기 방식. 처음 분석이 고른 방식이 미리 선택돼 있고, 마음에 안 들 때 다른 칸을 눌러 바꾼다.
// 앞의 셋은 변경사항 적용 때 로컬에서 지우고, AI는 확인 후 외부 이미지 모델로 지워 바로 저장한다.
const DEFAULT_ERASE_ENGINE = "lama";
const ERASE_OPTIONS = [
  { value: "lama", label: "질감", hint: "LaMa. 질감이 불규칙한 배경(풀, 하늘, 그림자)에 맞습니다. 변경사항 적용 시 반영됩니다." },
  { value: "telea", label: "단순", hint: "Telea. 단순하고 조용한 배경에 맞습니다. 변경사항 적용 시 반영됩니다." },
  { value: "stripe", label: "줄무늬", hint: "집중선·줄 톤 같은 규칙적인 평행선 배경을 줄 방향으로 이어 채웁니다. 변경사항 적용 시 반영됩니다." },
  { value: "tone", label: "톤", hint: "균일한 망점(스크린톤) 배경을 망점 간격에 맞춰 이어 채웁니다. 그러데이션 톤도 이어집니다. 망점이 아니면 LaMa로 지웁니다. 변경사항 적용 시 반영됩니다." },
  { value: "ai", label: "AI", hint: "위 방식으로 안 될 때(점 톤, 그라데이션 위의 선, 인물 위에 얹힌 글자) 이 영역만 이미지 모델로 지웁니다. 확인 후 실행되며 기본 경로는 Codex(ChatGPT 요금제 사용량)입니다. 효과음을 한국어로 바꾸려면 아래 효과음 줄을 쓰세요." },
];
// 그리기 도구를 고르면 캔버스 아래에 띄우는 안내. 도구를 한 번 쓰면 선택 도구로 돌아가며 함께 사라진다.
const DOTS_BANNER_OFFSET_KEY = "comic-translator-dots-banner-offset";

const TOOL_HINTS = {
  "tg-split": "나눌 TG 위로 선을 그으세요",
  wall: "글자 영역이 번지는 곳을 상자로 드래그해 막으세요",
  bubble: "말풍선 안쪽 빈 곳을 클릭하세요",
  "region-split": "나눌 경계를 따라 선을 그으세요",
  ubox: "글자를 감싸도록 상자를 드래그하세요",
  dots: "칠한 곳을 주변 도트로 바로 채웁니다 · Alt+클릭으로 원본을 지정하면 도장처럼 그 자리를 복사 · 클릭은 점, 드래그는 붓, Shift+클릭은 다각형, Shift+드래그는 사각형",
  mask: "놓친 곳을 칠하세요(흰칠 + OCR 반영) · 클릭은 점, 드래그는 붓, Shift+클릭은 다각형(첫 점·Enter로 닫기), Shift+드래그는 사각형",
};
// 지우기 보정 붓 굵기(원본 px) 단계. [ ]로 한 단계씩 바꾼다.
// 주변 채우기 도구에서는 글자·TG·R 표시를 모두 끄고 지워진 마스크 화면만 보여 준다.
// 비교 미리보기 탭 tooltip용 숫자키. keymap.js의 guidance.compare 항목에서 읽어 한곳에서만 정의한다.
const GUIDANCE_COMPARE_KEYS = Object.fromEntries(KEYMAP.filter((entry) => entry.action === "guidance.compare").map((entry) => [entry.arg, entry.keys[0][0]]));
const DOTS_VIEW_LAYERS = { tg: false, regions: false, guidance: false };
// 글자 입히기 자동 저장이 실패했을 때 다시 시도하는 횟수
const OVERLAY_AUTO_RETRIES = 4;
// 이 폭부터 영역 분석의 속성 패널을 오른쪽에 고정한다. styles.css의 같은 기준(max-width: 1319px)과 맞춘다.
const WIDE_VIEWPORT_MIN = 1320;
// 휴대폰 폭(styles.css의 max-width: 600px)은 전용 배치를 쓴다.
function readViewportTier() {
  const width = typeof window === "undefined" ? WIDE_VIEWPORT_MIN : window.innerWidth;
  return width >= WIDE_VIEWPORT_MIN ? "wide" : width > 600 ? "narrow" : "phone";
}
const SECONDARY_PANES_KEY = TOUCH_UI ? "ct.secondaryPanes.touch" : "ct.secondaryPanes.v3";
// 터치 화면에서 도구 아이콘 아래에 단축키 대신 보이는 짧은 이름(손가락에는 툴팁이 없다)
const TOUCH_TOOL_NAMES = {
  select: "선택", hand: "이동", "tg-delete": "제외", "tg-split": "TG분할", wall: "장벽",
  bubble: "시작점", "region-split": "영역분할", ubox: "텍스트", mask: "지우기", dots: "채우기",
};
const BG_OCR_IDLE = { running: false, cancelling: false, total: 0, done: 0, failed: 0, ids: [], finishedIds: [] };
const MASK_BRUSH_STEPS = [2, 4, 6, 8, 12, 16, 24, 32, 48, 64];


// AI 통번역 이미지를 그대로 보여 줄 때 캔버스에 넘기는 빈 편집값(렌더마다 같은 객체여야 다시 그리지 않는다)
const NO_OVERLAY_GUIDANCE = {};

export default function App() {
  const [sessionId, setSessionId] = useState("");
  // 홈 화면 위쪽에 잠깐 띄우는 안내(예: 기억해 둔 프로젝트를 찾지 못함)
  const [homeNotice, setHomeNotice] = useState("");
  const [projectName, setProjectName] = useState("");
  const [projectRedraw, setProjectRedraw] = useState(null); // 홈의 전체 다시 그리기 { recent, open, running, done, total, result, error }
  const [images, setImages] = useState([]);
  // 선택한 페이지의 전체 레코드(regions, integrated 등). 목록(images)은 요약만 담는다.
  const [pageDetail, setPageDetail] = useState(null);
  const {
    recentSessions, recentLoadState, recentHasMore, recentLoadingMore, recentSort, recentMenuId, setRecentMenuId,
    loadRecentSessions, refreshRecentSessions, changeRecentSort, loadMoreRecentSessions,
  } = useRecentSessions();
  const [selectedId, setSelectedId] = useState("");
  const [folderPath, setFolderPath] = useState("");
  const [status, setStatusRaw] = useState("");
  const [errorBanner, setErrorBanner] = useState(null);
  const setStatus = useCallback((next) => {
    setStatusRaw((prev) => {
      const resolved = typeof next === "function" ? next(prev) : next;
      const text = String(resolved || "").trim();
      if (isErrorStatus(text)) {
        setErrorBanner({ message: text, at: Date.now() });
      }
      return resolved;
    });
  }, []);
  const [ocrLog, setOcrLog] = useState("");
  const { busyTasks, setBusyTasks, taskLocksRef, runTask } = useBusyTasks(setStatus);
  const [activeTab, setActiveTabState] = useState("guidance");
  const activeTabRef = useRef("guidance");
  const [workspaceStarted, setWorkspaceStarted] = useState(false);
  const generationReviewMode = Boolean(new URLSearchParams(window.location.search).get("generation_review"));
  useEffect(() => {
    // 스크린샷용 임시 hash를 남기지 않고 현재 화면 이름을 표시한다.
    const hash = workspaceStarted ? "#editor" : "#home";
    if (window.location.hash !== hash) window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}${hash}`);
  }, [workspaceStarted]);
  const [tool, setTool] = useState("select");
  const [maskBrushWidth, setMaskBrushWidth] = useState(12);
  const [dotsBusy, setDotsBusy] = useState(false);
  const dotsBusyRef = useRef(false);
  const dotsHistoryRef = useRef({ done: [], undone: [] });
  // 영역 삭제 바로 적용: 대기 타이머, 이번 삭제 묶음 전 가이드, 자동 적용 뒤 Ctrl+Z로 돌아갈 가이드
  const autoApplyTimerRef = useRef(null);
  const autoDeleteBeforeRef = useRef(null);
  const autoDeleteUndoRef = useRef(null);
  const contextCancelRef = useRef(false);
  const [dotsDoneCount, setDotsDoneCount] = useState(0);
  // 주변 채우기 안내바 위치(기본 자리에서 옮긴 거리 px). 캔버스를 가리면 끌어서 옮기고, 브라우저에 기억한다.
  const [dotsBannerOffset, setDotsBannerOffset] = useState(() => {
    try {
      const saved = JSON.parse(window.localStorage.getItem(DOTS_BANNER_OFFSET_KEY) || "null");
      return saved && Number.isFinite(saved.x) && Number.isFinite(saved.y) ? saved : { x: 0, y: 0 };
    } catch { return { x: 0, y: 0 }; }
  });
  const [dotsUndoneCount, setDotsUndoneCount] = useState(0);
  const [sfxApplyPrompt, setSfxApplyPrompt] = useState(null);
  // 페이지를 넘기면 영역 편집 도구는 무조건 선택(V)으로 돌린다. 주변 채우기(P)·지우기 보정이 켜진 채 다음 페이지로 가지 않게 한다.
  useEffect(() => {
    dotsHistoryRef.current = { done: [], undone: [] }; setDotsDoneCount(0); setDotsUndoneCount(0); setSfxApplyPrompt(null); setTool("select");
    // 다른 페이지로 가면 영역 삭제 자동 적용 대기와 되돌리기 기록을 버린다.
    clearTimeout(autoApplyTimerRef.current);
    autoDeleteBeforeRef.current = null;
    autoDeleteUndoRef.current = null;
  }, [selectedId]);
  const [jobsDrawerOpen, setJobsDrawerOpen] = useState(false);
  // 단일/선택 작업 실시간 진행 팝업(Schedule-Manager 회의록 진행 창 패턴). 닫아도 작업은 서버에서 계속된다.
  const [taskProgress, setTaskProgress] = useState(null);
  const [taskModalOpen, setTaskModalOpen] = useState(false);
  const [cropModalOpen, setCropModalOpen] = useState(false);
  const [themeMode, setThemeMode] = useState(() => readStored("ct.themeMode", "light", (v) => ["light", "dark-canvas", "dark"].includes(v)));
  useEffect(() => {
    document.documentElement.dataset.theme = themeMode;
  }, [themeMode]);
  function cycleThemeMode() {
    setThemeMode((cur) => {
      const order = ["light", "dark-canvas", "dark"];
      const next = order[(order.indexOf(cur) + 1) % order.length];
      writeStored("ct.themeMode", next);
      const label = next === "dark" ? "다크 모드" : next === "dark-canvas" ? "어두운 캔버스" : "라이트 모드";
      setStatus(`화면 테마: ${label}`);
      return next;
    });
  }
  const [filmstripOpen, setFilmstripOpen] = useState(() => readStored("ct.filmstripOpen", false, (v) => typeof v === "boolean"));
  const [editorViewState, setEditorViewState] = useState(null);
  function toggleFilmstrip() {
    setFilmstripOpen((cur) => {
      const next = !cur;
      writeStored("ct.filmstripOpen", next);
      return next;
    });
  }
  function handlePageCropped(result) {
    if (Array.isArray(result?.images)) setImages(result.images);
    if (result?.image) {
      applyImageRecord(result.image);
      if (selectedIdRef.current === result.image.id) {
        const nextG = defaultGuidance(result.image);
        currentGuidanceRef.current = nextG;
        setGuidance(nextG);
        resetGuidanceHistory();
        setOverlayGuidance(defaultOverlayGuidance(result.image));
        resetOverlayHistory();
        setSelectedTg(null);
        setSelectedGuidanceRegionId(null);
        setSelectedRegionTracked(null);
      }
    }
    const oldSz = result?.old_size ? `${result.old_size[0]}×${result.old_size[1]}` : "";
    const newSz = result?.new_size ? `${result.new_size[0]}×${result.new_size[1]}` : "";
    setStatus(oldSz && newSz ? `여백 자르기 완료 (${oldSz} → ${newSz}) · 기존 작업 좌표도 함께 보정했습니다.` : "여백 자르기 완료");
  }
  function handlePageSplit(result) {
    if (Array.isArray(result?.images)) setImages(result.images);
    if (result?.selected_id) {
      setSelectedId(result.selected_id);
      selectedIdRef.current = result.selected_id;
    }
    if (result?.image) {
      applyImageRecord(result.image);
      const nextG = defaultGuidance(result.image);
      currentGuidanceRef.current = nextG;
      setGuidance(nextG);
      resetGuidanceHistory();
      setOverlayGuidance(defaultOverlayGuidance(result.image));
      resetOverlayHistory();
      setSelectedTg(null);
      setSelectedGuidanceRegionId(null);
      setSelectedRegionTracked(null);
    }
    const ids = Array.isArray(result?.created_ids) ? result.created_ids.join(", ") : "";
    setStatus(ids ? `두 쪽으로 분할 완료 (${ids})` : "두 쪽으로 분할 완료");
  }
  function startTaskProgress(config) {
    setTaskProgress({
      ...config,
      running: true,
      startedAt: Date.now(),
      finishedAt: null,
      error: "",
      logs: config.logs || [],
    });
    setTaskModalOpen(true);
  }
  function pushTaskLog(line, nextStage = null) {
    if (!line && !nextStage) return;
    setTaskProgress((current) => {
      if (!current) return current;
      return {
        ...current,
        stage: nextStage || current.stage,
        logs: line ? [...(current.logs || []), line].slice(-20) : current.logs,
      };
    });
  }
  function finishTaskProgress({ error = "", note = "", actionLabel = "", actionTargetId = "" } = {}) {
    setTaskProgress((current) => {
      if (!current) return current;
      return {
        ...current,
        running: false,
        finishedAt: Date.now(),
        error,
        note: note || current.note || "",
        actionLabel: actionLabel || current.actionLabel || "",
        actionTargetId: actionTargetId || current.actionTargetId || "",
      };
    });
  }
  const [jobsDrawerWide, setJobsDrawerWide] = useState(() => readStored("ct.jobsDrawerWide", false, (v) => typeof v === "boolean"));
  function toggleJobsDrawerWide() {
    setJobsDrawerWide((current) => {
      writeStored("ct.jobsDrawerWide", !current);
      return !current;
    });
  }
  const [inspectorDocked, setInspectorDocked] = useState(() => readStored("ct.inspectorDocked", true, (v) => typeof v === "boolean"));
  function toggleInspectorDocked() {
    setInspectorDocked((current) => {
      writeStored("ct.inspectorDocked", !current);
      return !current;
    });
  }
  const [cleaningLayerOn, setCleaningLayerOn] = useState(false);
  const [cleaningLayerOpacity, setCleaningLayerOpacity] = useState(() => readStored("ct.cleaningLayerOpacity", 100, (v) => Number.isFinite(v) && v >= 0 && v <= 100));
  const [maskPeekMode, setMaskPeekMode] = useState(() => readStored("ct.maskPeekMode.v2", "off", (v) => ["text_based", "all", "off"].includes(v)));
  const [guidanceLayersOpen, setGuidanceLayersOpen] = useState(() => readStored("ct.guidanceLayersOpen", false, (v) => typeof v === "boolean"));
  const [holdFlipMask, setHoldFlipMask] = useState(false);
  function changeCleaningOpacity(val) {
    const next = Math.max(0, Math.min(100, Number(val) || 0));
    setCleaningLayerOpacity(next);
    writeStored("ct.cleaningLayerOpacity", next);
    if (next > 0 && !cleaningLayerOn) setCleaningLayerOn(true);
  }
  function changeMaskPeekMode(mode) {
    setMaskPeekMode(mode);
    writeStored("ct.maskPeekMode.v2", mode);
  }
  function toggleGuidanceLayersOpen() {
    setGuidanceLayersOpen((cur) => {
      writeStored("ct.guidanceLayersOpen", !cur);
      return !cur;
    });
  }
  // 영역 분석 탭에서 \ 키를 누르고 있는 동안 원본 ↔ 마스킹 결과를 즉시 반전 비교한다.
  useEffect(() => {
    if (!workspaceStarted || activeTab !== "guidance") { setHoldFlipMask(false); return undefined; }
    const isTyping = (target) => ["INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName) || Boolean(target?.isContentEditable);
    const onDown = (event) => {
      if (event.code !== "Backslash" || event.repeat || event.metaKey || event.ctrlKey || event.altKey || isTyping(event.target)) return;
      setHoldFlipMask(true);
    };
    const onUp = (event) => { if (event.code === "Backslash") setHoldFlipMask(false); };
    const onBlur = () => setHoldFlipMask(false);
    window.addEventListener("keydown", onDown);
    window.addEventListener("keyup", onUp);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onDown);
      window.removeEventListener("keyup", onUp);
      window.removeEventListener("blur", onBlur);
    };
  }, [workspaceStarted, activeTab]);
  const [viewportTier, setViewportTier] = useState(readViewportTier);
  const wideViewport = viewportTier === "wide";
  useEffect(() => {
    const onResize = () => setViewportTier(readViewportTier());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const [selectedTg, setSelectedTg] = useState(null);
  const [selectedGuidanceRegionId, setSelectedGuidanceRegionId] = useState(null);
  const [selectedRegionId, setSelectedRegionId] = useState(null);
  // Shift/Cmd+클릭으로 더한 추가 선택. 글꼴·크기 같은 공통 스타일만 한꺼번에 바꾼다.
  const [extraSelectedIds, setExtraSelectedIds] = useState([]);
  const [overlayFocusRect, setOverlayFocusRect] = useState(null);
  const [guidance, setGuidance] = useState(defaultGuidance(null));
  const [overlayGuidance, setOverlayGuidance] = useState(defaultOverlayGuidance(null));
  const [layers, setLayersState] = useState(() => readStored(
    "ct.guidanceLayers",
    { tg: false, regions: true, guidance: true },
    (v) => v && typeof v === "object" && typeof v.tg === "boolean" && typeof v.regions === "boolean" && typeof v.guidance === "boolean",
  ));
  function setLayers(next) {
    setLayersState((cur) => {
      const resolved = typeof next === "function" ? next(cur) : next;
      writeStored("ct.guidanceLayers", resolved);
      return resolved;
    });
  }
  const [extraPrompt, setExtraPrompt] = useState("");
  const [ocrModels, setOcrModels] = useState([]);
  const [ocrDefaultModel, setOcrDefaultModel] = useState("");
  const [ocrKeyReady, setOcrKeyReady] = useState({});
  // 이미지 AI 경로: 서버가 주는 목록과 이 프로젝트에서 고른 값({작업: 경로}, 빈 작업은 기본값)
  const [imageCatalog, setImageCatalog] = useState(null);
  const [imageRoutes, setImageRoutes] = useState({});
  const pendingImageRoutesRef = useRef(null);
  const [ocrModel, setOcrModel] = useState("");
  const ocrModelMigratedRef = useRef(new Set());
  const [fonts, setFonts] = useState([]);
  const [fontPath, setFontPath] = useState("");
  const [analyzeWorkers, setAnalyzeWorkers] = useState(4);
  const [analysisPolicy, setAnalysisPolicy] = useState("reuse");
  const [importNameFocusRequest, setImportNameFocusRequest] = useState(0);
  const [imageStatuses, setImageStatuses] = useState({});
  const [clearOutputsConfirm, setClearOutputsConfirm] = useState(false);
  const [routeBusy, setRouteBusy] = useState(false);
  const [generationStatus, setGenerationStatus] = useState(null);
  const [guidanceCompareMode, setGuidanceCompareMode] = useState("auto");
  // AI 지우개·효과음 다시 그리기 작업. 쪽·탭을 옮겨도 계속 지켜본다.
  const eraseJobs = useAiEraseJobs();
  const [aiPatchesVersion, setAiPatchesVersion] = useState(0);
  // 방금 끝난 AI 지움({ pageId, patchId, label, usage, note, before }). 비교 미리보기에 결과를 띄우고 전·후 비교와 다시 시도를 안내한다.
  const [aiEraseReview, setAiEraseReview] = useState(null);
  // 마스크·최종 출력 탭 안의 [지금 | 후보] 선택. null이면 상황에 맞는 기본값을 쓴다.
  const [compareVariant, setCompareVariant] = useState({ masked: null, final: null });
  const [showAiEraseMarks, setShowAiEraseMarks] = useState(() => readStored("ct.aiEraseMarks", true));
  const [projectSettingsOpen, setProjectSettingsOpen] = useState(false);
  const [generationActionBusy, setGenerationActionBusy] = useState(false);
  const [aiEraseConfirmOpen, setAiEraseConfirmOpen] = useState(false);
  // 확인 창이 지우는 대상: 선택한 영역만(region) 또는 쪽 전체(page). 연 곳에 따라 정해진다.
  const [aiEraseTarget, setAiEraseTarget] = useState("region");
  // 영역 AI 확인 창을 어느 작업으로 열지: erase=글자 지우기(지우기 줄의 AI), redraw=효과음 다시 그리기(효과음 줄)
  const [aiEraseMode, setAiEraseMode] = useState("erase");
  // 불러온 가로 이미지를 분석 시작 때 나눌지(기본 켜짐). 표지처럼 가운데 한 장인 이미지는 가운데만 남긴다.
  const [splitLandscape, setSplitLandscape] = useState(() => readStored("ct.splitLandscape", true, (v) => typeof v === "boolean"));
  // 16:9 와이드 화면에서 세로형 만화 2장을 나란히 보는 편이 공간 활용이 좋아 기본 펼침으로 두고, 좁은 화면·집중 확대 시 '나란히 비교'로 접는다.
  // 터치 화면은 캔버스를 넓게 쓰도록 기본으로 접는다.
  const [secondaryPanes, setSecondaryPanes] = useState(() => readStored(SECONDARY_PANES_KEY, { compare: !TOUCH_UI, original: !TOUCH_UI }, (v) => v && typeof v === "object"));
  // 글자 입히기 오른쪽 패널의 세부 스타일(색·외곽선·기본 글꼴) 접기.
  // 9개 글자 스타일 그리드는 항상 한눈에 보이고, 세부 옵션만 접었다 펼쳐 대사 리스트 자리를 확보한다.
  const [overlayStyleOpen, setOverlayStyleOpen] = useState(() => readStored("ct.overlayStyleDetailsOpen", false, (v) => typeof v === "boolean"));
  function toggleOverlayStyleOpen() {
    setOverlayStyleOpen((open) => {
      writeStored("ct.overlayStyleDetailsOpen", !open);
      return !open;
    });
  }
  function toggleSecondaryPane(name) {
    setSecondaryPanes((current) => {
      const next = { ...current, [name]: current[name] === false };
      writeStored(SECONDARY_PANES_KEY, next);
      return next;
    });
  }
  const [dialogueFilter, setDialogueFilter] = useState("all");
  // 대사 편집을 ⌘Enter로 확정한 영역. 반영된 새 번역문으로 확인을 다시 기록한다.
  const dialogueConfirmAfterCommitRef = useRef(null);
  // 백그라운드 번역 진행 상태. 프로젝트별로 둔다({ [세션 id]: job }).
  const [bgOcrJobs, setBgOcrJobs] = useState({});
  const bgOcrJobsRef = useRef(bgOcrJobs);
  bgOcrJobsRef.current = bgOcrJobs;
  const bgOcr = bgOcrJobs[sessionId] || BG_OCR_IDLE;
  // 이 화면이 시작하지 않은 서버 작업({ [페이지 id]: { kind, status } })
  const [serverRunning, setServerRunning] = useState({});
  const runningWatchRef = useRef("");
  const [exportPreparing, setExportPreparing] = useState("");
  // AI 통번역 대기열. 만드는 중에도 다른 페이지를 편집하거나 더 의뢰할 수 있다.
  const genQueue = useImageGenQueue({
    onPageDone: handleGenPageDone,
    onLog: (message) => setExportLog((current) => `${current ? `${current}\n` : ""}${message}`),
  });
  const genQueueRef = useRef(genQueue.queue);
  genQueueRef.current = genQueue.queue;
  const [autoOverlayPreview, setAutoOverlayPreview] = useState(true);
  // 글자 입히기 저장 상태. 페이지·탭을 옮겨도 미적용 편집이 사라지지 않게 뒤에서 저장하고, 실패한 편집은 들고 있다가 되살린다.
  const overlayPageRef = useRef(null); // 지금 overlayGuidance가 어느 페이지 것인지 { sid, image }
  const overlayRequestChainRef = useRef(Promise.resolve()); // 저장 요청은 한 줄로 세워 늦은 요청이 최신 편집을 덮지 않게 한다
  const overlaySentRef = useRef(null); // 마지막으로 보낸 요청 { key, version, promise }
  const pendingOverlaySavesRef = useRef(new Map());
  const failedOverlayDraftsRef = useRef(new Map());
  const overlayFailureRef = useRef({ version: -1, count: 0 });
  // 프로젝트 글자 크기 프리셋(project.json overlay_font_scale_preset). 바꾸면 이미 그린 페이지를 모두 다시 그린다.
  const [fontScalePreset, setFontScalePreset] = useState(DEFAULT_FONT_SCALE_PRESET);
  const [fontSet, setFontSet] = useState(DEFAULT_FONT_SET);
  const [fontSets, setFontSets] = useState(FONT_SET_PRESETS);
  const [fontScaleBusy, setFontScaleBusy] = useState(false);
  const [sourceFontOpen, setSourceFontOpen] = useState(false); // "원본 글꼴 맞추기" 창
  // 프로젝트 대표 글자 크기(project.json overlay_body_font_pt, ""이면 끔). 작품마다 다르므로 기본값은 없다. 입력 중인 값은 Enter나 '적용'을 눌러야 저장한다.
  const selectImageRef = useRef(null);
  const [bodyFontPt, setBodyFontPt] = useState("");
  const [bodyFontDraft, setBodyFontDraft] = useState("");
  const bodyFontLoadedRef = useRef("");
  // 프로젝트를 만들기 전(홈 화면)에 고른 프리셋·폰트 세트. 프로젝트가 생기면 처음 읽을 때 한 번 저장한다.
  const pendingFontScaleRef = useRef("");
  const pendingFontSetRef = useRef("");
  // 서버에 기록된 이 프로젝트의 마지막 페이지(refresh가 채운다)
  const serverLastImageIdRef = useRef("");
  const [overlayEditVersion, setOverlayEditVersion] = useState(0);
  const [overlayApplyRequest, setOverlayApplyRequest] = useState(0);
  // 오른쪽 패널. 터치 화면의 글자 입히기에서는 접어 두고(박스 팝업과 아래 막대로 편집), 내보내기와 휴대폰 폭에서는 펴 둔다.
  const [toolsOpenState, setToolsOpenState] = useState(() => ({ all: true, overlay: !TOUCH_UI || window.innerWidth <= 600, export: true, overlayFocus: false }));
  // 데스크톱 글자 입히기의 배치. panel은 원본·캔버스·도구 패널, focus는 캔버스와 박스 옆 여백에 뜨는 도구 창만 둔다.
  const [overlayLayout, setOverlayLayoutState] = useState(() => readStored("ct.overlayLayout", "panel", (v) => v === "panel" || v === "focus"));
  const [focusSource, setFocusSourceState] = useState(() => readStored("ct.overlayFocusSource", true, (v) => typeof v === "boolean"));
  // 창이 좁을수록 자리가 아쉬우므로 대사 목록은 데스크톱 폭과 상관없이 늘 아래 줄로 보낸다.
  const deskOverlay = activeTab === "overlay" && !TOUCH_UI && viewportTier !== "phone";
  const focusLayout = deskOverlay && overlayLayout === "focus";
  function changeOverlayLayout(next) {
    writeStored("ct.overlayLayout", next);
    setOverlayLayoutState(next);
  }
  function changeFocusSource(next) {
    writeStored("ct.overlayFocusSource", next);
    setFocusSourceState(next);
  }
  const toolsOpenKey = focusLayout ? "overlayFocus" : TOUCH_UI && toolsOpenState[activeTab] !== undefined ? activeTab : "all";
  const toolsOpen = toolsOpenState[toolsOpenKey];
  const setToolsOpen = (open) => setToolsOpenState((current) => ({ ...current, [toolsOpenKey]: open }));
  const [guidanceUndoStack, setGuidanceUndoStack] = useState([]);
  const [guidanceRedoStack, setGuidanceRedoStack] = useState([]);
  const [guidanceNotice, setGuidanceNotice] = useState(null);
  // 글자 입히기 캔버스 도구: select | hand | eraser
  const [overlayTool, setOverlayTool] = useState("select");
  const [helpOpen, setHelpOpen] = useState(false);
  const [fontCandidateKey, setFontCandidateKey] = useState(null); // "글꼴 후보" 창을 연 박스 키
  // 영역 분석 상단 바의 펼침 메뉴("history" | "more" | null). 바깥을 누르면 닫는다.
  const { guidanceMenu, setGuidanceMenu, guidanceMenuRef } = useTopbarMenu();
  const { shortcutToast, showShortcutToast, hideShortcutToast } = useShortcutToast(setStatus);
  const fileRef = useRef(null);
  const editorCanvasRef = useRef(null);
  const overlayCanvasRef = useRef(null);
  const keyHandlerRef = useRef(null);
  // 글자 입히기 편집 기록(페이지 단위). 확정된 변경마다 직전 overlayGuidance를 쌓는다.
  const overlayHistoryRef = useRef(emptyOverlayHistory());
  const overlayGuidanceRef = useRef(overlayGuidance);
  overlayGuidanceRef.current = overlayGuidance;
  const sessionIdRef = useRef(sessionId);
  const selectedIdRef = useRef(selectedId);
  const imagesRef = useRef(images);
  const currentGuidanceRef = useRef(guidance);
  const autoOverlayTimerRef = useRef(null);
  const autoOverlayRunningRef = useRef(false);
  const overlayBootstrapRenderRef = useRef("");
  const overlayEditVersionRef = useRef(0);
  const overlayAppliedVersionRef = useRef(0);
  const handledOverlayApplyRequestRef = useRef(0);
  const selectedRegionIdRef = useRef(null);
  const projectNameDirtyRef = useRef(false);
  const autoAnalysisRequestedRef = useRef(new Set());
  const pageDetailRequestRef = useRef(0);
  const hydrationPendingRef = useRef(false);

  const baseSelected = useMemo(() => images.find((img) => img.id === selectedId) || images[0] || null, [images, selectedId]);
  // 목록 요약 위에 선택 페이지 상세를 얹는다. 요약 필드가 더 최신이므로 요약이 이긴다.
  const selected = useMemo(() => {
    if (!baseSelected) return null;
    if (
      pageDetail
      && pageDetail.id === baseSelected.id
      && (pageDetail.input_path || "") === (baseSelected.input_path || "")
    ) {
      return { ...pageDetail, ...baseSelected, detail_loaded: true };
    }
    return baseSelected;
  }, [baseSelected, pageDetail]);
  // id는 파일명 stem이라 세션이 달라도 겹칠 수 있다. 세션별 input_path로 페이지를 구분한다.
  const selectedKey = selected ? (selected.input_path || selected.id) : "";
  // 페이지 전환 직후 요약만 있을 때와 상세가 도착했을 때를 구분해, 상세 도착 시 편집 상태를 다시 초기화한다.
  const guidanceDirty = Boolean(selected?.detail_loaded && !guidanceEquals(guidance, defaultGuidance(selected)));
  const selectedDetailKey = selected ? `${selectedKey}|${selected.detail_loaded ? "detail" : "summary"}` : "";
  // 이벤트 처리기(캔버스 마우스 처리 등)는 처음 등록될 때의 렌더 값을 들고 있을 수 있다. 현재 페이지는 항상 이 ref로 읽는다.
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const effectiveOcrModel = ocrModels.some((model) => model.id === ocrModel) ? ocrModel : ocrDefaultModel;
  const ocrProvider = ocrModels.find((model) => model.id === effectiveOcrModel)?.provider || "openai";
  // 내보내기 탭(이미지 생성) 설정·선택·로그. 제공자 맞춤 effect가 함께 들어 있다.
  const {
    exportLog, setExportLog, exportImageModel, exportTextModel, setExportTextModel,
    exportImageQuality, setExportImageQuality, exportImageSize, setExportImageSize,
    exportOutputFormat, setExportOutputFormat, exportOutputCompression, setExportOutputCompression,
    exportPromptGuide, setExportPromptGuide, exportAnalyzeFirst, setExportAnalyzeFirst,
    exportGenerateIds, setExportGenerateIds, exportFocusedId, setExportFocusedId, toggleExportGenerateId,
  } = useExportSettings({ ocrProvider, effectiveOcrModel, imageCatalog, imageRoutes });
  const guidanceEditorUrl = selected?.input_url || null;
  const generatedCandidates = generationStatus?.session_id === sessionId && generationStatus?.image_id === selected?.id ? generationStatus.results || [] : [];
  // 외부(Codex)에서 등록한 통번역은 서버가 바로 최종 출력으로 적용한다. 보고 있던 페이지면 새 최종 출력을 불러와 보여 준다.
  const appliedGenerationId = generatedCandidates.filter((item) => item.status === "applied").sort((a, b) => String(a.applied_at).localeCompare(String(b.applied_at))).at(-1)?.result_id || "";
  const seenGenerationRef = useRef({ pageId: "", resultId: "" });
  const generationLoadedFor = generationStatus?.session_id === sessionId ? generationStatus?.image_id || "" : "";
  useEffect(() => {
    if (!generationLoadedFor || generationLoadedFor !== selected?.id) return;
    const seen = seenGenerationRef.current;
    seenGenerationRef.current = { pageId: generationLoadedFor, resultId: appliedGenerationId };
    if (seen.pageId !== generationLoadedFor || !appliedGenerationId || seen.resultId === appliedGenerationId) return;
    setGuidanceCompareMode("final");
    setStatus(`${selected.name} AI 통번역 이미지가 최종 출력으로 적용됐습니다.`);
    reloadSelectedPage();
  }, [generationLoadedFor, appliedGenerationId, selected?.id]);
  // 버리거나 이미 적용한 후보는 비교 대상에서 뺀다(버린 후보는 서버 목록에서도 빠진다).
  const reviewGeneratedCandidates = generatedCandidates.filter((item) => (item.status || "preview") === "preview");
  const latestGeneratedCandidate = reviewGeneratedCandidates.at(-1);
  const generationRecommended = selected?.analysis_route !== "standard" && (selected?.image_generation_recommendation?.priority === "recommended" || selected?.analysis_skip_reason === "cover_image_gen_redraw");
  // 처리 제외 페이지는 원본 그대로 출력하므로, 마스크·OCR 시트·최종 출력 모두 지우기 전 깨끗한 원본으로 보여 준다(분석 파일은 남겨 둔다).
  const pageExcluded = Boolean(selected?.processing_excluded);
  const pageAiTranslated = isAiTranslatedFinal(selected);
  // 확정한 배경 복원 패치(AI 지움 포함)가 있으면 그것까지 얹은 현재 지우기 결과를 보여 준다.
  const maskedCurrentUrl = pageExcluded ? selected?.input_url : selected?.restore_preview_url || selected?.masked_url;
  const finalCurrentUrl = pageExcluded ? selected?.input_url : selected?.final_url;
  const shownEraseReview = !pageExcluded && aiEraseReview?.pageId === selected?.id ? aiEraseReview : null;
  const showsEraseBefore = Boolean(shownEraseReview?.before && selected?.masked_url);
  // 생성 후보는 별도 탭 대신 최종 출력 탭 안에서 [지금 | 후보]로 바꿔 본다.
  const generatedCandidateUrl = pageExcluded ? null : latestGeneratedCandidate?.preview_url || null;
  const finalShowsCandidate = Boolean(generatedCandidateUrl) && (compareVariant.final === "candidate" || !finalCurrentUrl || (compareVariant.final == null && generationRecommended && !pageAiTranslated));
  // 지웠지만 아직 적용 전인 영역(제외 기록이 걸린 현재 영역). 마스크 미리보기에서 그 자리를 원본으로 먼저 보여 준다.
  const pendingDeletedShapes = useMemo(() => {
    if (!guidanceDirty || !selected) return null;
    const shapes = imageRegions(selected)
      .filter((region) => regionIsExcluded(region, guidance))
      .map((region) => (Array.isArray(region.contour) && region.contour.length > 2
        ? { points: region.contour }
        : { rect: region.unboxed_rect || region.bubble_rect || region.erase_rect || region.source_rect }))
      .filter((shape) => shape.points || (Array.isArray(shape.rect) && shape.rect.length === 4));
    return shapes.length ? shapes : null;
  }, [guidanceDirty, selected, guidance]);
  const guidanceCompareTabs = [
    ["masked", "마스크", showsEraseBefore ? selected.masked_url : maskedCurrentUrl],
    ["source", "원본", selected?.input_url],
    ["final", "최종 출력", finalShowsCandidate ? generatedCandidateUrl : finalCurrentUrl || generatedCandidateUrl],
    ["sheet", "OCR 시트", pageExcluded ? selected?.input_url : selected?.indexed_sheet_url],
  ];
  // AI 통번역으로 생성한 페이지는 다른 장을 다녀와도 기본 비교 미리보기에서 '최종 출력'을 우선 보여 준다.
  const preferredCompareMode = guidanceCompareMode === "auto"
    ? (pageAiTranslated ? "final" : latestGeneratedCandidate && generationRecommended ? "final" : "masked")
    : guidanceCompareMode;
  const guidanceCompareTab = guidanceCompareTabs.find(([id, _label, url]) => id === preferredCompareMode && url) || guidanceCompareTabs.find(([_id, _label, url]) => url) || guidanceCompareTabs[0];
  const effectiveGuidanceCompareMode = guidanceCompareTab?.[0] || guidanceCompareMode;
  const guidanceCompareUrl = guidanceCompareTab?.[2] || (pageExcluded ? null : selected?.masked_url) || selected?.input_url || null;
  useEffect(() => { setGuidanceCompareMode("auto"); setCompareVariant({ masked: null, final: null }); setClearOutputsConfirm(false); }, [selectedKey]);
  const selectedToolLabel = TOOL_LABELS.find(([id]) => id === tool)?.[1] || tool;
  const overlayRegions = overlayControlItems(selected, overlayGuidance);
  // 수동값 키는 영역 참조라 화면에는 현재 R 번호 라벨로 바꿔 보여 준다.
  const overlayKeyLabel = (key) => {
    const item = overlayRegions.find((region) => overlayItemKey(region) === String(key));
    return item ? overlayItemLabel(item) : "R?";
  };
  const guidanceRegions = useMemo(() => imageRegions(selected)
    .filter((region) => !regionIsExcluded(region, guidance))
    .sort((a, b) => regionId(a) - regionId(b)), [selected, guidance]);
  const selectedGuidanceRegion = selectedGuidanceRegionId != null
    ? guidanceRegions.find(region => regionId(region) === Number(selectedGuidanceRegionId)) || null
    : null;
  // 재분석으로 R 번호가 바뀌어도 선택은 같은 대사(region_ref)를 따라간다. 따라갈 영역이 없으면 다른 번호에 붙이지 않고 선택을 푼다.
  const selectedGuidanceRefRef = useRef(null);
  useEffect(() => {
    const wanted = selectedGuidanceRefRef.current;
    if (!wanted || selectedGuidanceRegionId == null) return;
    const current = guidanceRegions.find((region) => regionId(region) === Number(selectedGuidanceRegionId));
    if (current?.region_ref === wanted) return;
    const moved = guidanceRegions.find((region) => region.region_ref === wanted);
    if (moved) setSelectedGuidanceRegionId(regionId(moved));
    else if (guidanceRegions.some((region) => region.region_ref)) { selectedGuidanceRefRef.current = null; setSelectedGuidanceRegionId(null); }
  }, [guidanceRegions]);
  useEffect(() => {
    selectedGuidanceRefRef.current = selectedGuidanceRegion?.region_ref || null;
  }, [selectedGuidanceRegionId, selectedGuidanceRegion?.region_ref]);
  // 텍스트 기반 영역의 지우기 엔진: 자동 판정(Telea/LaMa) 또는 사용자가 LaMa·Telea로 고정.
  // 고정은 변경사항 적용 때 Step 3에서 반영되므로, 화면의 가이드와 저장된 가이드를 따로 본다.
  const selectedIsTextBased = Boolean(selectedGuidanceRegion && regionProcessingBasis(selectedGuidanceRegion) === TEXT_BASED);
  const selectedRegionKey = selectedGuidanceRegion ? regionBindingKey(selectedGuidanceRegion) : "";
  const engineOverrideOf = (source) => (source?.inpaint_engine_overrides || []).find((item) => selectedGuidanceRegion && recordTargetsRegion(item, selectedGuidanceRegion))?.engine || null;
  const enginePending = selectedIsTextBased ? engineOverrideOf(guidance) : null;
  const engineSaved = selectedIsTextBased ? engineOverrideOf(selected?.guidance) : null;
  // 이 영역에 적용된 AI 지움 패치(영역 모드). 있으면 지우기 줄의 "AI"가 선택된 상태다.
  const [aiPatches, setAiPatches] = useState([]);
  const regionAiPatch = selectedIsTextBased ? aiPatches.find((patch) => patchTargetsRegion(patch, selectedGuidanceRegion)) || null : null;
  // 마스크 비교 화면 위 AI 지움 경계(파랑, 이름표 없음).
  const aiEraseMarks = useMemo(() => {
    if (!showAiEraseMarks || pageExcluded || effectiveGuidanceCompareMode !== "masked") return null;
    return aiPatches.filter((patch) => Array.isArray(patch.rect)).map((patch) => ({
      id: patch.id, rect: patchMarkRect(patch), kind: "applied", selectable: isSelectableDrawing(patch),
    }));
  }, [showAiEraseMarks, pageExcluded, effectiveGuidanceCompareMode, aiPatches]);
  // 편집 캔버스(원본)에서 고르고 Delete로 지우는 AI 그림. 지우면 그 자리는 원본(영역이 있으면 앱 글자)이 보인다.
  const drawings = useMemo(() => (showAiEraseMarks && !pageExcluded ? aiDrawings(aiPatches) : []), [showAiEraseMarks, pageExcluded, aiPatches]);
  const [selectedDrawingId, setSelectedDrawingId] = useState(null);
  const drawingUndoRef = useRef([]);
  const chosenDrawing = drawings.find((drawing) => drawing.id === selectedDrawingId) || null;
  // 고정한 방식이 없으면 분석이 자동으로 고른(실제로 쓴) 엔진이 선택된 칸이다. 자동 칸은 따로 두지 않는다.
  const autoEngine = selectedIsTextBased && ENGINE_NAMES[selectedGuidanceRegion.inpaint_engine_used] ? selectedGuidanceRegion.inpaint_engine_used : DEFAULT_ERASE_ENGINE;
  const effectiveEngine = enginePending || autoEngine;
  const selectedCvGroups = imageGroups(selected).filter((group) => (selectedGuidanceRegion?.anchor_ids || [selectedTg]).map(Number).includes(tgId(group)));
  const selectedCvText = selectedCvGroups.map((group) => group.text || (group.lines || []).map((line) => line.text || (line.fragments || []).map((fragment) => fragment.text || "").join("")).filter(Boolean).join("\n")).filter(Boolean).join("\n\n");
  const selectedPageId = selected?.id || "";
  useEffect(() => { setOverlayFocusRect(null); }, [selectedPageId, activeTab]);

  // 화자 지정·작품 메모 인물·영역별 번역 메모. 두 effect는 이 자리에서 돈다(메모 입력칸 초기화는 원래 아래쪽에 있었다).
  const {
    setWorkMemo, speakerLabels, speakerCharacters, allSpeakerCharacters, speakerPickerOpen, setSpeakerPickerOpen,
    contextDraft, setContextDraft, savedRegionContext, regionContextValue, assignSpeaker, saveRegionContext,
  } = useSpeakerNotes({
    sessionId, selectedPageId, guidanceRegions, selectedGuidanceRegion, selectedRegionKey, selectedIdRef,
    setStatus, cycleGuidanceRegion,
  });
  const selectedRegion = selectedRegionId
    ? (overlayRegions.find((region) => overlayItemKey(region) === String(selectedRegionId)) || null)
    : null;
  const selectedEffectiveFontStyle = selectedRegion
    ? (overlayRegionValue(overlayGuidance, overlayItemKey(selectedRegion)).font_style || inferredRegionFontStyle(selected, selectedRegion, fontSet))
    : "normal";
  const selectedOverlayOverride = selectedRegion ? overlayRegionValue(overlayGuidance, overlayItemKey(selectedRegion)) : {};
  const selectedBaseFontSize = selectedRegion ? overlayItemFontSize(selectedRegion) : 0;
  const selectedFontSize = Number(selectedOverlayOverride.font_size || selectedBaseFontSize || 0);
  // 정한 값이 없으면 실제로 그린 두께(배경이 어두우면 자동으로 두꺼워진다)를 보여 준다.
  const strokeWidthOf = (override, region) => {
    const manual = override.stroke_width;
    if (manual != null && manual !== "" && Number.isFinite(Number(manual))) return Number(manual);
    const drawn = Number(overlayLayoutEntry(selected, region)?.draw?.stroke_width);
    return Number.isFinite(drawn) ? drawn : 1;
  };
  const selectedStrokeWidth = selectedRegion ? strokeWidthOf(selectedOverlayOverride, selectedRegion) : 1;
  // 여러 Region 선택: 존재하는 Region만 남기고 기본 선택을 맨 앞에 둔다.
  const groupKeys = selectedRegion
    ? [overlayItemKey(selectedRegion), ...extraSelectedIds.filter((id) => overlayRegions.some((region) => overlayItemKey(region) === id))]
    : [];
  const isGroupSelection = groupKeys.length > 1;
  const groupRegions = groupKeys.map((key) => overlayRegions.find((region) => overlayItemKey(region) === key)).filter(Boolean);
  const groupValue = (pick) => {
    const values = groupRegions.map((region) => pick(overlayRegionValue(overlayGuidance, overlayItemKey(region)), region));
    return values.every((value) => value === values[0]) ? values[0] : null;
  };
  const groupFontSize = isGroupSelection ? groupValue((o, region) => Number(o.font_size || overlayItemFontSize(region) || 0)) : null;
  const groupFontStyle = isGroupSelection ? groupValue((o, region) => o.font_style || inferredRegionFontStyle(selected, region, fontSet)) : null;
  const statusLabel = { idle: "대기", unanalyzed: "분석 전", queued: "대기", running: "진행", done: "완료", failed: "실패", skipped: "대상 아님" };
  const inputBusy = Boolean(busyTasks.input);
  const analyzeBusy = Boolean(busyTasks.analyze);
  const guidanceBusy = Boolean(busyTasks.guidance);
  const ocrBusy = Boolean(busyTasks.ocr) || bgOcr.running;
  const overlayBusy = Boolean(busyTasks.overlay);
  const exportBusy = genQueue.summary.active;
  // 백그라운드 번역 중에는 번역 중인 페이지만 편집을 잠근다(다른 페이지는 계속 편집할 수 있다).
  // 묶음 번역 중에도 번역이 끝난 페이지는 바로 편집할 수 있다
  const selectedInBackgroundOcr = bgOcr.running && bgOcr.ids.includes(selected?.id) && !(bgOcr.finishedIds || []).includes(selected?.id);
  const selectedInImageGen = genQueue.queue.some((item) => item.status === "running" && item.sid === sessionId && item.id === selected?.id);
  // 이미지 생성(export)은 서버에서 오래 돈다. 전체를 막지 않고 생성 중인 페이지만 막는다.
  const anyBusy = routeBusy || Object.entries(busyTasks).some(([kind, value]) => value && kind !== "export") || selectedInBackgroundOcr || selectedInImageGen || Boolean(serverRunning[selected?.id]);
  const renumberBlockedReason = bgOcr.running || Object.keys(serverRunning).length || busyTasks.ocr
    ? "번역이 끝난 뒤 정리할 수 있습니다"
    : genQueue.summary.active ? "AI 통번역이 끝난 뒤 정리할 수 있습니다" : "";
  const currentIndex = selected ? Math.max(0, images.findIndex((img) => img.id === selected.id)) : -1;
  const ocrReadyImages = images.filter((img) => {
    const state = ocrStateForImage(img);
    return !img.processing_excluded && state === "idle" && Boolean(img.indexed_sheet_url) && !img.final_url;
  });
  // 확인한 페이지 집계와 번역 알림(60%·80%·마지막 페이지·자동 번역), 대사 검수 상태. 네 effect는 이 자리에서 원래 순서대로 돈다.
  const {
    dialogueReview, setDialogueReview, manualReviewedIds, toggleManualReviewed, persistDialogueReviewEntry,
    ocrPromptOff, ocrAutoStart, lastPagePrompt, setLastPagePrompt,
    ocrBatchCandidates, ocrReachedMilestone, showOcrPrompt,
    translateRemainingFromLastPage, dismissOcrPrompt, markOcrMilestone, setProjectOcrAutoStart, changeOcrPromptOff,
  } = useReviewProgress({
    sessionId, selected, activeTab, guidanceDirty, images, ocrReadyImages, bgOcr, ocrBusy, startBackgroundOcr, onSaveError: setStatus,
  });
  useEffect(() => {
    const rid = dialogueConfirmAfterCommitRef.current;
    if (!rid || !selected) return;
    dialogueConfirmAfterCommitRef.current = null;
    const row = dialogueRows().find((item) => item.rid === String(rid));
    if (row && row.status !== "ok") setDialogueStatus(rid, "ok", { toggle: false });
  });
  // 대기열: 바로 번역할 수 있는 페이지 다음에 영역 분석 전 페이지를 둔다
  const ocrUnanalyzedImages = images.filter((img) => ocrStateForImage(img) === "unanalyzed");
  const ocrQueueImages = [...ocrReadyImages, ...ocrUnanalyzedImages];
  const ocrInProgressImages = images.filter((img) => {
    const state = ocrStateForImage(img);
    return state === "running" || state === "queued";
  });
  const successImages = images.filter((img) => {
    const state = ocrStateForImage(img);
    return state === "done" || state === "skipped";
  });
  const ocrNeedsAttentionImages = images.filter((img) => {
    const state = ocrStateForImage(img);
    return state === "failed";
  });
  const askPageIds = useMemo(() => {
    const ids = new Set();
    Object.entries(dialogueReview || {}).forEach(([key, entry]) => {
      if (entry?.status === "ask") {
        const pageId = key.split("|")[0];
        if (pageId) ids.add(pageId);
      }
    });
    return ids;
  }, [dialogueReview]);
  const filmstripAttentionCount = ocrNeedsAttentionImages.length + askPageIds.size;
  const finalImages = images.filter((img) => Boolean(img.final_url));
  const noResultImages = images.filter((img) => !img.processing_excluded && !img.final_url);
  const excludedWithoutFinal = images.filter((img) => img.processing_excluded && !img.final_url).length;
  const aiGeneratedCount = images.filter((img) => isAiTranslatedFinal(img)).length;
  const missingFinalImages = images.filter((img) => !img.processing_excluded && (!img.final_url || isImageGenerationFallback(img)));
  const selectedExportMissingIds = exportGenerateIds.filter((id) => missingFinalImages.some((img) => img.id === id));
  const exportFocusedImage = images.find((img) => img.id === exportFocusedId) || selected || missingFinalImages[0];
  const exportFocusedIsGenerated = isImageGenerationFallback(exportFocusedImage);
  const exportPreviewUrl = exportFocusedImage?.final_url || exportFocusedImage?.input_url || "";
  // Region List는 Tab 순서와 같은 읽는 순서(파이프라인이 매긴 region id 순)로 고정한다.
  useEffect(() => {
    // 목록 순서를 고정했으므로, 선택이 바뀌면 그 행이 보이도록만 스크롤한다.
    document.querySelector(".region-quick-item.active")?.scrollIntoView({ block: "nearest" });
  }, [selectedRegionId]);
  const forceDropLabel = ocrBusy ? "번역 중에는 놓을 수 없습니다." : "다른 목록의 파일을 여기로 끌어 놓으면 그 페이지만 다시 번역합니다.";

  // 비동기 응답이 어느 세션 것인지 판별하려면 세션 id를 ref에도 즉시 반영해야 한다.
  // inheritLastRoute: 방금 만든 새 프로젝트만 마지막으로 고른 AI 경로로 시작한다(기존 프로젝트를 열 때는 저장된 값만 쓴다).
  function setSessionTracked(nextSessionId, { inheritLastRoute = false } = {}) {
    const sid = nextSessionId || "";
    if (sid !== sessionIdRef.current) {
      // 다른 프로젝트로 바꾸면 이전 프로젝트의 페이지 목록·선택을 같은 render에서 비운다.
      // 그대로 두면 새 세션 id와 이전 페이지 id로 페이지 상세·화자 요청이 나가 404가 난다.
      setImages([]);
      setSelectedId("");
      selectedIdRef.current = "";
      setImageRoutes(pendingImageRoutesRef.current || {});
    }
    sessionIdRef.current = sid;
    setSessionId(sid);
    pageDetailRequestRef.current += 1;
    setPageDetail(null);
    const saved = readSessionSettings(sid);
    setExtraPrompt(typeof saved.extraPrompt === "string" ? saved.extraPrompt : "");
    let route = typeof saved.ocrModel === "string" ? saved.ocrModel : "";
    if (!route && inheritLastRoute) {
      // 새 프로젝트: 홈에서 고른 경로를 프로젝트에 남긴다(세션 상세를 처음 읽을 때 서버로 한 번 저장된다)
      route = readLastOcrModel();
      if (route) writeSessionSettings(sid, { ocrModel: route });
    }
    setOcrModel(route);
  }

  // 글자 크기 프리셋을 바꾸면 서버가 저장한 뒤 이미 그린 페이지를 모두 새 배수로 다시 그린다(유료 호출 없음).
  async function changeFontScalePreset(preset) {
    const sid = sessionIdRef.current;
    if (!preset || preset === fontScalePreset || fontScaleBusy) return;
    const previous = fontScalePreset;
    setFontScalePreset(preset);
    if (!sid) { pendingFontScaleRef.current = preset; return; }
    const label = FONT_SCALE_PRESETS.find((item) => item.id === preset)?.label || preset;
    if (!await redrawWithFontSettings(sid, { preset }, label, "글자 크기")) setFontScalePreset(previous);
  }

  // 프로젝트 폰트 세트를 바꾸면 서버가 저장한 뒤 이미 그린 페이지를 모두 새 세트로 다시 그린다(유료 호출 없음).
  async function changeFontSet(nextSet) {
    const sid = sessionIdRef.current;
    if (!nextSet || nextSet === fontSet || fontScaleBusy) return;
    const previous = fontSet;
    const previousFontPath = fontPath;
    const nextMeta = fontSets.find((item) => item.id === nextSet);
    setFontSet(nextSet);
    if (nextMeta?.default_font) setFontPath(nextMeta.default_font);
    if (!sid) { pendingFontSetRef.current = nextSet; return; }
    const label = nextMeta?.label || nextSet;
    if (!await redrawWithFontSettings(sid, { font_set: nextSet }, label, "폰트 세트")) {
      setFontSet(previous);
      setFontPath(previousFontPath);
    }
  }

  // 대표 글자 크기를 정하면 자동 크기가 ±20% 안인 대사를 모두 그 크기로 맞춰 다시 그린다. 빈 값이면 끈다.
  async function applyBodyFontPt(value = bodyFontDraft) {
    const sid = sessionIdRef.current;
    const next = value === "" ? "" : Math.round(Number(value));
    if (!sid || fontScaleBusy || next === bodyFontPt) return;
    if (await redrawWithFontSettings(sid, { body_font_pt: next || 0 }, next ? `대표 ${next}pt` : "대표 크기 없음", "글자 크기") && sessionIdRef.current === sid) {
      setBodyFontPt(next);
      setBodyFontDraft(next);
    }
  }

  // 홈의 "전체 다시 그리기": 편집기를 열지 않고 프로젝트 하나를 고른 설정으로 다시 그린다. 한 번에 하나만 돌린다.
  function openProjectRedraw(recent) {
    setRecentMenuId("");
    setProjectRedraw((job) => job?.running ? { ...job, open: true } : { recent, open: true, running: false, done: 0, total: 0 });
  }

  async function startProjectRedraw(recent, settings) {
    const sid = recent.session_id;
    const title = recent.project_name || recent.source_folder_name || "이름 없는 프로젝트";
    const patch = (change) => setProjectRedraw((job) => job?.recent.session_id === sid ? { ...job, ...change } : job);
    // 바꾸지 않은 값은 보내지 않는다. 기본값을 따르던 프로젝트가 지금 기본값으로 굳지 않게 한다.
    const changed = {
      ...(settings.font_set !== recent.font_set ? { font_set: settings.font_set } : {}),
      ...(settings.preset !== recent.font_scale_preset ? { preset: settings.preset } : {}),
    };
    patch({ running: true, done: 0, total: 0, error: "" });
    try {
      let result = null;
      const failures = [];
      await apiStream("/api/session/overlay-font-scale", { method: "POST", body: JSON.stringify({ session_id: sid, redraw: true, ...changed }) }, (event) => {
        collectRedrawFailure(failures, event);
        if (event.type === "start") patch({ total: event.total });
        if (event.type === "progress") patch({ done: event.done });
        if (event.type === "complete") result = event;
      });
      if (!result) throw new Error("서버 연결이 끊겨 끝까지 그리지 못했습니다. 다시 실행하세요.");
      patch({ running: false, result, failures });
      setStatus(`‘${title}’ ${result.rendered}장을 다시 그렸습니다${result.failed ? ` (실패 ${result.failed}장)` : ""}.`);
      if (sessionIdRef.current === sid) {
        if (changed.preset) setFontScalePreset(changed.preset);
        if (changed.font_set) {
          setFontSet(changed.font_set);
          const nextFont = fontSets.find((item) => item.id === changed.font_set)?.default_font;
          if (nextFont) setFontPath(nextFont);
        }
        await refresh(sid);
      }
    } catch (err) {
      const message = String(err.message || err);
      patch({ running: false, error: message });
      setStatus(`‘${title}’ 전체 다시 그리기 실패: ${message}`);
    }
    refreshRecentSessions();
  }

  // 상태줄 문구는 다음 작업에 바로 덮이므로, 실패한 쪽은 창으로 알리고 그 쪽으로 옮겨 준다.
  async function showRedrawFailures(sid, failures) {
    const go = await askConfirm({
      title: `다시 그리지 못한 쪽 ${failures.length}장`,
      message: `${redrawFailureLines(failures, images).join("\n")}\n\n이전 그림이 그대로 남아 있습니다. 그 쪽에서 '글자 입히기 적용'을 누르면 다시 그립니다.`,
      confirmLabel: "그 쪽으로 이동",
      cancelLabel: "닫기",
    });
    const image = images.find((item) => item.id === failures[0].id);
    if (!go || !image || sessionIdRef.current !== sid) return;
    setActiveTab("overlay");
    // 다시 그리는 동안 고친 가이드가 있으면 이동 전에 묻도록, 시작할 때가 아니라 지금의 이동 함수를 쓴다.
    await selectImageRef.current(image);
  }

  // 설정은 그대로 두고 이 프로젝트의 그려 둔 페이지를 모두 다시 그린다. 폰트 기준이 바뀐 뒤 페이지마다 적용하지 않아도 되게 한다.
  async function redrawAllPages(settings = {}) {
    const sid = sessionIdRef.current;
    if (!sid || fontScaleBusy) return;
    setFontScaleBusy(true);
    try {
      flushOverlayDraft();
      saveOverlayEdits();
      // 방금 고친 글이 빠지지 않게, 저장 중인 편집이 끝난 뒤 그린다.
      const saved = await Promise.all([...pendingOverlaySavesRef.current.values()]);
      if (saved.includes(false)) throw new Error("저장하지 못한 글자 편집이 있습니다. 편집을 저장한 뒤 다시 누르세요.");
      let result = null;
      const failures = [];
      await apiStream("/api/session/overlay-font-scale", { method: "POST", body: JSON.stringify({ session_id: sid, redraw: true, ...settings, font_path: fontPath || null }) }, (event) => {
        collectRedrawFailure(failures, event);
        if (event.type === "complete") result = event;
        if (event.type === "progress" && sessionIdRef.current === sid) setStatus(`전체 다시 그리는 중 ${event.done}/${event.total}`);
      });
      if (!result) throw new Error("서버 연결이 끊겨 끝까지 그리지 못했습니다. 다시 누르세요.");
      if (sessionIdRef.current !== sid) return;
      await refresh(sid);
      setStatus(`${result.rendered}장을 지금 폰트 기준으로 다시 그렸습니다${result.failed ? ` (실패 ${result.failed}장)` : ""}.`);
      if (failures.length) showRedrawFailures(sid, failures);
    } catch (err) {
      setStatus(`전체 다시 그리기 실패: ${String(err.message || err)}`);
    } finally {
      setFontScaleBusy(false);
    }
  }

  async function redrawWithFontSettings(sid, settings, label, subject = "글자 크기") {
    setFontScaleBusy(true);
    try {
      let result = null;
      const failures = [];
      await apiStream("/api/session/overlay-font-scale", { method: "POST", body: JSON.stringify({ session_id: sid, ...settings, font_path: fontPath || null }) }, (event) => {
        collectRedrawFailure(failures, event);
        if (sessionIdRef.current !== sid) return;
        if (event.type === "start") setStatus(`${subject}를 '${label}'로 바꾸고 ${event.total}장을 다시 그립니다.`);
        if (event.type === "progress") setStatus(`${subject} '${label}' 다시 그리는 중 ${event.done}/${event.total}`);
        if (event.type === "complete") result = event;
      });
      if (sessionIdRef.current !== sid) return true;
      await refresh(sid);
      setStatus(result ? `${subject}를 '${label}'로 바꿨습니다. ${result.rendered}장을 다시 그렸습니다${result.failed ? ` (실패 ${result.failed}장)` : ""}.` : `${subject}를 '${label}'로 바꿨습니다.`);
      if (failures.length) showRedrawFailures(sid, failures);
      return true;
    } catch (err) {
      setStatus(`${subject} 변경 실패: ${String(err.message || err)}`);
      return false;
    } finally {
      setFontScaleBusy(false);
    }
  }

  function updateExtraPrompt(value) {
    setExtraPrompt(value);
    writeSessionSettings(sessionIdRef.current, { extraPrompt: value });
  }

  // 상단 배지에서 번역 경로를 바꾼다. 이미 번역된 페이지는 건드리지 않고 앞으로 번역하는 페이지부터 적용된다.
  function changeOcrRoute(value) {
    if (!value || value === effectiveOcrModel) return;
    updateOcrModel(value);
    const label = (ocrModels.find((model) => model.id === value)?.label || value).replace(/\s*\(.*\)$/, "");
    const translated = images.filter((img) => img.has_integrated_json).length;
    setStatus(`번역 경로를 ${label}(으)로 바꿨습니다. 이미 번역된 ${translated}장은 그대로 두고, 앞으로 번역하는 페이지부터 이 경로로 처리합니다.`);
  }

  function updateOcrModel(value) {
    setOcrModel(value);
    writeSessionSettings(sessionIdRef.current, { ocrModel: value });
    // 다른 기기·일괄 스크립트도 같은 경로를 타도록 프로젝트에 저장한다(기본 모델이면 비운다)
    const sid = sessionIdRef.current;
    if (sid) api("/api/session/ocr-model", { method: "POST", body: JSON.stringify({ session_id: sid, ocr_model: value === ocrDefaultModel ? "" : value }) })
      .catch((err) => setStatus(`OCR·번역 모델 저장 실패: ${String(err.message || err)}`));
    writeLastOcrModel(value);
  }

  // 통번역·AI 지우개·효과음 다시 그리기의 이미지 경로. 이미 만든 결과는 그대로 두고 다음 작업부터 적용된다.
  async function changeImageRoute(job, route) {
    const previous = imageRoutes;
    const next = { ...previous, [job]: route };
    setImageRoutes((current) => ({ ...current, [job]: route }));
    const sid = sessionIdRef.current;
    if (!sid) { pendingImageRoutesRef.current = { ...pendingImageRoutesRef.current, [job]: route }; return; }
    try {
      await api("/api/session/image-routes", { method: "POST", body: JSON.stringify({ session_id: sid, routes: { [job]: route } }) });
      setStatus(`${imageCatalog?.jobs?.[job]?.label || job} 경로를 ${routeInfo(imageCatalog, next, job)?.label || "기본값"}(으)로 저장했습니다. 다음 작업부터 적용됩니다.`);
    } catch (err) {
      if (sessionIdRef.current === sid) setImageRoutes((current) => ({ ...current, [job]: previous[job] || "" }));
      setStatus(`이미지 경로 저장 실패: ${String(err.message || err)}`);
    }
  }

  // 서버 기본값과 같으면 null을 보내 백엔드 기본 동작(--model 생략)을 유지한다.
  function ocrModelForRequest() {
    return effectiveOcrModel && effectiveOcrModel !== ocrDefaultModel ? effectiveOcrModel : null;
  }

  function selectedRegionRefValue() {
    return selectedRegionId || selectedRegionIdRef.current || null;
  }

  function setSelectedRegionTracked(nextId) {
    selectedRegionIdRef.current = nextId || null;
    setSelectedRegionId(nextId || null);
    setExtraSelectedIds((items) => (items.length ? [] : items));
  }

  // 드래그 사각형으로 고른 Region들. additive면 기존 선택에 더하고, 아니면 이것들로 바꾼다.
  function selectRegionsInGroup(keys, additive) {
    const current = additive ? [selectedRegionIdRef.current, ...extraSelectedIds].filter(Boolean).map(String) : [];
    const merged = [...new Set([...current, ...keys.map(String)])];
    if (!merged.length) return;
    selectedRegionIdRef.current = merged[0];
    setSelectedRegionId(merged[0]);
    setExtraSelectedIds(merged.slice(1));
  }

  // 여러 Region 선택에 더하거나 뺀다. 첫 번째가 기본 선택(Selected Region 표시)이다.
  function toggleRegionInGroup(rid) {
    const key = rid ? String(rid) : "";
    if (!key) return;
    const primary = selectedRegionIdRef.current ? String(selectedRegionIdRef.current) : "";
    if (!primary) {
      selectedRegionIdRef.current = key;
      setSelectedRegionId(key);
      return;
    }
    if (key === primary) {
      const [nextPrimary, ...rest] = extraSelectedIds;
      if (!nextPrimary) return;
      selectedRegionIdRef.current = nextPrimary;
      setSelectedRegionId(nextPrimary);
      setExtraSelectedIds(rest);
      return;
    }
    setExtraSelectedIds((items) => (items.includes(key) ? items.filter((item) => item !== key) : [...items, key]));
  }

  function resetGuidanceHistory() {
    setGuidanceUndoStack([]);
    setGuidanceRedoStack([]);
  }

  function setGuidanceTracked(nextGuidance, label = "가이드 편집") {
    const previous = currentGuidanceRef.current || defaultGuidance(null);
    const resolved = typeof nextGuidance === "function" ? nextGuidance(previous) : nextGuidance;
    if (guidanceEquals(previous, resolved)) return;
    setGuidanceUndoStack((items) => [...items.slice(-29), { guidance: cloneJson(previous), label }]);
    setGuidanceRedoStack([]);
    currentGuidanceRef.current = cloneJson(resolved);
    setGuidance(cloneJson(resolved));
  }

  function undoGuidance() {
    const previousItem = guidanceUndoStack[guidanceUndoStack.length - 1];
    if (!previousItem && (undoDrawingDelete() || undoAutoAppliedDelete())) return;
    if (!previousItem) {
      // 이미 적용한 가이드를 여기서 지우면 방금 한 일이 아닌 옛 가이드가 사라진다. 적용한 항목은 편집 기록 목록에서 골라 지운다.
      setStatus("되돌릴 편집이 없습니다. 적용한 가이드는 '편집 기록'에서 지울 수 있습니다.");
      return;
    }
    const current = currentGuidanceRef.current || defaultGuidance(null);
    setGuidanceUndoStack((items) => items.slice(0, -1));
    setGuidanceRedoStack((items) => [...items.slice(-29), { guidance: cloneJson(current), label: previousItem.label }]);
    currentGuidanceRef.current = cloneJson(previousItem.guidance);
    setGuidance(cloneJson(previousItem.guidance));
    setStatus(`실행 취소: ${previousItem.label}`);
  }

  function redoGuidance() {
    const nextItem = guidanceRedoStack[guidanceRedoStack.length - 1];
    if (!nextItem) {
      setStatus("다시 실행할 편집이 없습니다");
      return;
    }
    const current = currentGuidanceRef.current || defaultGuidance(null);
    setGuidanceRedoStack((items) => items.slice(0, -1));
    setGuidanceUndoStack((items) => [...items.slice(-29), { guidance: cloneJson(current), label: nextItem.label }]);
    currentGuidanceRef.current = cloneJson(nextItem.guidance);
    setGuidance(cloneJson(nextItem.guidance));
    setStatus(`다시 실행: ${nextItem.label}`);
  }

  function jumpGuidanceUndo(targetIndex) {
    // targetIndex(0-based in guidanceUndoStack)의 스냅샷까지 한 번에 되돌린다.
    if (targetIndex < 0 || targetIndex >= guidanceUndoStack.length) return;
    const current = currentGuidanceRef.current || defaultGuidance(null);
    const chosen = guidanceUndoStack[targetIndex];
    const popped = guidanceUndoStack.slice(targetIndex + 1);
    const nextRedo = [
      ...guidanceRedoStack,
      { guidance: cloneJson(current), label: guidanceUndoStack[guidanceUndoStack.length - 1]?.label || "편집" },
      ...popped.reverse().map((item) => ({ guidance: cloneJson(item.guidance), label: item.label })),
    ].slice(-30);
    setGuidanceUndoStack(guidanceUndoStack.slice(0, targetIndex));
    setGuidanceRedoStack(nextRedo);
    currentGuidanceRef.current = cloneJson(chosen.guidance);
    setGuidance(cloneJson(chosen.guidance));
    setStatus(`실행 취소: ${chosen.label} 이전으로 복원`);
  }

  function jumpGuidanceRedo(targetIndex) {
    // targetIndex(0-based in guidanceRedoStack, 끝이 가장 최근 Undo)까지 다시 실행한다.
    if (targetIndex < 0 || targetIndex >= guidanceRedoStack.length) return;
    const current = currentGuidanceRef.current || defaultGuidance(null);
    const chosen = guidanceRedoStack[targetIndex];
    const skipped = guidanceRedoStack.slice(targetIndex + 1);
    const nextUndo = [
      ...guidanceUndoStack,
      { guidance: cloneJson(current), label: chosen.label },
      ...skipped.reverse().map((item) => ({ guidance: cloneJson(item.guidance), label: item.label })),
    ].slice(-30);
    setGuidanceUndoStack(nextUndo);
    setGuidanceRedoStack(guidanceRedoStack.slice(0, targetIndex));
    currentGuidanceRef.current = cloneJson(chosen.guidance);
    setGuidance(cloneJson(chosen.guidance));
    setStatus(`다시 실행: ${chosen.label}`);
  }

  function setGuidanceDirect(nextGuidance, statusText) {
    const resolved = cloneJson(nextGuidance || defaultGuidance(null));
    currentGuidanceRef.current = resolved;
    setGuidance(resolved);
    setStatus(statusText);
  }

  function updateOverlayRegion(rid, patch, historyKey = null) {
    if (!rid) return;
    const key = String(rid);
    setOverlayGuidanceTracked((current) => {
      const previousRegion = normalizeOverlayRegionOverride(((current || {}).regions || {})[key] || {});
      const patchValue = typeof patch === "function" ? patch(previousRegion) : patch;
      return {
        ...(current || { regions: {} }),
        regions: {
          ...((current || {}).regions || {}),
          [key]: normalizeOverlayRegionOverride({
            ...previousRegion,
            ...(patchValue || {}),
          }),
        },
      };
    }, { historyKey });
  }

  // 여러 Region에 같은 스타일 patch를 한 번의 편집(Undo 한 단계)으로 적용한다. 글자 내용은 건드리지 않는다.
  function updateOverlayRegions(keys, patch, historyKey = null) {
    const targets = [...new Set(keys.filter(Boolean).map(String))];
    if (!targets.length) return;
    setOverlayGuidanceTracked((current) => {
      const regions = { ...((current || {}).regions || {}) };
      targets.forEach((key) => {
        const previousRegion = normalizeOverlayRegionOverride(regions[key] || {});
        const patchValue = typeof patch === "function" ? patch(previousRegion, key) : patch;
        regions[key] = normalizeOverlayRegionOverride({ ...previousRegion, ...(patchValue || {}) });
      });
      return { ...(current || { regions: {} }), regions };
    }, { historyKey });
  }

  function overlayImageBounds() {
    const allRects = overlayRegions
      .flatMap((item) => [item.safe_text_rect, item.unboxed_rect, item.bubble_rect, item.source_rect])
      .filter((item) => Array.isArray(item) && item.length === 4);
    const inferredWidth = Math.max(0, ...allRects.map((item) => Number(item[0]) + Number(item[2])));
    const inferredHeight = Math.max(0, ...allRects.map((item) => Number(item[1]) + Number(item[3])));
    return {
      width: Number(selected?.width || selected?.image_width || selected?.regions?.image_width || inferredWidth || 0),
      height: Number(selected?.height || selected?.image_height || selected?.regions?.image_height || inferredHeight || 0),
    };
  }

  function regionBaseSafeRect(region) {
    if (!region) return [0, 0, OVERLAY_MIN_RECT_SIZE, OVERLAY_MIN_RECT_SIZE];
    return region.safe_text_rect || region.unboxed_rect || region.bubble_rect || region.source_rect || [0, 0, OVERLAY_MIN_RECT_SIZE, OVERLAY_MIN_RECT_SIZE];
  }

  function clampOverlayRect(rect) {
    const bounds = overlayImageBounds();
    const width = Math.max(OVERLAY_MIN_RECT_SIZE, Math.round(Number(rect[2]) || OVERLAY_MIN_RECT_SIZE));
    const height = Math.max(OVERLAY_MIN_RECT_SIZE, Math.round(Number(rect[3]) || OVERLAY_MIN_RECT_SIZE));
    if (bounds.width > 0 && bounds.height > 0) {
      const w = Math.min(width, bounds.width);
      const h = Math.min(height, bounds.height);
      return [
        Math.round(Math.min(Math.max(0, Number(rect[0]) || 0), Math.max(0, bounds.width - w))),
        Math.round(Math.min(Math.max(0, Number(rect[1]) || 0), Math.max(0, bounds.height - h))),
        w,
        h,
      ];
    }
    return [
      Math.round(Number(rect[0]) || 0),
      Math.round(Number(rect[1]) || 0),
      width,
      height,
    ];
  }

  function bumpOverlayEditVersion() {
    setOverlayEditVersion((version) => {
      const nextVersion = version + 1;
      overlayEditVersionRef.current = nextVersion;
      return nextVersion;
    });
  }

  // options.historyKey: 같은 key의 연속 변경(타이핑, 회전 드래그, 방향키 이동)은 기록 한 칸으로 묶는다.
  function setOverlayGuidanceTracked(nextGuidance, options = {}) {
    setOverlayGuidance((current) => {
      const requested = typeof nextGuidance === "function" ? nextGuidance(current || { regions: {} }) : nextGuidance;
      // 영역을 처음 고칠 때 그때의 렌더 글자 크기·줄을 함께 고정한다(이후 자동 재배치 없음).
      // 이 함수는 오래된 렌더의 처리기에서도 불리므로 페이지를 closure의 selected가 아니라 ref에서 읽는다.
      // closure 값을 쓰면 다른 페이지의 같은 키(tg:5 등) 글·크기가 이 페이지에 고정된다(사망플래그 2권 00062).
      const resolved = normalizeOverlayGuidance(pinAutoLayoutOnFirstEdit(current || { regions: {} }, requested, selectedRef.current));
      if (guidanceEquals(current || {}, resolved || {})) return current;
      recordOverlayHistory(current, options?.historyKey);
      bumpOverlayEditVersion();
      return resolved;
    });
  }

  function resetOverlayHistory() {
    overlayHistoryRef.current = emptyOverlayHistory();
  }

  function recordOverlayHistory(previous, historyKey) {
    recordOverlayHistoryEntry(overlayHistoryRef.current, previous, historyKey);
  }

  function stepOverlayHistory(direction) {
    const history = overlayHistoryRef.current;
    const from = direction < 0 ? history.undo : history.redo;
    if (!from.length) {
      setStatus(direction < 0 ? "되돌릴 편집이 없습니다" : "다시 실행할 편집이 없습니다");
      return;
    }
    const target = takeOverlayHistoryStep(history, direction, cloneJson(overlayGuidanceRef.current || {}));
    const next = normalizeOverlayGuidance(cloneJson(target));
    overlayGuidanceRef.current = next;
    setOverlayGuidance(next);
    // 일반 편집과 같은 경로로 auto preview가 다시 render한다.
    bumpOverlayEditVersion();
    setStatus(`${direction < 0 ? "실행 취소" : "다시 실행"} (남은 실행 취소 ${history.undo.length} · 다시 실행 ${history.redo.length})`);
  }

  const WRITING_MODE_LABELS = { horizontal: "가로", vertical: "세로" };

  // O 키: 가로 ↔ 세로. 여러 박스를 골랐으면 고른 박스를 모두 같은 방향으로 맞춘다.
  function cycleOverlayWritingMode() {
    const rid = selectedRegionRefValue();
    if (!rid) return;
    const region = overlayRegions.find((item) => overlayItemKey(item) === String(rid));
    const choice = overlayWritingModeChoice(overlayRegionValue(overlayGuidance, rid), region ? overlayLayoutEntry(selected, region) : null);
    const next = choice === "vertical" ? "horizontal" : "vertical";
    updateOverlayStyle({ force_horizontal: next === "horizontal", force_vertical: next === "vertical" });
    const label = isGroupSelection ? `${groupKeys.length}개 박스` : region ? overlayItemLabel(region) : overlayKeyLabel(rid);
    showShortcutToast(`${label} 쓰기 방향: ${WRITING_MODE_LABELS[next]}`);
  }

  // Delete: 위치·크기·회전 수동값만 자동으로 되돌린다. 대사와 스타일은 유지한다.
  function resetOverlayRegionLayout(rid) {
    if (!rid) return false;
    const region = overlayRegions.find((item) => overlayItemKey(item) === String(rid));
    const override = overlayRegionValue(overlayGuidance, rid);
    const label = region ? overlayItemLabel(region) : overlayKeyLabel(rid);
    if (isFreeBoxKey(rid)) {
      // 직접 추가한 텍스트 박스는 자동 위치가 없어 회전만 되돌린다.
      if (!override.rotation_deg) setStatus(`${label} 회전 없음`);
      else { updateOverlayRegion(rid, { rotation_deg: 0 }); setStatus(`${label} 회전 초기화`); }
      return true;
    }
    if (!override.safe_text_rect && !override.rotation_deg) {
      setStatus(`${label} 수동 위치·크기·회전 없음`);
      return true;
    }
    updateOverlayRegion(rid, { safe_text_rect: null, rotation_deg: 0 });
    setStatus(`${label} 위치·크기·회전 자동으로 초기화`);
    return true;
  }

  // 박스 삭제: 고른 박스의 번역문을 그리지 않고 그 자리를 원본으로 되돌린다. 고친 글은 그대로 두므로 되살리면 돌아온다.
  // 고른 박스가 모두 삭제 상태면 되살린다.
  // 직접 추가한 텍스트 박스(free:N)는 되살릴 원본이 없으니 수동값에서 지운다(실행 취소로 되돌릴 수 있다).
  function toggleOverlayItemsHidden() {
    if (!groupKeys.length) return false;
    const freeKeys = groupKeys.filter(isFreeBoxKey);
    const boxKeys = groupKeys.filter((key) => !isFreeBoxKey(key));
    if (freeKeys.length) {
      overlayCanvasRef.current?.discardEditor?.();
      setOverlayGuidanceTracked((current) => {
        const regions = { ...((current || {}).regions || {}) };
        freeKeys.forEach((key) => { delete regions[key]; });
        return { ...(current || {}), regions };
      });
      if (!boxKeys.length) {
        setSelectedRegionTracked(null);
        setStatus(`텍스트 박스 ${freeKeys.length > 1 ? `${freeKeys.length}개` : overlayKeyLabel(freeKeys[0])} 삭제 (실행 취소로 되돌릴 수 있음)`);
        return true;
      }
    }
    const hide = !boxKeys.every((key) => isOverlayItemHidden(overlayRegionValue(overlayGuidance, key)));
    updateOverlayRegions(boxKeys, { restore_original: hide ? true : undefined });
    if (freeKeys.length) setSelectedRegionTracked(boxKeys[0]);
    const label = boxKeys.length > 1 ? `${boxKeys.length}개 박스` : overlayKeyLabel(boxKeys[0]);
    if (!hide) { hideShortcutToast(); setStatus(`${label} 되살림`); return true; }
    // 상태 줄은 자동 적용 문구가 바로 덮으므로, 지운 사실과 되살리기를 알림으로 따로 보여 준다.
    const imageId = selectedIdRef.current;
    showShortcutToast(`${label} 삭제: 원본으로 되돌렸습니다`, {
      label: "되살리기",
      onClick: () => {
        // 알림이 떠 있는 동안 다른 쪽으로 넘어갔으면 그 쪽의 같은 번호 박스를 건드리지 않는다.
        if (selectedIdRef.current !== imageId) { setStatus("박스를 지운 쪽으로 돌아가 '박스 되살리기'를 눌러 주세요"); return; }
        updateOverlayRegions(boxKeys, { restore_original: undefined });
        setStatus(`${label} 되살림`);
      },
    });
    return true;
  }

  function selectGuidanceRegion(region, index, total) {
    setSelectedTg(null);
    setSelectedGuidanceRegionId(regionId(region));
    editorCanvasRef.current?.ensureRegionVisible(region);
    setStatus(`R${regionId(region)} 선택 (${index + 1}/${total})`);
    return true;
  }

  // 영역 분석 탭: 읽는 순서(region 번호)로 이동. onlyBoundary면 경계 기반 영역만 고른다.
  // noWrap: 화자 지정 뒤 다음 R로 넘어갈 때는 마지막 R에서 처음으로 돌아가지 않는다
  function cycleGuidanceRegion(step, noWrap = false) {
    const list = guidanceRegions;
    if (!list.length) return false;
    const current = selectedGuidanceRegion ? regionId(selectedGuidanceRegion) : null;
    let next;
    if (current == null) next = step > 0 ? list[0] : list[list.length - 1];
    else if (step > 0) next = list.find((region) => regionId(region) > current);
    else next = [...list].reverse().find((region) => regionId(region) < current);
    if (!next) {
      if (noWrap) return false;
      next = step > 0 ? list[0] : list[list.length - 1];
    }
    return selectGuidanceRegion(next, list.indexOf(next), list.length);
  }

  // 대사 리스트 행: overlayRegions 순서(읽는 순서)를 그대로 쓴다. 키는 영역 참조 기반 overlay 키다.
  function dialogueRows() {
    if (!selected) return [];
    return overlayRegions.map((region) => {
      const rid = overlayItemKey(region);
      const override = overlayRegionValue(overlayGuidance, rid);
      const cluster = regionCluster(selected, region);
      const preserved = isPreserveOriginal(region, cluster) && !String(override.text_override || "").trim();
      const translation = String(override.text_override ?? baseRegionText(selected, region) ?? "").trim();
      const original = String(cluster?.text || "").trim();
      const saved = dialogueReview[`${selected.id}|${rid}`];
      const manualSize = Number(override.font_size);
      const fontSizeManual = Number.isFinite(manualSize) && manualSize > 0;
      const fontSize = fontSizeManual ? Math.round(manualSize) : overlayItemFontSize(region);
      const layoutEntry = overlayLayoutEntry(selected, region);
      const warnings = [];
      if (!translation && !preserved) warnings.push("빈 번역");
      if (layoutEntry?.overflow) warnings.push("넘침");
      if (layoutEntry?.min_font_clamped) warnings.push("최소 크기");
      return {
        rid,
        region: preserved ? { ...region, preserve_original: true } : region,
        label: overlayItemLabel(region),
        fontSize: pxToPt(fontSize, selected),
        fontSizeManual,
        original,
        translation: translation || (preserved ? "(원본 유지)" : ""),
        warnings,
        status: saved && saved.text === translation ? saved.status : "none",
      };
    });
  }

  function setDialogueStatus(rid, status, { toggle = true } = {}) {
    const row = dialogueRows().find((item) => item.rid === String(rid));
    if (!row || !selected) return false;
    const key = `${selected.id}|${row.rid}`;
    const removing = Boolean(toggle && row.status === status);
    const nextEntry = removing ? null : { status, text: row.translation };
    setDialogueReview((current) => {
      const next = { ...current };
      if (removing) delete next[key];
      else next[key] = nextEntry;
      writeStored(`ct.dialogueReview.${sessionId || ""}`, next);
      return next;
    });
    persistDialogueReviewEntry(key, nextEntry);
    return true;
  }

  function selectDialogueRow(rid, event) {
    if (event && (event.shiftKey || event.metaKey || event.ctrlKey)) { toggleRegionInGroup(rid); return; }
    setSelectedRegionTracked(rid);
    overlayCanvasRef.current?.ensureRegionVisible(rid);
  }

  function jumpToNextNeedsReviewPage() {
    if (!images.length) return;
    const total = images.length;
    const start = currentIndex >= 0 ? currentIndex : -1;
    // 1순위: 질문 대사가 있는 다음 페이지, 2순위: 아직 수동 검토 완료가 아닌 다음 페이지
    for (const mode of ["ask", "unreviewed"]) {
      for (let step = 1; step <= total; step += 1) {
        const idx = (start + step) % total;
        const img = images[idx];
        if (!img || img.processing_excluded) continue;
        if (mode === "ask" && askPageIds.has(img.id)) {
          selectImage(img);
          setStatus(`질문 표시가 있는 ${idx + 1}쪽(${img.name || img.id})으로 이동했습니다.`);
          return;
        }
        if (mode === "unreviewed" && !manualReviewedIds.has(img.id) && (activeTab !== "overlay" || img.final_url)) {
          selectImage(img);
          setStatus(`미검토 ${idx + 1}쪽(${img.name || img.id})으로 이동했습니다.`);
          return;
        }
      }
    }
    setStatus("모든 처리 대상 페이지의 수동 검토가 완료되었습니다.");
  }

  function moveDialogue(step) {
    const rows = dialogueRows();
    const visible = rows.filter((row) => dialogueFilterMatches(row, dialogueFilter));
    if (!visible.length) return false;
    const currentKey = selectedRegionRefValue();
    const fullIndex = rows.findIndex((row) => row.rid === String(currentKey));
    // 필터 밖 행이 선택돼 있으면 전체 순서에서 그 앞뒤에 있는 보이는 행으로 간다.
    const candidates = visible.filter((row) => {
      const index = rows.indexOf(row);
      return step > 0 ? index > fullIndex : index < fullIndex;
    });
    const target = fullIndex < 0 ? (step > 0 ? visible[0] : visible[visible.length - 1]) : (step > 0 ? candidates[0] : candidates[candidates.length - 1]);
    if (!target) {
      setStatus(step > 0 ? "마지막 대사입니다" : "첫 대사입니다");
      return true;
    }
    setSelectedRegionTracked(target.rid);
    overlayCanvasRef.current?.ensureRegionVisible(target.rid);
    setStatus(`${target.label} 선택 (${rows.indexOf(target) + 1}/${rows.length})`);
    return true;
  }

  // Y: 고칠 게 없으면 확인으로 표시하고 다음 대사로 넘어간다.
  function confirmDialogueAndNext() {
    const rid = selectedRegionRefValue();
    if (!rid || !setDialogueStatus(rid, "ok", { toggle: false })) return false;
    moveDialogue(1);
    return true;
  }

  function cycleOverlayRegion(step) {
    const keys = overlayRegions.map((item) => overlayItemKey(item));
    if (!keys.length) return false;
    const currentKey = selectedRegionRefValue();
    const index = currentKey ? keys.indexOf(String(currentKey)) : -1;
    const nextIndex = index < 0
      ? (step > 0 ? 0 : keys.length - 1)
      : (index + step + keys.length) % keys.length;
    const nextKey = keys[nextIndex];
    setSelectedRegionTracked(nextKey);
    overlayCanvasRef.current?.ensureRegionVisible(nextKey);
    const region = overlayRegions[nextIndex];
    setStatus(`${overlayItemLabel(region)} 선택 (${nextIndex + 1}/${keys.length})`);
    return true;
  }

  function updateFontPath(nextFontPath) {
    setFontPath(nextFontPath);
    if (activeTab === "overlay" && canRenderOverlayImage(selected)) bumpOverlayEditVersion();
  }

  function fontStyleName(style) {
    return FONT_STYLES.find(([id]) => id === style)?.[2] || style;
  }

  function cycleOverlayFontStyle(rid, currentStyle) {
    if (!rid) return;
    const currentIndex = Math.max(0, FONT_STYLE_IDS.indexOf(currentStyle || "normal"));
    const nextStyle = FONT_STYLE_IDS[(currentIndex + 1) % FONT_STYLE_IDS.length];
    updateOverlayRegion(rid, overlayFontStylePatch(nextStyle));
    setStatus(`${overlayKeyLabel(rid)} 글꼴 스타일 ${fontStyleName(nextStyle)}`);
  }

  // "글꼴 후보" 창: 마지막 렌더의 글자 자리에 지금 편집 중인 글과 스타일을 얹어 여러 글꼴로 그려 달라고 한다.
  function loadFontCandidates(rid, options) {
    const region = overlayRegions.find((item) => overlayItemKey(item) === String(rid));
    const override = overlayRegionValue(overlayGuidance, rid);
    const entry = region ? overlayLayoutEntry(selected, region) : null;
    const drawn = entry?.draw || null;
    const text = String(override.text_override ?? entry?.text_layout ?? "").trim();
    const inner = [...(drawn?.inner_rect || entry?.inner_rect || [])];
    if (!text || inner.length !== 4) return Promise.reject(new Error("이 박스에 그려진 글이 없습니다. 글을 입력하고 한 번 그린 뒤 다시 열어 주세요."));
    const vertical = overlayWritingModeChoice(override, entry) === "vertical";
    // 텍스트 기반 박스는 inner가 아니라 박스 가운데에 그리므로 실제로 그린 세로 가운데를 쓴다.
    if (!vertical && Number.isFinite(drawn?.block_y) && Number.isFinite(drawn?.visual_top)) {
      inner[1] = Math.round(drawn.block_y + (drawn.visual_top + drawn.visual_bottom) / 2 - inner[3] / 2);
    }
    return api("/api/overlay/font-candidates", {
      method: "POST",
      body: JSON.stringify({
        session_id: sessionId,
        image_id: selected.id,
        text,
        font_size: Math.round(Number(override.font_size) || Number(entry.font_size) || 24),
        inner_rect: inner,
        override,
        eraser_rects: overlayEraserRects(overlayGuidance),
        stroke_width: Math.round(Number(override.stroke_width ?? drawn?.stroke_width) || 0),
        vertical,
        ...options,
      }),
    });
  }

  function pickFontCandidate(item) {
    setFontCandidateKey(null);
    updateOverlayStyle({ font_style: "etc", font_path: item.path, custom_font_path: "", font_weight: "" });
    setStatus(`${isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(fontCandidateKey)} 글꼴 ${item.label}`);
  }

  function overlayFontStylePatch(style) {
    const patch = { font_style: style };
    if (style === "etc") {
      const defaultEtcFont = fonts.find((font) => font.name === ETC_DEFAULT_FONT_NAME);
      if (defaultEtcFont) patch.font_path = defaultEtcFont.path;
    }
    if (style !== "etc") {
      patch.font_path = "";
      patch.custom_font_path = "";
      patch.font_weight = "";
    }
    return patch;
  }

  function adjustOverlayFontSize(rid, delta) {
    if (!rid) return;
    const region = overlayRegions.find((item) => overlayItemKey(item) === String(rid));
    updateOverlayRegion(rid, (current) => {
      const baseSize = Number(current.font_size || overlayItemFontSize(region) || 24);
      // delta는 pt(세로 1920px 기준) 단위다. 저장은 이 페이지 px로 한다.
      const nextSize = normalizedFontSize(stepFontPx(baseSize, delta, selected));
      setStatus(`${region ? overlayItemLabel(region) : overlayKeyLabel(rid)} 글자 크기 ${pxToPt(nextSize, selected)}pt`);
      return { font_size: nextSize };
    }, `size:${rid}`);
  }

  // 스타일 편집은 여러 선택이면 모두에, 아니면 기본 선택에만 적용한다.
  function updateOverlayStyle(patch, historyKey = null) {
    if (isGroupSelection) updateOverlayRegions(groupKeys, patch, historyKey && `${historyKey}:group`);
    else if (selectedRegionRefValue()) updateOverlayRegion(selectedRegionRefValue(), patch, historyKey && `${historyKey}:${selectedRegionRefValue()}`);
  }

  function overlayKeyAutoBold(key) {
    return inferredRegionBold(selected, overlayRegions.find((item) => overlayItemKey(item) === String(key)));
  }

  function overlayKeyBold(key) {
    return regionBoldOn(overlayRegionValue(overlayGuidance, key), overlayKeyAutoBold(key));
  }

  function setOverlayBold(keys, next) {
    updateOverlayRegions(keys, (current, key) => boldPatch(current, overlayKeyAutoBold(key), next), `bold:${keys.length > 1 ? "group" : keys[0]}`);
  }

  function adjustOverlayStyleFontSize(delta) {
    if (!isGroupSelection) {
      adjustOverlayFontSize(selectedRegionRefValue(), delta);
      return;
    }
    // 각 박스의 현재 크기에서 같은 만큼 올리고 내린다. 크기를 맞추려면 숫자 칸을 쓴다.
    updateOverlayRegions(groupKeys, (current, key) => {
      const region = overlayRegions.find((item) => overlayItemKey(item) === key);
      return { font_size: normalizedFontSize(stepFontPx(Number(current.font_size || overlayItemFontSize(region) || 24), delta, selected)) };
    }, "size:group");
    setStatus(`${groupKeys.length}개 박스 글자 크기 ${delta > 0 ? "+" : ""}${delta}pt`);
  }

  // 외곽선 두께를 1pt씩 바꾼다(0-16). 여러 박스를 골랐으면 각자의 두께에서 같은 만큼 바꾼다.
  function adjustOverlayStrokeWidth(delta) {
    const next = (px) => strokeInputPx(px, Math.min(16, Math.max(0, strokePxToPt(px, selected) + delta)), selected);
    if (!isGroupSelection) {
      updateOverlayStyle({ stroke_width: next(selectedStrokeWidth) }, "stroke");
      return;
    }
    updateOverlayRegions(groupKeys, (current, key) => ({
      stroke_width: next(strokeWidthOf(current, overlayRegions.find((item) => overlayItemKey(item) === key))),
    }), "stroke:group");
    setStatus(`${groupKeys.length}개 박스 외곽선 두께 ${delta > 0 ? "+" : ""}${delta}pt`);
  }

  function setOverlayStyleFontSize(value) {
    const size = normalizedFontSize(value);
    if (!size) return;
    updateOverlayStyle({ font_size: size }, "size");
    if (isGroupSelection) setStatus(`${groupKeys.length}개 글자 크기 ${pxToPt(size, selected)}pt로 통일`);
  }

  // 고른 박스를 프로젝트 대표 크기로 맞춘다. 크기 조절과 따로 되돌릴 수 있게 기록을 묶지 않는다.
  function applyProjectFontSize() {
    const size = normalizedFontSize(ptToPx(bodyFontPt, selected));
    if (!size || !selectedRegionRefValue()) return;
    updateOverlayStyle({ font_size: size });
    setStatus(`${isGroupSelection ? `${groupKeys.length}개 박스` : selectedRegion ? overlayItemLabel(selectedRegion) : "박스"} 글자 크기를 프로젝트 기준 ${bodyFontPt}pt로 맞췄습니다`);
  }

  function renderProjectSizeButton() {
    if (!bodyFontPt) return null;
    const current = pxToPt(isGroupSelection ? groupFontSize : selectedFontSize, selected);
    return (
      <button type="button" onClick={applyProjectFontSize} disabled={current === Number(bodyFontPt)}
        title="고른 박스의 글자 크기를 프로젝트 기준 크기로 바꿉니다 (단축키 0). 다른 박스와 페이지는 그대로입니다">
        기준 {bodyFontPt}pt로 맞추기
      </button>
    );
  }

  function matchAllOverlayFontSize(sizeValue) {
    const size = normalizedFontSize(sizeValue);
    if (!size || !overlayRegions.length) return;
    const allKeys = overlayRegions.map((region) => overlayItemKey(region));
    updateOverlayRegions(allKeys, { font_size: size }, "match_all_size");
    setStatus(`이 페이지 ${allKeys.length}개 박스 글자 크기를 ${pxToPt(size, selected)}pt로 맞췄습니다`);
  }

  function moveSelectedSafeRect(dx, dy) {
    const rid = selectedRegionRefValue();
    if (!rid || !selected) return false;
    // 여러 박스를 골랐으면 함께 옮긴다. 하나라도 이미지 밖으로 나가면 나간 박스만 가장자리에 맞춘다.
    const { width: imageWidth, height: imageHeight } = overlayImageBounds();
    const moves = new Map();
    (isGroupSelection ? groupKeys : [String(rid)]).forEach((key) => {
      const region = overlayRegions.find((item) => overlayItemKey(item) === key);
      const rect = region && (overlayRegionValue(overlayGuidance, key).safe_text_rect || regionBaseSafeRect(region));
      if (!rect || rect.length !== 4) return;
      const moved = [Number(rect[0]) + dx, Number(rect[1]) + dy, Number(rect[2]), Number(rect[3])];
      if (imageWidth > 0 && imageHeight > 0) {
        moved[0] = Math.min(Math.max(0, moved[0]), Math.max(0, imageWidth - moved[2]));
        moved[1] = Math.min(Math.max(0, moved[1]), Math.max(0, imageHeight - moved[3]));
      }
      moves.set(key, moved.map((value) => Math.round(value)));
    });
    if (!moves.size) return false;
    updateOverlayRegions([...moves.keys()], (_current, key) => ({ safe_text_rect: moves.get(key) }), `nudge:${[...moves.keys()].join(",")}`);
    setStatus(`${moves.size > 1 ? `${moves.size}개 박스` : overlayKeyLabel(rid)} 위치 이동`);
    return true;
  }

  async function refresh(sid = sessionIdRef.current) {
    if (!sid) return;
    const data = await api(`/api/session/${sid}`);
    // 요청 사이에 다른 세션을 열었으면 이전 세션 응답으로 이미지 목록을 덮어쓰지 않는다.
    if (sid !== sessionIdRef.current) return;
    serverLastImageIdRef.current = data.last_image_id || "";
    if (!projectNameDirtyRef.current) {
      setProjectName(data.session?.project_name || "");
    }
    const savedBodyFont = data.session?.overlay_body_font_pt || "";
    // 목록을 다시 읽을 때마다 입력 중인 값을 지우지 않도록 저장값이 바뀐 때만 칸을 채운다.
    if (bodyFontLoadedRef.current !== `${sid}:${savedBodyFont}`) {
      bodyFontLoadedRef.current = `${sid}:${savedBodyFont}`;
      setBodyFontPt(savedBodyFont);
      setBodyFontDraft(savedBodyFont);
    }
    const savedFontScale = data.session?.overlay_font_scale_preset || "";
    const pendingFontScale = pendingFontScaleRef.current;
    if (!savedFontScale && pendingFontScale) {
      pendingFontScaleRef.current = "";
      setFontScalePreset(pendingFontScale);
      // 새 프로젝트라 다시 그릴 페이지가 없다. 저장만 하고 응답 줄은 버린다.
      apiStream("/api/session/overlay-font-scale", { method: "POST", body: JSON.stringify({ session_id: sid, preset: pendingFontScale }) }, () => {})
        .catch((err) => setStatus(`글자 크기 저장 실패: ${String(err.message || err)}`));
    } else {
      // 저장값이 없으면 서버가 정한 실제 적용값(프리셋 도입 전 프로젝트는 '말풍선 채우기')을 보여 준다.
      setFontScalePreset(savedFontScale || data.font_scale_preset || DEFAULT_FONT_SCALE_PRESET);
    }
    const savedFontSet = data.session?.overlay_font_set || "";
    const pendingFontSet = pendingFontSetRef.current;
    if (!savedFontSet && pendingFontSet) {
      pendingFontSetRef.current = "";
      setFontSet(pendingFontSet);
      apiStream("/api/session/overlay-font-scale", { method: "POST", body: JSON.stringify({ session_id: sid, font_set: pendingFontSet }) }, () => {})
        .catch((err) => setStatus(`폰트 세트 저장 실패: ${String(err.message || err)}`));
    } else {
      const nextSet = savedFontSet || data.font_set || DEFAULT_FONT_SET;
      setFontSet(nextSet);
    }
    const savedImageRoutes = data.session?.image_routes;
    const pendingImageRoutes = pendingImageRoutesRef.current;
    pendingImageRoutesRef.current = null;
    if (!savedImageRoutes && pendingImageRoutes) {
      setImageRoutes(pendingImageRoutes);
      api("/api/session/image-routes", { method: "POST", body: JSON.stringify({ session_id: sid, routes: pendingImageRoutes }) })
        .catch((err) => setStatus(`이미지 경로 저장 실패: ${String(err.message || err)}`));
    } else {
      setImageRoutes(savedImageRoutes || {});
    }
    // OCR·번역 모델(LLM 경로)은 프로젝트에 저장한다. 예전에 이 브라우저에만 저장한 값은 한 번 서버로 옮긴다.
    const serverOcrModel = data.session?.ocr_model || "";
    if (serverOcrModel) {
      setOcrModel(serverOcrModel);
      writeSessionSettings(sid, { ocrModel: serverOcrModel });
    } else if (!ocrModelMigratedRef.current.has(sid)) {
      ocrModelMigratedRef.current.add(sid);
      const localModel = readSessionSettings(sid).ocrModel;
      if (localModel) api("/api/session/ocr-model", { method: "POST", body: JSON.stringify({ session_id: sid, ocr_model: localModel }) }).catch(() => {});
    }
    const nextImages = data.images || [];
    hydrationPendingRef.current = Boolean(data.hydration_pending);
    setImages(nextImages);
    if (nextImages.length) {
      const currentId = selectedIdRef.current || selectedId;
      const stillExists = currentId && nextImages.some((img) => img.id === currentId);
      const nextSelectedId = stillExists ? currentId : nextImages[0].id;
      if (selectedIdRef.current !== nextSelectedId || selectedId !== nextSelectedId) {
        setSelectedId(nextSelectedId);
      }
      selectedIdRef.current = nextSelectedId;
    } else if (selectedIdRef.current || selectedId) {
      selectedIdRef.current = "";
      setSelectedId("");
    }
    return nextImages;
  }

  // import 직후 서버가 백그라운드로 캐시를 연결하는 동안에만 요약 목록을 다시 받는다.
  // 요약 GET은 가볍고, hydration_pending이 false가 되면 멈춘다.
  function scheduleLazyRefresh(sid, maxRounds = 120, intervalMs = 1500) {
    let count = 0;
    const tick = async () => {
      if (sid !== sessionIdRef.current) return;
      count += 1;
      try {
        await refresh(sid);
      } catch (err) {
        setStatus(String(err.message || err));
      }
      if (hydrationPendingRef.current && count < maxRounds && sid === sessionIdRef.current) window.setTimeout(tick, intervalMs);
    };
    if (hydrationPendingRef.current) window.setTimeout(tick, intervalMs);
  }

  // AI 지움이 끝나면 접어 둔 비교 미리보기도 펴서 결과를 바로 보여 준다. 함께 찾은 효과음은 영역 후보로 넣는다(변경사항 적용을 눌러야 영역이 된다).
  function showFinishedErase(item) {
    const texts = finishedTexts(item.job);
    setAiEraseReview({ ...texts.review, pageId: item.id, before: false });
    const view = texts.review.target === "final" ? "final" : "masked";
    setCompareVariant((current) => ({ ...current, [view]: view === "final" ? "current" : null }));
    setGuidanceCompareMode(view);
    if (secondaryPanes.compare === false) toggleSecondaryPane("compare");
    setAiPatchesVersion((version) => version + 1);
    reloadSelectedPage();
    if (item.job.meta?.sfx_items?.length) addSfxRegions(item.job.meta.sfx_items);
    setStatus(texts.status);
  }

  function handleAiEraseRemoved() {
    setAiEraseReview(null);
    return reloadSelectedPage();
  }

  async function viewEraseResult(item) {
    const image = images.find((img) => img.id === item.id);
    if (!image) return;
    await selectImage(image);
    if (selectedIdRef.current !== item.id) return; // 저장하지 않은 편집 때문에 이동을 취소했다
    setActiveTab("guidance"); // 이 쪽의 영역 분석 화면이 열리면 아래 효과가 결과를 띄운다
  }

  async function retryErase(item) {
    try {
      await eraseJobs.start(item);
      eraseJobs.remove(item.key);
    } catch (err) {
      setStatus(`AI 작업을 다시 시작하지 못했습니다: ${err.message}`);
    }
  }

  function selectDrawing(id) {
    setSelectedDrawingId(id);
    if (id) { setSelectedTg(null); setSelectedGuidanceRegionId(null); }
  }

  async function changeDrawing(path, patchId, imageId, message) {
    try {
      await api(path, { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: imageId, patch_id: patchId }) });
      setSelectedDrawingId(null);
      setAiPatchesVersion((version) => version + 1);
      await reloadSelectedPage();
      setStatus(message);
      return true;
    } catch (err) {
      setStatus(`AI 그림을 바꾸지 못했습니다: ${err.message}`);
      return false;
    }
  }

  async function deleteDrawing(drawing) {
    const imageId = selected.id;
    const name = drawing.text ? `AI 그림 「${drawing.text}」` : "AI로 지운 그림";
    if (await changeDrawing("/api/restore/patch/remove", drawing.id, imageId, `${name}을 지웠습니다 (Ctrl+Z로 되돌리기).`)) {
      drawingUndoRef.current = [...drawingUndoRef.current, { imageId, id: drawing.id, at: Date.now() }];
    }
  }

  // 방금 지운 AI 그림을 되살린다. 그 뒤에 영역을 지웠으면 그쪽이 먼저라 false.
  function undoDrawingDelete() {
    const last = drawingUndoRef.current[drawingUndoRef.current.length - 1];
    if (!drawingUndoFirst(last, autoDeleteUndoRef.current, selected?.id)) return false;
    drawingUndoRef.current = drawingUndoRef.current.slice(0, -1);
    changeDrawing("/api/restore/patch/undo-remove", last.id, last.imageId, "지운 AI 그림을 되살렸습니다.");
    return true;
  }

  async function undoReviewedAiErase() {
    const review = shownEraseReview;
    if (!review) return;
    try {
      await api("/api/restore/patch/remove", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: review.pageId, patch_id: review.patchId }) });
      setStatus(review.target === "final" ? "다시 그린 곳을 되돌렸습니다. 그 자리는 통번역 이미지로 돌아갑니다." : "AI 지움을 되돌렸습니다. 기본 지우기 결과로 돌아갑니다.");
      setAiEraseReview(null);
      setAiPatchesVersion((version) => version + 1);
      await reloadSelectedPage();
    } catch (err) {
      setStatus(`AI 지움 되돌리기 실패: ${err.message}`);
    }
  }

  // 등록된 생성 후보를 최종 출력으로 적용한다(AI 통번역 적용과 같은 표시가 남는다). 바뀌기 전 최종 출력은 서버가 보존한다.
  async function applyGeneratedCandidate(candidate) {
    if (!candidate || !selected) return;
    if (!await askConfirm({ title: "생성 후보 적용", message: `${selected.name}의 최종 출력을 이 생성 후보로 바꿉니다. 지금 최종 출력은 생성 결과 폴더에 보관되고, 'AI 통번역 결과 적용됨' 띠의 되돌리기로 글자 입히기 결과로 돌아갈 수 있습니다.${candidate.stale ? " 이 후보는 입력·번역·작품 메모가 바뀐 뒤라 재검토가 필요합니다." : ""}`, confirmLabel: "이걸로 적용" })) return;
    setGenerationActionBusy(true);
    try {
      const result = await api("/api/image-generation/apply", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, result_id: candidate.result_id }) });
      if (result.image) applyImageRecord(result.image);
      if (result.generation) setGenerationStatus(result.generation);
      setCompareVariant((current) => ({ ...current, final: "current" }));
      setGuidanceCompareMode("final");
      setStatus("생성 후보를 최종 출력으로 적용했습니다.");
    } catch (err) {
      setStatus(`생성 후보 적용 실패: ${err.message}`);
    } finally {
      setGenerationActionBusy(false);
    }
  }

  // 생성 후보를 버린다. 파일은 지우지 않고 버림 표시만 남겨 목록에서 뺀다.
  async function discardGeneratedCandidate(candidate) {
    if (!candidate || !selected) return;
    setGenerationActionBusy(true);
    try {
      const result = await api("/api/image-generation/discard", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, result_id: candidate.result_id }) });
      setGenerationStatus(result);
      setCompareVariant((current) => ({ ...current, final: null }));
      setStatus("생성 후보를 버렸습니다(파일은 보관됩니다).");
    } catch (err) {
      setStatus(`생성 후보 버리기 실패: ${err.message}`);
    } finally {
      setGenerationActionBusy(false);
    }
  }

  // AI 통번역으로 바뀐 최종 출력을 글자 입히기 결과로 되돌린다. AI 결과는 서버가 보존한다.
  async function revertAiTranslatedFinal() {
    if (!selected) return;
    if (!await askConfirm({ title: "AI 통번역 되돌리기", message: `${selected.name}의 최종 출력을 글자 입히기 결과로 되돌립니다. 지금 AI 결과는 생성 결과 폴더에 보관됩니다. 번역이 없는 페이지는 최종 출력이 비워집니다.`, confirmLabel: "되돌리기" })) return;
    setGenerationActionBusy(true);
    try {
      const result = await api("/api/export-recovery/revert", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, font_path: fontPath || null }) });
      if (result.image) applyImageRecord(result.image);
      setStatus(result.rendered ? "글자 입히기 결과로 되돌렸습니다." : "번역 결과가 없어 최종 출력을 비웠습니다. AI 결과는 보관돼 있습니다.");
    } catch (err) {
      setStatus(`되돌리기 실패: ${err.message}`);
    } finally {
      setGenerationActionBusy(false);
    }
  }

  // 통번역 이미지를 새 바탕으로 놓고 한글 대사를 다시 읽어, 편집할 수 있는 글자로 바꾼다. 되돌리기 전까지 이전 상태는 서버가 보관한다.
  async function editFromTranslatedImage() {
    if (!selected || !isAiTranslatedFinal(selected)) return;
    if (!await askConfirm({ title: "통번역 결과를 편집하기", message: `${selected.name}의 통번역 이미지를 바탕으로 삼아 영역을 다시 분석합니다. 이미지 속 한글 대사는 지우고 같은 글을 편집할 수 있는 글자로 다시 입힙니다. 효과음처럼 영역으로 잡히지 않은 글자는 그림에 남습니다. Cloud Vision과 번역 모델을 한 번씩 부르며(이미지 생성 없음), 언제든 통번역 결과로 되돌릴 수 있습니다.`, confirmLabel: "편집으로 전환" })) return;
    const requestSid = sessionId;
    const requestImageId = selected.id;
    setGenerationActionBusy(true);
    try {
      await runTask("ocr", "통번역 결과를 편집할 수 있게 바꾸기", async () => {
        const body = { session_id: requestSid, image_id: requestImageId };
        const show = (image) => {
          if (sessionIdRef.current !== requestSid || !image) return;
          applyImageRecord(image);
          if (selectedIdRef.current === requestImageId) setOverlayGuidance(defaultOverlayGuidance(image));
        };
        show((await api("/api/export-recovery/rebase", { method: "POST", body: JSON.stringify(body) })).image);
        setStatus("통번역 이미지에서 영역을 찾는 중...");
        await api("/api/analyze", { method: "POST", body: JSON.stringify(body) });
        setStatus("한글 대사를 읽어 글자로 옮기는 중...");
        show((await api("/api/run-final", { method: "POST", body: JSON.stringify({ ...body, font_path: fontPath, ocr_model: ocrModelForRequest() }) })).image);
        return { logs: "통번역 결과를 편집할 수 있게 바꿨습니다. 겹친 상자는 영역 분석 탭에서 나눌 수 있습니다." };
      });
    } finally {
      setGenerationActionBusy(false);
    }
  }

  async function undoTranslatedImageEdit() {
    if (!selected?.rebased_from_translation) return;
    if (!await askConfirm({ title: "통번역 결과로 되돌리기", message: `${selected.name}을(를) 편집으로 바꾸기 전의 통번역 이미지로 되돌립니다. 그 뒤에 고친 내용은 화면에서 사라지고 프로젝트 폴더에만 보관됩니다.`, confirmLabel: "되돌리기" })) return;
    setGenerationActionBusy(true);
    try {
      const result = await api("/api/export-recovery/rebase/undo", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id }) });
      if (result.image) {
        applyImageRecord(result.image);
        setOverlayGuidance(defaultOverlayGuidance(result.image));
      }
      setStatus("통번역 결과로 되돌렸습니다.");
    } catch (err) {
      setStatus(`되돌리기 실패: ${err.message}`);
    } finally {
      setGenerationActionBusy(false);
    }
  }

  // 선택 페이지 상세를 다시 받아 반영한다(복원 패치 적용·해제 뒤 미리보기 갱신).
  // 탭을 옮기면 선택 페이지 레코드를 다시 읽는다. 다른 탭에 있는 동안 서버가 바꾼 결과
  // (예: AI 지움은 끝나는 즉시 서버가 적용하고 최종 출력을 다시 그린다)가 화면에 바로 보이게 한다.
  const previousTabRef = useRef(activeTab);
  useEffect(() => {
    if (previousTabRef.current === activeTab) return;
    previousTabRef.current = activeTab;
    reloadSelectedPage();
  }, [activeTab]);

  async function reloadSelectedPage() {
    const sid = sessionIdRef.current;
    const imageId = selectedIdRef.current;
    if (!sid || !imageId) return;
    try {
      const data = await api(`/api/session/${encodeURIComponent(sid)}/page/${encodeURIComponent(imageId)}`);
      if (data?.image) applyImageRecord(data.image);
    } catch (err) {
      setStatus(String(err.message || err));
    }
  }

  // 서버가 돌려준 전체 레코드 하나를 반영한다. 목록에는 요약만, 선택 페이지면 상세에도 넣는다.
  function applyImageRecord(record, { insertIfMissing = false } = {}) {
    if (!record?.id) return;
    const summary = imageSummaryOf(record);
    // 일부 응답 레코드는 manifest 없이 만들어져 hash가 비어 있다. 목록의 기존 hash를 지우지 않는다.
    if (summary.image_sha256 == null) delete summary.image_sha256;
    setImages((items) => {
      const found = items.some((item) => item.id === record.id);
      if (!found) return insertIfMissing ? [...items, summary] : items;
      return items.map((item) => (item.id === record.id ? { ...item, ...summary } : item));
    });
    if (record.detail_loaded !== false && record.id === selectedIdRef.current) {
      pageDetailRequestRef.current += 1;
      setPageDetail(record);
    }
  }

  async function saveProjectName(nextName = projectName) {
    if (!sessionId) return;
    const result = await api("/api/session/meta", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId, project_name: nextName }),
    });
    projectNameDirtyRef.current = false;
    setProjectName(result.session?.project_name || "");
    refreshRecentSessions();
  }

  useEffect(() => {
    // 세션은 첫 import/업로드 때 서버가 만든다. 앱을 열 때마다 빈 세션이 쌓이지 않게 여기서는 만들지 않는다.
    loadRecentSessions();
    api("/api/fonts").then((data) => {
      setFonts(data.fonts || []);
      setFontPath(data.default || "");
      if (Array.isArray(data.font_sets) && data.font_sets.length) setFontSets(data.font_sets);
    }).catch(() => {});
    api("/api/ocr-models").then((data) => {
      setOcrModels(Array.isArray(data.models) ? data.models : []);
      setOcrDefaultModel(data.default || "");
      setOcrKeyReady(data.key_ready || {});
      setImageCatalog(data.image_routes || null);
    }).catch(() => {});
  }, []);

  useEffect(() => {
    if (!sessionId || !baseSelected?.id) return;
    const sameDocument = pageDetail
      && pageDetail.id === baseSelected.id
      && (pageDetail.input_path || "") === (baseSelected.input_path || "");
    if (sameDocument && pageDetail.detail_rev === baseSelected.detail_rev) {
      // A→B→A처럼 되돌아온 경우, 아직 진행 중인 B 요청이 A의 상세를 덮어쓰지 않도록 무효화한다.
      pageDetailRequestRef.current += 1;
      return;
    }
    const requestId = pageDetailRequestRef.current + 1;
    pageDetailRequestRef.current = requestId;
    const requestSid = sessionId;
    const requestImageId = baseSelected.id;
    // 이 페이지의 글자 편집을 뒤에서 저장하는 중이면 끝난 뒤 읽는다(저장 전 내용으로 편집을 이어 가지 않게).
    Promise.resolve(pendingOverlaySavesRef.current.get(overlaySaveKey(requestSid, requestImageId)))
      .then(() => api(`/api/session/${encodeURIComponent(requestSid)}/page/${encodeURIComponent(requestImageId)}`))
      .then((data) => {
        // 그 사이 다른 페이지/세션으로 이동했거나 더 새 요청이 있으면 버린다.
        if (pageDetailRequestRef.current !== requestId || sessionIdRef.current !== requestSid) return;
        if (data?.image && data.image.id === selectedIdRef.current) setPageDetail(data.image);
      })
      .catch((err) => {
        if (pageDetailRequestRef.current === requestId) setStatus(String(err.message || err));
      });
  }, [sessionId, baseSelected?.id, baseSelected?.input_path, baseSelected?.detail_rev]);

  useEffect(() => {
    // 상태를 새 페이지 것으로 바꾸기 전에, 이전 페이지의 미적용 글자 편집을 저장한다.
    saveOverlayEdits();
    const next = defaultGuidance(selected);
    currentGuidanceRef.current = next;
    setGuidance(next);
    resetGuidanceHistory();
    const failedKey = selected?.detail_loaded ? overlaySaveKey(sessionId, selected.id) : "";
    const failedDraft = failedOverlayDraftsRef.current.get(failedKey);
    overlayPageRef.current = selected ? { sid: sessionId, image: selected } : null;
    setOverlayGuidance(failedDraft || defaultOverlayGuidance(selected));
    setExtraSelectedIds([]);
    resetOverlayHistory();
    // 페이지가 바뀌면 edit version을 한 단계 올리고 적용 완료로 맞춘다.
    // 이전 페이지 요청의 version은 새 페이지 version과 절대 같아지지 않는다.
    const nextVersion = overlayEditVersionRef.current + 1;
    overlayEditVersionRef.current = nextVersion;
    // 지난번에 저장하지 못한 편집을 되살렸으면 미적용 상태로 두어 다시 저장되게 한다.
    overlayAppliedVersionRef.current = failedDraft ? nextVersion - 1 : nextVersion;
    if (failedDraft) {
      failedOverlayDraftsRef.current.delete(failedKey);
      setStatus("지난번에 저장되지 않은 글자 편집을 되살렸습니다. 다시 저장합니다.");
    }
    setOverlayEditVersion(nextVersion);
    // 이전 페이지에서 대기 중이던 floating editor 적용 요청은 버린다.
    handledOverlayApplyRequestRef.current = overlayApplyRequest;
    setSelectedTg(null); setSelectedGuidanceRegionId(null);
    setSelectedRegionTracked(null);
  }, [selectedDetailKey]);

  // 끝난 AI 지움은 그 쪽의 영역 분석 화면을 보고 있을 때 띄운다. 다른 쪽·탭에 있었으면 돌아왔을 때 띄운다.
  // 위 효과가 페이지 가이드를 새로 채운 뒤에 돌아야 찾은 효과음이 덮이지 않는다.
  useEffect(() => {
    if (activeTab !== "guidance" || !selected?.detail_loaded) return;
    const item = eraseJobs.items.find((row) => row.status === "done" && !row.viewed && row.sid === sessionId && row.id === selected.id);
    if (!item) return;
    eraseJobs.markViewed(item.key);
    showFinishedErase(item);
  }, [eraseJobs.items, activeTab, sessionId, selectedDetailKey]);

  useEffect(() => {
    currentGuidanceRef.current = guidance;
  }, [guidance]);

  useEffect(() => {
    selectedIdRef.current = selected?.id || selectedId || "";
  }, [selected?.id, selectedId]);

  useEffect(() => {
    selectedRegionIdRef.current = selectedRegionId || null;
  }, [selectedRegionId]);

  useEffect(() => {
    imagesRef.current = images;
  }, [images]);

  useEffect(() => {
    overlayEditVersionRef.current = overlayEditVersion;
  }, [overlayEditVersion]);

  // 보고 있는 페이지 자동 분석과 다음 페이지 미리 분석. 두 effect는 이 자리(페이지 상태 동기화 effect 다음)에서 이 순서로 돈다.
  const { autoAnalyzeOnVisit, changeAutoAnalyzeOnVisit, prefetchEnabled, prefetchingId, prefetchPromiseRef, changePrefetchEnabled, startEarlyAnalysis, earlyProgress } = useAutoAnalysis({
    workspaceStarted, generationReviewMode, activeTab, selected, sessionId, images,
    inputBusy, analyzeBusy, guidanceBusy, routeBusy, busyTasks,
    autoAnalysisRequestedRef, sessionIdRef, taskLocksRef, setStatus, analyze, applyImageRecord,
    analysisPolicy, hydrationPendingRef,
  });

  useEffect(() => {
    if (autoOverlayTimerRef.current) {
      window.clearTimeout(autoOverlayTimerRef.current);
      autoOverlayTimerRef.current = null;
    }
    if (
      !autoOverlayPreview
      || activeTab !== "overlay"
      || !canRenderOverlayImage(selected)
      || !selected?.detail_loaded
      || overlayBusy
      || overlayEditVersion <= overlayAppliedVersionRef.current
    ) {
      return undefined;
    }
    // 저장이 실패하면 간격을 늘려 몇 번만 다시 시도하고 멈춘다. 새로 편집하면 처음부터 다시 시도한다.
    const failures = overlayFailureRef.current.version === overlayEditVersion ? overlayFailureRef.current.count : 0;
    if (failures > OVERLAY_AUTO_RETRIES) return undefined;
    autoOverlayTimerRef.current = window.setTimeout(() => {
      autoOverlayTimerRef.current = null;
      runAutoOverlayPreview();
    }, failures ? 2000 * 2 ** (failures - 1) : 300);
    return () => {
      if (autoOverlayTimerRef.current) {
        window.clearTimeout(autoOverlayTimerRef.current);
        autoOverlayTimerRef.current = null;
      }
    };
  }, [autoOverlayPreview, activeTab, selected?.id, selected?.has_integrated_json, selected?.final_url, selected?.detail_loaded, overlayEditVersion, overlayBusy]);

  useEffect(() => {
    if (
      activeTab !== "overlay"
      || !canRenderOverlayImage(selected)
      || !selected?.detail_loaded
      || selected?.final_url
      || overlayBusy
    ) {
      return;
    }
    const key = `${selected.id}:${selected.integrated_json || ""}:${selected.overlay_guidance_json || ""}`;
    if (overlayBootstrapRenderRef.current === key) return;
    overlayBootstrapRenderRef.current = key;
    setStatus(`${selected.name} 최종 이미지를 처음 그리는 중입니다`);
    applyOverlayRequest({
      image: selected,
      guidance: defaultOverlayGuidance(selected),
      font: fontPath,
      silent: true,
      version: overlayEditVersionRef.current,
    });
  }, [activeTab, selectedKey, selected?.has_integrated_json, selected?.final_url, selected?.detail_loaded, overlayBusy, fontPath]);

  // 전역 키보드 디스패처. 조합 판정과 표시는 keymap.js가, 동작은 아래 표가 맡는다.
  function selectPageByStep(step) {
    const items = imagesRef.current || [];
    if (!items.length) return false;
    const currentId = selectedIdRef.current || items[0].id;
    const index = Math.max(0, items.findIndex((item) => item.id === currentId));
    const nextIndex = Math.min(items.length - 1, Math.max(0, index + step));
    if (nextIndex === index) {
      setStatus(step > 0 ? "마지막 페이지입니다" : "첫 페이지입니다");
      return true;
    }
    selectImage(items[nextIndex]);
    return true;
  }

  function activeCanvasRef() {
    if (activeTab === "guidance") return editorCanvasRef;
    if (activeTab === "overlay") return overlayCanvasRef;
    return null;
  }

  const shortcutConditions = {
    regionSelected: () => Boolean(selectedRegionRefValue()),
    maskTool: () => activeTab === "guidance" && (tool === "mask" || tool === "dots"),
    maskPolygon: () => activeTab === "guidance" && (tool === "mask" || tool === "dots") && Boolean(editorCanvasRef.current?.hasMaskPolygon()),
    nothingSelected: () => {
      if (activeTab === "overlay") return !selectedRegionRefValue() && !overlayCanvasRef.current?.hasSelectedEraser();
      if (activeTab === "guidance") return selectedTg == null && selectedGuidanceRegionId == null;
      return true;
    },
    inFloatingEditor: () => Boolean(overlayCanvasRef.current?.isTextEditing()),
    notInFloatingEditor: () => !overlayCanvasRef.current?.isTextEditing(),
  };

  const shortcutActions = {
    "view.fit": () => activeCanvasRef()?.current?.fit(),
    "view.zoom100": () => activeCanvasRef()?.current?.zoom100(),
    "view.zoomSelection": () => activeCanvasRef()?.current?.zoomToSelection(),
    "view.zoomIn": () => activeCanvasRef()?.current?.zoomBy(1.25),
    "view.zoomOut": () => activeCanvasRef()?.current?.zoomBy(1 / 1.25),
    tab: (_event, tab) => {
      setActiveTab(tab);
      setStatus(`${WORKFLOW_TABS.find(([id]) => id === tab)?.[1] || tab} 탭`);
    },
    "tab.toggle": () => {
      const tab = activeTab === "guidance" ? "overlay" : "guidance";
      setActiveTab(tab);
      setStatus(`${WORKFLOW_TABS.find(([id]) => id === tab)?.[1] || tab} 탭`);
    },
    "drawer.jobs": () => {
      setJobsDrawerOpen((open) => !open);
    },
    "page.prev": () => selectPageByStep(-1),
    "page.next": () => selectPageByStep(1),
    tool: (_event, nextTool) => {
      if (activeTab === "overlay") {
        const resolved = nextTool === "eraser" && overlayTool === "eraser" ? "select" : nextTool;
        setOverlayTool(resolved);
        const resolvedTool = nextTool === "textbox" && overlayTool === "textbox" ? "select" : resolved;
        setOverlayTool(resolvedTool);
        setStatus(resolvedTool === "textbox"
          ? "텍스트 박스 추가: 번역문이 없는 자리에 드래그해 박스를 그리세요"
          : `도구: ${resolvedTool === "eraser" ? "지우개" : resolvedTool === "hand" ? "화면 이동" : "선택"}`);
        return;
      }
      if (nextTool === "mask") { startMaskTool(); return; }
      setTool(nextTool);
      setStatus(`도구: ${TOOL_LABELS.find(([id]) => id === nextTool)?.[1] || nextTool}`);
    },
    escape: () => {
      if (activeTab === "overlay") {
        if (overlayCanvasRef.current?.clearEraserSelection()) return true;
        if (selectedRegionRefValue()) {
          setSelectedRegionTracked(null);
          setStatus("선택 해제");
          return true;
        }
        if (overlayTool !== "select") {
          setOverlayTool("select");
          setStatus("도구: 선택");
          return true;
        }
        return false;
      }
      // 찍던 다각형이 있으면 그것만 먼저 취소한다(선택은 유지)
      if (editorCanvasRef.current?.cancelMaskPolygon()) return true;
      if (editorCanvasRef.current?.clearSplitSelection()) return true;
      if (selectedTg != null || selectedGuidanceRegionId != null || selectedDrawingId) {
        setSelectedDrawingId(null); setSelectedTg(null); setSelectedGuidanceRegionId(null);
        setStatus("선택 해제");
        return true;
      }
      if (tool !== "select") {
        setTool("select");
        setStatus("도구: 선택");
        return true;
      }
      return false;
    },
    undo: () => (activeTab === "overlay" ? stepOverlayHistory(-1) : tool === "dots" ? undoDotFill() : undoGuidance()),
    redo: () => (activeTab === "overlay" ? stepOverlayHistory(1) : tool === "dots" ? redoDotFill() : redoGuidance()),
    "guidance.tg.delete": () => editorCanvasRef.current?.excludeSelection() ?? false,
    delete: (event) => {
      if (activeTab === "guidance") {
        if (chosenDrawing && !anyBusy) { deleteDrawing(chosenDrawing); return true; }
        return editorCanvasRef.current?.deleteSelection() ?? false;
      }
      if (overlayCanvasRef.current?.hasSelectedEraser()) return overlayCanvasRef.current.deleteSelectedEraser();
      // 글 편집이 끝난 줄 모르고 Backspace를 눌러 박스가 통째로 지워지는 일이 있었다(7권 00008 R2). 박스는 Delete로만 지운다.
      if (event.code === "Backspace") {
        if (groupKeys.length) showShortcutToast(`박스는 '박스 삭제' 버튼이나 ${shortcutById("overlay.delete")} 키(맥 노트북은 fn+delete)로 지웁니다. 글을 고치려면 Enter를 누르세요`);
        return true;
      }
      return toggleOverlayItemsHidden();
    },
    "overlay.resetLayout": () => {
      const rid = selectedRegionRefValue();
      return rid ? resetOverlayRegionLayout(rid) : false;
    },
    "overlay.nudge": (event, step) => {
      const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.code];
      if (!dir) return false;
      moveSelectedSafeRect(dir[0] * step, dir[1] * step);
      return true;
    },
    "overlay.cycleRegion": (_event, step) => cycleOverlayRegion(step),
    "guidance.cycleRegion": (_event, step) => cycleGuidanceRegion(step),
    "guidance.maskPolygonClose": () => editorCanvasRef.current?.closeMaskPolygon() ?? false,
    "guidance.maskBrush": (_event, step) => {
      const index = MASK_BRUSH_STEPS.findIndex((value) => value >= maskBrushWidth);
      const current = index < 0 ? MASK_BRUSH_STEPS.length - 1 : index;
      const next = MASK_BRUSH_STEPS[Math.max(0, Math.min(MASK_BRUSH_STEPS.length - 1, current + step))];
      setMaskBrushWidth(next);
      setStatus(`지우기 보정 붓 ${next}px`);
      return true;
    },
    // 비교 미리보기 숫자키(1-4). 그 페이지에 해당 이미지가 없으면 바꾸지 않고 상태줄로 알린다.
    "guidance.compare": (_event, mode) => {
      const tab = guidanceCompareTabs.find(([id]) => id === mode);
      if (!tab) return false;
      if (!tab[2]) {
        setStatus(`${tab[1]} 이미지가 아직 없습니다`);
        return true;
      }
      setGuidanceCompareMode(mode);
      return true;
    },
    "guidance.speaker": (event, slot) => {
      assignSpeaker(slot === "digit" ? Number(event.code.slice(-1)) : slot);
      return true;
    },
    "overlay.dialogue": (_event, step) => moveDialogue(step),
    "overlay.dialogue.confirm": () => confirmDialogueAndNext(),
    "overlay.dialogue.ask": () => {
      const rid = selectedRegionRefValue();
      return rid ? setDialogueStatus(rid, "ask") : false;
    },
    "overlay.openEditor": () => overlayCanvasRef.current?.openEditorForSelected() ?? false,
    "overlay.style": (_event, style) => {
      const rid = selectedRegionRefValue();
      // 여러 박스를 골랐으면 모두에 적용한다.
      updateOverlayStyle(overlayFontStylePatch(style));
      setStatus(`${isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(rid)} 글꼴 스타일 ${fontStyleName(style)}`);
    },
    "overlay.fontBase": () => {
      if (bodyFontPt) applyProjectFontSize();
      else setStatus("프로젝트 대표 글자 크기가 꺼져 있습니다. 오른쪽 패널의 '대표 글자 크기'를 먼저 정하세요");
    },
    "overlay.fontSize": (event, sign) => {
      // 일반 키보드의 + 는 Shift+= 라 1 step, 숫자패드 +/- 는 3 step
      adjustOverlayStyleFontSize(sign * (event.shiftKey ? 1 : 3));
    },
    "overlay.align": (_event, align) => {
      // 버튼과 같은 동작이다. 여러 박스를 골랐으면 모두에 적용한다.
      updateOverlayStyle({ text_align: align }, "align");
      const label = isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(selectedRegionRefValue());
      showShortcutToast(`${label} ${{ left: "왼쪽", center: "가운데", right: "오른쪽" }[align]} 정렬`);
    },
    "overlay.boldToggle": () => {
      const keys = isGroupSelection ? groupKeys : (selectedRegionRefValue() ? [String(selectedRegionRefValue())] : []);
      if (!keys.length) return;
      const next = !keys.every(overlayKeyBold);
      setOverlayBold(keys, next);
      const label = isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(selectedRegionRefValue());
      showShortcutToast(`${label} 굵게 ${next ? "켬" : "끔"}`);
    },
    "overlay.italicToggle": () => {
      const keys = isGroupSelection ? groupKeys : (selectedRegionRefValue() ? [String(selectedRegionRefValue())] : []);
      if (!keys.length) return;
      const allItalic = keys.every((k) => overlayRegionValue(overlayGuidance, k).font_italic === true);
      const next = !allItalic;
      updateOverlayStyle({ font_italic: next }, "italic");
      const label = isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(selectedRegionRefValue());
      showShortcutToast(`${label} 기울임 ${next ? "켬" : "끔"}`);
    },
    "overlay.writingMode": (_event, mode) => {
      const keys = isGroupSelection ? groupKeys : (selectedRegionRefValue() ? [String(selectedRegionRefValue())] : []);
      if (!keys.length) return;
      const patch = mode === "vertical"
        ? { force_vertical: true, force_horizontal: false }
        : { force_horizontal: true, force_vertical: false };
      updateOverlayStyle(patch, "writing");
      const label = isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(selectedRegionRefValue());
      showShortcutToast(`${label} ${mode === "vertical" ? "세로쓰기" : "가로쓰기"}`);
    },
    "overlay.orientation": () => cycleOverlayWritingMode(),
    apply: (event) => {
      if (typeof event.target?.blur === "function" && event.target !== document.body) event.target.blur();
      if (activeTab === "guidance") {
        if (!guidanceBusy && !analyzeBusy && selected) applyGuidance();
        return true;
      }
      if (canRenderOverlayImage(selected) && !overlayBusy) applyOverlay();
      return true;
    },
    // ⌘Enter: 반영 후 렌더하고, 이 대사를 확인으로 표시한 뒤 다음 대사로 넘어간다.
    "editor.commit": () => {
      const rid = selectedRegionRefValue();
      const committed = overlayCanvasRef.current?.commitEditor() ?? false;
      if (committed && rid) {
        dialogueConfirmAfterCommitRef.current = rid;
        moveDialogue(1);
      }
      return committed;
    },
    "editor.cancel": () => overlayCanvasRef.current?.closeEditor() ?? false,
    "help.toggle": () => setHelpOpen((open) => !open),
  };

  function handleShortcutKeyDown(event) {
    // 도움말은 초점이 창 안팎 어디에 있어도 Esc와 ?로 닫고, 떠 있는 동안 뒤 화면의 단축키는 막는다.
    if (helpOpen) {
      if (event.code === "Escape" || event.key === "?") {
        event.preventDefault();
        event.stopPropagation();
        setHelpOpen(false);
      }
      return;
    }
    // 창이 떠 있으면 초점이 밖에 있어도 뒤 화면이 움직이지 않게 한다.
    const insideDialog = Boolean(event.target?.closest?.("[role='dialog'], [aria-modal='true']"));
    if (insideDialog || document.querySelector("[aria-modal='true']")) {
      if (event.code === "Escape" && !insideDialog) {
        if (speakerPickerOpen) setSpeakerPickerOpen(false);
        else if (guidanceNotice) setGuidanceNotice(null);
        else if (projectSettingsOpen) setProjectSettingsOpen(false);
      }
      return;
    }
    if (jobsDrawerOpen) {
      if (event.code === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        setJobsDrawerOpen(false);
      }
      return;
    }
    // 화자 목록 팝업이 열려 있으면 포커스가 밖에 있어도 캔버스 단축키를 쓰지 않는다.
    if (speakerPickerOpen) {
      if (event.code === "Escape") setSpeakerPickerOpen(false);
      return;
    }
    // IME 조합 중(한글 입력 등)에는 어떤 단축키도 쓰지 않는다.
    if (event.isComposing || event.keyCode === 229) return;
    const target = event.target;
    const tag = target?.tagName?.toLowerCase();
    // 체크박스에 초점이 남아 있어도 단축키는 그대로 쓴다. 글을 입력하는 칸이 아니다.
    const isToggleTarget = tag === "input" && ["checkbox", "radio"].includes(target.type);
    const isTextTarget = (tag === "input" && !isToggleTarget) || tag === "textarea" || tag === "select" || Boolean(target?.isContentEditable);
    // 버튼·링크 등에 포커스가 있으면 일반 Enter는 그 컨트롤의 기본 동작에 맡긴다.
    const isInteractiveTarget = !isToggleTarget && Boolean(target?.closest?.(
      "button, a[href], input, select, textarea, summary, [role='button'], [role='link'], [role='checkbox'], [role='radio'], [role='tab'], [role='menuitem'], [contenteditable='true']",
    ));
    const contexts = [];
    if (activeTab === "overlay" && overlayCanvasRef.current?.isEditorOpen()) contexts.push("floatingEditor");
    if (activeTab === "guidance" || activeTab === "overlay") contexts.push(activeTab);
    contexts.push("global");
    for (const context of contexts) {
      for (const entry of KEYMAP) {
        if (entry.passive || entry.kind !== "key" || !entry.action) continue;
        if (!entryInContext(entry, context) || !entryVisibleOnPlatform(entry)) continue;
        if (!eventMatches(entry, event)) continue;
        if (isTextTarget && !entry.allowInInput) continue;
        if (!entry.allowInInput && event.code === "Enter" && !event.metaKey && !event.ctrlKey && isInteractiveTarget) continue;
        if ((entry.when || []).some((name) => !shortcutConditions[name]?.(event))) continue;
        const handler = shortcutActions[entry.action];
        if (!handler) continue;
        const result = handler(event, entry.arg);
        // false를 돌려주면 처리하지 않은 것으로 보고 브라우저 기본 동작을 남긴다.
        if (result === false) return;
        event.preventDefault();
        event.stopPropagation();
        return;
      }
    }
  }
  keyHandlerRef.current = handleShortcutKeyDown;

  // 전역 keydown(캡처)·캔버스 포인터 리스너. 두 effect는 이 자리에서 원래 순서대로 돈다.
  useGlobalKeyboard(keyHandlerRef);

  // floating text editor의 Cmd/Ctrl+Enter: 초안 반영과 같은 render에서 갱신된 overlayGuidance로 적용한다.
  // 다른 overlay 렌더가 진행 중이면 끝난 뒤 한 번 적용한다.
  useEffect(() => {
    if (overlayApplyRequest === handledOverlayApplyRequestRef.current) return;
    if (overlayBusy) return;
    handledOverlayApplyRequestRef.current = overlayApplyRequest;
    if (activeTab === "overlay" && canRenderOverlayImage(selected)) applyOverlay();
  }, [overlayApplyRequest, overlayBusy]);

  // 세션 id가 아직 없을 때 서버가 새 세션을 만들었다면 그 세션을 현재 세션으로 채택한다.
  async function adoptCreatedSession(requestSid, resultSid) {
    if (!requestSid && resultSid && resultSid !== sessionIdRef.current) {
      setSessionTracked(resultSid, { inheritLastRoute: true });
      // 방금 만든 프로젝트만 등록과 동시에 앞쪽 페이지 분석을 시작한다(홈 준비 화면에 있는 동안)
      startEarlyAnalysis(resultSid);
      const pendingName = projectName.trim();
      if (projectNameDirtyRef.current && pendingName) {
        await api("/api/session/meta", { method: "POST", body: JSON.stringify({ session_id: resultSid, project_name: pendingName }) })
          .then(() => { projectNameDirtyRef.current = false; })
          .catch(() => {});
      }
    }
  }

  // 폴더 선택 창에서 고른 경로는 state 반영 전에 바로 넘겨받는다. 버튼 클릭 이벤트는 경로로 쓰지 않는다.
  // 기본은 항상 폴더 기준 새 프로젝트를 만들고, appendToCurrent=true일 때만 현재 준비 중인 프로젝트에 추가한다.
  async function importPath(pathOverride, options = {}) {
    const append = Boolean(options?.appendToCurrent && sessionId);
    const requestSid = append ? sessionId : "";
    const path = typeof pathOverride === "string" ? pathOverride : folderPath;
    if (!append && sessionId) {
      startEarlyAnalysis("");
      projectNameDirtyRef.current = false;
    }
    await runTask("input", append ? "현재 프로젝트에 폴더 추가" : "새 프로젝트 불러오기", async () => {
      const result = await api("/api/import-path", { method: "POST", body: JSON.stringify({ session_id: requestSid, path, recursive: true }) });
      await adoptCreatedSession(requestSid, result.session_id);
      const imgs = await refresh(result.session_id);
      if (result.imported > 0) {
        scheduleLazyRefresh(result.session_id);
        if (!append) setImportNameFocusRequest((request) => request + 1);
        // 방금 등록·갱신한 프로젝트가 홈의 최근 목록에 바로 보이게 한다.
        refreshRecentSessions();
      }
      setImageStatuses({});
      if (imgs?.length) {
        setSelectedId(imgs[0].id);
        selectedIdRef.current = imgs[0].id;
      }
      setActiveTab("guidance");
      return {
        logs: append
          ? `현재 프로젝트에 ${result.imported}개 이미지 추가 완료. 캐시 확인은 백그라운드에서 진행 중`
          : `새 프로젝트로 ${result.imported}개 이미지 import 완료. 캐시 확인은 백그라운드에서 진행 중`,
      };
    });
  }

  async function uploadFromInput(input, options = {}) {
    await uploadFiles(Array.from(input.files || []), input, options);
  }

  // 파일 input과 Start page 드롭 영역이 같은 업로드 경로를 쓴다.
  // 기본은 항상 새 프로젝트를 만들고, appendToCurrent=true일 때만 현재 준비 중인 프로젝트에 추가한다.
  async function uploadFiles(files, input = null, options = {}) {
    if (!files.length) return;
    const append = Boolean(options?.appendToCurrent && sessionId);
    const requestSid = append ? sessionId : "";
    if (!append && sessionId) {
      startEarlyAnalysis("");
      projectNameDirtyRef.current = false;
    }
    await runTask("input", append ? "현재 프로젝트에 파일 추가" : "새 프로젝트 업로드", async () => {
      const form = new FormData();
      files.forEach((file) => form.append("files", file));
      const folderName = files[0]?.webkitRelativePath?.split("/")[0] || "";
      const result = await api(`/api/upload?session_id=${requestSid}&source_folder_name=${encodeURIComponent(folderName)}`, { method: "POST", body: form });
      await adoptCreatedSession(requestSid, result.session_id);
      await refresh(result.session_id);
      if (result.imported > 0) {
        scheduleLazyRefresh(result.session_id);
        if (!append) setImportNameFocusRequest((request) => request + 1);
        // 방금 등록·갱신한 프로젝트가 홈의 최근 목록에 바로 보이게 한다.
        refreshRecentSessions();
      }
      setImageStatuses({});
      setActiveTab("guidance");
      if (input) input.value = "";
      return {
        logs: append
          ? `현재 프로젝트에 ${result.imported}개 이미지 추가 완료. 캐시 확인은 백그라운드에서 진행 중`
          : `새 프로젝트로 ${result.imported}개 이미지 업로드 완료. 캐시 확인은 백그라운드에서 진행 중`,
      };
    });
  }

  // 서버 재시작·새로고침 뒤 보던 프로젝트로 돌아가기, 마지막으로 보던 페이지 기억. 세 effect는 이 자리에서 돈다.
  const { reloadAfterServerRestart, forgetOpenWorkspace } = useWorkspaceResume({
    workspaceStarted, sessionId, selectedId, images, activeTab, selectedIdRef,
    setSelectedId, setActiveTab, setJobsDrawerOpen, setStatus, openSessionForSetup, openRecentSession,
  });

  // 기억해 둔 프로젝트가 지워졌거나 다른 기기에 있으면(서버 404) 기억을 지우고 안내와 함께 홈으로 간다.
  function leaveMissingSession(sid) {
    if (sessionIdRef.current === sid) {
      setSessionTracked("");
      setProjectName("");
      setImages([]);
      setSelectedId("");
      selectedIdRef.current = "";
    }
    setWorkspaceStarted(false);
    forgetOpenWorkspace();
    setActiveTab("guidance");
    refreshRecentSessions();
    setHomeNotice("프로젝트를 찾을 수 없어 홈으로 돌아왔습니다. 삭제됐거나 다른 기기에 있는 프로젝트일 수 있습니다.");
    setStatus("프로젝트를 찾을 수 없습니다.");
  }

  // 프로젝트 목록을 받아 온다. 없는 프로젝트면 홈으로 보내고 null을 돌려준다.
  async function refreshOrLeaveMissing(sid) {
    try {
      return await refresh(sid);
    } catch (err) {
      if (err?.status !== 404) throw err;
      leaveMissingSession(sid);
      return null;
    }
  }

  // 열었으면 true, 프로젝트가 없어 홈으로 갔으면 false
  async function openRecentSession(recent) {
    if (!recent?.session_id) return false;
    setHomeNotice("");
    // 세션을 바꾸기 전에 읽어야 이전 세션 선택이 저장돼도 영향받지 않는다
    const localLastImageId = readSessionSettings(recent.session_id).lastImageId;
    setSessionTracked(recent.session_id);
    selectedIdRef.current = "";
    serverLastImageIdRef.current = "";
    const imgs = await refreshOrLeaveMissing(recent.session_id);
    if (imgs === null) return false;
    if (sessionIdRef.current !== recent.session_id) return false;
    // 마지막 페이지는 서버 기록(어느 기기에서든 마지막으로 본 쪽)을 먼저 쓰고, 없으면 이 브라우저 기록을 쓴다.
    const lastImageId = serverLastImageIdRef.current || recent.last_image_id || localLastImageId;
    scheduleLazyRefresh(recent.session_id);
    const lastIndex = imgs?.length ? imgs.findIndex((img) => img.id === lastImageId) : -1;
    if (imgs?.length) {
      const target = imgs[Math.max(lastIndex, 0)];
      setSelectedId(target.id);
      selectedIdRef.current = target.id;
    }
    setWorkspaceStarted(true);
    setActiveTab("guidance");
    setStatus(`${recent.project_name || "프로젝트"} 열기${lastIndex > 0 ? ` · 마지막으로 보던 ${lastIndex + 1}페이지` : ""}`);
    return true;
  }

  // 편집기로 들어가지 않고 홈의 준비 화면(이미지 확인·제외, 가로 이미지 나누기)에 프로젝트를 불러온다.
  async function openSessionForSetup(recent) {
    if (!recent?.session_id) return false;
    setRecentMenuId("");
    setHomeNotice("");
    setSessionTracked(recent.session_id);
    selectedIdRef.current = "";
    setImageStatuses({});
    if (await refreshOrLeaveMissing(recent.session_id) === null) return false;
    if (sessionIdRef.current !== recent.session_id) return false;
    scheduleLazyRefresh(recent.session_id);
    setWorkspaceStarted(false);
    forgetOpenWorkspace();
    setStatus("준비 화면에서 열었습니다. 나누기·제외를 확인한 뒤 ‘분석하고 작업 시작’을 누르세요.");
    return true;
  }

  async function renameRecentSession(recent) {
    if (!recent?.session_id) return;
    const currentName = recent.project_name || "";
    const nextName = await askText({ title: "프로젝트 이름 변경", initialValue: currentName, confirmLabel: "변경" });
    if (nextName === null) return;
    const result = await api("/api/session/meta", {
      method: "POST",
      body: JSON.stringify({ session_id: recent.session_id, project_name: nextName }),
    });
    setRecentMenuId("");
    if (recent.session_id === sessionId) setProjectName(result.session?.project_name || "");
    refreshRecentSessions();
    setStatus("프로젝트 이름을 변경했습니다.");
  }

  // 검토를 마친 프로젝트의 중간 이미지를 지운다(내보내기와 별개). 편집기에서는 지운 뒤 쪽 정보를 다시 읽어 미리보기 주소를 바꾼다.
  async function finishSession(sid, label) {
    try {
      const result = await finishProject(sid, label);
      setRecentMenuId("");
      if (!result) return;
      setStatus(`작업 완료: 중간 이미지 ${result.files}개를 지워 ${sizeLabel(result.bytes)}를 비웠습니다.`);
      if (sid !== sessionIdRef.current) return;
      await refresh(sid);
      await reloadSelectedPage();
    } catch (err) {
      setStatus(`작업 완료 실패: ${err.message || err}`);
    }
  }

  async function deleteRecentSession(recent) {
    if (!recent?.session_id) return;
    const label = recent.project_name || recent.session_id;
    if (!await askConfirm({ title: "프로젝트 삭제", message: `${label} 프로젝트를 삭제합니다. 분석·번역·편집 결과가 모두 지워지며 되돌릴 수 없습니다.`, confirmLabel: "삭제", danger: true })) return;
    // 지우려는 프로젝트의 등록 직후 미리 분석을 먼저 멈춘다. 그래야 진행 중인 한 장이 끝나도 다음 쪽 요청이 나가지 않는다.
    if (recent.session_id === sessionIdRef.current) startEarlyAnalysis("");
    // 미리 분석 중인 한 장이 있으면 끝난 뒤 지운다. 지운 폴더에 분석 결과가 다시 쓰여 빈 프로젝트가 남지 않게 한다.
    if (prefetchPromiseRef.current) {
      setStatus("진행 중인 미리 분석 한 장이 끝나면 삭제합니다…");
      await prefetchPromiseRef.current;
    }
    const result = await api("/api/session/delete", {
      method: "POST",
      body: JSON.stringify({ session_id: recent.session_id }),
    });
    setRecentMenuId("");
    refreshRecentSessions();
    removeSessionSettings(recent.session_id);
    if (recent.session_id === sessionId) {
      setSessionTracked("");
      setProjectName("");
      setImages([]);
      setSelectedId("");
      selectedIdRef.current = "";
      setWorkspaceStarted(false);
      forgetOpenWorkspace();
    }
    setStatus("프로젝트를 삭제했습니다.");
  }

  function releaseLamaWorker() {
    // 프로젝트를 떠나면 서버의 LaMa 작업 프로세스를 끝내 메모리를 돌려준다. 다른 작업이 돌고 있으면 서버가 미룬다.
    api("/api/lama/release", { method: "POST" }).catch(() => {});
  }

  // 미적용 가이드(guidanceDirty)가 있을 때 페이지 이동·홈 이탈·창 닫기 전 유실을 막는다.
  const guidanceDirtyRef = useRef(false);
  guidanceDirtyRef.current = guidanceDirty;
  useEffect(() => {
    if (!workspaceStarted) return undefined;
    const onBeforeUnload = (event) => {
      const overlayUnsaved = overlayCanvasRef.current?.hasDraft()
        || overlayEditVersionRef.current > overlayAppliedVersionRef.current
        || pendingOverlaySavesRef.current.size > 0
        || failedOverlayDraftsRef.current.size > 0;
      if (!guidanceDirtyRef.current && !overlayUnsaved) return;
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [workspaceStarted]);

  function overlaySaveKey(sid, imageId) {
    return `${sid}:${imageId}`;
  }

  // 입력창에 남아 있는 글을 편집 상태에 바로 반영한다. 페이지나 탭을 옮기기 직전에 부른다.
  function flushOverlayDraft() {
    if (overlayCanvasRef.current?.hasDraft()) flushSync(() => overlayCanvasRef.current?.flushDraft());
  }

  function hasUnsavedOverlay() {
    return overlayEditVersionRef.current > overlayAppliedVersionRef.current;
  }

  // 저장하지 않을 편집(지운 페이지 등)을 적용된 것으로 치고 버린다.
  function discardOverlayEdits() {
    overlayAppliedVersionRef.current = overlayEditVersionRef.current;
  }

  // 저장 요청 하나를 줄 끝에 세운다. 요청이 겹치면 먼저 보낸 옛 편집이 나중에 써질 수 있다.
  function postOverlay(sid, imageId, guidance, font, version) {
    const request = overlayRequestChainRef.current.then(() => api("/api/overlay/apply", {
      method: "POST",
      body: JSON.stringify({
        session_id: sid,
        image_id: imageId,
        font_path: font,
        overlay_guidance: overlayGuidancePayload(guidance),
        // 편집기는 항상 전체 상태를 보낸다. 병합하면 실행 취소·초기화로 지운 키가 되살아난다.
        replace: true,
      }),
    }));
    overlayRequestChainRef.current = request.catch(() => {
      if (overlaySentRef.current?.promise === request) overlaySentRef.current = null;
    });
    overlaySentRef.current = { key: overlaySaveKey(sid, imageId), version, promise: request };
    return request;
  }

  // 미적용 글자 편집을 화면과 별개로 저장한다. '자동 저장'이 꺼져 있어도 페이지·탭·프로젝트를 옮길 때는 저장한다.
  function saveOverlayEdits() {
    const page = overlayPageRef.current;
    // 상세를 받기 전 화면에는 저장된 편집이 없다. 그 상태를 보내면 기존 편집을 지운다.
    if (!page?.sid || !page.image?.detail_loaded || !hasUnsavedOverlay()) return null;
    const { sid, image } = page;
    const key = overlaySaveKey(sid, image.id);
    const guidance = cloneJson(overlayGuidanceRef.current || {});
    const version = overlayEditVersionRef.current;
    const sent = overlaySentRef.current;
    // 같은 내용을 이미 보내는 중이면 그 결과를 쓴다.
    const request = sent?.key === key && sent.version === version ? sent.promise : postOverlay(sid, image.id, guidance, fontPath, version);
    const save = request.then((result) => {
      failedOverlayDraftsRef.current.delete(key);
      if (sessionIdRef.current !== sid) return true;
      const samePage = overlayPageRef.current?.sid === sid && overlayPageRef.current?.image?.id === image.id;
      if (samePage && overlayEditVersionRef.current === version) {
        overlayAppliedVersionRef.current = version;
        setOverlayGuidance(normalizeOverlayGuidance(defaultOverlayGuidance(result.image)));
      }
      applyImageRecord(result.image);
      return true;
    }).catch((err) => {
      const samePage = overlayPageRef.current?.sid === sid && overlayPageRef.current?.image?.id === image.id;
      // 그 페이지를 떠났으면 편집을 들고 있다가 다시 열 때 되살린다. 아직 보고 있으면 편집이 화면에 그대로 남아 있다.
      if (!samePage) failedOverlayDraftsRef.current.set(key, guidance);
      setStatus(`${image.name || image.id}의 글자 편집 저장 실패: ${err.message || err}${samePage ? "" : " 그 페이지를 다시 열면 편집을 되살립니다."}`);
      return false;
    }).finally(() => {
      if (pendingOverlaySavesRef.current.get(key) === save) pendingOverlaySavesRef.current.delete(key);
    });
    pendingOverlaySavesRef.current.set(key, save);
    // 떠난 페이지로 바로 돌아왔을 때 저장 전 상세가 다시 쓰이지 않게 비운다.
    setPageDetail((current) => (current?.id === image.id && image.id !== selectedIdRef.current ? null : current));
    return save;
  }

  // 탭을 옮기면 글자 입히기 캔버스가 사라진다. 입력 중이던 글을 반영하고 저장한 뒤 옮긴다.
  function setActiveTab(tab) {
    if (activeTabRef.current === "overlay" && tab !== "overlay") {
      flushOverlayDraft();
      saveOverlayEdits();
    }
    activeTabRef.current = tab;
    setActiveTabState(tab);
  }

  async function confirmLeaveDirtyGuidance(destinationLabel = "다른 페이지로 이동") {
    if (!guidanceDirtyRef.current || !selectedRef.current || selectedRef.current.processing_excluded) return true;
    const choice = await askChoice({
      title: "적용하지 않은 변경사항이 있습니다",
      message: `${selectedRef.current.name || selectedRef.current.id}에 적용 전 영역 가이드 변경이 있습니다. ${destinationLabel} 전에 어떻게 할까요?`,
      choices: [
        { value: "cancel", label: "머무르기", cancel: true },
        { value: "discard", label: "버리고 이동", danger: true },
        { value: "apply", label: "적용 후 이동", primary: true },
      ],
    });
    if (choice === "apply") {
      clearTimeout(autoApplyTimerRef.current);
      const ok = await applyGuidance();
      return Boolean(ok);
    }
    return choice === "discard";
  }

  async function returnToStartPage() {
    flushOverlayDraft();
    if (!await confirmLeaveDirtyGuidance("홈으로 이동")) return;
    // 프로젝트는 저장된 채로 남기고, 홈은 항상 새 프로젝트를 바로 만들 수 있는 빈 상태로 돌아간다.
    setErrorBanner(null);
    startEarlyAnalysis("");
    setSessionTracked("");
    setProjectName("");
    projectNameDirtyRef.current = false;
    setImages([]);
    setSelectedId("");
    selectedIdRef.current = "";
    setImageStatuses({});
    setFolderPath("");
    setWorkspaceStarted(false);
    forgetOpenWorkspace();
    releaseLamaWorker();
    setActiveTab("guidance");
    setAnalysisPolicy("reuse");
    refreshRecentSessions();
    setStatus("홈으로 돌아왔습니다.");
  }

  async function startRegionAnalysis() {
    if (!images.length || analyzeBusy || inputBusy) return;
    const force = analysisPolicy === "refresh";
    if (force && !await askConfirm({ title: "처음부터 다시 분석", message: `${images.length}개 이미지를 다시 분석합니다. 기존 분석결과를 쓰지 않으며 Cloud Vision 호출 비용이 발생할 수 있습니다.`, confirmLabel: `${images.length}장 다시 분석` })) return;
    if (splitLandscape && images.some((image) => image.wide_spread_candidate && !image.parent_id)) {
      // 등록 직후 미리 분석 중인 한 장이 있으면 끝난 뒤 나눈다(프로젝트 파일을 동시에 고치지 않게)
      if (prefetchPromiseRef.current) await prefetchPromiseRef.current;
      try {
        const result = await api("/api/pages/split", { method: "POST", body: JSON.stringify({ session_id: sessionId, include_worked: false }) });
        await adoptSplitResult(result);
      } catch (err) {
        setStatus(`가로 이미지를 나누지 못했습니다: ${String(err.message || err)}`);
        return;
      }
    }
    setWorkspaceStarted(true);
    setActiveTab("guidance");
    // 처음부터 다시 분석은 전체를 강제로 돈다. 그 외에는 바로 편집기로 들어가 보이는 페이지를 먼저 분석하고,
    // 그 뒤 페이지는 '다음 페이지 미리 분석'(기본 켜짐)이 화면을 잠그지 않고 한 장씩 이어간다.
    if (force) await analyze("all", { force });
  }

  function changeSplitLandscape(value) {
    setSplitLandscape(value);
    writeStored("ct.splitLandscape", value);
  }

  async function analyze(target = "all", options = {}) {
    const requestSid = sessionId;
    await runTask("analyze", "영역 분석", async () => {
      // 미리 분석 중인 페이지와 겹쳐 처리하지 않도록 끝날 때까지 기다린다
      if (prefetchPromiseRef.current) await prefetchPromiseRef.current;
      const logLines = [];
      let completedImages = null;
      const initialStatuses = {};
      images.forEach((img) => {
        initialStatuses[img.id] = { phase: "analysis", status: target === "all" || target === img.id ? "queued" : "idle", detail: "" };
      });
      setImageStatuses(initialStatuses);
      const appendLog = (message) => {
        logLines.push(message);
        setStatus(logLines.join("\n"));
      };
      await apiStream(
        "/api/analyze-stream",
        { method: "POST", body: JSON.stringify({ session_id: requestSid, image_id: target, force: options.force ?? (target !== "all"), max_workers: analyzeWorkers }) },
        (event) => {
          // 다른 세션으로 바뀐 뒤의 이벤트는 현재 세션 상태에 반영하지 않는다.
          if (sessionIdRef.current !== requestSid) return;
          if (event.type === "log") appendLog(event.message);
          if (event.type === "image_status") {
            setImageStatuses((current) => ({
              ...current,
              [event.image_id]: { phase: "analysis", status: event.status, detail: event.detail || "" },
            }));
            if (event.image) {
              applyImageRecord(event.image, { insertIfMissing: true });
              if (event.status === "done" && !selectedIdRef.current) setSelectedId(event.image_id);
            }
          }
          if (event.type === "error") {
            appendLog(event.message);
            // 이미지 단위 실패는 해당 이미지만 실패로 표시하고 나머지 진행 상황은 계속 추적한다.
            if (event.image_id) {
              setImageStatuses((current) => ({
                ...current,
                [event.image_id]: { phase: "analysis", status: "failed", detail: "실패" },
              }));
              return;
            }
            throw new Error(event.message);
          }
          if (event.type === "complete") {
            completedImages = event.images || [];
            if (event.ok === false) appendLog("일부 이미지 분석 실패");
            appendLog(`${completedImages.length}개 분석 완료`);
          }
        },
      );
      if (sessionIdRef.current !== requestSid) return { logs: logLines.join("\n") };
      if (completedImages) {
        setImages(completedImages);
        const currentId = selectedIdRef.current || selected?.id;
        const stillExists = currentId && completedImages.some((img) => img.id === currentId);
        const nextSelected = stillExists ? currentId : (completedImages[0]?.id || "");
        setSelectedId(nextSelected);
        selectedIdRef.current = nextSelected;
      } else {
        await refresh(requestSid);
      }
      return { logs: logLines.join("\n") };
    });
  }

  // 목록 요약만 있고 페이지 상세가 아직 없으면 guidance가 비어 있어, 저장하면 기존 편집을 지운다.
  function pageDetailReady() {
    if (selected?.detail_loaded) return true;
    setStatus("페이지 정보를 불러오는 중입니다. 잠시 후 다시 시도하세요.");
    return false;
  }

  async function switchToStandardAnalysis() {
    if (!selected || anyBusy || selected.processing_excluded || !pageDetailReady()) return;
    const sid = sessionId, id = selected.id;
    setRouteBusy(true);
    // 정책 응답이 도착한 뒤 자동 분석과 명시적 분석이 중복 실행되지 않게 한다.
    autoAnalysisRequestedRef.current.add(`${id}:${selected.image_sha256 || ""}`);
    try {
      const result = await api("/api/page-analysis-route", {method:"POST", body:JSON.stringify({session_id:sid, image_id:id, route:"standard"})});
      if (sessionIdRef.current !== sid) return;
      applyImageRecord(result.image);
      setGuidanceCompareMode("masked");
      await analyze(id, {force:false});
    } catch (err) { setStatus(`기존 방식 전환 실패: ${err.message}`); }
    finally { setRouteBusy(false); }
  }

  async function switchToCoverRoute() {
    if (!selected || anyBusy || selected.processing_excluded || !pageDetailReady()) return;
    const sid = sessionId, id = selected.id;
    setRouteBusy(true);
    autoAnalysisRequestedRef.current.add(`${id}:${selected.image_sha256 || ""}`);
    try {
      // 표지는 OCR 없이 이미지 생성 대상으로 넘긴다. 되돌릴 때는 '기존 방식으로 처리'를 쓴다.
      const result = await api("/api/page-analysis-route", {method:"POST", body:JSON.stringify({session_id:sid, image_id:id, route:"cover"})});
      if (sessionIdRef.current !== sid) return;
      applyImageRecord(result.image);
      await analyze(id, {force:false});
    } catch (err) { setStatus(`표지 지정 실패: ${err.message}`); }
    finally { setRouteBusy(false); }
  }

  async function togglePageProcessing() {
    if (!selected || anyBusy) return;
    const sid = sessionId, id = selected.id;
    await runTask("guidance", "페이지 처리 상태 변경", async () => {
      const result = await api("/api/page-processing", {method:"POST", body:JSON.stringify({session_id:sid, image_id:id, excluded:!selected.processing_excluded})});
      if (sessionIdRef.current !== sid) return {};
      autoAnalysisRequestedRef.current.add(`${id}:${selected.image_sha256 || ""}`);
      applyImageRecord(result.image);
      return {logs:result.image.processing_excluded ? "페이지 처리에서 제외했습니다. 원본 그대로 출력합니다." : "처리 대상으로 복원했습니다. 기존 TG 편집과 분석 결과는 유지됩니다."};
    });
  }

  function preventPlainAnalysisEnter(event) {
    if ((event.key === "Enter" || event.code === "NumpadEnter") && !event.metaKey && !event.ctrlKey) event.preventDefault();
  }

  // options.auto: 영역 삭제 뒤 자동 적용. 끝나면 실행 취소용으로 지우기 전 가이드를 남긴다.
  async function applyGuidance(options = {}) {
    if (!selected || selected.processing_excluded || !pageDetailReady()) return;
    const requestSid = sessionId;
    const requestImageId = selected.id;
    const sentGuidance = currentGuidanceRef.current || guidance;
    if (!options.auto) autoDeleteUndoRef.current = null;
    let applied = false;
    await runTask("guidance", options.auto ? "영역 삭제 적용" : "변경사항 적용", async () => {
      const result = await api("/api/guidance", { method: "POST", body: JSON.stringify({ session_id: requestSid, image_id: requestImageId, guidance: sentGuidance }) });
      const refreshedImages = await refresh(requestSid);
      if (!refreshedImages || sessionIdRef.current !== requestSid) return { logs: "변경사항 적용 완료" };
      // 목록은 요약만 담으므로 guidance 등 상세는 응답의 전체 레코드를 쓴다.
      const refreshedImage = result.image;
      applyImageRecord(refreshedImage);
      // 작업 중 다른 페이지로 이동했다면 선택을 되돌리지 않고, 보고 있는 페이지의 guidance도 건드리지 않는다.
      // 적용하는 동안 가이드를 또 고쳤으면(영역을 연달아 삭제 등) 그 편집을 덮어쓰지 않고 남겨 다음 적용에 넘긴다.
      const editedMeanwhile = !guidanceEquals(currentGuidanceRef.current || {}, sentGuidance || {});
      applied = true;
      if (selectedIdRef.current === requestImageId && editedMeanwhile) {
        scheduleAutoApply();
      } else if (selectedIdRef.current === requestImageId) {
        const next = defaultGuidance(refreshedImage);
        currentGuidanceRef.current = next;
        setGuidance(next);
        resetGuidanceHistory();
        setSfxApplyPrompt(null);
        // 지우기 보정(M)은 여러 번 칠할 수 있게 유지하다가, 적용으로 마스크 영역을 확정하면 선택 도구로 돌아간다.
        setTool((current) => (current === "mask" ? "select" : current));
      }
      const notices = guidanceEdgeNotices(result.image?.guidance_report || refreshedImage.guidance_report);
      if (notices.length) setGuidanceNotice({ title: "Edge 장벽 확인", notices });
      return { logs: `${refreshedImage.name || refreshedImage.id} 변경사항을 적용했습니다` };
    });
    return applied;
  }

  // 영역 분석 탭에 들어오면 LaMa 작업 프로세스를 미리 깨운다(처음 적용 3초 → 1초대). 이미 떠 있으면 서버가 그냥 넘긴다.
  // 1시간 동안 안 쓰거나 프로젝트 홈으로 나가면 서버가 다시 끈다(메모리 약 1.6GB).
  useEffect(() => {
    if (activeTab !== "guidance" || !sessionId) return;
    api("/api/lama/warm", { method: "POST", body: "{}" }).catch(() => {});
  }, [activeTab, sessionId]);

  // 영역 삭제는 바로 적용한다(쪽당 1-5초). 연달아 지우면 0.7초 안의 삭제를 한 번에 적용한다.
  // 적용하면 실행 취소 기록이 비워지므로, 지우기 전 가이드를 남겨 두었다가 Ctrl+Z로 되돌리고 다시 적용한다.
  const applyGuidanceRef = useRef(null);
  applyGuidanceRef.current = applyGuidance;
  const autoApplyStateRef = useRef({});
  autoApplyStateRef.current = { anyBusy, guidanceDirty, selectedId: selected?.id };

  function scheduleAutoApply() {
    clearTimeout(autoApplyTimerRef.current);
    const imageId = selectedIdRef.current;
    autoApplyTimerRef.current = setTimeout(async function run() {
      const state = autoApplyStateRef.current;
      if (selectedIdRef.current !== imageId) return;
      if (state.anyBusy) { autoApplyTimerRef.current = setTimeout(run, 500); return; }
      if (!state.guidanceDirty) return;
      const before = autoDeleteBeforeRef.current;
      autoDeleteBeforeRef.current = null;
      const applied = await applyGuidanceRef.current({ auto: true });
      if (applied && before && selectedIdRef.current === imageId) autoDeleteUndoRef.current = { imageId, guidance: before, at: Date.now() };
    }, 700);
  }

  function onRegionDeleted(beforeGuidance) {
    if (!autoDeleteBeforeRef.current) autoDeleteBeforeRef.current = cloneJson(beforeGuidance);
    scheduleAutoApply();
  }

  // 자동 적용한 영역 삭제 되돌리기: 지우기 전 가이드로 돌려 다시 적용한다. 되돌릴 것이 없으면 false.
  function undoAutoAppliedDelete() {
    const saved = autoDeleteUndoRef.current;
    if (!saved || saved.imageId !== selected?.id || guidanceDirty) return false;
    autoDeleteUndoRef.current = null;
    autoDeleteBeforeRef.current = null;
    setGuidanceDirect(cloneJson(saved.guidance), "영역 삭제 되돌리기 · 다시 적용합니다");
    scheduleAutoApply();
    return true;
  }

  async function clearGuidanceOutputs() {
    if (!selected) return;
    const requestSid = sessionId;
    const requestImageId = selected.id;
    await runTask("guidance", "영역 분석 산출물 삭제", async () => {
      const result = await api("/api/guidance/clear", { method: "POST", body: JSON.stringify({ session_id: requestSid, image_id: requestImageId }) });
      if (sessionIdRef.current !== requestSid) return { logs: "영역 분석 산출물 삭제 완료" };
      applyImageRecord(result.image);
      if (selectedIdRef.current === requestImageId) {
        const next = defaultGuidance(result.image);
        currentGuidanceRef.current = next;
        setGuidance(next);
        resetGuidanceHistory();
        setSelectedTg(null); setSelectedGuidanceRegionId(null);
      }
      return { logs: "영역 분석 산출물 삭제 완료" };
    });
  }

  // AI 통번역 페이지는 그 이미지를 최종본으로 믿는다. 글자인식·번역을 돌리면 이미지를 덮어쓰므로 실행하지 않고 방법을 안내한다.
  function keepsAiTranslatedFinal(image) {
    if (!isAiTranslatedFinal(image)) return false;
    setStatus(`${image.name || image.id}은(는) AI 통번역 이미지가 최종 출력입니다. 다시 만들려면 'AI로 통번역'을, 이 이미지의 대사를 고치려면 '편집으로 전환'을 누르세요.`);
    return true;
  }

  async function runFinal(force = false) {
    if (!selected || !pageDetailReady()) return;
    if (keepsAiTranslatedFinal(selected)) return;
    if (taskLocksRef.current.has("ocr")) {
      setStatus("번역 작업이 이미 진행 중입니다. 끝난 뒤 다시 시도하세요.");
      return;
    }
    if (force && !await confirmRetranslate(selected)) return;
    const requestSid = sessionId;
    const requestImageId = selected.id;
    const requestImageName = selected.name || selected.id;
    const requestVersion = overlayEditVersionRef.current;
    const modelLabel = (ocrModels.find((m) => m.id === effectiveOcrModel)?.label || effectiveOcrModel || "기본 모델").replace(/\s*\(.*\)$/, "");
    startTaskProgress({
      kind: "ocr",
      title: force ? `페이지 다시 번역 · ${requestImageName}` : `페이지 번역 · ${requestImageName}`,
      subtitle: `${ROUTE_NAMES[ocrProvider] || "OpenAI"} · ${modelLabel}`,
      stage: "ocr",
      steps: [
        { id: "prepare", label: "영역·화자·번역 메모 준비" },
        { id: "ocr", label: "OCR·번역 모델 호출" },
        { id: "render", label: "글자 입히기 최종 렌더" },
      ],
      logs: ["서버로 OCR·번역 요청을 보냈습니다…"],
    });
    let taskError = "";
    try {
      await runTask("ocr", "이 페이지 번역", async () => {
        const result = await api("/api/run-final", {
          method: "POST",
          body: JSON.stringify({
            session_id: requestSid,
            image_id: requestImageId,
            extra_prompt: extraPrompt,
            font_path: fontPath,
            overlay_guidance: overlayGuidancePayload(overlayGuidance),
            // 편집기는 전체 상태를 보내므로 병합하지 않고 교체한다(지운 값이 되살아나지 않게).
            replace: true,
            force,
            ocr_model: ocrModelForRequest(),
          }),
        });
        pushTaskLog("글자 입히기 최종 렌더 완료", "render");
        if (sessionIdRef.current !== requestSid) return { logs: "번역과 글자 입히기를 마쳤습니다" };
        applyImageRecord(result.image);
        // 같은 페이지에 머물러 있고 요청 이후 overlay 편집이 없을 때만 서버 값으로 교체한다.
        if (selectedIdRef.current === requestImageId && overlayEditVersionRef.current === requestVersion) {
          setOverlayGuidance(defaultOverlayGuidance(result.image));
          overlayAppliedVersionRef.current = requestVersion;
        }
        return { logs: "번역과 글자 입히기를 마쳤습니다" };
      }, { rethrow: true });
    } catch (err) {
      taskError = String(err?.message || err);
    } finally {
      finishTaskProgress({ error: taskError, note: taskError ? "" : "번역과 글자 입히기가 완료되었습니다." });
    }
  }

  // 여러 장은 화면을 잠그지 않는 백그라운드로 돌린다. 장수와 비용은 한 번 확인받는다.
  async function runUnfinishedOcr() {
    // 버튼에 보인 장수와 실제 실행 대상이 같도록 페이지를 지정해 보낸다(영역 분석 전 페이지는 들어가지 않는다).
    const ids = ocrReadyImages.map((img) => img.id);
    if (!ids.length) return;
    if (ids.length > 1 && !await askConfirm({ title: "미완료 페이지 일괄 번역", message: `${ids.length}장의 글자인식·번역을 실행합니다. 페이지마다 LLM 호출 비용이 발생합니다. 도는 동안 다른 페이지를 편집할 수 있습니다.`, confirmLabel: `${ids.length}장 번역` })) return;
    startBackgroundOcr(ids);
  }

  async function retryFailedOcr() {
    const ids = ocrNeedsAttentionImages.filter((img) => !img.processing_excluded).map((img) => img.id);
    if (!ids.length) return;
    if (ids.length > 1 && !await askConfirm({ title: "실패한 페이지 다시 시도", message: `실패한 ${ids.length}장의 글자인식·번역을 다시 실행합니다. 페이지마다 LLM 호출 비용이 발생합니다.`, confirmLabel: `${ids.length}장 다시 시도` })) return;
    startBackgroundOcr(ids);
  }

  // 결과가 있는 페이지를 다시 번역하기 전에 확인받는다. 실패하면 서버가 이전 결과를 되돌린다.
  async function confirmRetranslate(image) {
    if (!image) return false;
    if (!image.has_integrated_json && !image.final_url) return true;
    return askConfirm({
      title: "이 페이지 다시 번역",
      message: `${image.name || image.id}의 글자인식·번역을 처음부터 다시 실행합니다. 지금 번역과 최종 이미지가 새 결과로 바뀌며, 실패하면 지금 결과를 그대로 둡니다. LLM 호출 비용이 발생합니다.`,
      confirmLabel: "다시 번역",
    });
  }

  // 한 페이지를 진행 창과 함께 번역한다. 여러 장은 startBackgroundOcr가 맡는다.
  async function runFinalStream(target, force = false) {
    const targetImage = images.find((img) => img.id === target);
    if (!targetImage) return;
    if (keepsAiTranslatedFinal(targetImage)) return;
    if (taskLocksRef.current.has("ocr")) {
      setStatus("번역 작업이 이미 진행 중입니다. 끝난 뒤 다시 시도하세요.");
      return;
    }
    const requestSid = sessionId;
    const startSelectedId = selectedIdRef.current;
    const modelLabel = (ocrModels.find((m) => m.id === effectiveOcrModel)?.label || effectiveOcrModel || "기본 모델").replace(/\s*\(.*\)$/, "");
    const titleLabel = `${force ? "이 페이지 다시 번역" : "이 페이지 번역"} · ${targetImage.name || target}`;
    startTaskProgress({
      kind: "ocr",
      title: titleLabel,
      subtitle: `${ROUTE_NAMES[ocrProvider] || "OpenAI"} · ${modelLabel}`,
      stage: "prepare",
      steps: [
        { id: "prepare", label: "영역·화자·번역 메모 준비" },
        { id: "ocr", label: "OCR·번역 모델 호출" },
        { id: "render", label: "글자 입히기 최종 렌더" },
      ],
      logs: ["작업을 시작합니다…"],
    });
    let streamError = "";
    let partialFailed = false;
    try {
    await runTask("ocr", "이 페이지 번역", async () => {
      const logLines = [];
      setOcrLog("");
      setImageStatuses((current) => ({ ...current, [target]: { phase: "ocr", status: "queued", detail: "대기" } }));
      const appendLog = (message) => {
        logLines.push(message);
        setOcrLog(logLines.join("\n"));
        setStatus(logLines.join("\n"));
        const lower = String(message || "").toLowerCase();
        const nextStage = lower.includes("overlay") || lower.includes("렌더") ? "render"
          : lower.includes("ocr") || lower.includes("번역") ? "ocr" : null;
        pushTaskLog(message, nextStage);
      };
      await apiStream(
        "/api/run-final-stream",
        {
          method: "POST",
          body: JSON.stringify({
            session_id: requestSid,
            image_id: target,
            extra_prompt: extraPrompt,
            font_path: fontPath,
            overlay_guidance: target === selected?.id && selected?.detail_loaded ? overlayGuidancePayload(overlayGuidance) : null,
            replace: target === selected?.id && Boolean(selected?.detail_loaded),
            max_workers: analyzeWorkers,
            force,
            ocr_model: ocrModelForRequest(),
          }),
        },
        (event) => {
          if (sessionIdRef.current !== requestSid) return;
          if (event.type === "log") {
            appendLog(event.message);
            if (event.image_id) {
              const detail = String(event.message || "").replace(/^\[[^\]]+\]\s*/, "").slice(0, 120);
              setImageStatuses((current) => ({
                ...current,
                [event.image_id]: {
                  ...(current[event.image_id] || {}),
                  phase: "ocr",
                  status: ["done", "failed", "skipped"].includes(current[event.image_id]?.status) ? current[event.image_id].status : "running",
                  detail,
                },
              }));
            }
          }
          if (event.type === "final_error") {
            partialFailed = true;
            appendLog(event.message);
          }
          if (event.type === "image_status") {
            setImageStatuses((current) => ({
              ...current,
              [event.image_id]: { phase: "ocr", status: event.status, detail: event.detail || "" },
            }));
            if (event.status === "running") pushTaskLog(null, "ocr");
            if (event.image) {
              applyImageRecord(event.image);
            }
          }
          if (event.type === "error") {
            appendLog(event.message);
            streamError = String(event.message || "OCR/번역 오류");
            throw new Error(event.message);
          }
          if (event.type === "complete") {
            setImages(event.images || []);
            if (!event.ok) partialFailed = true;
          }
        },
      );
      // 작업 중 사용자가 다른 페이지로 이동했다면 완료 시 선택을 되돌리지 않는다.
      if (targetImage?.id && sessionIdRef.current === requestSid && selectedIdRef.current === startSelectedId) {
        setSelectedId(targetImage.id);
        selectedIdRef.current = targetImage.id;
      }
      return { logs: logLines.join("\n") };
    }, { rethrow: true });
    } catch (err) {
      streamError = streamError || String(err?.message || err);
    } finally {
      finishTaskProgress({
        error: streamError || (partialFailed ? "번역에 실패했습니다. 이전 결과가 있었다면 그대로 남아 있습니다. ‘번역·작업’에서 다시 시도할 수 있습니다." : ""),
        note: streamError || partialFailed ? "" : "번역과 글자 입히기가 완료되었습니다.",
        actionLabel: !streamError && !partialFailed && targetImage?.id ? "최종 출력 보기" : "",
        actionTargetId: targetImage?.id || "",
      });
    }
  }

  // 여러 페이지의 OCR·번역을 백그라운드로 돌린다. 작업 잠금(busyTasks)을 쓰지 않아 다른 페이지는 계속 편집할 수 있다.
  // 진행 상태는 프로젝트마다 따로 둔다. 도는 중에 다른 프로젝트를 열어도 상태가 섞이지 않고, 돌아오면 이어서 보인다.
  async function startBackgroundOcr(idsOverride = null) {
    // 지금 보고 있는 페이지는 아직 편집 중이므로 번역 대상에서 뺀다(마지막 페이지 알림에서 포함을 고르면 넣는다).
    const ids = Array.isArray(idsOverride) ? idsOverride : ocrBatchCandidates.map((img) => img.id);
    if (!ids.length || ocrBusy) return;
    const requestSid = sessionId;
    const updateJob = (patch) => setBgOcrJobs((jobs) => {
      const job = jobs[requestSid] || BG_OCR_IDLE;
      return { ...jobs, [requestSid]: { ...job, ...(typeof patch === "function" ? patch(job) : patch) } };
    });
    const isCurrent = () => sessionIdRef.current === requestSid;
    // 보고 있는 페이지도 대상이면, 서버가 읽기 전에 미적용 글자 편집을 먼저 저장한다.
    flushOverlayDraft();
    const pendingSave = saveOverlayEdits();
    markOcrMilestone(ocrReachedMilestone);
    updateJob({ ...BG_OCR_IDLE, running: true, total: ids.length, ids });
    setImageStatuses((current) => {
      const next = { ...current };
      ids.forEach((id) => { next[id] = { phase: "ocr", status: "queued", detail: "대기" }; });
      return next;
    });
    setStatus(`${ids.length}장 번역을 백그라운드로 시작했습니다.`);
    const finished = new Set();
    let failed = 0;
    let cancelled = 0;
    const clearStatuses = (targets) => setImageStatuses((current) => {
      const next = { ...current };
      targets.forEach((id) => { delete next[id]; });
      return next;
    });
    try {
      await pendingSave;
      await apiStream(
        "/api/run-final-stream",
        {
          method: "POST",
          body: JSON.stringify({
            session_id: requestSid,
            image_id: "batch",
            image_ids: ids,
            extra_prompt: extraPrompt,
            font_path: fontPath,
            overlay_guidance: null,
            replace: false,
            max_workers: analyzeWorkers,
            force: false,
            ocr_model: ocrModelForRequest(),
          }),
        },
        (event) => {
          if (event.type === "log" || event.type === "final_error") {
            if (isCurrent()) setOcrLog((current) => [...String(current || "").split("\n").filter(Boolean).slice(-200), event.message].join("\n"));
          }
          if (event.type === "image_status") {
            const wasCancelled = event.status === "cancelled";
            if (isCurrent()) {
              if (wasCancelled) clearStatuses([event.image_id]);
              else setImageStatuses((current) => ({ ...current, [event.image_id]: { phase: "ocr", status: event.status, detail: event.detail || "" } }));
              if (event.image) applyImageRecord(event.image);
            }
            if (["done", "skipped", "failed", "cancelled"].includes(event.status) && !finished.has(event.image_id)) {
              finished.add(event.image_id);
              if (event.status === "failed") failed += 1;
              if (wasCancelled) cancelled += 1;
              updateJob((job) => ({ done: job.done + (wasCancelled ? 0 : 1), failed, finishedIds: [...job.finishedIds, event.image_id] }));
            }
          }
          if (event.type === "error") throw new Error(event.message);
          if (event.type === "complete" && isCurrent()) {
            setImages(event.images || []);
            // 이미 결과가 있어 서버가 건너뛴 페이지는 상태가 오지 않는다. 남은 '대기' 표시를 지운다.
            clearStatuses(ids.filter((id) => !finished.has(id)));
          }
        },
      );
      const translated = finished.size - failed - cancelled;
      const summary = [`번역 ${translated}장 완료`, failed ? `실패 ${failed}장` : "", cancelled ? `중단해서 남은 ${cancelled}장` : ""].filter(Boolean).join(" · ");
      setStatus(isCurrent() ? `${summary}.` : `다른 프로젝트의 백그라운드 번역이 끝났습니다: ${summary}.`);
    } catch (err) {
      // 연결만 끊기고 서버는 계속 도는 경우가 있다. 서버에 물어 처리 중인 페이지는 그대로 이어서 본다.
      const unfinished = ids.filter((id) => !finished.has(id));
      let active = null;
      try { active = (await api(`/api/session/${encodeURIComponent(requestSid)}/running`)).pages || {}; } catch { /* 서버에 닿지 않으면 끊긴 것으로 표시한다 */ }
      if (isCurrent()) {
        if (active) {
          clearStatuses(unfinished);
          if (unfinished.some((id) => active[id])) { watchRunningPages(requestSid); setStatus("번역 진행 연결이 끊겨 다시 연결했습니다. 서버에서 계속 처리 중입니다."); }
          else { await refresh(requestSid).catch(() => {}); setStatus(`백그라운드 번역이 중단됐습니다: ${String(err.message || err)}`); }
        } else {
          setImageStatuses((current) => {
            const next = { ...current };
            unfinished.forEach((id) => { next[id] = { phase: "ocr", status: "failed", detail: "연결 끊김" }; });
            return next;
          });
          setStatus(`백그라운드 번역이 중단됐습니다: ${String(err.message || err)}`);
        }
      } else {
        setStatus(`다른 프로젝트의 백그라운드 번역이 중단됐습니다: ${String(err.message || err)}`);
      }
    } finally {
      updateJob({ running: false, cancelling: false });
    }
  }

  // 아직 시작하지 않은 페이지만 멈춘다. 이미 모델을 부른 페이지는 비용이 나갔으므로 끝까지 처리한다.
  async function cancelBackgroundOcr() {
    const sid = sessionId;
    try {
      await api("/api/run-final/cancel", { method: "POST", body: JSON.stringify({ session_id: sid }) });
      setBgOcrJobs((jobs) => (jobs[sid]?.running ? { ...jobs, [sid]: { ...jobs[sid], cancelling: true } } : jobs));
      setStatus("남은 페이지 번역을 멈춥니다. 이미 시작한 페이지는 끝까지 처리합니다.");
    } catch (err) {
      setStatus(`번역 중단 실패: ${err.message || err}`);
    }
  }

  // 새로고침하거나 다른 창에서 시작해 이 화면이 모르는 서버 작업을 찾아, 끝날 때까지 그 페이지를 '진행'으로 보여 주고 잠근다.
  async function watchRunningPages(sid) {
    if (!sid || runningWatchRef.current === sid) return;
    runningWatchRef.current = sid;
    let seen = [];
    try {
      while (sessionIdRef.current === sid) {
        const { pages = {} } = await api(`/api/session/${encodeURIComponent(sid)}/running`);
        if (sessionIdRef.current !== sid) return;
        const ids = Object.keys(pages);
        // 이 화면이 직접 돌리는 작업은 자기 스트림으로 상태를 받는다.
        const job = bgOcrJobsRef.current[sid];
        const mine = new Set([...(job?.running ? job.ids : []), ...(taskLocksRef.current.has("ocr") ? ids : []), ...genQueueRef.current.filter((item) => item.sid === sid && item.status === "running").map((item) => item.id)]);
        const remote = ids.filter((id) => !mine.has(id));
        const ended = seen.filter((id) => !remote.includes(id) && !mine.has(id));
        setServerRunning(Object.fromEntries(remote.map((id) => [id, pages[id]])));
        if (remote.length || ended.length) {
          setImageStatuses((current) => {
            const next = { ...current };
            ended.forEach((id) => { delete next[id]; });
            remote.forEach((id) => { next[id] = { phase: "ocr", status: pages[id].status === "queued" ? "queued" : "running", detail: pages[id].kind === "image" ? "AI 통번역 중" : "서버에서 번역 중" }; });
            return next;
          });
        }
        if (ended.length) await refresh(sid);
        seen = remote;
        if (!remote.length) return;
        await new Promise((resolve) => { window.setTimeout(resolve, 3000); });
      }
    } catch {
      // 서버가 잠깐 멈춘 경우다. 다음에 프로젝트를 열 때 다시 확인한다.
    } finally {
      if (runningWatchRef.current === sid) runningWatchRef.current = "";
      if (sessionIdRef.current === sid) setServerRunning({});
    }
  }

  useEffect(() => {
    setServerRunning({});
    if (workspaceStarted && sessionId) watchRunningPages(sessionId);
  }, [workspaceStarted, sessionId]);

  async function applyOverlayRequest({ image, guidance, font, silent = false, version = overlayEditVersionRef.current } = {}) {
    const targetImage = image || selected;
    if (!targetImage) return null;
    const requestSid = sessionId;
    const run = async () => {
      const result = await postOverlay(requestSid, targetImage.id, guidance || overlayGuidance, font ?? fontPath, version);
      overlayFailureRef.current = { version: -1, count: 0 };
      const isCurrentSession = sessionIdRef.current === requestSid;
      const isCurrentImage = isCurrentSession && selectedIdRef.current === targetImage.id;
      // 현재 페이지 + 요청 시점 이후 편집이 없을 때만 overlay 상태를 교체하고 적용 version을 올린다.
      const isCurrentEdit = isCurrentImage && overlayEditVersionRef.current === version;
      if (!isCurrentSession) {
        return { logs: "다른 프로젝트로 이동해 화면 갱신 생략", version, stale: true };
      }
      if (silent && isCurrentImage && !isCurrentEdit) {
        // 응답을 기다리는 사이 편집이 더 있었다. 편집 내용(overlayGuidance)과 적용 version은 건드리지 않고,
        // 새로 그려진 이미지만 반영해 계속 편집하는 동안에도 화면이 따라오게 한다. 마지막 편집은 바로 이어서 다시 보낸다.
        applyImageRecord(result.image);
        return { logs: "중간 저장 완료(최신 편집은 이어서 저장)", version, stale: true };
      }
      applyImageRecord(result.image);
      if (isCurrentEdit) {
        setOverlayGuidance(normalizeOverlayGuidance(defaultOverlayGuidance(result.image)));
        overlayAppliedVersionRef.current = Math.max(overlayAppliedVersionRef.current, version);
      }
      return { logs: "글자 입히기를 저장하고 최종 이미지를 다시 그렸습니다", version };
    };
    if (!silent) {
      return runTask("overlay", "글자 입히기 적용", run);
    }
    setBusyTasks((current) => ({ ...current, overlay: true }));
    try {
      const result = await run();
      if (!result?.stale) setStatus("글자 입히기 자동 저장 완료");
      return result;
    } catch (err) {
      const count = overlayFailureRef.current.version === version ? overlayFailureRef.current.count + 1 : 1;
      overlayFailureRef.current = { version, count };
      setStatus(`글자 입히기 자동 저장 실패: ${err.message || err}${count > OVERLAY_AUTO_RETRIES ? " 자동 저장을 멈췄습니다. '적용'을 눌러 다시 시도하세요." : ""}`);
      return null;
    } finally {
      setBusyTasks((current) => ({ ...current, overlay: false }));
    }
  }

  async function applyOverlay() {
    if (!selected || !pageDetailReady()) return;
    await applyOverlayRequest();
  }

  async function runAutoOverlayPreview() {
    if (!autoOverlayPreview || activeTab !== "overlay" || !canRenderOverlayImage(selected)) return;
    if (autoOverlayRunningRef.current || overlayBusy) return;
    autoOverlayRunningRef.current = true;
    // 기다리는 사이 편집이 더 있었으면 overlayBusy가 풀릴 때 자동 저장 effect가 최신 상태로 다시 부른다.
    // 여기서 다시 부르면 옛 페이지·옛 편집을 담은 함수가 새 저장을 덮어쓴다.
    await applyOverlayRequest({
      image: selected,
      guidance: overlayGuidance,
      font: fontPath,
      silent: true,
      version: overlayEditVersionRef.current,
    });
    autoOverlayRunningRef.current = false;
  }

  // 파일을 먼저 만들고(실패는 앱 안에 표시) 다 되면 내려받는다. 주소로 바로 이동하면 실패했을 때 오류 페이지로 넘어가 버린다.
  async function runExport(kind, label, imageId = "") {
    if (!sessionId || exportPreparing) return;
    const sid = sessionId;
    setExportPreparing(kind);
    setStatus(`${label} 파일을 만드는 중입니다…`);
    try {
      flushOverlayDraft();
      saveOverlayEdits();
      // 방금 고친 글이 빠지지 않게, 저장 중인 편집이 끝난 뒤 만든다.
      const saved = await Promise.all([...pendingOverlaySavesRef.current.values()]);
      if (saved.includes(false)) throw new Error("저장하지 못한 글자 편집이 있어 멈췄습니다. 편집을 저장한 뒤 다시 내보내세요.");
      const result = await api(`/api/session/${encodeURIComponent(sid)}/export/prepare`, { method: "POST", body: JSON.stringify({ kind, image_id: imageId }) });
      const link = document.createElement("a");
      link.href = result.url;
      link.download = result.name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setStatus(`${result.name} 내려받기를 시작했습니다.`);
    } catch (err) {
      setStatus(`${label} 내보내기 실패: ${err.message || err}`);
    } finally {
      setExportPreparing("");
    }
  }

  async function renumberSessionFiles() {
    if (!sessionId || !images.length || anyBusy || renumberBlockedReason) return;
    const needsRenumber = images.some((img, idx) => img.id !== String(idx + 1).padStart(5, "0"));
    if (!needsRenumber) {
      setStatus("모든 페이지 파일명이 이미 00001부터 순서대로 정리되어 있습니다.");
      return;
    }
    if (!await askConfirm({
      title: "파일명 순번 정리 (00001…)",
      message: `현재 프로젝트의 ${images.length}장 페이지 파일명과 연관 작업 파일(JSON·마스크·복원 패치·최종 이미지)을 현재 순서대로 00001부터 5자리 숫자로 통일합니다. 외부 원본 파일과 원래 확장자는 그대로 유지됩니다.`,
      confirmLabel: "순번 정리 실행",
    })) return;
    const requestSid = sessionId;
    const prevIndex = Math.max(0, images.findIndex((img) => img.id === selectedIdRef.current));
    await runTask("input", "파일명 순번 정리", async () => {
      // 파일 이름이 바뀌면 페이지 id도 바뀐다. 미적용 편집을 먼저 저장해 옛 id로 늦게 저장되는 일을 막는다.
      flushOverlayDraft();
      saveOverlayEdits();
      const saved = await Promise.all([...pendingOverlaySavesRef.current.values()]);
      if (saved.includes(false)) throw new Error("글자 편집을 저장하지 못해 멈췄습니다.");
      discardOverlayEdits();
      const result = await api("/api/session/renumber", {
        method: "POST",
        body: JSON.stringify({ session_id: requestSid, digits: 5 }),
      });
      if (sessionIdRef.current !== requestSid) return { logs: "순번 정리 완료" };
      const nextImages = result.images || [];
      setImages(nextImages);
      setExportGenerateIds([]);
      setExportFocusedId("");
      const nextTarget = nextImages[Math.min(prevIndex, Math.max(0, nextImages.length - 1))];
      if (nextTarget) {
        setSelectedId(nextTarget.id);
        selectedIdRef.current = nextTarget.id;
        setPageDetail(null);
      }
      return { logs: `순번 정리 완료 (${result.renamed_pages || 0}장 변경 · 파일 ${result.moved_files || 0}개 이동)` };
    });
  }

  // 통번역을 대기열에 넣는다. 만드는 중에도 더 넣을 수 있고, 진행과 결과는 오른쪽 아래 카드(ImageGenProgress)에 보인다.
  function generateMissingFinals(options = {}) {
    if (!sessionId) {
      setStatus("세션이 없어 이미지 생성을 시작할 수 없습니다.");
      return;
    }
    const targetIds = options.imageIds || selectedExportMissingIds;
    if (!targetIds.length) {
      setStatus("이미지 생성 후보를 먼저 선택하세요.");
      return;
    }
    const request = {
      model: exportImageModel,
      prompt_guide: exportPromptGuide,
      analyze_first: exportAnalyzeFirst,
      text_model: exportTextModel || "gpt-6.1-terra",
      quality: exportImageQuality,
      size: exportImageSize,
      output_format: exportOutputFormat,
      output_compression: exportOutputCompression,
      force: Boolean(options.force),
    };
    const added = genQueue.enqueue(targetIds.map((id) => ({ sid: sessionId, id, name: images.find((img) => img.id === id)?.name || id, request })));
    if (!options.imageIds) setExportGenerateIds([]);
    const already = targetIds.length - added.length;
    setStatus([added.length ? `AI 통번역 ${added.length}장을 대기열에 넣었습니다.` : "", already ? `${already}장은 이미 대기 중이거나 만드는 중입니다.` : ""].filter(Boolean).join(" "));
  }

  // 한 장이 끝날 때마다 바로 반영한다. 보고 있는 페이지면 새 최종 출력을 보여 준다.
  function handleGenPageDone(sid, imageId, record) {
    if (sessionIdRef.current !== sid) return;
    if (record) applyImageRecord(record);
    setExportFocusedId(imageId);
    if (selectedIdRef.current === imageId) setGuidanceCompareMode("final");
  }

  async function viewGenResult(item) {
    const image = images.find((img) => img.id === item.id);
    if (!image) return;
    await selectImage(image);
    if (selectedIdRef.current !== item.id) return; // 저장하지 않은 편집 때문에 이동을 취소했다
    genQueue.markViewed(item.key);
    if (activeTab === "export") setExportFocusedId(item.id);
    if (activeTab === "guidance" && secondaryPanes.compare === false) toggleSecondaryPane("compare");
    setGuidanceCompareMode("final");
  }

  // 편집기에서 이 페이지 하나만 이미지 생성 모델로 통번역한다. 설정(모델·품질 등)은 내보내기 탭의 이미지 생성 설정을 따른다.
  async function translatePageWithImageModel(image = selected) {
    if (!image || image.processing_excluded) return;
    const routeLabel = routeInfo(imageCatalog, imageRoutes, "translate")?.label || "기본 이미지 모델";
    const warning = routeWarning(imageCatalog, imageRoutes, "translate");
    const replace = Boolean(image.final_url);
    if (!await askConfirm({ title: "AI로 통번역", message: `${image.name}을(를) ${routeLabel} 경로로 통번역합니다(프로젝트 설정).${warning ? ` ${warning}` : ""}${replace ? " 지금 최종 출력을 새 생성 결과로 바꿉니다." : ""} 이미지 생성 비용이 발생합니다.${genQueue.summary.active ? " 지금 만드는 작업에 이어 대기열에 넣습니다." : " 만드는 동안 다른 페이지를 편집하거나 더 의뢰할 수 있습니다."}`, confirmLabel: "통번역 실행" })) return;
    setGuidanceMenu(null);
    generateMissingFinals({ imageIds: [image.id], force: true });
  }

  async function selectImage(img, options = {}) {
    if (!img?.id) return;
    flushOverlayDraft();
    if (!options.force && img.id !== selectedIdRef.current) {
      const ok = await confirmLeaveDirtyGuidance(`${img.name || img.id}(으)로 이동`);
      if (!ok) return;
    }
    setSelectedId(img.id);
    selectedIdRef.current = img.id;
    setExportFocusedId(""); // 내보내기 미리보기와 '이 쪽 PSD'도 옮긴 페이지를 따라간다
    setStatus(`${img.name} 선택`);
  }

  selectImageRef.current = selectImage;

  function selectImageByIndex(index, options = {}) {
    if (!images.length) return;
    const nextIndex = Math.min(images.length - 1, Math.max(0, index));
    selectImage(images[nextIndex], options);
  }

  function ocrStateForImage(img) {
    return ocrStateOf(img, imageStatuses);
  }

  function ocrDetailForImage(img) {
    return ocrDetailOf(img, imageStatuses);
  }

  function renderOcrImageButton(img) {
    const state = ocrStateForImage(img);
    const detail = ocrDetailForImage(img);
    const progress = ocrProgressForImage(img, state, detail);
    return (
      <button
        key={img.id}
        className={`image-status ${state} ${selected?.id === img.id ? "active" : ""}`}
        draggable={!ocrBusy && Boolean(img.indexed_sheet_url)}
        onDragStart={(event) => {
          event.dataTransfer.setData("text/plain", img.id);
          event.dataTransfer.effectAllowed = "move";
        }}
        onClick={() => selectImage(img)}
      >
        <img className="image-status-thumb" src={img.input_url} alt="" loading="lazy" />
        <span>{img.name}</span>
        <strong>{statusLabel[state] || state}</strong>
        {detail ? <em>{detail}</em> : null}
        {state === "running" ? (
          <div className="ocr-progress" aria-hidden="true">
            <i style={{ width: `${progress}%` }} />
          </div>
        ) : null}
      </button>
    );
  }

  // 브라우저 스포이드로 화면의 색을 찍는다(Chromium 계열). 취소하면 아무것도 바꾸지 않는다.
  async function pickColorFromScreen(apply) {
    try {
      const result = await new window.EyeDropper().open();
      if (result?.sRGBHex) apply(result.sRGBHex);
    } catch (_error) {
      // 사용자가 Esc로 취소
    }
  }

  // 색 지정(글자색·외곽선색). 여러 박스를 골랐으면 모두에 적용하고, 기본 버튼은 지정을 지워 기본색으로 되돌린다.
  function renderColorField(label, key, defaultHex, title) {
    const value = (isGroupSelection ? groupValue((o) => o[key] || "") : selectedOverlayOverride[key]) || defaultHex;
    return (
      <div className="field compact-field">
        <label>{label}</label>
        <div className="color-field">
          <input
            type="color"
            value={value}
            onChange={(e) => updateOverlayStyle({ [key]: e.target.value }, key)}
            disabled={!selectedRegionRefValue()}
            title={title}
          />
          <button type="button" className="swatch" style={{ background: "#000000" }} onClick={() => updateOverlayStyle({ [key]: "#000000" }, key)} disabled={!selectedRegionRefValue()} title="검정" aria-label="검정" />
          <button type="button" className="swatch" style={{ background: "#ffffff" }} onClick={() => updateOverlayStyle({ [key]: "#ffffff" }, key)} disabled={!selectedRegionRefValue()} title="흰색" aria-label="흰색" />
          {typeof window !== "undefined" && "EyeDropper" in window ? (
            <button type="button" onClick={() => pickColorFromScreen((hex) => updateOverlayStyle({ [key]: hex }, key))} disabled={!selectedRegionRefValue()} title="화면(캔버스)에서 색을 찍어 지정합니다">스포이드</button>
          ) : null}
          <button type="button" onClick={() => updateOverlayStyle({ [key]: "" })} disabled={!selectedRegionRefValue()} title="기본색으로 되돌립니다">기본</button>
        </div>
      </div>
    );
  }

  // 고른 박스의 크기·정렬·굵기·쓰기 방향. 오른쪽 패널과 집중 배치의 여백 창이 함께 쓴다.
  function renderRegionPane() {
    return (
      <div className="selected-overlay-pane overlay-region-section">
        <div className="side-section-head">
          <h2>선택한 영역</h2>
        </div>
        {isGroupSelection ? (
          <div className="overlay-group-card">
            <strong>{groupKeys.length}개 선택됨</strong>
            <span className="overlay-group-hint">글꼴·크기 같은 공통 스타일만 바꿉니다. 글자 내용은 그대로 둡니다.</span>
            <div className="overlay-group-chips">
              {groupRegions.map((region) => <span key={overlayItemKey(region)} className="overlay-group-chip">{overlayItemLabel(region)}</span>)}
            </div>
            {renderFontSizeControl()}
            {bodyFontPt ? <div className="project-size-row">{renderProjectSizeButton()}</div> : null}
            <div className="overlay-box-actions">
              {renderHideButton()}
              {renderAlignButtons()}
              {renderEmphasisButtons()}
              {renderWritingModeButtons()}
            </div>
            <button type="button" onClick={() => setExtraSelectedIds([])}>추가 선택 해제</button>
          </div>
        ) : selectedRegion ? (
          <div className="overlay-single-size-bar">
            <strong>{overlayItemLabel(selectedRegion)}</strong>
            {renderFontSizeControl()}
            {selectedFontSize > 0 ? (
              <button
                type="button"
                className="size-match-all-button"
                onClick={() => matchAllOverlayFontSize(selectedFontSize)}
                title={`이 페이지의 모든 박스(${overlayRegions.length}개)를 ${pxToPt(selectedFontSize, selected)}pt로 맞춥니다 (Ctrl+Z로 되돌리기)`}
              >전체 맞춤</button>
            ) : null}
            {selectedFontSize > 0 ? (
              <div className="project-size-row">
                <button
                  type="button"
                  onClick={() => applyBodyFontPt(pxToPt(selectedFontSize, selected))}
                  disabled={fontScaleBusy || Math.round(pxToPt(selectedFontSize, selected)) === Number(bodyFontPt)}
                  title="이 박스의 크기를 프로젝트 대표 크기로 저장합니다. 모든 페이지와 앞으로 번역할 페이지에서 비슷한 크기(±20%)의 대사를 이 크기로 맞추고, 이미 그린 페이지는 다시 그립니다"
                >이 크기를 기준으로</button>
                {renderProjectSizeButton() || (deskOverlay ? null : <small>아직 기준 크기가 없습니다</small>)}
                {deskOverlay ? renderFontCandidatesButton() : null}
              </div>
            ) : null}
            <div className="overlay-box-actions">
              {renderHideButton()}
              {renderAlignButtons()}
              {renderEmphasisButtons()}
              {renderWritingModeButtons()}
            </div>
          </div>
        ) : <div className="empty compact-empty">영역을 선택하세요. Shift/Cmd+클릭으로 여러 개를 고를 수 있습니다.</div>}
      </div>
    );
  }

  // 기본 세트 밖의 글꼴 비교 창을 연다.
  function renderFontCandidatesButton() {
    return (
      <button type="button" className="font-candidates-button" disabled={!selectedRegionRefValue()} onClick={() => setFontCandidateKey(selectedRegionRefValue())}
        title="이 박스의 대사를 기본 세트에 없는 여러 글꼴로 그려 비교합니다">글꼴 후보 보기</button>
    );
  }

  // 글꼴 스타일 9개와 기타 글꼴 선택
  function renderFontStylePart() {
    return (
      <>
      <div className="font-style-toolbar">
        {FONT_STYLES.map(([id, _short, label, sample]) => (
          <button
            key={id}
            className={(isGroupSelection ? groupFontStyle : selectedEffectiveFontStyle) === id ? "active" : ""}
            onClick={() => updateOverlayStyle(overlayFontStylePatch(id))}
            disabled={!selectedRegionRefValue()}
            title={`${label} (${shortcutById(`overlay.style.${id}`)})`}
          >
            <span className={`font-style-sample sample-${id}`}>{sample}</span>
            <span className="font-style-name">{label}</span>
            <kbd className="font-style-key">{shortcutById(`overlay.style.${id}`)}</kbd>
          </button>
        ))}
      </div>
      {deskOverlay ? null : renderFontCandidatesButton()}
      {(isGroupSelection ? groupFontStyle : selectedEffectiveFontStyle) === "etc" ? (
        <div className="overlay-etc-inline-row">
          <div className="field compact-field">
            <label>기타 글꼴</label>
            <select
              value={(isGroupSelection ? groupValue((o) => o.font_path || "") : selectedOverlayOverride.font_path) || ""}
              onChange={(e) => updateOverlayStyle({ font_path: e.target.value })}
              disabled={!selectedRegionRefValue()}
            >
              <option value="">기본</option>
              {fonts.map((font) => <option key={font.path} value={font.path}>{font.name}</option>)}
            </select>
          </div>
          <div className="field compact-field">
            <label>굵기</label>
            <select
              value={(isGroupSelection ? groupValue((o) => o.font_weight || "") : selectedOverlayOverride.font_weight) || ""}
              onChange={(e) => updateOverlayStyle({ font_weight: e.target.value })}
              disabled={!selectedRegionRefValue()}
            >
              <option value="">기본</option>
              {[100, 200, 300, 400, 500, 600, 700, 800, 900].map((weight) => (
                <option key={weight} value={weight}>{weight}</option>
              ))}
            </select>
          </div>
        </div>
      ) : null}
      </>
    );
  }

  // 프로젝트 전체에 적용하는 글꼴 맞추기·다시 그리기
  function renderProjectActions() {
    return (
      <div className="project-actions">
      <button type="button" className="font-candidates-button" onClick={() => setSourceFontOpen(true)} disabled={fontScaleBusy || !sessionId}
        title="원본 일본어 글자의 서체와 굵기를 읽어, 종류별로 한글 글꼴을 한 번에 정합니다">원본 글꼴 맞추기</button>
      <button type="button" className="redraw-all-button" onClick={() => redrawAllPages()} disabled={fontScaleBusy}
        title="이 프로젝트에서 이미 그린 페이지를 지금 폰트 세트·글자 크기 기준으로 모두 다시 그립니다. 직접 고친 글과 크기·위치는 그대로이고 AI 비용은 들지 않습니다">
        {fontScaleBusy ? "다시 그리는 중…" : "프로젝트 전체 다시 그리기"}
      </button>
      </div>
    );
  }

  // 글자색·외곽선색·외곽선 두께
  function renderStyleFields() {
    return (
      <div className="overlay-style-fields">
        {renderColorField("글자색", "font_color", "#000000", "글자색. 기본은 검정입니다")}
        {renderColorField("외곽선색", "stroke_color", "#ffffff", "외곽선색. 기본은 흰색입니다")}
        <div className="field compact-field">
          <label>외곽선 두께</label>
          <span className="stroke-width-row">
          <button type="button" className="step" onClick={() => adjustOverlayStrokeWidth(-1)} disabled={!selectedRegionRefValue() || (!isGroupSelection && !(selectedStrokeWidth > 0))} aria-label="외곽선 얇게">−</button>
          <LiveNumberInput
            min={0}
            max={16}
            key={groupKeys.join(",") || selectedRegionRefValue()}
            placeholder={isGroupSelection ? "혼합" : "자동"}
            title="pt 단위(세로 1920px 페이지 기준). 정하지 않으면 배경에 맞춰 자동으로 정합니다"
            value={isGroupSelection ? (groupValue((o, region) => strokePxToPt(strokeWidthOf(o, region), selected)) ?? "") : strokePxToPt(selectedStrokeWidth, selected)}
            onCommit={(value) => updateOverlayStyle({ stroke_width: strokeInputPx(isGroupSelection ? groupValue(strokeWidthOf) : selectedStrokeWidth, value, selected) }, "stroke")}
            disabled={!selectedRegionRefValue()}
          />
          <button type="button" className="step" onClick={() => adjustOverlayStrokeWidth(1)} disabled={!selectedRegionRefValue() || (!isGroupSelection && strokePxToPt(selectedStrokeWidth, selected) >= 16)} aria-label="외곽선 굵게">+</button>
          <button type="button" onClick={() => updateOverlayStyle({ stroke_width: "" })} disabled={!selectedRegionRefValue()} title="지정을 지우고 자동 두께로 되돌립니다">기본</button>
          </span>
        </div>
      </div>
    );
  }

  // 글자 크기 조절. 텍스트 편집 영역 아래에 두며, 여러 박스를 골랐으면 모두에 적용된다.
  function renderHideButton() {
    const allHidden = groupKeys.length > 0 && groupKeys.every((key) => isOverlayItemHidden(overlayRegionValue(overlayGuidance, key)));
    return (
      <button
        type="button"
        className="overlay-hide-button"
        onClick={toggleOverlayItemsHidden}
        title={allHidden
          ? `삭제한 박스에 번역문을 다시 그립니다. 고쳐 둔 글도 그대로 돌아옵니다 (${shortcutById("overlay.delete")})`
          : `중복으로 잡힌 박스처럼 필요 없는 박스의 번역문을 빼고 그 자리를 원본 그대로 되돌립니다. 박스는 흐린 점선으로 남아 다시 살릴 수 있습니다 (${shortcutById("overlay.delete")})`}
      >{allHidden ? "박스 되살리기" : "박스 삭제"}</button>
    );
  }

  // 글자 정렬(박스 안 좌·중·우). 편집 툴바와 같은 아이콘이고, 여러 박스를 골랐으면 모두에 적용된다.
  function renderAlignButtons() {
    const current = isGroupSelection ? groupValue((o) => o.text_align || "center") : (selectedOverlayOverride.text_align || "center");
    return (
      <span className="overlay-align-buttons" role="group" aria-label="글자 정렬">
        {ALIGN_OPTIONS.map(([align, label]) => (
          <button
            key={align}
            type="button"
            className={current === align ? "active" : ""}
            onClick={() => updateOverlayStyle({ text_align: align }, "align")}
            disabled={!selectedRegionRefValue() && !isGroupSelection}
            title={isGroupSelection ? `선택한 ${groupKeys.length}개 박스 ${label}` : label}
            aria-label={label}
          ><AlignIcon kind={align} /></button>
        ))}
      </span>
    );
  }

  // 굵게(B)·기울임(I) 토글. 여러 박스를 골랐으면 모두에 적용된다.
  function renderEmphasisButtons() {
    const keys = isGroupSelection ? groupKeys : (selectedRegionRefValue() ? [String(selectedRegionRefValue())] : []);
    const allBold = keys.length > 0 && keys.every(overlayKeyBold);
    const allItalic = keys.length > 0 && keys.every((k) => overlayRegionValue(overlayGuidance, k).font_italic === true);
    return (
      <span className="overlay-align-buttons overlay-emphasis-buttons" role="group" aria-label="굵게·기울임">
        <button
          type="button"
          className={allBold ? "active" : ""}
          onClick={() => setOverlayBold(keys, !allBold)}
          disabled={!keys.length}
          title={isGroupSelection ? `선택한 ${groupKeys.length}개 박스 굵게 (B)` : "굵게 (B) — Bold 폰트 자동 교체 또는 보정"}
          aria-label="굵게 (B)"
          aria-pressed={allBold}
        ><strong style={{ fontWeight: 800 }}>B</strong></button>
        <button
          type="button"
          className={allItalic ? "active" : ""}
          onClick={() => updateOverlayStyle({ font_italic: !allItalic }, "italic")}
          disabled={!keys.length}
          title={isGroupSelection ? `선택한 ${groupKeys.length}개 박스 기울임 (I)` : "기울임 (I) — 11° 기울임"}
          aria-label="기울임 (I)"
          aria-pressed={allItalic}
        ><em style={{ fontStyle: "italic", fontFamily: "Georgia, serif" }}>I</em></button>
      </span>
    );
  }

  // 쓰기 방향(가로·세로). 편집 툴바와 같은 아이콘이고, 여러 박스를 골랐으면 모두에 적용된다.
  function renderWritingModeButtons() {
    const choiceOf = (key) => {
      const region = overlayRegions.find((item) => overlayItemKey(item) === String(key));
      return overlayWritingModeChoice(overlayRegionValue(overlayGuidance, key), region ? overlayLayoutEntry(selected, region) : null);
    };
    const keys = isGroupSelection ? groupKeys : (selectedRegionRefValue() ? [String(selectedRegionRefValue())] : []);
    const choices = new Set(keys.map(choiceOf));
    const current = choices.size === 1 ? [...choices][0] : "";
    const apply = (mode) => updateOverlayStyle(mode === "vertical" ? { force_vertical: true, force_horizontal: false } : { force_horizontal: true, force_vertical: false }, "writing");
    return (
      <span className="overlay-align-buttons overlay-writing-buttons" role="group" aria-label="쓰기 방향">
        {[["horizontal", "가로쓰기", "H"], ["vertical", "세로쓰기", "V"]].map(([mode, label, keyHint]) => (
          <button
            key={mode}
            type="button"
            className={current === mode ? "active" : ""}
            onClick={() => apply(mode)}
            disabled={!keys.length}
            title={isGroupSelection ? `선택한 ${groupKeys.length}개 박스 ${label} (${keyHint})` : `${label} (${keyHint} · O 키로 전환)`}
            aria-label={`${label} (${keyHint})`}
          ><WritingIcon vertical={mode === "vertical"} /></button>
        ))}
      </span>
    );
  }

  function renderFontSizeControl() {
    // 화면 값은 pt(세로 1920px 페이지 기준), 저장은 이 페이지 px
    const value = pxToPt(isGroupSelection ? groupFontSize : selectedFontSize, selected);
    const ratio = !isGroupSelection && selectedRegion ? sourceRatioText(selectedFontSize, overlayLayoutEntry(selected, selectedRegion)) : "";
    return (
      <div className="font-size-control compact-font-size region-size-control" onClick={(event) => event.stopPropagation()}>
        <span className="region-size-label">글자 크기</span>
        <button type="button" onClick={() => adjustOverlayStyleFontSize(-1)} disabled={!selectedRegionRefValue()}>−</button>
        <LiveNumberInput
          className="group-font-size-input"
          min={8}
          max={160}
          placeholder={isGroupSelection ? "혼합" : "자동"}
          key={groupKeys.join(",") || selectedRegionRefValue()}
          value={value || ""}
          onCommit={(number) => setOverlayStyleFontSize(fontInputPx(isGroupSelection ? groupFontSize : selectedFontSize, number, selected))}
          title="pt 단위(세로 1920px 페이지 기준)입니다. 해상도가 다른 권에서도 같은 숫자가 같은 크기로 보입니다. 숫자를 바꾸면 바로 이 크기로 지정합니다(여러 박스를 골랐으면 모두 같은 크기로 통일)"
        />
        <button type="button" onClick={() => adjustOverlayStyleFontSize(1)} disabled={!selectedRegionRefValue()}>+</button>
        <span className="region-size-unit">pt</span>
        {ratio ? <span className="region-size-ratio" title="원문 글자 크기 대비 배율">{ratio}</span> : null}
      </div>
    );
  }

  async function removeLoadedImage(imageId) {
    if (!imageId || !sessionId) return;
    const target = images.find((img) => img.id === imageId);
    // 준비 화면에서도 이미 작업한 페이지면 결과가 함께 지워지므로 확인받는다.
    const hasWork = Boolean(target?.has_analysis || target?.has_integrated_json || target?.final_url);
    if ((workspaceStarted || hasWork) && !await askConfirm({ title: "페이지 삭제", message: `${target?.name || imageId} 페이지를 이 프로젝트에서 삭제합니다.${hasWork ? " 이 페이지의 분석·번역·편집 결과도 함께 지워지며 되돌릴 수 없습니다." : ""} 원본 폴더의 이미지는 지우지 않습니다.`, confirmLabel: "삭제", danger: true })) return;
    await runTask("input", "페이지 삭제", async () => {
      if (overlayPageRef.current?.image?.id === imageId) discardOverlayEdits();
      const removedIndex = Math.max(0, images.findIndex((img) => img.id === imageId));
      const result = await api("/api/image/remove", {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId, image_id: imageId }),
      });
      const nextImages = result.images || [];
      if (result.session?.project_name != null && !projectNameDirtyRef.current) {
        setProjectName(result.session.project_name || "");
      }
      if (result.sessions) refreshRecentSessions();
      setImages(nextImages);
      setImageStatuses((current) => {
        const next = { ...current };
        delete next[imageId];
        return next;
      });
      if (selectedIdRef.current === imageId || !nextImages.some((img) => img.id === selectedIdRef.current)) {
        const nextSelected = nextImages[Math.min(removedIndex, nextImages.length - 1)] || null;
        setSelectedId(nextSelected?.id || "");
        selectedIdRef.current = nextSelected?.id || "";
        setSelectedTg(null); setSelectedGuidanceRegionId(null);
        setSelectedRegionTracked(null);
      }
      return { logs: nextImages.length ? "페이지를 삭제했습니다" : "페이지를 삭제했습니다. 프로젝트에 남은 페이지가 없습니다." };
    });
  }

  // 텍스트 기반 영역 지우기 엔진: 기본은 배경 분류(Telea/LaMa) 자동, 켜면 LaMa로 고정한다.
  function toggleTextBasedForcedLama(historyItem) {
    setGuidanceTracked((current) => {
      const next = cloneJson(current || defaultGuidance(null));
      const region = (next.manual_regions || [])[historyItem.index];
      if (!region || regionProcessingBasis(region) !== TEXT_BASED) return current;
      if (region.inpaint_engine === "lama") delete region.inpaint_engine;
      else region.inpaint_engine = "lama";
      return next;
    }, "텍스트 기반 영역 엔진 변경");
  }

  // 선택한 텍스트 기반 영역(자동·수동 모두)의 지우기 엔진을 고정(lama/telea)하거나 자동(null)으로 되돌린다.
  // 영역 키에 저장하며 변경사항 적용 때 반영된다.
  function setSelectedRegionEngine(engine) {
    const region = selectedGuidanceRegion;
    if (!region || regionProcessingBasis(region) !== TEXT_BASED) return;
    const key = regionBindingKey(region);
    const current = (guidance.inpaint_engine_overrides || []).find((item) => recordTargetsRegion(item, region))?.engine || null;
    if (current === engine) return;
    setGuidanceTracked((value) => {
      const next = cloneJson(value || defaultGuidance(null));
      const list = (next.inpaint_engine_overrides || []).filter((item) => !recordTargetsRegion(item, region));
      if (engine) list.push({ target_key: key, ...(region.region_instance_ref ? { instance_ref: region.region_instance_ref } : {}), engine, display_region_id: regionId(region) });
      next.inpaint_engine_overrides = list;
      return next;
    }, engine ? `${ENGINE_NAMES[engine]}로 고정` : "지우기 자동 판정");
    setStatus(`R${regionId(region)} 지우기: ${engine ? `${ENGINE_NAMES[engine]} 고정` : "자동 판정"} · 변경사항 적용(${shortcutById("guidance.apply")})으로 반영됩니다.`);
  }

  // 지우기 보정 도구를 켠다. R을 선택해 두었으면 그 R로 확대하고 칠한 것을 그 R의 OCR에 붙인다.
  // 선택이 없으면 분석 때 가장 많이 겹치는 영역에 붙는다. 칠한 곳은 어느 쪽이든 흰칠된다.
  function startMaskTool() {
    setTool("mask");
    if (selectedGuidanceRegion || selectedTg != null) editorCanvasRef.current?.zoomToSelection();
    setStatus(selectedGuidanceRegion
      ? `R${regionId(selectedGuidanceRegion)}에 지우기 보정 · 칠한 곳은 흰칠되고 이 R의 OCR에 들어갑니다`
      : "지우기 보정(자동 배정) · 칠한 곳은 흰칠되고 가장 많이 겹치는 영역의 OCR에 들어갑니다");
  }

  // 주변 채우기: 칠한 모양을 서버로 보내 지금 지우기 결과의 주변 도트로 채운 패치를 만든다. 유료 호출 없음.
  // 결과는 바로 왼쪽 마스크 미리보기와 이 캔버스에 반영되고, 글자 입히기 렌더에도 쓰인다.
  // 실행 취소(Ctrl+Z)는 방금 채운 패치를 지우고, 다시 실행(Ctrl+Shift+Z)은 그 모양을 지금 결과에서 다시 채운다.
  async function runDotsStep(work) {
    if (dotsBusyRef.current || !selected?.id) return;
    dotsBusyRef.current = true;
    setDotsBusy(true);
    try {
      await work();
      await reloadSelectedPage();
    } catch (exc) {
      setStatus(String(exc.message || exc));
    } finally {
      dotsBusyRef.current = false;
      setDotsBusy(false);
    }
  }

  function moveDotsBanner(next) {
    setDotsBannerOffset(next);
    try { window.localStorage.setItem(DOTS_BANNER_OFFSET_KEY, JSON.stringify(next)); } catch { /* 저장 실패는 무시 */ }
  }

  // 안내바의 버튼이 아닌 곳을 누르고 끌면 옮긴다. 캔버스 영역 밖으로 완전히 나가지 않게 자른다.
  function startDotsBannerDrag(event) {
    if (event.button !== 0 || event.target.closest("button")) return;
    const banner = event.currentTarget;
    const area = banner.closest(".guidance-canvas-banners")?.parentElement;
    const start = { x: event.clientX, y: event.clientY, offset: dotsBannerOffset };
    const base = banner.getBoundingClientRect();
    const bounds = area?.getBoundingClientRect();
    event.preventDefault();
    banner.setPointerCapture?.(event.pointerId);
    let latest = start.offset;
    const onMove = (moveEvent) => {
      let dx = moveEvent.clientX - start.x;
      let dy = moveEvent.clientY - start.y;
      if (bounds) {
        dx = Math.min(Math.max(dx, bounds.left - base.left), bounds.right - base.right);
        dy = Math.min(Math.max(dy, bounds.top - base.top), bounds.bottom - base.bottom);
      }
      latest = { x: Math.round(start.offset.x + dx), y: Math.round(start.offset.y + dy) };
      setDotsBannerOffset(latest);
    };
    const onUp = () => {
      banner.removeEventListener("pointermove", onMove);
      banner.removeEventListener("pointerup", onUp);
      banner.removeEventListener("pointercancel", onUp);
      moveDotsBanner(latest);
    };
    banner.addEventListener("pointermove", onMove);
    banner.addEventListener("pointerup", onUp);
    banner.addEventListener("pointercancel", onUp);
  }

  async function postDotFill(shape) {
    const info = await api("/api/restore/dot-fill", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, ...shape }) });
    const dots = (info.patches || []).filter((p) => p.engine === "dot-fill");
    return dots.length ? dots[dots.length - 1].id : null;
  }

  function fillDotsShape(shape) {
    return runDotsStep(async () => {
      const id = await postDotFill(shape);
      dotsHistoryRef.current = { done: [...dotsHistoryRef.current.done, { id, shape }], undone: [] };
      setDotsDoneCount(dotsHistoryRef.current.done.length);
      setDotsUndoneCount(0);
      setStatus("주변 도트로 채웠습니다. 왼쪽 마스크 미리보기에 반영됐습니다 (Ctrl+Z로 되돌리기).");
    });
  }

  function undoDotFill() {
    const last = dotsHistoryRef.current.done[dotsHistoryRef.current.done.length - 1];
    if (!last) { setStatus("되돌릴 주변 채우기가 없습니다."); return; }
    return runDotsStep(async () => {
      await api("/api/restore/patch/remove", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, patch_id: last.id }) });
      const { done, undone } = dotsHistoryRef.current;
      dotsHistoryRef.current = { done: done.slice(0, -1), undone: [...undone, last.shape] };
      setDotsDoneCount(dotsHistoryRef.current.done.length);
      setDotsUndoneCount(dotsHistoryRef.current.undone.length);
      setStatus("방금 채운 곳을 되돌렸습니다.");
    });
  }

  function redoDotFill() {
    const shape = dotsHistoryRef.current.undone[dotsHistoryRef.current.undone.length - 1];
    if (!shape) { setStatus("다시 실행할 주변 채우기가 없습니다."); return; }
    return runDotsStep(async () => {
      const id = await postDotFill(shape);
      const { done, undone } = dotsHistoryRef.current;
      dotsHistoryRef.current = { done: [...done, { id, shape }], undone: undone.slice(0, -1) };
      setDotsDoneCount(dotsHistoryRef.current.done.length);
      setDotsUndoneCount(dotsHistoryRef.current.undone.length);
      setStatus("주변 채우기를 다시 실행했습니다.");
    });
  }

  // 입력칸을 벗어나면 저장한다. 번역은 실행하지 않는다.
  // 화자·번역 메모를 바꾼 뒤 이 페이지만 OCR·번역을 다시 돌린다(OCR 탭의 Force Current와 같음).
  // 적어 둔 메모가 아직 저장 전이면 먼저 저장해 이번 번역에 들어가게 한다.
  async function retranslateSelectedPage() {
    if (!selected) return;
    if (!await confirmRetranslate(selected)) return;
    if (contextDraft != null) await saveRegionContext();
    await runFinalStream(selected.id, true);
  }

  // 영역이 바뀐 뒤에도 기존 번역을 그대로 쓴다. 알림만 끈다.
  async function keepStaleTranslation() {
    if (!selected) return;
    try {
      const result = await api("/api/ocr-stale/keep", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id }) });
      if (result.image) applyImageRecord(result.image);
      setStatus("기존 번역을 유지합니다.");
    } catch (err) {
      setStatus(`기존 번역 유지 실패: ${err.message}`);
    }
  }

  // 지우기 줄에서 AI 외의 방식을 고르면, 이 영역에 적용된 AI 지움을 먼저 해제한다(AI 패치가 위에 얹혀 있으면 다른 방식이 보이지 않는다).
  // 효과음 찾기(요청할 때만): CV가 못 잡는 그림 위 효과음의 대략적인 위치를 모델에게 묻고, 찾은 박스를 텍스트 기반 영역으로
  // 가이드에 추가한다. 변경사항 적용을 눌러야 영역이 만들어지고, 박스가 효과음 일부만 감싸면 영역 크기를 조절해 맞춘다.
  // 찾은 효과음 박스를 텍스트 기반 영역(U 도구와 같은 수동 영역)으로 가이드에 추가한다.
  function addSfxRegions(items) {
    const stamp = Date.now();
    setGuidanceTracked((value) => {
      const next = cloneJson(value || defaultGuidance(null));
      next.manual_regions = [
        ...(next.manual_regions || []),
        ...items.map((item, index) => ({ id: `manual_ubox_${stamp}_${index}`, type: "unboxed", unboxed_rect: item.rect, source_method: "manual_ubox_guide" })),
      ];
      return next;
    }, `효과음 ${items.length}개 추가`);
    const reads = items.map((item) => item.text).filter(Boolean).join(", ");
    setSfxApplyPrompt({ count: items.length, reads });
    setStatus(`효과음 ${items.length}개${reads ? `(${reads})` : ""}를 텍스트 기반 영역으로 추가했습니다. 변경사항 적용(${shortcutById("guidance.apply")})으로 반영하고, 박스가 작으면 크기를 조절하세요.`);
  }

  async function locateSfx() {
    if (!selected?.id || !sessionId) return;
    setGuidanceMenu(null);
    const modelLabel = ocrModels.find((model) => model.id === effectiveOcrModel)?.label || effectiveOcrModel || "기본 모델";
    if (!await askConfirm({ title: "효과음 찾기", message: `이 페이지 이미지를 ${modelLabel}에 보내 그림 위의 효과음 위치를 찾습니다(쪽당 1회 호출, 비용은 센트 미만). 찾은 위치는 텍스트 기반 영역으로 추가되며 변경사항 적용을 눌러야 반영됩니다. 박스가 효과음 일부만 감싸면 크기를 조절하세요.`, confirmLabel: "효과음 찾기" })) return;
    setStatus("효과음을 찾는 중…");
    startTaskProgress({
      kind: "sfx",
      title: `효과음 찾기 · ${selected.name || selected.id}`,
      subtitle: modelLabel.replace(/\s*\(.*\)$/, ""),
      stage: "locate",
      steps: [
        { id: "locate", label: "비전 모델로 효과음 위치 탐색 및 정밀 다듬기" },
        { id: "apply", label: "텍스트 기반 영역 후보 추가" },
      ],
      logs: ["페이지 이미지를 모델로 보냈습니다…"],
    });
    try {
      const result = await api("/api/sfx/locate", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, ocr_model: effectiveOcrModel || null }) });
      const items = result.items || [];
      if (!items.length) {
        setStatus("새로 찾은 효과음이 없습니다. 있다면 U 도구로 직접 지정하세요.");
        finishTaskProgress({ note: "새로 찾은 효과음이 없습니다. 필요하면 U 도구로 직접 지정하세요." });
        return;
      }
      pushTaskLog(`효과음 ${items.length}개 후보를 찾았습니다.`, "apply");
      addSfxRegions(items);
      finishTaskProgress({ note: `효과음 ${items.length}개 후보를 가이드에 추가했습니다. 변경사항 적용(${shortcutById("guidance.apply")})으로 반영하세요.` });
    } catch (err) {
      setStatus(`효과음 찾기 실패: ${err.message}`);
      finishTaskProgress({ error: `효과음 찾기 실패: ${err.message}` });
    }
  }

  async function chooseRegionErase(value) {
    if (value === "ai") {
      setAiEraseTarget("region");
      setAiEraseMode("erase");
      setAiEraseConfirmOpen(true);
      return;
    }
    if (regionAiPatch) {
      try {
        await api("/api/restore/patch/remove", { method: "POST", body: JSON.stringify({ session_id: sessionId, image_id: selected.id, patch_id: regionAiPatch.id }) });
        await reloadSelectedPage();
        setStatus(`R${regionId(selectedGuidanceRegion)}의 AI 지움을 해제했습니다.`);
      } catch (err) {
        setStatus(`AI 지움 해제 실패: ${err.message}`);
        return;
      }
    }
    if (!enginePending && value === autoEngine) return; // 이미 선택된 칸이면 고정을 새로 만들지 않는다
    setSelectedRegionEngine(value);
  }

  function guidanceHistoryItems() {
    return buildGuidanceHistoryItems(guidance, guidanceRegions);
  }

  function removeGuidanceHistoryItem(historyItem) {
    if (!historyItem) return false;
    const current = currentGuidanceRef.current || guidance || defaultGuidance(null);
    const next = stripGuidanceHistoryItem(current, historyItem);
    if (guidanceEquals(current, next)) return false;
    setGuidanceUndoStack((items) => [...items.slice(-29), { guidance: cloneJson(current), label: `${historyItem.label} 제거` }]);
    setGuidanceRedoStack([]);
    setGuidanceDirect(next, `${historyItem.label} 제거`);
    return true;
  }

  function clearUnsavedGuidance() {
    if (!selected) return;
    setGuidanceTracked(defaultGuidance({ ...selected, guidance: {} }), "가이드 전체 비우기");
    setSelectedTg(null); setSelectedGuidanceRegionId(null);
    setStatus("화면의 가이드를 모두 비웠습니다. 저장 결과는 변경사항 적용 시 변경되며, 적용 전에는 실행 취소로 되돌릴 수 있습니다.");
  }

  const guidanceHistory = guidanceHistoryItems();

  // 같은 프로젝트 안에서 가로 이미지를 나눈 결과를 화면에 반영한다.
  function splitSummary(result) {
    if (!result.split_pages) return result.skipped_worked?.length ? `분석·편집 흔적이 있는 ${result.skipped_worked.length}장은 나누지 않았습니다.` : "나눌 가로 이미지가 없습니다.";
    const parts = [`가로 이미지 ${result.split_pages}장을 ${result.created}쪽으로 나눴습니다`];
    if (result.center_kept) parts.push(`가운데 한 장만 남긴 이미지 ${result.center_kept}장 포함`);
    if (result.skipped_worked?.length) parts.push(`작업 흔적이 있는 ${result.skipped_worked.length}장은 건너뜀`);
    return `${parts.join(" · ")}.`;
  }

  async function adoptSplitResult(result) {
    setImages(result.images || []);
    setImageStatuses({});
    setStatus(splitSummary(result));
  }
  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const reviewSession = query.get("generation_review");
    if (!reviewSession) return;
    let cancelled = false;
    (async () => {
      try {
        const opened = await openRecentSession({ session_id: reviewSession });
        if (!cancelled && opened && query.get("image_id")) setSelectedId(query.get("image_id"));
      } catch (error) { if (!cancelled) setStatus(error.message); }
    })();
    return () => { cancelled = true; };
  }, []);
  const previewSessionId = new URLSearchParams(window.location.search).get("page_preview");
  const sourceLinksControl = (sessionId || previewSessionId) ? <SourceLinks key={sessionId || previewSessionId} sessionId={sessionId || previewSessionId} disabled={anyBusy} onChanged={() => refresh(sessionId || previewSessionId)} /> : null;
  // 가로 이미지 나누기는 분석 전에 한 번 쓰는 준비 단계라 시작 화면에서만 보여 준다.
  const pagePreparationControl = (sessionId || previewSessionId) ? <PagePreparation sessionId={sessionId || previewSessionId} disabled={anyBusy} onSplit={adoptSplitResult} onOverride={() => refresh(sessionId || previewSessionId)} autoOpen={Boolean(previewSessionId)} label="미리보기·페이지별 조정" className="link-button" /> : null;

  if (!workspaceStarted) {
    return <><StartScreen
      images={images} recentSessions={recentSessions} projectName={projectName}
      ocrModelLabel={(id) => {
        const model = ocrModels.find((item) => item.id === (id || ocrDefaultModel));
        const name = model?.label?.replace(/\s*\(.*\)$/, "") || id || ocrDefaultModel || "기본";
        return `${ROUTE_NAMES[model?.provider] || "OpenAI"} · ${name}${id ? "" : " (기본)"}`;
      }}
      recentLoadState={recentLoadState} loadRecentSessions={loadRecentSessions}
      recentSort={recentSort} changeRecentSort={changeRecentSort} recentHasMore={recentHasMore} recentLoadingMore={recentLoadingMore} loadMoreRecentSessions={loadMoreRecentSessions}
      importNameFocusRequest={importNameFocusRequest}
      pagePreparationControl={pagePreparationControl} sourceLinksControl={sourceLinksControl} pagePreviewMode={Boolean(previewSessionId)}
      onProjectNameChange={(value) => { projectNameDirtyRef.current = true; setProjectName(value); }}
      saveProjectName={saveProjectName} folderPath={folderPath} setFolderPath={setFolderPath}
      fileRef={fileRef} uploadFiles={uploadFiles} uploadFromInput={uploadFromInput} importPath={importPath}
      inputBusy={inputBusy} analyzeBusy={analyzeBusy} analyzeWorkers={analyzeWorkers} setAnalyzeWorkers={setAnalyzeWorkers}
      analysisPolicy={analysisPolicy} setAnalysisPolicy={setAnalysisPolicy} startRegionAnalysis={startRegionAnalysis}
      splitLandscape={splitLandscape} setSplitLandscape={changeSplitLandscape}
      removeLoadedImage={removeLoadedImage} openRecentSession={openRecentSession} openSessionForSetup={openSessionForSetup}
      recentMenuId={recentMenuId} setRecentMenuId={setRecentMenuId}
      renameRecentSession={renameRecentSession} deleteRecentSession={deleteRecentSession} finishSession={finishSession}
      projectRedraw={projectRedraw} openProjectRedraw={openProjectRedraw} startProjectRedraw={startProjectRedraw}
      closeProjectRedraw={() => setProjectRedraw((job) => job?.running ? { ...job, open: false } : null)}
      ocrModels={ocrModels} ocrModel={effectiveOcrModel} ocrDefaultModel={ocrDefaultModel} ocrKeyReady={ocrKeyReady}
      onOcrModelChange={changeOcrRoute}
      imageCatalog={imageCatalog} imageRoutes={imageRoutes} onImageRouteChange={changeImageRoute}
      fontScalePreset={fontScalePreset} onFontScalePresetChange={changeFontScalePreset} fontScaleBusy={fontScaleBusy}
      fontSet={fontSet} fontSets={fontSets} onFontSetChange={changeFontSet}
      themeMode={themeMode} onCycleTheme={cycleThemeMode}
      earlyProgress={earlyProgress} prefetchEnabled={prefetchEnabled}
      status={status} setStatus={setStatus} homeNotice={homeNotice} onDismissHomeNotice={() => setHomeNotice("")}
    /><DialogHost /></>;
  }

  const guidanceDocked = activeTab === "guidance" && inspectorDocked && wideViewport;
  const prefetchingName = prefetchingId ? (images.find((img) => img.id === prefetchingId)?.name || prefetchingId) : "";
  const serverRunningCount = Object.keys(serverRunning).length;
  const jobsActive = Boolean(serverRunningCount || ocrBusy || bgOcr.running || prefetchingId || genQueue.summary.active);
  const jobsChipLabel = bgOcr.running
    ? `번역 중 ${bgOcr.done}/${bgOcr.total}`
    : ocrBusy || serverRunningCount
      ? serverRunningCount ? `서버에서 처리 중 ${serverRunningCount}장` : "번역 실행 중"
      : genQueue.summary.active
        ? `AI 통번역 중 ${genQueue.summary.total - genQueue.summary.queued - genQueue.summary.running}/${genQueue.summary.total}`
        : ocrNeedsAttentionImages.length > 0
          ? `번역·작업 · 실패 ${ocrNeedsAttentionImages.length}`
          : ocrReadyImages.length > 0
            ? `번역·작업 · 대기 ${ocrReadyImages.length}`
            : prefetchingId
              ? "번역·작업 · 미리 분석"
              : "번역·작업";
  const jobsChipTone = jobsActive ? "running" : ocrNeedsAttentionImages.length > 0 ? "attention" : "";

  // AI 지우기가 영역마다 지우는 사각형(서버 region_erase_rect와 같은 우선순위)
  function aiEraseRegionRect(region) {
    return region?.unboxed_rect || region?.erase_rect || region?.bubble_rect || null;
  }

  const aiEraseNode = (
    <AiErasePanel
      sessionId={sessionId}
      page={selected?.detail_loaded ? selected : null}
      region={aiEraseTarget === "region" && selectedGuidanceRegion ? { id: regionId(selectedGuidanceRegion), rect: aiEraseRegionRect(selectedGuidanceRegion) } : null}
      pageRegions={guidanceRegions.map((item) => ({ id: regionId(item), rect: aiEraseRegionRect(item) })).filter((item) => item.id != null && item.rect)}
      disabled={anyBusy || selected?.processing_excluded}
      running={eraseJobs.items.some((item) => isActiveErase(item) && item.sid === sessionId && item.id === selected?.id)}
      patchesVersion={aiPatchesVersion}
      onStart={(request) => eraseJobs.start({ sid: sessionId, id: selected.id, name: selected.name || selected.id, request })}
      onRemoved={handleAiEraseRemoved}
      onPatches={setAiPatches}
      setStatus={setStatus}
      ocrModel={effectiveOcrModel}
      imageCatalog={imageCatalog}
      imageRoutes={imageRoutes}
      confirmOpen={aiEraseConfirmOpen}
      confirmMode={aiEraseTarget === "region" ? aiEraseMode : "erase"}
      onConfirmClose={() => setAiEraseConfirmOpen(false)}
    />
  );

  function openSfxRedraw() {
    setAiEraseTarget("region");
    setAiEraseMode("redraw");
    setAiEraseConfirmOpen(true);
    setGuidanceMenu(null);
  }

  function openPageErase() {
    setAiEraseTarget("page");
    setAiEraseConfirmOpen(true);
    setGuidanceMenu(null);
  }

  // 아무것도 고르지 않았을 때의 선택 정보 칸: 영역과 무관하게 쪽에서 바로 할 수 있는 AI 작업을 보여 준다.
  const pageAiDisabled = !selected?.detail_loaded || anyBusy || selected?.processing_excluded;
  const guidanceEmptyBody = (
    <div className="inspector">
      <p className="hint docked-empty-hint">캔버스에서 영역(R)이나 글자 묶음(TG)을 클릭하면 대사 지우기·효과음·원문·화자·번역 메모가 여기에 표시됩니다.</p>
      {selected ? <div className="inspector-row">
        <span className="inspector-label">이 쪽에서 할 수 있는 작업</span>
        <button type="button" className="inspector-wide-button" disabled={pageAiDisabled} onClick={() => translatePageWithImageModel()}>AI로 통번역{TOKEN_TAG}</button>
        <small className="hint">쪽 전체를 한국어로 다시 그려 최종 출력으로 씁니다.</small>
        <button type="button" className="inspector-wide-button" disabled={pageAiDisabled} onClick={openSfxRedraw}>{pageAiTranslated ? "일부만 다시 그리기" : "효과음 다시 그리기"}{TOKEN_TAG}</button>
        <small className="hint">{pageAiTranslated ? "통번역 이미지에서 고칠 곳만 감싸 한국어를 적으면 그곳만 바뀝니다." : "효과음을 드래그해 지정하고, 자리마다 그릴 한국어를 적습니다."}</small>
        <button type="button" className="inspector-wide-button" disabled={pageAiDisabled} onClick={openPageErase}>AI로 쪽 전체 지우기{TOKEN_TAG}</button>
        <small className="hint">대사와 효과음을 지운 배경을 만듭니다. 지울 범위는 다음 창에서 고릅니다.</small>
      </div> : null}
    </div>
  );

  const guidanceInspectorBody = (selectedGuidanceRegion || selectedTg != null) ? (
    <div className="inspector">
      {selectedIsTextBased ? <div className="inspector-row">
        <span className="inspector-label">대사 지우기</span>
        <div className="segmented erase-local-seg" role="radiogroup" aria-label="대사 지우기 방식">
          {ERASE_OPTIONS.filter((opt) => opt.value !== "ai").map(({ value, label, hint }) => {
            const active = !regionAiPatch && effectiveEngine === value;
            return (
              <button key={label} role="radio" aria-checked={active} className={active ? "active" : ""} disabled={anyBusy} onClick={() => chooseRegionErase(value)}
                title={hint}>{label}</button>
            );
          })}
        </div>
        <button
          type="button"
          className={`inspector-wide-button${regionAiPatch && regionAiPatch.mode !== "redraw" ? " active" : ""}`}
          disabled={anyBusy}
          onClick={() => chooseRegionErase("ai")}
          title={ERASE_OPTIONS.find((opt) => opt.value === "ai")?.hint}
        >
          AI로 이 영역 지우기{TOKEN_TAG}
        </button>
        {regionAiPatch ? <small className="inspector-pending">{regionAiPatch.mode === "redraw" ? `AI로 효과음을 다시 그림${regionAiPatch.redraw_text ? ` 「${regionAiPatch.redraw_text}」` : ""}` : "AI로 지운 배경"} 적용됨 · 다른 방식을 고르면 해제됩니다</small>
          : enginePending !== engineSaved ? <small className="inspector-pending">변경사항 적용 시 반영</small> : null}
      </div> : null}
      {selectedGuidanceRegion ? <div className="inspector-row">
        <span className="inspector-label">효과음 다시 그리기</span>
        <button type="button" className={`inspector-wide-button${regionAiPatch?.mode === "redraw" ? " active" : ""}`} disabled={anyBusy || selected?.processing_excluded}
          onClick={openSfxRedraw}
          title="그림 위 일본어 효과음을 같은 화풍의 한국어로 다시 그립니다. 확인 창에서 의성어(대응표·모델 제안)와 배치를 고른 뒤 실행합니다.">AI로 한국어 다시 그리기{TOKEN_TAG}</button>
        <small className="inspector-note">번역 글자 상자 대신 선택한 영역의 효과음을 그림 위에 직접 한국어로 다시 그립니다. 확인 창에서 의성어·배치를 고릅니다.</small>
      </div> : null}
      <div className="inspector-row">
        <span className="inspector-label">원문 <small>CV</small></span>
        <textarea aria-label="선택 영역 CV 텍스트" readOnly value={selectedCvText} placeholder="연결된 CV 텍스트가 없습니다." rows={3} />
      </div>
      {selectedGuidanceRegion ? <div className="inspector-row">
        <span className="inspector-label">화자 <strong>{speakerLabels[regionId(selectedGuidanceRegion)] || "미지정"}</strong></span>
        {speakerCharacters.length ? <div className="speaker-keys">
          {speakerCharacters.map((row, index) => (
            <button key={row.id} onClick={() => assignSpeaker(index + 1)} title={row.speech || row.personality || ""}>
              <kbd>{index + 1}</kbd>{row.name}{row.protagonist ? " ★" : ""}
            </button>
          ))}
          {allSpeakerCharacters.length > 0 ? <button onClick={() => assignSpeaker(9)}><kbd>9</kbd>기타{allSpeakerCharacters.length > 8 ? ` (${allSpeakerCharacters.length - 8})` : ""}…</button> : null}
          <button onClick={() => assignSpeaker("narration")}><kbd>N</kbd>내레이션</button>
          <button onClick={() => assignSpeaker(0)}><kbd>0</kbd>해제</button>
        </div> : <p className="hint">상단 작품 메모에 인물을 추가하면 숫자키로 화자를 지정할 수 있습니다.</p>}
      </div> : <p className="hint">TG만 선택했습니다. 화자는 R(처리 영역)을 선택해 지정합니다. 같은 곳을 한 번 더 클릭하면 R이 선택됩니다.</p>}
      {selectedGuidanceRegion ? <div className="inspector-row">
        <label className="inspector-label" htmlFor="region-context-input">번역 메모 <small>이 영역 번역에만 · 선택</small></label>
        <textarea id="region-context-input" rows={2} maxLength={500} value={regionContextValue}
          placeholder="예: 비꼬는 말투 / 앞 칸 대사에 대한 대답 / 효과음이라 짧게"
          onChange={(event) => setContextDraft(event.target.value)}
          onBlur={() => {
            // Esc는 입력을 버린다. blur가 저장으로 이어지지 않게 표시를 보고 건너뛴다.
            if (contextCancelRef.current) { contextCancelRef.current = false; setContextDraft(null); } else saveRegionContext();
          }}
          onKeyDown={(event) => { if (event.key === "Escape") { contextCancelRef.current = true; event.currentTarget.blur(); } }} />
        <small className="inspector-note">{contextDraft != null && contextDraft.trim() !== savedRegionContext ? "칸을 벗어나면 저장" : savedRegionContext ? "저장됨 · 다음 번역 때 반영" : "작품 메모·화자와 함께 번역 가이드로 들어갑니다"}</small>
      </div> : null}
      <div className="inspector-actions">
        <button onClick={() => editorCanvasRef.current?.excludeSelection()} disabled={anyBusy} title={`선택한 ${selectedGuidanceRegion ? "R" : "TG"}을 처리에서 제외 (${shortcutById("guidance.tg.delete")})`}>{selectedGuidanceRegion ? "이 영역 제외" : "이 TG 제외"} <kbd>{shortcutById("guidance.tg.delete")}</kbd></button>
      </div>
    </div>
  ) : null;

  return (
    <div className={`app workspace-mode ${toolsOpen ? "" : "tools-collapsed"} ${activeTab === "overlay" ? "overlay-mode" : ""} ${deskOverlay ? "overlay-desk" : ""} ${focusLayout ? "overlay-focus" : ""} ${activeTab === "export" ? "export-mode" : ""} ${activeTab === "guidance" ? "guidance-mode" : ""} ${guidanceDocked ? "guidance-docked" : ""}`}>
      <header className="workspace-global-topbar">
        <div className="workspace-brand-group">
          <button className="workspace-brand" type="button" onClick={returnToStartPage} title="홈으로 돌아가기">Comic Translator</button>
          <ServerStatus onRestarted={reloadAfterServerRestart} />
        </div>
        <div className="project-identity">
        <input
          className="project-name-input"
          value={projectName}
          onChange={(event) => {
            projectNameDirtyRef.current = true;
            setProjectName(event.target.value);
          }}
          onBlur={() => { if (projectNameDirtyRef.current) saveProjectName().catch((err) => setStatus(`프로젝트 이름 저장 실패: ${err.message || err}`)); }}
          onKeyDown={(event) => {
            if (event.key === "Enter") event.currentTarget.blur();
          }}
          aria-label="프로젝트 이름"
          title={projectName || "프로젝트 이름"}
          placeholder="이름 없는 프로젝트"
        />
        <GlossaryPanel sessionId={sessionId} projectName={projectName} ocrBusy={ocrBusy} analysisReady={images.some((image) => image.has_analysis)} onMemoChange={setWorkMemo} />
        </div>
        <div className="topbar-mode-cluster">
          <nav className="workflow-tabs top-workflow-tabs">
            {WORKFLOW_TABS.map(([id, label]) => (
              <button key={id} className={activeTab === id ? "active" : ""} onClick={() => setActiveTab(id)} title={`${label} (${shortcutById(`tab.${id}`)})`}>
                {label}
              </button>
            ))}
          </nav>
          {/* 작업 칩 묶음. 모델 선택은 이 드로어 안에서 한다 */}
          <div className="topbar-jobs">
          <button
            type="button"
            className={`jobs-drawer-trigger ${jobsChipTone}${jobsDrawerOpen ? " active" : ""}`}
            onClick={() => setJobsDrawerOpen((open) => !open)}
            aria-expanded={jobsDrawerOpen}
            title={`번역·작업 드로어 열기/닫기 (${shortcutById("drawer.jobs")}) · 현재 모델: ${ROUTE_NAMES[ocrProvider] || "OpenAI"} ${(ocrModels.find((model) => model.id === effectiveOcrModel)?.label || effectiveOcrModel || "기본").replace(/\s*\(.*\)$/, "")}`}
          >
            <i className="jobs-dot" aria-hidden="true" />
            <span>{jobsChipLabel}</span>
          </button>
          <button type="button" className="jobs-drawer-trigger" onClick={() => setProjectSettingsOpen(true)} aria-haspopup="dialog" title="이 프로젝트의 작업별 AI 모델과 경로를 보고 바꿉니다">AI 설정</button>
          <button type="button" className="jobs-drawer-trigger" onClick={() => finishSession(sessionId, projectName || "이 프로젝트")} disabled={!sessionId || anyBusy || Boolean(renumberBlockedReason)}
            title="검토를 마친 프로젝트에서 AI 작업의 비교·요청 이미지와 미리보기를 지워 용량을 줄입니다. 지우기 전에 줄어들 용량을 보여 줍니다">작업 완료</button>
          {taskProgress?.running && !taskModalOpen ? (
            <button
              type="button"
              className="task-reopen-pill"
              onClick={() => setTaskModalOpen(true)}
              title="백그라운드에서 진행 중인 작업의 진행 팝업을 다시 엽니다"
            >진행 보기</button>
          ) : null}
          </div>
        </div>
        <div className={`file-navigator top-file-nav${selected?.processing_excluded ? " has-excluded-pill" : ""}`}>
          {selected?.processing_excluded ? (
            <button
              type="button"
              className="page-excluded-pill"
              disabled={anyBusy}
              onClick={togglePageProcessing}
              title="이 페이지는 처리 제외 상태(원본 그대로 출력)입니다. 클릭하면 처리 대상으로 복원합니다."
            >제외됨</button>
          ) : null}
          <button className="nav-step-btn" onClick={() => selectImageByIndex(currentIndex - 1)} disabled={currentIndex <= 0} title="이전 페이지 (← / PgUp)">‹</button>
          <PageJump key={selected?.id || "none"} current={currentIndex + 1} total={images.length} disabled={!images.length} onGo={(number) => selectImageByIndex(number - 1)} />
          <button className="nav-step-btn" onClick={() => selectImageByIndex(currentIndex + 1)} disabled={currentIndex < 0 || currentIndex >= images.length - 1} title="다음 페이지 (→ / PgDn)">›</button>
          <button
            type="button"
            className={`filmstrip-toggle-btn${filmstripOpen ? " active" : ""}${filmstripAttentionCount ? " has-badge" : ""}`}
            onClick={toggleFilmstrip}
            aria-expanded={filmstripOpen}
            disabled={!images.length}
            title={filmstripOpen ? "썸네일 페이지 목록 접기" : "썸네일 페이지 목록·상태 배지 열기"}
          >
            목록{filmstripAttentionCount ? <em className="filmstrip-toggle-dot">{filmstripAttentionCount}</em> : null}
          </button>
          <button
            type="button"
            className={`manual-review-btn${selected && manualReviewedIds.has(selected.id) ? " active" : ""}`}
            disabled={!selected || selected.processing_excluded}
            aria-pressed={Boolean(selected && manualReviewedIds.has(selected.id))}
            onClick={() => {
              if (!selected) return;
              const done = toggleManualReviewed(selected.id);
              setStatus(done ? `${selected.name || selected.id} 수동 검토 완료로 표시했습니다.` : `${selected.name || selected.id} 수동 검토 완료 표시를 해제했습니다.`);
            }}
            title={`이 페이지의 수동 검토 완료를 기록합니다 (현재 ${manualReviewedIds.size}/${images.length}장 검토 완료)`}
          >
            {selected && manualReviewedIds.has(selected.id) ? "✓" : "검토"}
          </button>
          <button className="shortcut-help-button nav-step-btn" type="button" onClick={() => setHelpOpen((open) => !open)} title={`단축키 도움말 (${shortcutById("help.toggle")})`}>?</button>
          {/* 원본 연결은 원본을 못 찾을 때만 경고로 띄운다. 평소 진입점은 영역 분석 ⋯ 메뉴 */}
          {sessionId ? <SourceLinks key={sessionId} sessionId={sessionId} disabled={anyBusy} onChanged={() => refresh(sessionId)} onlyWhenMissing /> : null}
        </div>
      </header>

      <main className="workspace">
        {errorBanner ? (
          <div className="workspace-error-banner" role="alert">
            <span className="workspace-error-icon" aria-hidden="true">!</span>
            <span className="workspace-error-text">{errorBanner.message}</span>
            <button type="button" className="icon-button" onClick={() => setErrorBanner(null)} aria-label="오류 알림 닫기" title="닫기">×</button>
          </div>
        ) : null}
        {filmstripOpen && images.length ? (
          <PageFilmstrip
            images={images}
            selectedId={selected?.id || ""}
            ocrStateForImage={ocrStateForImage}
            askPageIds={askPageIds}
            manualReviewedIds={manualReviewedIds}
            onSelect={(img) => selectImage(img)}
            onClose={toggleFilmstrip}
          />
        ) : null}
        {activeTab === "guidance" ? (
        <div className="guidance-workspace">
          <div className={`viewer-grid guidance-grid${secondaryPanes.compare === false ? " secondary-collapsed" : ""}`}>
            <section className="preview-card guidance-preview-card">
              <div className="card-head">
                <span>비교 미리보기</span>
                <div className="preview-tabs">
                  {guidanceCompareTabs.map(([id, label, url]) => (
                    <button key={id} className={effectiveGuidanceCompareMode === id ? "active" : ""} onClick={() => setGuidanceCompareMode(id)} disabled={!url} title={GUIDANCE_COMPARE_KEYS[id] ? `단축키 ${GUIDANCE_COMPARE_KEYS[id]} (선택한 영역·TG가 없을 때)` : undefined}>
                      {label}
                    </button>
                  ))}
                </div>
              </div>
              {pageAiTranslated ? <div className="ai-translated-strip" role="status">
                <span><strong>AI 통번역 결과 적용됨</strong> · 최종 출력으로 저장되어 있습니다{selected?.export_recovery?.model ? ` (${selected.export_recovery.model})` : ""}.</span>
                <span className="ai-translated-actions">
                  {effectiveGuidanceCompareMode !== "final" ? <button type="button" onClick={() => setGuidanceCompareMode("final")}>최종 출력 보기</button> : null}
                  <button type="button" className="primary" onClick={editFromTranslatedImage} disabled={anyBusy || generationActionBusy} title="이미지 속 한글 대사를 다시 읽어 편집할 수 있는 글자로 바꿉니다. 이미지 생성은 하지 않습니다.">편집으로 전환</button>
                  <button type="button" onClick={openSfxRedraw} disabled={pageAiDisabled} title="덜 번역된 효과음처럼 고칠 곳을 감싸면, 통번역 이미지에서 그곳만 다시 그립니다. 나머지는 그대로 둡니다.">일부만 다시 그리기</button>
                  <button type="button" onClick={revertAiTranslatedFinal} disabled={anyBusy || generationActionBusy} title="AI 결과는 보관하고, 최종 출력을 글자 입히기 결과로 다시 렌더합니다. 번역이 없는 페이지는 최종 출력을 비웁니다.">되돌리기(글자 입히기 결과로)</button>
                </span>
              </div> : null}
              {selected?.rebased_from_translation && !pageAiTranslated ? <div className="compare-variant-strip">
                <span>통번역 이미지를 바탕으로 편집 중</span>
                <span className="compare-variant-actions"><button type="button" onClick={undoTranslatedImageEdit} disabled={anyBusy || generationActionBusy}>통번역 결과로 되돌리기</button></span>
              </div> : null}
              {shownEraseReview ? <div className="compare-variant-strip ai-erase-review" role="status">
                <span><strong>{shownEraseReview.target === "final" ? "다시 그리기 완료" : "AI 지움 완료"}</strong> · {[shownEraseReview.label, shownEraseReview.usage].filter(Boolean).join(" · ")} · {shownEraseReview.note}</span>
                {shownEraseReview.target === "final" ? (effectiveGuidanceCompareMode === "final" ? null : <button type="button" onClick={() => setGuidanceCompareMode("final")}>결과 보기</button>) : effectiveGuidanceCompareMode === "masked" ? <div className="compare-variant-toggle" role="group" aria-label="AI 지움 전후 비교">
                  <button type="button" className={showsEraseBefore ? "active" : ""} onClick={() => setAiEraseReview((current) => current && ({ ...current, before: true }))}>기본 지우기</button>
                  <button type="button" className={!showsEraseBefore ? "active" : ""} onClick={() => setAiEraseReview((current) => current && ({ ...current, before: false }))}>AI 결과</button>
                </div> : <button type="button" onClick={() => setGuidanceCompareMode("masked")}>결과 보기</button>}
                <span className="compare-variant-actions">
                  <button type="button" onClick={() => setAiEraseConfirmOpen(true)} disabled={anyBusy} title="같은 작업 창을 다시 엽니다. 새 결과가 나오면 지금 결과를 대신합니다.">다시 시도</button>
                  <button type="button" onClick={undoReviewedAiErase} disabled={anyBusy}>되돌리기</button>
                  <button type="button" className="primary" onClick={() => setAiEraseReview(null)}>확인</button>
                </span>
              </div> : null}
              {!shownEraseReview && effectiveGuidanceCompareMode === "masked" && aiPatches.length ? <div className="compare-variant-strip">
                <span>AI 지움 {aiPatches.length}건 적용됨</span>
                <label className="compare-variant-check"><input type="checkbox" checked={showAiEraseMarks} onChange={(event) => { setShowAiEraseMarks(event.target.checked); writeStored("ct.aiEraseMarks", event.target.checked); }} />AI로 지운 곳 경계 표시</label>
              </div> : null}
              {effectiveGuidanceCompareMode === "final" && generatedCandidateUrl ? <div className="compare-variant-strip">
                <div className="compare-variant-toggle" role="group" aria-label="최종 출력 비교 대상">
                  <button type="button" className={!finalShowsCandidate ? "active" : ""} onClick={() => setCompareVariant((current) => ({ ...current, final: "current" }))} disabled={!finalCurrentUrl}>지금 최종</button>
                  <button type="button" className={finalShowsCandidate ? "active candidate" : "candidate"} onClick={() => setCompareVariant((current) => ({ ...current, final: "candidate" }))}>생성 후보{reviewGeneratedCandidates.length > 1 ? ` (${reviewGeneratedCandidates.length}개 중 최근)` : ""}</button>
                </div>
                {finalShowsCandidate ? <span className="compare-variant-actions">
                  {latestGeneratedCandidate?.stale ? <small title="입력·번역·작품 메모가 바뀐 뒤 만든 후보입니다.">재검토 필요</small> : null}
                  <button type="button" className="primary" onClick={() => applyGeneratedCandidate(latestGeneratedCandidate)} disabled={anyBusy || generationActionBusy}>이걸로 적용</button>
                  <button type="button" onClick={() => discardGeneratedCandidate(latestGeneratedCandidate)} disabled={anyBusy || generationActionBusy} title="후보를 목록에서 뺍니다. 파일은 지우지 않고 보관합니다.">버리기</button>
                </span> : <small>후보는 아직 최종 출력에 반영되지 않았습니다.</small>}
              </div> : null}
              {!selected?.processing_excluded && selected?.ocr_stale ? <div className="generation-preview-notice" role="status">
                <span>번역한 뒤 영역이 바뀌어 기존 번역이 지금 영역과 맞지 않을 수 있습니다.</span>
                <button type="button" onClick={retranslateSelectedPage} disabled={anyBusy}>현재 영역으로 다시 번역</button>
                <button type="button" onClick={keepStaleTranslation} disabled={anyBusy}>기존 번역 유지</button>
              </div> : null}
              {!selected?.processing_excluded && latestGeneratedCandidate ? <div className="generation-result-strip">
                <span title={latestGeneratedCandidate.stale ? "입력·번역·작품 메모 변경으로 재검토가 필요합니다. 등록 결과는 보존됩니다." : "등록된 생성 결과입니다."}><strong>생성 결과 {reviewGeneratedCandidates.length}개</strong> · 출력 미반영{latestGeneratedCandidate.stale ? " · 재검토 필요" : ""}</span>
                {generationRecommended ? <details><summary>기존 방식으로 전환</summary><div>
                  <p>기존 CV는 재사용하며, 없으면 유료 CV 호출이 발생할 수 있습니다. 생성 결과와 원본은 보존합니다. 번역·이미지 생성은 실행하지 않습니다.</p>
                  <button type="button" onClick={switchToStandardAnalysis} onKeyDown={preventPlainAnalysisEnter} disabled={anyBusy || !selected?.detail_loaded}>기존 방식으로 처리 · CV/자동 분석</button>
                </div></details> : <span>기존 방식으로 처리 중</span>}
              </div> : !selected?.processing_excluded && (generationRecommended || selected?.analysis_route === "standard") ? <div className="generation-preview-notice" role="status">
                <strong>{generationRecommended ? "이미지 생성 권장 페이지" : "기존 방식으로 처리하는 페이지"}</strong>
                <p>{generationRecommended ? "현재 페이지는 자동 분석을 시작하지 않습니다. 생성 결과를 등록하거나 기존 CV·영역 분석 방식으로 전환할 수 있습니다." : "CV → TG → 처리 영역 분석을 사용합니다. 원본은 그대로 보관합니다."}</p>
                <p>등록된 생성 결과가 없습니다. 원본을 표시합니다.</p>
                {generationRecommended ? <><button type="button" className="primary" onClick={switchToStandardAnalysis} onKeyDown={preventPlainAnalysisEnter} disabled={anyBusy || !selected?.detail_loaded}>기존 방식으로 처리 · CV/자동 분석</button><small>기존 CV 결과가 있으면 재사용합니다. 없으면 유료 CV 호출이 발생할 수 있습니다. 번역·이미지 생성은 실행하지 않습니다.</small></> : null}
              </div> : null}
              <ImagePreview
                src={guidanceCompareUrl}
                marks={aiEraseMarks}
                selectedMarkId={selectedDrawingId}
                onMarkSelect={(mark) => selectDrawing(mark.id)}
                restoreSrc={effectiveGuidanceCompareMode === "masked" && !pageExcluded ? selected?.input_url : null}
                restoreShapes={pendingDeletedShapes}
                layerBaseSrc={effectiveGuidanceCompareMode === "masked" && !pageExcluded ? selected?.input_url : null}
                layerOverlaySrc={effectiveGuidanceCompareMode === "masked" && !pageExcluded ? selected?.cleaning_layer_url : null}
                syncView={editorViewState}
                compareBeforeSrc={effectiveGuidanceCompareMode !== "source" && effectiveGuidanceCompareMode !== "sheet" ? selected?.input_url : null}
              />
            </section>

            <section className="viewer-card guidance-editor-card">
              <div className="card-head editor-head">
                <div className="editor-title">
                  <button type="button" className={`secondary-pane-toggle${secondaryPanes.compare !== false ? " active" : ""}`} onClick={() => toggleSecondaryPane("compare")} aria-pressed={secondaryPanes.compare !== false}
                    title={secondaryPanes.compare === false ? "왼쪽 비교 미리보기(마스크·원본·최종·OCR 시트)를 나란히 펼칩니다" : "비교 미리보기를 접고 단일 대형 캔버스로 봅니다"}>나란히 비교</button>
                  {selectedGuidanceRegionId != null ? <strong className="editor-selection-pill">R{selectedGuidanceRegionId}</strong>
                    : selectedTg != null ? <strong className="editor-selection-pill">TG{selectedTg}</strong> : null}
                  {wideViewport && !guidanceDocked ? (
                    <button type="button" className="dock-restore-btn" onClick={toggleInspectorDocked} title="접어 둔 우측 속성·레이어 패널을 다시 고정합니다">우측 패널 고정</button>
                  ) : null}
                </div>
                <div className="guidance-topbar" ref={guidanceMenuRef}>
                  <ImageGenerationPanel key={`${sessionId}:${selected?.id}`} sessionId={sessionId} image={selected} onStatus={setGenerationStatus} />
                  {selected?.processing_excluded || guidanceDirty || (selected?.has_analysis && selected?.ocr_region_count === 0) ? (
                    <span className={`guidance-change-state ${guidanceDirty ? "dirty" : ""}`} role="status">
                      {selected?.processing_excluded ? "처리 제외 · 원본 출력" : guidanceDirty ? "미적용 변경" : "처리 대상 없음"}
                    </span>
                  ) : null}
                  <div className="topbar-popover-wrap">
                    <span className="guidance-undo-group" role="group" aria-label="실행 취소·다시 실행·작업 내역">
                      <button type="button" className="icon-button" onClick={undoGuidance} disabled={anyBusy || (!guidanceUndoStack.length && drawingUndoRef.current.at(-1)?.imageId !== selected?.id && (guidanceDirty || autoDeleteUndoRef.current?.imageId !== selected?.id))} aria-label="실행 취소" title={`실행 취소 (${shortcutById("edit.undo")})`}>↶</button>
                      <button type="button" className="icon-button" onClick={redoGuidance} disabled={anyBusy || !guidanceRedoStack.length} aria-label="다시 실행" title={`다시 실행 (${shortcutById("edit.redo")})`}>↷</button>
                      <button
                        type="button"
                        className={`icon-button history-drop-btn${guidanceMenu === "history" ? " active" : ""}`}
                        onClick={() => setGuidanceMenu(guidanceMenu === "history" ? null : "history")}
                        aria-expanded={guidanceMenu === "history"}
                        aria-label="작업 내역 펼치기"
                        title="편집 작업 내역·되돌리기 목록"
                      >
                        ▾{(guidanceUndoStack.length + guidanceHistory.length) > 0 ? <em>{guidanceUndoStack.length || guidanceHistory.length}</em> : null}
                      </button>
                    </span>
                    {guidanceMenu === "history" ? (
                      <div className="topbar-popover history-popover" role="dialog" aria-label="편집 작업 내역">
                        <div className="history-popover-head">
                          <strong>편집 작업 내역</strong>
                          <span>실행 취소 {guidanceUndoStack.length} · 가이드 {guidanceHistory.length}</span>
                        </div>
                        {guidanceRedoStack.length ? (
                          <div className="history-popover-section">
                            <div className="history-sub-label">다시 실행 가능</div>
                            {guidanceRedoStack.map((item, idx) => (
                              <button key={`redo-${idx}`} type="button" className="history-step-row redo" onClick={() => { jumpGuidanceRedo(idx); setGuidanceMenu(null); }}>
                                <span>↷ {item.label}</span>
                                <em>다시 실행</em>
                              </button>
                            ))}
                          </div>
                        ) : null}
                        {guidanceUndoStack.length ? (
                          <div className="history-popover-section">
                            <div className="history-sub-label">방금 한 편집 (클릭 시 이전 상태로 복원)</div>
                            {guidanceUndoStack.slice().reverse().map((item, revIdx) => {
                              const realIdx = guidanceUndoStack.length - 1 - revIdx;
                              return (
                                <button key={`undo-${realIdx}`} type="button" className="history-step-row" onClick={() => { jumpGuidanceUndo(realIdx); setGuidanceMenu(null); }}>
                                  <span>{realIdx + 1}. {item.label}</span>
                                  <em>되돌리기</em>
                                </button>
                              );
                            })}
                          </div>
                        ) : null}
                        <div className="history-popover-section">
                          <div className="history-sub-label">현재 페이지 가이드 ({guidanceHistory.length}건 · 클릭 시 제거)</div>
                          {guidanceHistory.length ? (
                            <div className="history-list side-history-list">
                              {guidanceHistory.slice().reverse().map((item) => (
                                <div key={item.key} className="history-row-wrap">
                                  <button className="history-row" title={`${item.detail || item.label} 제거`} onClick={() => removeGuidanceHistoryItem(item)}>
                                    <span>{item.label}</span>
                                    {item.detail ? <em>{item.detail}</em> : null}
                                  </button>
                                  {item.isTextBased ? (
                                    <button
                                      className={`history-engine-toggle${item.forcedLama ? " active" : ""}`}
                                      title={item.forcedLama ? "LaMa 강제 해제 (배경에 따라 자동 선택)" : "이 텍스트 기반 영역을 LaMa로 지우기"}
                                      onClick={() => toggleTextBasedForcedLama(item)}
                                    >
                                      LaMa
                                    </button>
                                  ) : null}
                                </div>
                              ))}
                            </div>
                          ) : (
                            <div className="history-empty side-history-empty">아직 추가한 가이드가 없습니다.</div>
                          )}
                        </div>
                      </div>
                    ) : null}
                  </div>
                  <button className={`primary guidance-apply${guidanceDirty ? " is-dirty" : ""}`} onClick={applyGuidance} onKeyDown={preventPlainAnalysisEnter} disabled={anyBusy || !selected?.detail_loaded || selected.processing_excluded} title="그어 둔 가이드로 마스크·OCR 영역을 다시 계산합니다. Cloud Vision·번역은 실행하지 않습니다.">변경사항 적용 <kbd>{shortcutById("guidance.apply")}</kbd></button>
                  <button
                    type="button"
                    className={selected?.wide_spread_candidate ? "page-layout-btn highlight" : "page-layout-btn"}
                    disabled={!selected || anyBusy}
                    onClick={() => { setGuidanceMenu(null); setCropModalOpen(true); }}
                    title="현재 페이지의 좌우·상하 여백을 자르거나, 가로 펼침을 오른쪽→왼쪽 두 쪽으로 나눕니다."
                  >여백·쪽 분할</button>
                  <div className="topbar-popover-wrap">
                    <button
                      type="button"
                      className={`ai-tools-trigger${guidanceMenu === "ai" ? " active" : ""}`}
                      onClick={() => setGuidanceMenu(guidanceMenu === "ai" ? null : "ai")}
                      aria-expanded={guidanceMenu === "ai"}
                      title="이 페이지에서 실행하는 유료 AI 도구(번역·효과음 찾기·AI 지우기·통번역)"
                    >AI 도구 ▾</button>
                    {guidanceMenu === "ai" ? <div className="topbar-popover ai-tools-popover" role="dialog" aria-label="AI 도구">
                      <p className="hint">이 페이지에 모델 호출(토큰 비용)을 실행합니다.</p>
                      <button
                        type="button"
                        onClick={() => { setGuidanceMenu(null); retranslateSelectedPage(); }}
                        disabled={anyBusy || ocrBusy || guidanceDirty || !selected?.indexed_sheet_url || selected.processing_excluded}
                        title={guidanceDirty ? "변경사항 적용을 먼저 하세요" : "이 페이지만 OCR·번역을 다시 실행합니다. 화자·번역 메모가 반영됩니다. LLM 비용이 발생합니다."}
                      >
                        <span>{selected?.has_integrated_json || selected?.final_url ? "이 페이지 다시 번역" : "이 페이지 번역"}{guidanceDirty ? " (적용 필요)" : ""}</span>
                        {TOKEN_TAG}
                      </button>
                      <button
                        type="button"
                        disabled={!selected?.detail_loaded || anyBusy || selected?.processing_excluded}
                        onClick={locateSfx}
                        title={selected?.processing_excluded ? "처리 대상으로 복원한 뒤 쓸 수 있습니다" : "Cloud Vision이 못 잡는 그림 위 효과음의 위치를 모델에게 물어 텍스트 기반 영역으로 추가합니다. 요청할 때만 실행되며 쪽당 1회 호출됩니다."}
                      >
                        <span>효과음 찾기</span>
                        {TOKEN_TAG}
                      </button>
                      <button
                        type="button"
                        disabled={!selected?.detail_loaded || anyBusy || selected?.processing_excluded}
                        onClick={openSfxRedraw}
                        title="그림 위 일본어 효과음을 같은 화풍의 한국어로 다시 그립니다. 쪽 위에서 효과음을 드래그해 지정하고, 자리마다 그릴 한국어를 적습니다."
                      >
                        <span>효과음 다시 그리기</span>
                        {TOKEN_TAG}
                      </button>
                      <button
                        type="button"
                        disabled={!selected?.detail_loaded || anyBusy || selected?.processing_excluded}
                        onClick={openPageErase}
                        title={selected?.processing_excluded ? "처리 대상으로 복원한 뒤 쓸 수 있습니다" : "이미지 모델로 이 페이지의 글자를 지웁니다. 대화 영역만 지울지 쪽 전체 글자를 지울지 확인 창에서 고릅니다. 비용이 발생합니다."}
                      >
                        <span>AI로 쪽 전체 지우기</span>
                        {TOKEN_TAG}
                      </button>
                      <button
                        type="button"
                        disabled={!selected || anyBusy || selected.processing_excluded}
                        onClick={() => { setGuidanceMenu(null); translatePageWithImageModel(); }}
                        title={selected?.processing_excluded ? "처리 대상으로 복원한 뒤 쓸 수 있습니다" : "이미지 생성 모델로 이 페이지 전체를 한국어로 다시 그려 최종 출력으로 씁니다. 이미지 생성 비용이 발생합니다."}
                      >
                        <span>AI로 통번역</span>
                        {TOKEN_TAG}
                      </button>
                    </div> : null}
                  </div>
                  <div className="topbar-popover-wrap">
                    <button className={guidanceMenu === "more" ? "active" : ""} onClick={() => setGuidanceMenu(guidanceMenu === "more" ? null : "more")} aria-expanded={guidanceMenu === "more"} aria-label="더 보기" title="실행 취소·편집 기록 · 표시 설정 · 고급 편집">⋯{guidanceHistory.length ? <span className="more-count-dot" aria-hidden="true" /> : null}</button>
                    {guidanceMenu === "more" ? <div className="topbar-popover more-popover" role="dialog" aria-label="더 보기">
                      <div className="more-section-label">페이지 정책</div>
                      {/* 권당 한두 번 쓰는 페이지 지정. 상단 바 상시 버튼에서 옮겼다. 지정 상태는 쪽 이동 줄·상단 상태 문구로 보인다. */}
                      <div className="more-page-actions">
                        <button
                          type="button"
                          className={selected?.processing_excluded ? "page-excluded-control" : ""}
                          disabled={!selected || anyBusy}
                          onClick={() => { setGuidanceMenu(null); togglePageProcessing(); }}
                          title={selected?.processing_excluded ? "현재 페이지는 원본 그대로 출력합니다. 클릭하면 처리 대상으로 복원합니다." : "이 페이지를 영역 분석·OCR·번역에서 빼고 원본 그대로 출력합니다(그림만 있는 쪽, 판권 쪽 등)."}
                        >{selected?.processing_excluded ? "페이지 처리 제외 해제" : "이 페이지 처리 제외"}</button>
                        {selected?.analysis_route !== "cover" && selected?.analysis_skip_reason !== "cover_image_gen_redraw" ? <button
                          type="button"
                          disabled={!selected || anyBusy || selected?.processing_excluded || !selected?.detail_loaded}
                          onClick={() => { setGuidanceMenu(null); switchToCoverRoute(); }}
                          title="이 페이지를 표지로 지정합니다. OCR·번역 없이 AI 통번역(이미지 생성) 대상으로 넘깁니다. 되돌리려면 '기존 방식으로 처리'를 누릅니다."
                        >표지로 지정</button> : null}
                      </div>
                      <div className="more-section-label">분석 · 표시</div>
                      <details className="guidance-disclosure">
                        <summary>편집 기록 {guidanceHistory.length ? <span>{guidanceHistory.length}건</span> : null}</summary>
                        <p className="hint">항목을 누르면 그 가이드를 지웁니다. 실행 취소로 되돌릴 수 있습니다.</p>
                        {guidanceHistory.length ? (
                          <div className="history-list side-history-list">
                            {guidanceHistory.slice().reverse().map((item) => (
                              <div key={item.key} className="history-row-wrap">
                                <button className="history-row" title={`${item.detail || item.label} 제거`} onClick={() => removeGuidanceHistoryItem(item)}>
                                  <span>{item.label}</span>
                                  {item.detail ? <em>{item.detail}</em> : null}
                                </button>
                                {item.isTextBased ? (
                                  <button
                                    className={`history-engine-toggle${item.forcedLama ? " active" : ""}`}
                                    title={item.forcedLama ? "LaMa 강제 해제 (배경에 따라 자동 선택)" : "이 텍스트 기반 영역을 LaMa로 지우기"}
                                    onClick={() => toggleTextBasedForcedLama(item)}
                                  >
                                    LaMa
                                  </button>
                                ) : null}
                              </div>
                            ))}
                          </div>
                        ) : (
                          <div className="history-empty side-history-empty">아직 추가한 가이드가 없습니다.</div>
                        )}
                      </details>
                      <div className="prefetch-setting">
                        <label className="check">
                          <input type="checkbox" checked={autoAnalyzeOnVisit} onChange={(e) => changeAutoAnalyzeOnVisit(e.target.checked)} />
                          페이지 이동 시 자동 분석{autoAnalyzeOnVisit ? " (켜짐)" : " (꺼짐)"}
                        </label>
                        <label className="check">
                          <input type="checkbox" checked={prefetchEnabled} onChange={(e) => changePrefetchEnabled(e.target.checked)} />
                          다음 페이지 미리 분석{prefetchEnabled ? " (켜짐)" : " (꺼짐)"}
                        </label>
                        <p className="hint">보고 있는 페이지 분석이 끝나면 뒤의 {PREFETCH_LOOKAHEAD}장까지 로컬 검출기(CTD)로 미리 분석합니다. 번역(LLM)은 호출하지 않습니다.</p>
                      </div>
                      <details className="guidance-disclosure">
                        <summary>표시 설정{Object.values(layers).some((visible) => !visible) ? <span>일부 숨김</span> : null}</summary>
          <p className="hint">겹친 표시를 확인할 때만 끕니다. 분석·출력 결과는 바뀌지 않습니다.</p>
          <div className="region-color-legend"><span><i style={{color:"#22c55e"}}>●</i> 경계 기반 (Edge)</span><span><i style={{color:"#1d4ed8"}}>●</i> 경계 기반</span><span><i style={{color:"#eab308"}}>●</i> 텍스트 기반</span></div>
          <div className="toggles">
            {Object.entries({ tg: "텍스트 묶음 (TG)", regions: "처리 영역 (R)", guidance: "가이드" }).map(([key, label]) => (
              <label className="check" key={key}>
                <input type="checkbox" checked={layers[key]} onChange={(e) => setLayers({ ...layers, [key]: e.target.checked })} />
                {label}
              </label>
            ))}
          </div>
                      </details>
                      {sessionId ? <SourceLinks key={sessionId} sessionId={sessionId} disabled={anyBusy} onChanged={() => refresh(sessionId)} inline /> : null}
                      <div className="more-section-label danger">초기화 · 삭제</div>
                      <details className="guidance-disclosure guidance-advanced">
                        <summary>고급 편집·초기화</summary>
          <details className="guidance-json-editor"><summary>가이드 JSON 직접 편집</summary>
          <textarea aria-label="영역 분석 JSON"
            value={JSON.stringify(guidance, null, 2)}
            onChange={(e) => {
              try {
                setGuidanceTracked(JSON.parse(e.target.value), "가이드 JSON 편집");
              } catch {
                setStatus("JSON 형식 오류");
              }
            }}
            style={{ minHeight: 280 }}
          />
          </details>
          <div className="guidance-reset-actions">
            <p className="hint">저장된 가이드도 포함해 화면의 가이드를 모두 비웁니다. 변경사항 적용 전에는 저장 결과가 유지되고 실행 취소로 되돌릴 수 있습니다.</p>
            <button onClick={clearUnsavedGuidance} disabled={anyBusy || !selected?.detail_loaded || selected.processing_excluded}>가이드 전체 비우기</button>
            <p className="hint">이 페이지의 가이드·분석·번역·최종 이미지를 삭제합니다. 원본 이미지·CV·TG·등록된 생성 결과는 유지합니다.</p>
            {!clearOutputsConfirm ? <button className="danger" onClick={() => setClearOutputsConfirm(true)} disabled={anyBusy || !selected?.detail_loaded || selected.processing_excluded}>이 페이지 작업 결과 삭제…</button> : <div className="guidance-delete-confirm" role="group" aria-label="작업 결과 삭제 확인">
              <p>이 페이지의 저장된 작업 결과를 삭제할까요?</p>
              <button className="danger" onClick={() => { setClearOutputsConfirm(false); clearGuidanceOutputs(); }} disabled={anyBusy}>작업 결과 삭제</button>
              <button onClick={() => setClearOutputsConfirm(false)}>취소</button>
            </div>}
          </div>
                      </details>
                      <button type="button" className="danger-text-button" disabled={!selected || inputBusy || analyzeBusy || guidanceBusy}
                        onClick={() => { setGuidanceMenu(null); if (selected) removeLoadedImage(selected.id); }}
                        title="현재 페이지를 이 프로젝트에서 삭제합니다. 확인 창이 한 번 뜹니다.">이 페이지를 프로젝트에서 삭제</button>
                    </div> : null}
                  </div>
                </div>
              </div>
                <EditorCanvas
                  ref={editorCanvasRef}
                  image={selected}
                  baseUrl={tool === "dots" ? (selected?.restore_preview_url || selected?.masked_url || guidanceEditorUrl) : guidanceEditorUrl}
                  cleaningUrl={!pageExcluded ? (maskedCurrentUrl || null) : null}
                  cleaningOpacity={holdFlipMask ? (cleaningLayerOn ? 0 : 1) : (cleaningLayerOn ? cleaningLayerOpacity / 100 : 0)}
                  maskPeekMode={maskPeekMode}
                  reserveRightPanel={!guidanceDocked}
                  guidance={guidance}
                  stale={guidanceDirty}
                  setGuidance={setGuidanceTracked}
                  tool={tool === "dots" ? "mask" : tool}
                  layers={tool === "dots" ? DOTS_VIEW_LAYERS : tool === "tg-split" ? { ...layers, tg: true } : layers}
                  maskSink={tool === "dots" ? fillDotsShape : null}
                  selectedTg={selectedTg}
                setSelectedTg={setSelectedTg}
                selectedRegionId={selectedGuidanceRegionId}
                setSelectedRegionId={setSelectedGuidanceRegionId}
                onToolComplete={() => setTool("select")}
                onRegionDeleted={onRegionDeleted}
                drawings={drawings}
                selectedDrawingId={selectedDrawingId}
                onSelectDrawing={setSelectedDrawingId}
                onViewChange={setEditorViewState}
                setStatus={setStatus}
                maskBrushWidth={maskBrushWidth}
                onUndo={() => { if (!anyBusy) shortcutActions.undo(); }}
              />
              {(tool === "dots" && !selected?.processing_excluded)
                || (sfxApplyPrompt && guidanceDirty && !selected?.processing_excluded)
                || (!autoAnalyzeOnVisit && selected && !selected.processing_excluded && !selected.has_analysis && !generationRecommended && !analyzeBusy) ? (
                <div className="guidance-canvas-banners">
                  {!autoAnalyzeOnVisit && selected && !selected.processing_excluded && !selected.has_analysis && !generationRecommended && !analyzeBusy ? (
                    <div className="manual-analyze-banner" role="status">
                      <span>이 페이지는 아직 분석 전입니다 (이동 시 자동 분석 꺼짐)</span>
                      <button type="button" className="primary" disabled={anyBusy} onClick={() => analyze(selected.id, { force: false })}>이 페이지 분석 실행</button>
                    </div>
                  ) : null}
                  {tool === "dots" && !selected?.processing_excluded ? (
                    <div
                      className="dots-mode-banner"
                      role="status"
                      style={{ transform: `translate(${dotsBannerOffset.x}px, ${dotsBannerOffset.y}px)` }}
                      title="빈 곳을 끌어 옮길 수 있습니다 (더블클릭하면 원래 자리)"
                      onPointerDown={startDotsBannerDrag}
                      onDoubleClick={(event) => { if (!event.target.closest("button")) moveDotsBanner({ x: 0, y: 0 }); }}
                    >
                      <strong>주변 채우기 모드</strong>
                      <span>{TOUCH_UI
                        ? "아래 ‘사각형’을 켜고 끌면 망점 사각형 채우기 · ‘도장 원본’을 켜고 탭하면 원본 지정 · 즉시 저장"
                        : `붓 ${maskBrushWidth}px ([ ]) · Shift+드래그: 망점 사각형 채우기 · Alt+클릭: 도장 원본 · 즉시 저장`}</span>
                      <div className="dots-mode-actions">
                        <button type="button" onClick={undoDotFill} disabled={dotsBusy || dotsDoneCount === 0} title={`방금 채운 곳 되돌리기 (${shortcutById("edit.undo")})`}>되돌리기{dotsDoneCount ? ` (${dotsDoneCount})` : ""}</button>
                        <button type="button" onClick={redoDotFill} disabled={dotsBusy || dotsUndoneCount === 0} title={`다시 실행 (${shortcutById("edit.redo")})`}>다시 실행</button>
                        <button type="button" onClick={() => { if (editorCanvasRef.current?.clearCloneSource()) setStatus("도장 원본 해제: 주변에서 자동으로 찾아 채웁니다"); }} title="도장 원본을 풀고 자동 채우기로 돌아갑니다">자동으로</button>
                        <button type="button" onClick={() => setTool("select")} title="선택 도구로 돌아가기 (Esc)">끝내기</button>
                      </div>
                    </div>
                  ) : null}
                  {sfxApplyPrompt && guidanceDirty && !selected?.processing_excluded ? (
                    <div className="sfx-apply-banner" role="status">
                      <span>효과음 {sfxApplyPrompt.count}개 후보{sfxApplyPrompt.reads ? ` (${sfxApplyPrompt.reads})` : ""}를 가이드에 추가했습니다.</span>
                      <button type="button" className="primary" onClick={applyGuidance} disabled={anyBusy}>지금 변경사항 적용</button>
                      <button type="button" className="icon-button" onClick={() => setSfxApplyPrompt(null)} aria-label="안내 닫기">×</button>
                    </div>
                  ) : null}
                </div>
              ) : null}
              {!guidanceDocked ? <div className="guidance-ai-dock">{aiEraseNode}</div> : null}
              {!guidanceDocked && (selectedGuidanceRegion || selectedTg != null) ? (
                <FloatingPanel
                  id="guidance-inspector"
                  avoidKey={`${selectedGuidanceRegion ? regionBindingKey(selectedGuidanceRegion) : `tg${selectedTg}`}`}
                  avoidRect={() => selectedGuidanceRegion ? editorCanvasRef.current?.regionScreenRect?.(selectedGuidanceRegion) : null}
                  title={selectedGuidanceRegion ? `R${regionId(selectedGuidanceRegion)}` : `TG${selectedTg}`}
                  subtitle={selectedGuidanceRegion ? regionDetectionLabel(selectedGuidanceRegion) : ""}
                  headerAction={wideViewport ? (
                    <button type="button" className="dock-toggle-button" onClick={toggleInspectorDocked} title="오른쪽 패널로 고정(도킹)해 캔버스를 가리지 않게 씁니다">고정</button>
                  ) : null}
                  className="guidance-inspector"
                >
                  {guidanceInspectorBody}
                </FloatingPanel>
              ) : null}
              {TOOL_HINTS[tool] && tool !== "dots" && !selected?.processing_excluded ? <div className="tool-hint" role="status">
                <strong>{TOOL_LABELS.find(([id]) => id === tool)?.[1]} <kbd>{shortcutFor("guidance", "tool", tool)}</kbd></strong>
                <span>{tool !== "mask" ? TOOL_HINTS[tool] : TOUCH_UI
                  ? "놓친 곳을 칠하세요 · 탭은 점, 끌면 붓 · 아래 ‘사각·다각’을 켜면 끌어서 사각형, 탭으로 다각형(첫 점을 누르면 닫힘)"
                  : `${TOOL_HINTS[tool]} · 굵기 ${maskBrushWidth}px ([ ])`}</span>
                <em>Esc 취소</em>
              </div> : null}
              <div className="guidance-quick-layers" role="group" aria-label="캔버스 레이어 빠른 표시">
                {[["tg", "TG"], ["regions", "R"], ["guidance", "가이드"]].map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={layers[key] ? "active" : ""}
                    aria-pressed={layers[key]}
                    onClick={() => setLayers({ ...layers, [key]: !layers[key] })}
                    title={`${label} 레이어 ${layers[key] ? "숨기기" : "보이기"}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {!pageExcluded && maskedCurrentUrl && tool !== "dots" ? (
                <button
                  type="button"
                  className={`guidance-hold-flip${holdFlipMask ? " holding" : ""}`}
                  onPointerDown={() => setHoldFlipMask(true)}
                  onPointerUp={() => setHoldFlipMask(false)}
                  onPointerLeave={() => setHoldFlipMask(false)}
                  onPointerCancel={() => setHoldFlipMask(false)}
                  title="누르고 있거나 키보드 \ 키를 홀드하면 원본과 마스킹 결과를 즉시 반전 비교합니다"
                >
                  {holdFlipMask ? (cleaningLayerOn ? "원본 보는 중" : "마스크 보는 중") : `${cleaningLayerOn ? "원본" : "마스크"} 홀드 (\\)`}
                </button>
              ) : null}
              <div className="floating-toolbox" aria-label="영역 분석 도구">
                {TOOL_LABELS.map(([id, label]) => (
                  <button
                    key={id}
                    className={`${tool === id ? "active" : ""} ${["tg-delete", "mask"].includes(id) ? "tool-group-start" : ""}`}
                    onClick={() => id === "tg-delete" ? editorCanvasRef.current?.excludeSelection() : id === "mask" ? startMaskTool() : setTool(id)}
                    disabled={id === "tg-delete" && selectedTg == null && selectedGuidanceRegionId == null}
                    aria-pressed={id === "tg-delete" ? undefined : tool === id}
                    aria-label={label}
                    title={`${label} (${(id === "tg-delete" ? shortcutById("guidance.tg.delete") : shortcutFor("guidance", "tool", id))})`}
                  >
                    <span><GuidanceToolIcon tool={id} /></span>
                    <em>{TOUCH_UI ? TOUCH_TOOL_NAMES[id] : (id === "tg-delete" ? shortcutById("guidance.tg.delete") : shortcutFor("guidance", "tool", id))}</em>
                  </button>
                ))}
              </div>
            </section>
          </div>
        </div>
        ) : null}

        {activeTab === "overlay" ? (
          <div className={`overlay-grid${focusLayout || secondaryPanes.original === false ? " secondary-collapsed" : ""}`}>
            <section className="viewer-card overlay-stage-card overlay-final-card">
              <div className="card-head editor-head">
                <div className="editor-title">
                  <span>원본 이미지</span>
                  <strong>{selected?.name || "-"}</strong>
                </div>
              </div>
              <div className="preview-body overlay-preview-body">
                <OriginalFocusPane src={selected?.input_url} focusRect={overlayFocusRect} />
              </div>
            </section>
            <section className="viewer-card overlay-stage-card overlay-source-card">
              <div className="card-head editor-head">
                <div className="editor-title">
                  {focusLayout ? null : <button type="button" className="secondary-pane-toggle" onClick={() => toggleSecondaryPane("original")} aria-pressed={secondaryPanes.original !== false}
                    title={secondaryPanes.original === false ? "원본 이미지 펼치기" : "원본 이미지 접기 · 캔버스를 넓게"}>{secondaryPanes.original === false ? "원본 ▸" : "◂ 원본"}</button>}
                  <span>글자 입히기 편집</span>
                  {selectedRegion ? <strong>{overlayItemLabel(selectedRegion)}</strong> : null}
                </div>
                {deskOverlay ? (
                  <div className="overlay-layout-switch" role="group" aria-label="화면 배치">
                    <button type="button" className={focusLayout ? "" : "active"} aria-pressed={!focusLayout} onClick={() => changeOverlayLayout("panel")} title="원본 · 캔버스 · 도구 패널을 나란히 봅니다">나란히</button>
                    <button type="button" className={focusLayout ? "active" : ""} aria-pressed={focusLayout} onClick={() => changeOverlayLayout("focus")} title="캔버스만 넓게 보고, 박스를 고르면 옆 여백에 도구가 뜹니다. 더블클릭하면 확대해서 고칩니다">집중</button>
                  </div>
                ) : null}
              </div>
              {pageAiTranslated ? <div className="ai-translated-strip" role="status">
                <span><strong>AI 통번역 이미지</strong> · 이 이미지가 그대로 최종 출력입니다. 대사를 고치려면 편집으로 전환하세요.</span>
                <span className="ai-translated-actions">
                  <button type="button" className="primary" onClick={editFromTranslatedImage} disabled={anyBusy || generationActionBusy} title="이미지 속 한글 대사를 다시 읽어 편집할 수 있는 글자로 바꿉니다. 이미지 생성은 하지 않습니다.">편집으로 전환</button>
                  <button type="button" onClick={revertAiTranslatedFinal} disabled={anyBusy || generationActionBusy} title="AI 결과는 보관하고, 최종 출력을 글자 입히기 결과로 다시 렌더합니다. 번역이 없는 페이지는 최종 출력을 비웁니다.">되돌리기(글자 입히기 결과로)</button>
                </span>
              </div> : null}
              {selected?.rebased_from_translation && !pageAiTranslated ? <div className="compare-variant-strip">
                <span>통번역 이미지를 바탕으로 편집 중</span>
                <span className="compare-variant-actions"><button type="button" onClick={undoTranslatedImageEdit} disabled={anyBusy || generationActionBusy}>통번역 결과로 되돌리기</button></span>
              </div> : null}
              <div className="overlay-stage-body">
                  <OverlayCanvas
                    ref={overlayCanvasRef}
                    readOnly={pageAiTranslated}
                    tool={pageAiTranslated ? "select" : overlayTool}
                    setTool={setOverlayTool}
                    image={selected}
                    overlayGuidance={pageAiTranslated ? NO_OVERLAY_GUIDANCE : overlayGuidance}
                    setOverlayGuidance={setOverlayGuidanceTracked}
                    selectedRegionId={selectedRegionRefValue()}
                    setSelectedRegionId={setSelectedRegionTracked}
                    extraSelectedIds={extraSelectedIds}
                    onToggleRegion={toggleRegionInGroup}
                    onSelectRegions={selectRegionsInGroup}
                    onFocusRect={setOverlayFocusRect}
                    onMatchAllFontSize={matchAllOverlayFontSize}
                    onOpenFontCandidates={() => setFontCandidateKey(selectedRegionRefValue())}
                    setStatus={setStatus}
                    onRequestApply={() => setOverlayApplyRequest((count) => count + 1)}
                    onUndo={() => shortcutActions.undo()}
                    fontSet={fontSet}
                    sessionId={sessionId}
                    fontPath={fontPath}
                    focusLayout={focusLayout}
                    focusSource={focusSource}
                    focusPanel={focusLayout && !toolsOpen && !pageAiTranslated && selectedRegionRefValue() ? (
                      <>
                        <label className="overlay-focus-source-toggle"><input type="checkbox" checked={focusSource} onChange={(event) => changeFocusSource(event.target.checked)} />원본 함께 보기</label>
                        {renderRegionPane()}
                        <div className="overlay-style-section">
                          {renderFontStylePart()}
                          {renderStyleFields()}
                        </div>
                      </>
                    ) : null}
                    quickStyle={selectedRegionRefValue() ? {
                      label: isGroupSelection ? `${groupKeys.length}개 박스` : selectedRegion ? overlayItemLabel(selectedRegion) : "",
                      pt: pxToPt(isGroupSelection ? groupFontSize : selectedFontSize, selected),
                      basePt: Number(bodyFontPt) || 0,
                      fontStyle: isGroupSelection ? groupFontStyle : selectedEffectiveFontStyle,
                      onStep: adjustOverlayStyleFontSize,
                      onBase: applyProjectFontSize,
                      onFontStyle: (id) => updateOverlayStyle(overlayFontStylePatch(id)),
                      emphasis: renderEmphasisButtons(),
                    } : null}
                  />
              </div>
            </section>
          </div>
        ) : null}

        {activeTab === "export" ? (
          <div className="export-workspace">
            <section className="export-left-panel">
              <div className="export-status-card">
                <div className="export-status-head">
                  <span>진행 현황</span>
                  <strong>{finalImages.length} / {images.length}</strong>
                </div>
                <div className="export-progress-track">
                  <span style={{ width: `${images.length ? Math.round((finalImages.length / images.length) * 100) : 0}%` }} />
                </div>
                <div className="export-status-legend">
                  <span><i className="ready-dot" />결과 있음 {finalImages.length}{aiGeneratedCount ? ` (AI 생성 ${aiGeneratedCount})` : ""}</span>
                  <span><i className="missing-dot" />결과 없음 {noResultImages.length}</span>
                  {excludedWithoutFinal ? <span>처리 제외 {excludedWithoutFinal}</span> : null}
                </div>
              </div>
              {missingFinalImages.length ? <>
              <div className="export-missing-list-head">
                <strong>결과 없는 페이지{aiGeneratedCount ? " · AI 생성본" : ""}</strong>
                <button
                  type="button"
                  onClick={() => setExportGenerateIds(selectedExportMissingIds.length ? [] : noResultImages.map((img) => img.id))}
                  disabled={!noResultImages.length && !selectedExportMissingIds.length}
                  title="결과가 없는 페이지만 고릅니다. 이미 만든 AI 생성본은 하나씩 체크하세요"
                >
                  {selectedExportMissingIds.length ? "선택 해제" : "결과 없음 모두 선택"}
                </button>
              </div>
              <div className="export-missing-file-list">
                {missingFinalImages.map((img) => (
                  <button
                    key={img.id}
                    className={`export-missing-file ${exportFocusedImage?.id === img.id ? "active" : ""}`}
                    onClick={() => setExportFocusedId(img.id)}
                  >
                    <div className="export-missing-thumb">
                      {img.input_url ? <img src={img.input_url} alt="" /> : <div className="export-thumb-empty" />}
                    </div>
                    <input
                      type="checkbox"
                      checked={selectedExportMissingIds.includes(img.id)}
                      onChange={(event) => {
                        event.stopPropagation();
                        toggleExportGenerateId(img.id);
                      }}
                      onClick={(event) => event.stopPropagation()}
                    />
                    <span>{img.name || img.id}</span>
                    <em>{isImageGenerationFallback(img) ? "AI 생성본" : "결과 없음 · 원본으로 출력"}</em>
                  </button>
                ))}
              </div>
              </> : <p className="export-all-ready">{images.length ? "모든 페이지에 결과 이미지가 있습니다." : "페이지가 없습니다."}</p>}
            </section>
            <section className="export-center-panel">
              <section className="export-preview-panel">
                <div className="export-preview-head">
                  <div>
                    <span>{exportFocusedIsGenerated ? "AI 생성본 미리보기" : "출력 미리보기"}</span>
                    <strong>{exportFocusedImage?.name || "-"}</strong>
                  </div>
                  <div className="export-preview-actions">
                    <button
                      type="button"
                      onClick={renumberSessionFiles}
                      disabled={anyBusy || Boolean(renumberBlockedReason) || !sessionId || !images.length}
                      title={renumberBlockedReason || "현재 프로젝트의 모든 페이지와 작업 파일을 00001부터 5자리 순번으로 통일합니다(외부 원본·확장자 유지)"}
                    >
                      순번 정리 (00001…)
                    </button>
                    <button
                      onClick={() => translatePageWithImageModel(exportFocusedImage)}
                      disabled={anyBusy || !exportFocusedImage || exportFocusedImage.processing_excluded}
                      title="이 페이지를 이미지 생성 모델로 다시 만듭니다. 이미지 생성 비용이 발생합니다."
                    >
                      AI로 다시 생성{TOKEN_TAG}
                    </button>
                  </div>
                </div>
                <div className="export-preview-stage">
                  {exportPreviewUrl ? <img src={exportPreviewUrl} /> : <div className="empty">미리보기 없음</div>}
                </div>
              </section>
            </section>
          </div>
        ) : null}
      </main>

      <aside className={`tools ${toolsOpen || guidanceDocked ? "open" : "collapsed"}`}>
        <div className="tools-head">
          <h2>{activeTab === "guidance" ? (selectedGuidanceRegion ? `R${regionId(selectedGuidanceRegion)}` : selectedTg != null ? `TG${selectedTg}` : "선택 정보") : "작업"}</h2>
          {activeTab === "guidance" ? (
            <button className="dock-toggle-button" type="button" onClick={toggleInspectorDocked} title="오른쪽 고정을 풀고 캔버스 위 플로팅 패널로 전환">플로팅</button>
          ) : (
            <button className="icon-button" onClick={() => setToolsOpen(!toolsOpen)} title={toolsOpen ? "패널 접기" : "패널 열기"}>
              {toolsOpen ? "›" : "‹"}
            </button>
          )}
        </div>

        {activeTab !== "guidance" ? <div className="page-processing-controls">
          {/* 페이지 처리 제외는 영역 분석 ⋯ 메뉴와 파일 이동 줄의 "제외됨" 표시에서 다룬다 */}
          <ImageGenerationPanel key={`${sessionId}:${selected?.id}`} sessionId={sessionId} image={selected} onStatus={setGenerationStatus} />
        </div> : null}

        {guidanceDocked ? (
          <>
          <div className="guidance-docked-body">
            {selectedGuidanceRegion ? <div className="docked-region-sub">{regionDetectionLabel(selectedGuidanceRegion)}</div> : null}
            {guidanceInspectorBody || guidanceEmptyBody}
            <div className="guidance-docked-ai">{aiEraseNode}</div>
          </div>
          <section className={`guidance-layers-dock${guidanceLayersOpen ? " open" : ""}`} aria-label="영역 분석 레이어">
            <div className="guidance-layers-bar">
              <button
                type="button"
                className="guidance-layers-toggle"
                onClick={toggleGuidanceLayersOpen}
                aria-expanded={guidanceLayersOpen}
                title={guidanceLayersOpen ? "레이어 상세 접기" : "레이어 상세 펼치기"}
              >
                <span>{guidanceLayersOpen ? "▾" : "▸"}</span>
                <strong>레이어</strong>
              </button>
              <button
                type="button"
                className={`layer-eye-btn${cleaningLayerOn ? " on" : ""}`}
                disabled={!maskedCurrentUrl || pageExcluded}
                aria-pressed={cleaningLayerOn}
                onClick={() => setCleaningLayerOn((v) => !v)}
                title={cleaningLayerOn ? "메인 캔버스에서 글자 지우기 레이어 숨기기" : "메인 캔버스에 글자 지우기 레이어 겹쳐 보기"}
              >
                {cleaningLayerOn ? "👁" : "○"}
              </button>
              <input
                type="range"
                className="layers-bar-slider"
                min="0"
                max="100"
                step="5"
                disabled={!maskedCurrentUrl || pageExcluded}
                value={cleaningLayerOn ? cleaningLayerOpacity : 0}
                aria-label="글자 지우기 레이어 투명도"
                title="글자 지우기(마스킹) 레이어 투명도"
                onChange={(e) => {
                  const v = Number(e.target.value);
                  if (v === 0) setCleaningLayerOn(false);
                  else changeCleaningOpacity(v);
                }}
              />
              <span className="layer-mini-meta">{cleaningLayerOn ? `${cleaningLayerOpacity}%` : "OFF"}</span>
            </div>
            {guidanceLayersOpen ? (
              <div className="guidance-layers-detail">
                <div className="layer-mini-list">
                  <div className={`layer-mini-row${!Object.values(layers).some(Boolean) ? " is-off" : ""}`}>
                    <span className="layer-mini-name">표시</span>
                    <div className="layer-mini-chips">
                      {[["regions", "R"], ["tg", "TG"], ["guidance", "가이드"]].map(([key, label]) => (
                        <button
                          key={key}
                          type="button"
                          className={layers[key] ? "active" : ""}
                          aria-pressed={layers[key]}
                          onClick={() => setLayers({ ...layers, [key]: !layers[key] })}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className={`layer-mini-row${aiPatches.length ? "" : " is-muted"}`}>
                    <span className="layer-mini-name">AI 보정·패치</span>
                    <span className="layer-mini-meta">{aiPatches.length ? `${aiPatches.length}건 적용` : "없음"}</span>
                  </div>
                  <div className="layer-mini-row is-locked">
                    <span className="layer-mini-name">원본</span>
                    <span className="layer-mini-meta">잠김 · \ 홀드</span>
                  </div>
                </div>
                <div className="mask-peek-setting">
                  <span>선택 영역 마스크 팝업</span>
                  <div className="mask-peek-seg" role="group" aria-label="선택 영역 마스크 팝업 모드">
                    {[["off", "끄기"], ["text_based", "텍스트만"], ["all", "전체 R"]].map(([id, label]) => (
                      <button
                        key={id}
                        type="button"
                        className={maskPeekMode === id ? "active" : ""}
                        onClick={() => changeMaskPeekMode(id)}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ) : null}
          </section>
          </>
        ) : null}

        {toolsOpen && !guidanceDocked ? <>
        {activeTab === "overlay" ? <>
        <div className="section compact-section">
          <div className="row">
            <button className="primary" onClick={applyOverlay} disabled={overlayBusy || !canRenderOverlayImage(selected)} title={`편집한 내용으로 결과 이미지를 다시 그립니다 (${shortcutById("overlay.apply")}). 비용이 들지 않습니다.`}>글자 입히기 적용</button>
            <button onClick={() => runFinal(true)} disabled={ocrBusy || !selected || selected.processing_excluded || pageAiTranslated} title="현재 추가 번역 프롬프트로 이 페이지의 글자인식·번역부터 다시 실행합니다. LLM 호출 비용이 발생합니다.">이 페이지 다시 번역{TOKEN_TAG}</button>
            {/* 기록은 ref라 편집·Undo마다 올라가는 overlayEditVersion 리렌더 때 개수를 다시 읽는다 */}
            <button className="icon-button" onClick={() => stepOverlayHistory(-1)} disabled={!overlayHistoryRef.current.undo.length} aria-label="글자 입히기 실행 취소" title={`실행 취소 (${shortcutById("edit.undo")})`}>↶</button>
            <button className="icon-button" onClick={() => stepOverlayHistory(1)} disabled={!overlayHistoryRef.current.redo.length} aria-label="글자 입히기 다시 실행" title={`다시 실행 (${shortcutById("edit.redo")})`}>↷</button>
          </div>
          <div className="auto-preview-row">
          <label className="auto-preview-toggle" title="끄면 '글자 입히기 적용'을 누르거나 다른 페이지로 옮길 때 저장합니다">
            <input
              type="checkbox"
              checked={autoOverlayPreview}
              onChange={(event) => setAutoOverlayPreview(event.target.checked)}
            />
            <span>편집하면 자동 저장·다시 그리기</span>
            {hasUnsavedOverlay() ? <em className="overlay-unsaved">{overlayBusy ? "저장 중…" : "저장 안 됨"}</em> : null}
          </label>
          {deskOverlay ? <button type="button" className="icon-button" onClick={() => setToolsOpen(false)} title="패널 접기" aria-label="패널 접기">›</button> : null}
          </div>
        </div>
        <div className="section selected-overlay-section">
          <div className="selected-overlay-grid">
            {renderRegionPane()}
            <div className={`selected-overlay-pane overlay-style-section${overlayStyleOpen || deskOverlay ? "" : " collapsed"}`}>
              {renderFontStylePart()}
              {deskOverlay ? null : renderProjectActions()}
              {deskOverlay ? null : <div className="side-section-head overlay-style-head">
                <button type="button" className="overlay-style-toggle" onClick={toggleOverlayStyleOpen} aria-expanded={overlayStyleOpen}
                  title={overlayStyleOpen ? "색·외곽선·프로젝트 글자 크기·글꼴 접기" : "색·외곽선·프로젝트 글자 크기·글꼴 펼치기"}>
                  <span aria-hidden="true">{overlayStyleOpen ? "▾" : "▸"}</span><h2>색 · 외곽선 · 프로젝트 글자 크기·글꼴</h2>
                </button>
              </div>}
              {overlayStyleOpen || deskOverlay ? <>
              {renderStyleFields()}
              {deskOverlay ? <div className="project-settings-head"><span>프로젝트 전체</span><small>바꾸면 전체 다시 그림</small></div> : null}
              <div className="project-default-font-row">
                <label>폰트 세트 <small>전체 다시 그림</small></label>
                <select value={fontSet} disabled={fontScaleBusy} onChange={(e) => changeFontSet(e.target.value)}
                  title="프로젝트 전체의 기본 폰트 묶음(Normal·Bold·Shout 등)을 바꿉니다. 바꾸면 이미 그린 페이지를 모두 다시 그립니다">
                  {fontSets.map((item) => <option key={item.id} value={item.id} title={item.note}>{item.label}</option>)}
                </select>
              </div>
              <div className="project-default-font-row">
                <label>글자 크기 기준 <small>전체 다시 그림</small></label>
                <select value={fontScalePreset} disabled={fontScaleBusy} onChange={(e) => changeFontScalePreset(e.target.value)}
                  title="프로젝트 전체의 자동 글자 크기 기준입니다. 바꾸면 이미 그린 페이지를 모두 다시 그립니다(직접 지정한 크기는 그대로)">
                  {FONT_SCALE_PRESETS.map((item) => <option key={item.id} value={item.id} title={item.note}>{item.label}</option>)}
                </select>
              </div>
              <div className="project-default-font-row body-font-row">
                <label htmlFor="body-font-pt">대표 글자 크기 <small>전체 다시 그림</small></label>
                <span>
                  <input id="body-font-pt" type="number" min="12" max="120" placeholder="끔" value={bodyFontDraft} disabled={fontScaleBusy}
                    onChange={(e) => setBodyFontDraft(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter" && !e.metaKey && !e.ctrlKey) applyBodyFontPt(); }}
                    title="pt 단위(세로 1920px 페이지 기준). 보통 대사를 모두 이 크기로 맞춥니다. 정하면 위의 글자 크기 기준보다 우선합니다. 큰 외침과 직접 지정한 크기는 그대로입니다. 비우면 끕니다" />
                  <button type="button" onClick={() => applyBodyFontPt()} disabled={fontScaleBusy || String(bodyFontDraft) === String(bodyFontPt)}>적용</button>
                </span>
              </div>
              {(isGroupSelection ? groupFontStyle : selectedEffectiveFontStyle) !== "etc" ? (
                <div className="project-default-font-row">
                  <label>프로젝트 기본 글꼴 <small>전체 적용</small></label>
                  <select value={fontPath} onChange={(e) => updateFontPath(e.target.value)} title="선택 영역이 아니라 프로젝트 전체의 기본 글꼴을 바꿉니다">
                    <option value={fontPath}>{fontPath ? "기본" : "글꼴"}</option>
                    {fonts.map((font) => <option key={font.path} value={font.path}>{font.name}</option>)}
                  </select>
                </div>
              ) : null}
              {deskOverlay ? renderProjectActions() : null}
              </> : null}
            </div>
          </div>
        </div>
        {deskOverlay ? null : <div className="section compact-section dialogue-section">
          <DialogueList
            rows={dialogueRows()}
            selectedKey={selectedRegionRefValue()}
            extraKeys={extraSelectedIds}
            filter={dialogueFilter}
            onFilter={setDialogueFilter}
            onSelect={selectDialogueRow}
            onStatus={setDialogueStatus}
            onNextUnreviewedPage={jumpToNextNeedsReviewPage}
          />
        </div>}
        </> : null}
        {activeTab === "export" ? <>
        <div className="section export-primary-section">
          <div className="side-section-head">
            <h2>최종 내보내기</h2>
            <span>{finalImages.length}/{images.length}장</span>
          </div>
          <div className="export-primary-actions">
            <button className="primary wide" onClick={() => runExport("images", "전체 결과 ZIP")} disabled={anyBusy || Boolean(exportPreparing) || !sessionId || !images.length}>
              {exportPreparing === "images" ? "ZIP 만드는 중…" : "전체 결과 ZIP 내보내기"}
            </button>
            <div className="export-secondary-row">
              <button
                type="button"
                onClick={() => runExport("psd", "PSD ZIP")}
                disabled={anyBusy || Boolean(exportPreparing) || !sessionId || !images.length}
                title="전체 페이지를 레이어 분리 PSD와 Photoshop 텍스트 생성 스크립트(.jsx) ZIP으로 내려받습니다."
              >
                {exportPreparing === "psd" ? "PSD 만드는 중…" : "PSD 레이어 ZIP"}
              </button>
              <button
                type="button"
                onClick={() => runExport("page_psd", `${exportFocusedImage?.name || "이 쪽"} PSD`, exportFocusedImage?.id)}
                disabled={anyBusy || Boolean(exportPreparing) || !sessionId || !exportFocusedImage}
                title="현재 선택된 페이지를 Original·Cleaning·AI Retouch·Text 레이어가 분리된 PSD로 내려받습니다."
              >
                {exportPreparing === "page_psd" ? "PSD 만드는 중…" : "이 쪽 PSD"}
              </button>
            </div>
          </div>
        </div>
        <div className="section export-config-section">
          <div className="side-section-head">
            <h2>미생성 페이지 AI 보완</h2>
            <span>{selectedExportMissingIds.length}/{missingFinalImages.length}</span>
          </div>
          <div className="export-side-config">
            <label className="field compact-field">
              <span>추가 지시</span>
              <textarea
                className="export-prompt-guide"
                value={exportPromptGuide}
                onChange={(event) => setExportPromptGuide(event.target.value)}
                placeholder="작품명, 인물 말투, 고유명사, 번역 톤, 레이아웃 유지 지시 등을 적어주세요."
              />
            </label>
            <button
              className="primary wide"
              onClick={() => generateMissingFinals()}
              disabled={anyBusy || !selectedExportMissingIds.length}
              title={selectedExportMissingIds.length ? "선택한 후보만 이미지 생성" : "왼쪽 후보를 먼저 선택하세요"}
            >
              {selectedExportMissingIds.length ? `선택한 ${selectedExportMissingIds.length}장 AI로 생성` : "생성할 페이지를 고르세요"}{TOKEN_TAG}
            </button>
            <details className="export-advanced-details">
              <summary>모델 · 품질 · 크기 고급 설정 <span>{routeInfo(imageCatalog, imageRoutes, "translate")?.label || "기본"}</span></summary>
              <div className="export-advanced-body">
                <label className="field compact-field">
                  <span>이미지 경로 (프로젝트 설정)</span>
                  <select value={effectiveRoute(imageCatalog, imageRoutes, "translate")} onChange={(event) => changeImageRoute("translate", event.target.value)}>
                    {routeOptions(imageCatalog, "translate").map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                  </select>
                </label>
                {routeWarning(imageCatalog, imageRoutes, "translate") ? <p className="hint image-route-warn">{routeWarning(imageCatalog, imageRoutes, "translate")}</p> : null}
                <div className="export-side-options">
                  <label className="field compact-field">
                    <span>품질</span>
                    <select value={exportImageQuality} onChange={(event) => setExportImageQuality(event.target.value)}>
                      {["low", "medium", "high", "auto"].map((value) => <option key={value} value={value}>{value}</option>)}
                    </select>
                  </label>
                  <label className="field compact-field">
                    <span>크기</span>
                    <select value={exportImageSize} onChange={(event) => setExportImageSize(event.target.value)}>
                      <option value="match_input">원본 크기에 맞춤 (16px 단위)</option>
                      {["auto", "1024x1024", "1024x1536", "1536x1024", "2048x2048", "2048x1152", "3840x2160", "2160x3840"].map((value) => (
                        <option key={value} value={value}>{value}</option>
                      ))}
                    </select>
                  </label>
                  <label className="field compact-field">
                    <span>형식</span>
                    <select value={exportOutputFormat} onChange={(event) => setExportOutputFormat(event.target.value)}>
                      {["jpeg", "png", "webp"].map((value) => <option key={value} value={value}>{value}</option>)}
                    </select>
                  </label>
                  <label className="field compact-field">
                    <span>압축률</span>
                    <input
                      type="number"
                      min="0"
                      max="100"
                      value={exportOutputCompression}
                      disabled={exportOutputFormat === "png"}
                      onChange={(event) => setExportOutputCompression(Number(event.target.value || 0))}
                    />
                  </label>
                </div>
                <label className="field compact-field">
                  <span>번역 가이드 모델</span>
                  <input value={exportTextModel} onChange={(event) => setExportTextModel(event.target.value)} disabled={!exportAnalyzeFirst} />
                </label>
                <label className="auto-preview-toggle">
                  <input
                    type="checkbox"
                    checked={exportAnalyzeFirst}
                    onChange={(event) => setExportAnalyzeFirst(event.target.checked)}
                  />
                  <span>번역/레이아웃 가이드 추출</span>
                </label>
              </div>
            </details>
          </div>
        </div>
        <div className="section export-log-section">
          <div className="side-section-head">
            <h2>내보내기 기록</h2>
            <span>{exportBusy ? "실행 중" : "대기"}</span>
          </div>
          <div className="log side-log">{exportLog || status || "대기 중"}</div>
        </div>
        <div className="section">
          <h2>선택한 페이지</h2>
          <div className="image-status-list">
            {selectedExportMissingIds.length ? missingFinalImages.filter((img) => selectedExportMissingIds.includes(img.id)).map((img) => (
              <button key={img.id} className="image-status warning" onClick={() => { selectImage(img); setActiveTab("overlay"); }}>
                <span>{img.name || img.id}</span>
                <strong>선택됨</strong>
              </button>
            )) : <div className="empty compact-empty">선택된 후보 없음</div>}
          </div>
        </div>
        <div className="section compact-section export-summary-section">
          <h2>요약</h2>
          <div className="metric-grid">
            <div className="metric"><strong>{finalImages.length}</strong><span>결과 있음</span></div>
            <div className="metric"><strong>{noResultImages.length}</strong><span>결과 없음</span></div>
            <div className="metric"><strong>{aiGeneratedCount}</strong><span>AI 생성본</span></div>
            <div className="metric"><strong>{selectedExportMissingIds.length}</strong><span>선택</span></div>
          </div>
        </div>
        </> : null}
        </> : null}
      </aside>

      <footer className={`status-bar${TOUCH_UI ? " touch-bar" : ""}`} role="status">
        {TOUCH_UI ? (
          <TouchBarLeft
            activeTab={activeTab}
            tool={activeTab === "overlay" ? overlayTool : tool}
            onUndo={() => shortcutActions.undo()}
            onRedo={() => shortcutActions.redo()}
            canUndo={activeTab === "overlay" ? Boolean(overlayHistoryRef.current.undo.length)
              : tool === "dots" ? !dotsBusy && dotsDoneCount > 0
              : !anyBusy && (guidanceUndoStack.length > 0 || drawingUndoRef.current.at(-1)?.imageId === selected?.id || (!guidanceDirty && autoDeleteUndoRef.current?.imageId === selected?.id))}
            canRedo={activeTab === "overlay" ? Boolean(overlayHistoryRef.current.redo.length)
              : tool === "dots" ? !dotsBusy && dotsUndoneCount > 0
              : !anyBusy && guidanceRedoStack.length > 0}
            onCancel={(activeTab === "overlay" ? overlayTool !== "select" || selectedRegion : tool !== "select" || selectedTg != null || selectedGuidanceRegionId != null) ? () => shortcutActions.escape() : null}
            onDelete={activeTab === "overlay" && (selectedRegion || overlayTool === "eraser") ? () => shortcutActions.delete({ code: "Delete" }) : null}
            onBrush={activeTab === "guidance" && (tool === "mask" || tool === "dots") ? (step) => shortcutActions["guidance.maskBrush"](null, step) : null}
            brushWidth={maskBrushWidth}
          />
        ) : null}
        {deskOverlay ? (
          <DialogueDock
            rows={dialogueRows()}
            selectedKey={selectedRegionRefValue()}
            extraKeys={extraSelectedIds}
            filter={dialogueFilter}
            onFilter={setDialogueFilter}
            onSelect={selectDialogueRow}
            onStatus={setDialogueStatus}
            onNextUnreviewedPage={jumpToNextNeedsReviewPage}
          />
        ) : null}
        {!deskOverlay || overlayBusy || bgOcr.running ? <span className="status-bar-meta">
          {deskOverlay
            ? [overlayBusy ? "그리는 중" : "", bgOcr.running ? `번역 ${bgOcr.done}/${bgOcr.total}` : ""].filter(Boolean).join(" · ")
            : activeTab === "overlay"
            ? `상태: ${overlayBusy ? "그리는 중" : "대기"} | 파일: ${selected?.name || "-"}${selectedRegion ? ` | 영역: ${overlayItemLabel(selectedRegion)}` : ""}${bgOcr.running ? ` | 백그라운드 번역: ${bgOcr.done}/${bgOcr.total}` : ""}`
            : activeTab === "export"
              ? `상태: ${anyBusy ? "실행 중" : "대기"} | 결과: ${finalImages.length}/${images.length} | 프로젝트: ${projectName || "이름 없음"}`
              : `상태: ${guidanceBusy || analyzeBusy ? "실행 중" : "대기"} | 도구: ${TOOL_LABELS.find(([id]) => id === tool)?.[1] || tool} | 파일: ${selected?.name || "-"}${prefetchingName ? ` | 미리 분석: ${prefetchingName}` : ""}${bgOcr.running ? ` | 백그라운드 번역: ${bgOcr.done}/${bgOcr.total}` : ""}`}
        </span> : null}
        {activeTab === "guidance" ? (
          <span className="status-bar-pills">
            <button
              type="button"
              className={`status-pill${autoAnalyzeOnVisit ? " on" : ""}`}
              onClick={() => changeAutoAnalyzeOnVisit(!autoAnalyzeOnVisit)}
              title="페이지 이동 시 미분석 페이지 자동 분석(기본 로컬 CTD 검출·마스킹, 번역 호출 없음) 켜기/끄기"
            >
              자동분석 {autoAnalyzeOnVisit ? "ON" : "OFF"}
            </button>
            <button
              type="button"
              className={`status-pill${prefetchEnabled ? " on" : ""}`}
              onClick={() => changePrefetchEnabled(!prefetchEnabled)}
              title={`뒤 ${PREFETCH_LOOKAHEAD}장 미리 분석(기본 로컬 CTD 검출·마스킹, 번역 호출 없음) 켜기/끄기`}
            >
              미리분석 {prefetchEnabled ? "ON" : "OFF"}
            </button>
          </span>
        ) : null}
        {status ? (
          <span className={`status-bar-message${isErrorStatus(status) ? " is-error" : ""}`} title={status}>
            {String(status).split("\n").filter(Boolean).at(-1)}
          </span>
        ) : null}
        <button
          className="status-pill status-theme-btn"
          type="button"
          onClick={cycleThemeMode}
          title={`화면 테마 전환 (현재: ${themeMode === "dark" ? "다크" : themeMode === "dark-canvas" ? "어두운 캔버스" : "라이트"})`}
        >
          {themeMode === "dark" ? "☾ 다크" : themeMode === "dark-canvas" ? "◐ 어두운 캔버스" : "☀ 라이트"}
        </button>
        {TOUCH_UI ? (
          <TouchBarRight
            onPage={(step) => selectPageByStep(step)}
            pageDisabled={anyBusy || images.length < 2}
            apply={activeTab === "guidance"
              ? { label: "변경사항 적용", run: () => applyGuidance(), dirty: guidanceDirty, disabled: anyBusy || !selected?.detail_loaded || selected.processing_excluded }
              : activeTab === "overlay"
                ? { label: "글자 입히기 적용", run: () => applyOverlay(), dirty: hasUnsavedOverlay(), disabled: overlayBusy || !canRenderOverlayImage(selected) }
                : null}
          />
        ) : null}
      </footer>
      <ProjectSettingsDialog
        open={projectSettingsOpen}
        onClose={() => setProjectSettingsOpen(false)}
        projectName={projectName}
        ocrModels={ocrModels}
        ocrModel={effectiveOcrModel}
        ocrKeyReady={ocrKeyReady}
        ocrBusy={ocrBusy}
        onChangeOcrModel={changeOcrRoute}
        imageCatalog={imageCatalog}
        imageRoutes={imageRoutes}
        onChangeImageRoute={changeImageRoute}
      />
      <OcrJobsDrawer
        open={jobsDrawerOpen}
        wide={jobsDrawerWide}
        onClose={() => setJobsDrawerOpen(false)}
        onToggleWide={toggleJobsDrawerWide}
        ocrProvider={ocrProvider}
        ocrModels={ocrModels}
        effectiveOcrModel={effectiveOcrModel}
        ocrKeyReady={ocrKeyReady}
        onUpdateOcrModel={updateOcrModel}
        imageCatalog={imageCatalog}
        imageRoutes={imageRoutes}
        onChangeImageRoute={changeImageRoute}
        extraPrompt={extraPrompt}
        onUpdateExtraPrompt={updateExtraPrompt}
        analyzeWorkers={analyzeWorkers}
        onChangeAnalyzeWorkers={setAnalyzeWorkers}
        selected={selected}
        ocrBusy={ocrBusy}
        ocrLog={ocrLog}
        status={status}
        prefetchingName={prefetchingName}
        bgOcr={bgOcr}
        genSummary={genQueue.summary}
        ocrReadyImages={ocrReadyImages}
        ocrUnanalyzedImages={ocrUnanalyzedImages}
        ocrQueueImages={ocrQueueImages}
        ocrInProgressImages={ocrInProgressImages}
        successImages={successImages}
        ocrNeedsAttentionImages={ocrNeedsAttentionImages}
        renderOcrImageButton={renderOcrImageButton}
        forceDropLabel={forceDropLabel}
        images={images}
        selectImage={selectImage}
        runFinalStream={runFinalStream}
        retranslatePage={async (image) => { if (await confirmRetranslate(image)) runFinalStream(image.id, true); }}
        retryFailedOcr={retryFailedOcr}
        cancelBackgroundOcr={cancelBackgroundOcr}
        runUnfinishedOcr={runUnfinishedOcr}
        tokenTag={TOKEN_TAG}
      />
      {shortcutToast ? (
        <div className={`shortcut-toast${shortcutToast.action ? " has-action" : ""}`} role="status" aria-live="polite">
          {shortcutToast.text}
          {shortcutToast.action ? (
            <button type="button" onClick={() => { hideShortcutToast(); shortcutToast.action.onClick(); }}>{shortcutToast.action.label}</button>
          ) : null}
        </div>
      ) : null}
      <DialogHost />
      <SpeakerPicker
        open={speakerPickerOpen}
        characters={allSpeakerCharacters}
        regionLabel={selectedGuidanceRegion ? `R${regionId(selectedGuidanceRegion)}` : ""}
        onClose={() => setSpeakerPickerOpen(false)}
        onPick={(row) => { setSpeakerPickerOpen(false); assignSpeaker(row); }}
      />
      <OcrBatchPrompt
        show={showOcrPrompt && !ocrAutoStart && !lastPagePrompt}
        pending={ocrBatchCandidates.length}
        percent={ocrReachedMilestone}
        promptOff={ocrPromptOff}
        onPromptOff={changeOcrPromptOff}
        onStart={startBackgroundOcr}
        onLater={dismissOcrPrompt}
        autoStart={ocrAutoStart}
        onAutoStart={() => { setProjectOcrAutoStart(true); startBackgroundOcr(); }}
        onAutoOff={() => { setProjectOcrAutoStart(false); setStatus("자동 번역을 껐습니다. 다음 묶음부터 다시 묻습니다."); }}
        running={bgOcr.running}
        progress={bgOcr}
        selectedLocked={selectedInBackgroundOcr}
      />
      {lastPagePrompt && !bgOcr.running ? <LastPagePrompt prompt={lastPagePrompt} onTranslate={translateRemainingFromLastPage} onLater={() => setLastPagePrompt(null)} /> : null}
      <TaskProgressModal
        task={taskProgress}
        open={taskModalOpen}
        onHide={() => setTaskModalOpen(false)}
        onClose={() => { setTaskModalOpen(false); setTaskProgress(null); }}
        onAction={() => {
          const targetId = taskProgress?.actionTargetId;
          const img = targetId ? images.find((item) => item.id === targetId) : null;
          if (img) selectImage(img);
          setGuidanceCompareMode("final");
          setTaskModalOpen(false);
          setTaskProgress(null);
        }}
      />
      <PageCropModal
        open={cropModalOpen}
        sessionId={sessionId}
        image={selected}
        onClose={() => setCropModalOpen(false)}
        onCropped={handlePageCropped}
        onSplit={handlePageSplit}
      />
      <div className="ai-progress-stack">
        <AiEraseProgress
          items={eraseJobs.items}
          summary={eraseJobs.summary}
          images={images}
          sessionId={sessionId}
          onView={viewEraseResult}
          onRetry={retryErase}
          onClear={eraseJobs.clearFinished}
        />
        <ImageGenProgress
          queue={genQueue.queue}
          summary={genQueue.summary}
          images={images}
          sessionId={sessionId}
          onView={viewGenResult}
          onRetry={(item) => genQueue.enqueue([{ sid: item.sid, id: item.id, name: item.name, request: item.request }])}
          onCancel={(item) => genQueue.cancel(item.key)}
          onClear={genQueue.clearFinished}
        />
      </div>
      {sourceFontOpen ? (
        <SourceFontDialog
          key={sessionId}
          sessionId={sessionId}
          projectPt={Number(bodyFontPt) || 0}
          preset={fontScalePreset}
          onApply={(settings) => { setSourceFontOpen(false); redrawAllPages(settings); }}
          onClose={() => setSourceFontOpen(false)}
        />
      ) : null}
      {fontCandidateKey && activeTab === "overlay" && selected ? (
        <FontCandidateDialog
          key={`${selected.id}:${fontCandidateKey}`}
          title={isGroupSelection ? `${groupKeys.length}개 박스` : overlayKeyLabel(fontCandidateKey)}
          currentPath={overlayRegionValue(overlayGuidance, fontCandidateKey).font_style === "etc" ? overlayRegionValue(overlayGuidance, fontCandidateKey).font_path : ""}
          load={(options) => loadFontCandidates(fontCandidateKey, options)}
          onPick={pickFontCandidate}
          onClose={() => setFontCandidateKey(null)}
        />
      ) : null}
      <ShortcutHelp open={helpOpen} activeTab={activeTab} onClose={() => setHelpOpen(false)} />
      {guidanceNotice ? (
        <div className="notice-backdrop" role="presentation" onClick={() => setGuidanceNotice(null)}>
          <div className="notice-dialog" role="dialog" aria-modal="true" aria-label={guidanceNotice.title} onClick={(event) => event.stopPropagation()}>
            <div className="notice-head">
              <strong>{guidanceNotice.title}</strong>
              <button className="icon-button" onClick={() => setGuidanceNotice(null)} title="닫기">×</button>
            </div>
            <div className="notice-list">
              {guidanceNotice.notices.map((item) => (
                <div className="notice-item" key={item.key}>
                  <strong>{item.title}</strong>
                  <p>{item.message}</p>
                  <em>{item.detail}</em>
                </div>
              ))}
            </div>
            <button className="primary wide" onClick={() => setGuidanceNotice(null)}>확인</button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
