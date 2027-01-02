import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import LiveNumberInput from "./LiveNumberInput.jsx";
import Konva from "konva";
import {
  OVERLAY_HANDLE_NAMES,
  OVERLAY_MIN_RECT_SIZE,
  HIDDEN_BOX_COLOR,
  isOverlayItemHidden,
  overlayItemKey,
  overlayItemLabel,
  overlayControlItems,
  overlayRegionColor,
  rectsApproximatelyEqual,
  regionDisplayRect,
  canRenderOverlayImage,
  baseRegionText,
  overlayRegionValue,
  overlayEraserRects,
  overlayItemFontSize,
  overlayWritingModeChoice,
  verticalColumnsText,
  pxToPt,
  ptToPx,
  strokePxToPt,
  strokePtToPx,
  stepFontPx,
  sourceRatioText,
  fontInputPx,
  strokeInputPx,
  api,
  overlayGuidancePayload,
  pinAutoLayoutOnFirstEdit,
  inferredRegionFontStyle,
  inferredRegionBold,
  regionBoldOn,
  boldPatch,
  overlayLayoutEntry,
  defaultOverlayGuidance,
  FONT_STYLES,
  nextFreeBoxKey,
  FREE_BOX_COLOR,
} from "./lib.js";
import GuidanceToolIcon from "./GuidanceToolIcon.jsx";
import RegionTypeBadge from "./RegionTypeBadge.jsx";
import { TEXT_BASED, regionProcessingBasis } from "./regionTypes.js";
import { createViewport } from "./viewportControls.js";
import TouchTextSelect from "./TouchTextSelect.jsx";
import { placeFocusPanel, placeQuickBar, placeSideToolbar, rotatedBounds } from "./quickBarPlace.js";
import { TOUCH_UI, canvasTouches, isPalmEvent, pinStageToCanvasTouches, shiftOn, watchLostTouchEnd } from "./touch.js";
import { clampRect, clampMovedRect, clampEditableRect } from "./overlayNormalize.js";
import { shortcutFor } from "./keymap.js";
import { liveHorizontalGeometry, liveVerticalGeometry } from "./liveText.js";
import { releasesZoom } from "./zoomRelease.js";
import { applySpanStyle, layoutRichText, lineRangeAt, normalizeSpans, selectionRects, shiftSpans, stylesFromSpans, wordRangeAt } from "./textSpans.js";

// 캔버스 왼쪽 도구. 텍스트 박스와 지우개는 한 번 더 누르면 선택으로 돌아간다.
const OVERLAY_TOOLS = [
  ["select", "선택", "박스를 눌러 고르고, 끌어서 옮깁니다 (Esc)"],
  ["hand", "화면 이동", "끌어서 화면을 옮깁니다. 박스는 움직이지 않습니다 (Space를 누른 채 끌어도 됩니다)"],
  ["textbox", "텍스트 박스 추가", `번역문이 없는 자리에 드래그해 박스를 그리고 글을 입력합니다. 선택 후 Delete로 삭제 (${shortcutFor("overlay", "tool", "textbox")})`],
  ["eraser", "지우개", `드래그해 영역 추가, 클릭으로 영역 선택 후 Delete (${shortcutFor("overlay", "tool", "eraser")})`],
];
const OVERLAY_TOOL_SHORT = { select: "선택", hand: "이동", textbox: "텍스트", eraser: "지우개" };

// 툴바 아이콘: 정렬 줄 모양 / 가로·세로쓰기 / 글자·외곽선 "A"
const ALIGN_LINES = {
  left: [[3, 15], [3, 10], [3, 15], [3, 8]],
  center: [[3, 15], [6, 12], [3, 15], [7, 11]],
  right: [[3, 15], [8, 15], [3, 15], [10, 15]],
};

// 세로쓰기는 정렬이 열의 세로 위치를 뜻하므로 버튼 설명에 함께 적는다.
export const ALIGN_OPTIONS = [
  ["left", "왼쪽 정렬 (L) · 세로쓰기 여러 열은 위쪽에 맞춤"],
  ["center", "가운데 정렬 (C) · 세로쓰기 여러 열은 세로 가운데에 맞춤"],
  ["right", "오른쪽 정렬 (R) · 세로쓰기 여러 열은 아래쪽에 맞춤"],
];

export function AlignIcon({ kind }) {
  return (
    <svg width="18" height="16" viewBox="0 0 18 16" aria-hidden="true">
      {ALIGN_LINES[kind].map(([x1, x2], index) => (
        <line key={index} x1={x1} x2={x2} y1={3 + index * 3.4} y2={3 + index * 3.4} stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
      ))}
    </svg>
  );
}

export function WritingIcon({ vertical }) {
  return vertical
    ? <span className="wm-icon vertical" aria-hidden="true"><i>가</i><i>나</i><i>다</i></span>
    : <span className="wm-icon" aria-hidden="true">가나다</span>;
}

function ColorLetterIcon({ color, outlined }) {
  return (
    <span className="color-letter" aria-hidden="true">
      <b className={outlined ? "outlined" : ""}>A</b>
      <i style={{ background: color }} />
    </span>
  );
}

const COLOR_PRESETS = [["#000000", "검정"], ["#ffffff", "흰색"]];

// 스타일 프리셋: 글자색·외곽선색·외곽선 두께를 한 번에 맞춘다. 기본값도 같은 기준이다(밝은 배경 없음, 어두운 배경 3).
const STYLE_PRESETS = [
  { id: "light-bg", label: "밝은 배경", hint: "검정 글자 · 외곽선 없음", style: { font_color: "#000000", stroke_color: "#ffffff", stroke_width: 0 } },
  { id: "dark-bg", label: "어두운 배경", hint: "검정 글자 · 흰 외곽선 3", style: { font_color: "#000000", stroke_color: "#ffffff", stroke_width: 3 } },
];
// 직전에 쓴 글꼴·색·외곽선 조합을 기억해 다른 박스에 한 번에 붙인다. 브라우저에 저장하며 프로젝트와 무관하다.
const LAST_STYLE_KEY = "overlay-last-style";
const LAST_STYLE_KEYS = ["font_style", "font_path", "custom_font_path", "font_weight", "font_bold", "font_italic", "font_color", "stroke_color", "stroke_width", "text_tremble", "char_size_jitter"];

const TREMBLE_STEPS = [
  { value: 0, label: "떨림" },
  { value: 0.35, label: "떨림 · 약" },
  { value: 0.55, label: "떨림 · 중" },
  { value: 0.9, label: "떨림 · 강" },
];
const JITTER_STEPS = [
  { value: 0, label: "크기변주" },
  { value: 0.12, label: "크기변주 · 약" },
  { value: 0.22, label: "크기변주 · 강" },
];

function nextEffectStep(steps, currentValue) {
  const num = Number(currentValue || 0);
  const idx = steps.findIndex((step) => Math.abs(step.value - num) < 0.03);
  return steps[(idx >= 0 ? idx + 1 : 1) % steps.length];
}

function currentEffectLabel(steps, currentValue) {
  const num = Number(currentValue || 0);
  if (num <= 0.01) return steps[0].label;
  const hit = steps.find((step) => Math.abs(step.value - num) < 0.03);
  return hit ? hit.label : `${steps[0].label} · ${num}`;
}

function readLastStyle() {
  try {
    const value = JSON.parse(window.localStorage.getItem(LAST_STYLE_KEY) || "null");
    return value && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

function writeLastStyle(value) {
  try { window.localStorage.setItem(LAST_STYLE_KEY, JSON.stringify(value)); } catch { /* 저장소를 못 쓰면 이번 화면에서만 유지 */ }
}

function describeLastStyle(style) {
  if (!style) return "아직 기억한 스타일이 없습니다";
  const parts = [];
  if (style.font_style) parts.push(style.font_style);
  if (style.font_color) parts.push(`글자 ${style.font_color}`);
  if (style.stroke_color) parts.push(`외곽선 ${style.stroke_color}`);
  if (style.stroke_width !== undefined && style.stroke_width !== "") parts.push(`두께 ${style.stroke_width}`);
  return parts.length ? `직전 스타일: ${parts.join(" · ")}` : "아직 기억한 스타일이 없습니다";
}

// 제자리 편집 글꼴: 렌더가 쓰는 폰트 파일(/fonts/<이름>)을 FontFace로 한 번만 불러 둔다.
const editorFontFaces = new Map();
const editorFontListeners = new Set();
let editorStyleFonts = null;
let editorFontSetsMap = null;
let editorFontScales = null;
let editorBoldNext = null;
let editorFontTrackings = null;

function editorFontFilename(fontPath) {
  return String(fontPath || "").replace(/\\/g, "/").split("/").pop() || "";
}

function editorStyleFontsForSet(fontSet) {
  if (fontSet && editorFontSetsMap?.[fontSet]) return editorFontSetsMap[fontSet];
  return editorStyleFonts || {};
}

function editorFontVisualScale(fontPath) {
  const name = editorFontFilename(fontPath);
  const scale = name ? Number(editorFontScales?.[name]) : NaN;
  return Number.isFinite(scale) && scale > 0 ? scale : 1;
}

function editorFontFamily(fontPath) {
  const name = editorFontFilename(fontPath);
  if (!name || typeof FontFace === "undefined") return null;
  let entry = editorFontFaces.get(name);
  if (!entry) {
    entry = { family: `overlay-edit-${editorFontFaces.size}`, ready: false };
    editorFontFaces.set(name, entry);
    const face = new FontFace(entry.family, `url("/fonts/${encodeURIComponent(name)}")`);
    face.load().then((loaded) => {
      document.fonts.add(loaded);
      entry.ready = true;
      editorFontListeners.forEach((fn) => fn());
    }).catch(() => { entry.failed = true; });
  }
  return entry.ready ? entry.family : null;
}

function loadEditorStyleFonts() {
  if (editorStyleFonts) return;
  editorStyleFonts = {};
  editorFontSetsMap = {};
  editorFontScales = {};
  editorBoldNext = {};
  fetch("/api/fonts").then((res) => res.json()).then((data) => {
    editorStyleFonts = data?.styles || {};
    editorFontScales = data?.scales || {};
    editorBoldNext = data?.bold_next || {};
    editorFontTrackings = data?.trackings || {};
    const setsMap = {};
    for (const item of (data?.font_sets || [])) {
      if (item?.id && item?.styles) setsMap[item.id] = item.styles;
    }
    editorFontSetsMap = setsMap;
    editorFontListeners.forEach((fn) => fn());
  }).catch(() => {});
}

// 렌더에 쓰인 수동값과 지금 수동값이 같은지(= 미리보기 이미지가 현재 편집 상태를 그린 것인지).
function overridesMatch(a, b) {
  const norm = (value) => (value === undefined || value === null || value === "" || value === false ? null : value);
  const keys = new Set([...Object.keys(a || {}), ...Object.keys(b || {})].filter((key) => !key.startsWith("_")));
  for (const key of keys) {
    const x = norm(a?.[key]);
    const y = norm(b?.[key]);
    if (x === y) continue;
    if (x != null && y != null && typeof x !== "object" && Number.isFinite(Number(x)) && Number(x) === Number(y)) continue;
    if (JSON.stringify(x) !== JSON.stringify(y)) return false;
  }
  return true;
}

let measureCanvas = null;
function measureEditorText(font, letterSpacingPx, lines) {
  measureCanvas = measureCanvas || document.createElement("canvas");
  const ctx = measureCanvas.getContext("2d");
  ctx.font = font;
  try { ctx.letterSpacing = `${letterSpacingPx}px`; } catch (_e) { /* 구형 브라우저 */ }
  const probe = ctx.measureText("가Ag");
  return {
    widths: lines.map((line) => ctx.measureText(line).width),
    ascent: probe.fontBoundingBoxAscent,
    descent: probe.fontBoundingBoxDescent,
  };
}

// 부분 스타일 배치용 측정: 폭과 기준선에서 잰 잉크·글꼴 높이
function measureEditorRun(font, letterSpacingPx, text) {
  measureCanvas = measureCanvas || document.createElement("canvas");
  const ctx = measureCanvas.getContext("2d");
  ctx.font = font;
  try { ctx.letterSpacing = `${letterSpacingPx}px`; } catch (_e) { /* 구형 브라우저 */ }
  const m = ctx.measureText(text);
  return {
    width: m.width,
    inkTop: m.actualBoundingBoxAscent,
    inkBottom: m.actualBoundingBoxDescent,
    ascent: m.fontBoundingBoxAscent,
    descent: m.fontBoundingBoxDescent,
  };
}

// 제자리 편집에서 글자 입력을 가이던스(=미리보기 렌더 요청·실행 취소 기록)에 모아 반영하는 지연
const EDITOR_COMMIT_DELAY_MS = 120;
// 편집 글자 그림이 이보다 늦으면 브라우저 글자로 먼저 보여 준다(그림이 오면 다시 그림으로 바꾼다).
const LIVE_TEXT_WAIT_MS = 400;

// 편집 중에도 캔버스를 다시 그릴 필요가 없는 영역 값(글·글자 스타일). 이것만 바뀌면 Konva 재구성을 건너뛴다.
const EDITOR_TEXT_STYLE_KEYS = new Set([
  "text_override", "text_spans", "blank_lines", "font_size", "font_size_delta", "font_style", "font_path", "custom_font_path", "font_weight",
  "font_bold", "font_italic",
  "font_color", "stroke_color", "stroke_width", "text_align", "force_horizontal", "force_vertical",
  "text_tremble", "char_size_jitter",
]);

// 직접 친 글. 빈 줄이 있으면 렌더러가 그 줄 자리를 비우게 표시한다(표시가 없는 예전 글의 빈 줄은 그리지 않는다).
function typedText(text) {
  const blank = text.trim() !== "" && text.split("\n").some((line) => !line.trim());
  return { text_override: text, blank_lines: blank ? true : undefined };
}

function onlyEditorTextStyleChanged(prev, next, rid) {
  if (!prev || !next || rid == null) return false;
  if (prev === next) return true;
  const prevKeys = Object.keys(prev);
  for (const key of new Set([...prevKeys, ...Object.keys(next)])) {
    if (key === "regions") continue;
    if (prev[key] !== next[key]) return false;
  }
  const a = prev.regions || {};
  const b = next.regions || {};
  for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
    if (a[key] === b[key]) continue;
    if (key !== String(rid)) return false;
    const ra = a[key] || {};
    const rb = b[key] || {};
    for (const field of new Set([...Object.keys(ra), ...Object.keys(rb)])) {
      if (ra[field] !== rb[field] && !EDITOR_TEXT_STYLE_KEYS.has(field)) return false;
    }
  }
  return true;
}

// 클릭/더블클릭의 미세한 흔들림을 이동으로 저장하지 않기 위한 화면 px 기준
const DRAG_COMMIT_THRESHOLD_PX = 3;

// 회전 핸들을 Shift와 함께 끌면 이 각도 단위로 맞춘다.
const ROTATION_SNAP_DEG = 15;

// 누르고 있는 동안만 보기를 바꾸는 키(\\)를 글자로 받아야 하는 입력칸인지. 체크박스 같은 칸은 해당하지 않는다.
function typesText(target) {
  if (!(target instanceof Element)) return false;
  if (target.tagName === "INPUT") return !["checkbox", "radio", "range", "color", "button"].includes(target.type);
  return ["TEXTAREA", "SELECT"].includes(target.tagName) || Boolean(target.isContentEditable);
}

// 세로쓰기 입력창에서 글자와 띄어쓰기가 실제로 차지하는 높이(글자 크기 대비). 글꼴마다 달라, 렌더와 같은 간격으로 맞추려면 재야 한다.
// 그려 둔 글자가 없을 때 쓰는 세로쓰기 글자 간격(글자 크기 대비). 렌더러 vertical_line_offsets의 보통 값이다.
const VERTICAL_STEP_RATIO = 0.94;
const verticalAdvanceCache = new Map();
function verticalAdvances(familyCss, weight) {
  const key = `${weight} ${familyCss}`;
  if (!verticalAdvanceCache.has(key)) {
    const probe = document.createElement("span");
    Object.assign(probe.style, { position: "absolute", visibility: "hidden", whiteSpace: "pre", writingMode: "vertical-rl", textOrientation: "upright", letterSpacing: "0", fontFamily: familyCss, fontWeight: String(weight), fontSize: "100px" });
    document.body.append(probe);
    const heightOf = (text) => { probe.textContent = text; return probe.getBoundingClientRect().height / 100; };
    const glyph = heightOf("가") || 1;
    const space = heightOf("가 가") - glyph * 2;
    probe.remove();
    verticalAdvanceCache.set(key, { glyph, space });
  }
  return verticalAdvanceCache.get(key);
}

// 집중 배치의 도구 창(CSS .overlay-focus-panel의 폭과 같다)
const FOCUS_PANEL_WIDTH = 346;
const FOCUS_PANEL_HEIGHT_GUESS = 400;
const FOCUS_PANEL_INSET_LEFT = 50; // 왼쪽 세로 도구 막대 자리
const FOCUS_PANEL_INSET_BOTTOM = 52; // 오른쪽 아래 배율 조작 자리
const FOCUS_ON_CLICK_KEY = "comic-translator-overlay-focus-on-click";
// 선택한 박스 옆에 원문 조각을 띄울지(일본어를 함께 보고 싶은 사람용, 기본 끔). 브라우저에 저장한다.
const SOURCE_PEEK_KEY = "comic-translator-overlay-source-peek";
const SOURCE_PEEK_GAP = 10;
const SOURCE_PEEK_MIN_WIDTH = 90;
// 빠른 크기 막대의 첫 측정 전 크기 추정값(px)
const QUICK_BAR_SIZE_GUESS = [430, 56];
// 원문 조각 여백(원본 이미지 px): 영역 긴 변의 12%, 최소 16px. 영역 사각형이 글자에 딱 붙어 가장자리 글자가 잘려 보이지 않게 한다.
const SOURCE_PEEK_PAD_RATIO = 0.12;
const SOURCE_PEEK_PAD_MIN = 16;
// 박스 위 회전 손잡이까지의 거리(화면 px)
const ROTATION_HANDLE_OFFSET = 30;
const ROTATION_HANDLE_RADIUS = TOUCH_UI ? 11 : 7;
// 편집 툴바 배치: 박스 위 간격(회전 손잡이를 가리지 않는 값), 박스 아래 간격, 화면 가장자리 여백, 첫 측정 전 높이 추정값(px)
const TOOLBAR_GAP_ABOVE = ROTATION_HANDLE_OFFSET + 14;
const TOOLBAR_GAP_BELOW = 10;
const TOOLBAR_VIEWPORT_MARGIN = 4;
const TOOLBAR_HEIGHT_GUESS = 300;
// 세로쓰기는 글이 위아래로 길어지므로 툴바를 세로로 접어 박스 옆에 둔다: 폭, 박스와의 간격, 첫 측정 전 높이 추정값(px)
const SIDE_TOOLBAR_WIDTH = TOUCH_UI ? 300 : 248;
const SIDE_TOOLBAR_GAP = ROTATION_HANDLE_RADIUS + 9;
const SIDE_TOOLBAR_HEIGHT_GUESS = 440;
// 캔버스 왼쪽 도구 칸 폭(px)
const LOCAL_TOOLS_WIDTH = 56;
// 보이는 화면이 이보다 많이 줄면 화면 키보드가 뜬 것으로 본다(px). 외장 키보드의 보조 막대는 이보다 낮다.
const KEYBOARD_MIN_HEIGHT = 120;
// 렌더 이미지와 글자를 지운 배경의 채널 차이가 이 값 이상이면 글자 픽셀로 본다(JPEG 잡음은 넘지 않는 값).
const TEXT_INK_DIFF = 40;

const OverlayCanvas = forwardRef(function OverlayCanvas({ image, overlayGuidance, setOverlayGuidance, selectedRegionId, setSelectedRegionId, extraSelectedIds = [], onToggleRegion, onSelectRegions, onFocusRect, onMatchAllFontSize, onOpenFontCandidates, setStatus, onRequestApply, tool = "select", setTool, readOnly = false, fontSet = "editorial_light", sessionId = "", fontPath = "", onUndo = null, quickStyle = null, focusLayout = false, focusPanel = null, focusSource = false }, ref) {
  const hostRef = useRef(null);
  const stageRef = useRef(null);
  const imageObjRef = useRef(null);
  // 글자를 지운 배경(복원 패치 반영본 또는 masked.jpg). 제자리 편집 중 구워진 글자를 가리는 데 쓴다.
  const maskImgRef = useRef(null);
  // 누르고 있는 동안만 바꾸는 보기. "clean"은 경계선 없이 완성된 모습, "original"은 같은 자리의 원본.
  const [peek, setPeek] = useState(null);
  const peekRef = useRef(null);
  peekRef.current = peek;
  const originalImgRef = useRef(null);
  const transformRef = useRef({ scale: 1, x: 0, y: 0 });
  const dragRef = useRef(null);
  const dragSeqRef = useRef(0);
  const [viewTick, setViewTick] = useState(0);
  const [colorPopover, setColorPopover] = useState(null);
  const [lastStyle, setLastStyle] = useState(readLastStyle);
  const floatingEditorRef = useRef(null);
  // 편집 툴바는 박스 바로 위에 띄운다. 높이는 화면 폭에 따라 줄바꿈으로 달라지므로 그릴 때마다 잰다.
  const toolbarRef = useRef(null);
  const quickBarRef = useRef(null);
  const [quickBarSize, setQuickBarSize] = useState(QUICK_BAR_SIZE_GUESS);
  const [toolbarHeight, setToolbarHeight] = useState(TOOLBAR_HEIGHT_GUESS);
  const [sideToolbarHeight, setSideToolbarHeight] = useState(SIDE_TOOLBAR_HEIGHT_GUESS);
  const floatingEditorStateRef = useRef(null);
  const onFocusRectRef = useRef(null);
  onFocusRectRef.current = onFocusRect;
  const focusOpenedAtRef = useRef(0);
  // 박스를 한 번 누르면 그 박스로 확대한다(기본 켬). 끄면 선택만 한다. 글 편집은 더블클릭이나 Enter.
  const [focusOnClick, setFocusOnClick] = useState(() => {
    try { return window.localStorage.getItem(FOCUS_ON_CLICK_KEY) !== "0"; } catch { return true; }
  });
  const [sourcePeek, setSourcePeek] = useState(() => {
    try { return window.localStorage.getItem(SOURCE_PEEK_KEY) === "1"; } catch { return false; }
  });
  // OCR 인덱스 시트 원본 크기(배경으로 잘라 보이려면 전체 크기가 필요하다). 주소가 바뀔 때만 다시 읽는다.
  const [sheetDims, setSheetDims] = useState(null);
  const sheetUrl = sourcePeek ? image?.indexed_sheet_url || null : null;
  useEffect(() => {
    if (!sheetUrl || sheetDims?.url === sheetUrl) return undefined;
    let cancelled = false;
    const img = new window.Image();
    img.onload = () => { if (!cancelled) setSheetDims({ url: sheetUrl, w: img.naturalWidth, h: img.naturalHeight }); };
    img.src = sheetUrl;
    return () => { cancelled = true; };
  }, [sheetUrl]);
  const focusOnClickRef = useRef(focusOnClick && !focusLayout);
  // 집중 배치에서는 한 번 누르면 여백에 도구 창을 띄우고, 확대는 더블클릭으로만 한다.
  focusOnClickRef.current = focusOnClick && !focusLayout;
  const focusPanelRef = useRef(null);
  const [focusPanelHeight, setFocusPanelHeight] = useState(FOCUS_PANEL_HEIGHT_GUESS);
  const overlayLayerRef = useRef(null);
  const previewNodeRef = useRef(null);
  const imageRef = useRef(image);
  const overlayRef = useRef(overlayGuidance);
  const selectedRegionRef = useRef(selectedRegionId);
  const extraSelectedRef = useRef(extraSelectedIds);
  extraSelectedRef.current = extraSelectedIds;
  const onToggleRegionRef = useRef(onToggleRegion);
  onToggleRegionRef.current = onToggleRegion;
  const onSelectRegionsRef = useRef(onSelectRegions);
  onSelectRegionsRef.current = onSelectRegions;
  const loadedPageKeyRef = useRef("");
  const [floatingEditor, setFloatingEditor] = useState(null);
  floatingEditorStateRef.current = floatingEditor;
  const [floatingDraft, setFloatingDraft] = useState("");
  // 글자마다 다른 글꼴·크기·색(부분 스타일). 입력하는 대로 원래 글자를 따라 옮긴다.
  const [floatingSpans, setFloatingSpans] = useState([]);
  const draftRef = useRef({ text: "", spans: [] });
  function setEditorDraft(text, spans) {
    const next = normalizeSpans(spans, text.length);
    draftRef.current = { text, spans: next };
    setFloatingDraft(text);
    setFloatingSpans(next);
  }
  const richGeoRef = useRef(null);
  // 편집 상자의 자리와 회전. 누른 화면 좌표를 회전 전 편집 상자 좌표로 되돌릴 때 쓴다.
  const editorSpaceRef = useRef(null);
  // 편집 중 글자 배치 기준(열 때의 렌더 기록). editorSnapshotFrom 참고.
  const editorSnapshotRef = useRef(null);
  // 입력은 입력창 상태로 바로 그리고, 가이던스 반영은 잠깐 모아서(EDITOR_COMMIT_DELAY_MS) 한 번에 한다.
  const editorCommitTimerRef = useRef(null);
  const editorPendingTextRef = useRef(null);
  const editorComposingRef = useRef(false);
  const [editorCaret, setEditorCaret] = useState({ start: 0, end: 0, dir: "none", focused: false });
  const editorTextareaRef = useRef(null);
  // 편집 중 글자를 최종 렌더러가 그린 그림. {rid, text, bitmap, rect, center, rotation, carets}
  const [liveText, setLiveText] = useState(null);
  // 그림을 기다리다 늦거나 실패한 박스 키. 이때는 브라우저 글자로 보여 준다.
  const [liveFallback, setLiveFallback] = useState(null);
  const editorCoveredRef = useRef(false);
  const liveCanvasRef = useRef(null);
  const liveQueueRef = useRef({ busy: false, next: null, sent: null, serial: 0 });
  useEffect(() => {
    // 프로그램으로 바꾼 선택(setSelectionRange 등)도 커서에 반영한다.
    const onSelectionChange = () => {
      const el = editorTextareaRef.current;
      if (!el) return;
      const focused = document.activeElement === el;
      setEditorCaret((current) => (
        current.start === el.selectionStart && current.end === el.selectionEnd && current.focused === focused
          ? current
          : { start: el.selectionStart, end: el.selectionEnd, dir: el.selectionDirection, focused }
      ));
    };
    document.addEventListener("selectionchange", onSelectionChange);
    return () => document.removeEventListener("selectionchange", onSelectionChange);
  }, []);
  const [, setFontTick] = useState(0);
  useEffect(() => {
    const listener = () => setFontTick((tick) => tick + 1);
    editorFontListeners.add(listener);
    loadEditorStyleFonts();
    return () => { editorFontListeners.delete(listener); };
  }, []);
  const eraserActive = tool === "eraser";
  const toolRef = useRef(tool);
  toolRef.current = tool;
  const eraserActiveRef = useRef(eraserActive);
  eraserActiveRef.current = eraserActive;
  // 텍스트 박스 도구: 드래그한 자리에 번역·영역과 무관한 자유 텍스트 박스를 만든다.
  const textBoxActive = tool === "textbox";
  const textBoxActiveRef = useRef(textBoxActive);
  textBoxActiveRef.current = textBoxActive;
  // 새로 만든 박스는 수동값이 반영된 다음 렌더에서 편집기를 연다.
  const pendingEditKeyRef = useRef(null);
  // 지우개 도구에서 클릭으로 고른 eraser rect 번호. Delete로 지운다.
  const [selectedEraser, setSelectedEraser] = useState(null);
  const selectedEraserRef = useRef(null);
  const suppressStagePointerUntilRef = useRef(0);
  const setStatusRef = useRef(setStatus);
  setStatusRef.current = setStatus;
  const [zoomHud, setZoomHud] = useState({ percent: 100, isFit: true, ready: false });
  const onUndoRef = useRef(onUndo);
  onUndoRef.current = onUndo;
  const vpRef = useRef(null);
  if (!vpRef.current) {
    vpRef.current = createViewport({
      getHost: () => hostRef.current,
      getImage: () => imageObjRef.current,
      getKey: () => (imageObjRef.current ? viewKey(imageObjRef.current) : imageKey()),
      fitPadding: 0.96,
      redraw: () => draw(),
      onStatus: (text) => setStatusRef.current?.(text),
      isPanTool: () => toolRef.current === "hand",
      // 두 손가락 확대가 시작되면 첫 손가락이 끌던 박스를 제자리에 둔다
      onGestureStart: () => {
        dragRef.current = null;
        clearPreviewRect();
      },
      onMultiTap: (count) => { if (count === 3) onUndoRef.current?.(); },
    });
  }

  function selectEraserIndex(index) {
    selectedEraserRef.current = index;
    setSelectedEraser(index);
  }

  function selectRegionId(nextId) {
    setSelectedRegionId(nextId);
  }

  useEffect(() => {
    imageRef.current = image;
    overlayRef.current = overlayGuidance;
    selectedRegionRef.current = selectedRegionId;
    const pendingKey = pendingEditKeyRef.current;
    if (pendingKey && overlayGuidance?.regions?.[pendingKey]) {
      pendingEditKeyRef.current = null;
      openFloatingEditor(pendingKey, true);
    }
  }, [image, overlayGuidance, selectedRegionId]);

  // 페이지 단위 key. final_url의 ?v= 버전이 바뀌어도 같은 페이지면 zoom/pan을 유지한다.
  function imageKey() {
    const current = imageRef.current || {};
    return `${current.id || ""}:${current.input_url || ""}`;
  }

  function viewKey(img) {
    return `${imageKey()}|${img.width}x${img.height}`;
  }

  function toStageRect(rect) {
    const t = transformRef.current;
    return { x: t.x + rect[0] * t.scale, y: t.y + rect[1] * t.scale, width: rect[2] * t.scale, height: rect[3] * t.scale };
  }

  function toStageRotatedRect(rect, angleDeg = 0) {
    const stageRect = toStageRect(rect);
    if (!angleDeg) return stageRect;
    return {
      x: stageRect.x + stageRect.width / 2,
      y: stageRect.y + stageRect.height / 2,
      width: stageRect.width,
      height: stageRect.height,
      offsetX: stageRect.width / 2,
      offsetY: stageRect.height / 2,
      rotation: angleDeg,
    };
  }

  function pointerToImage(stage) {
    const p = stage.getPointerPosition();
    const t = transformRef.current;
    return { x: Math.round((p.x - t.x) / t.scale), y: Math.round((p.y - t.y) / t.scale) };
  }

  function eventClientPoint(event) {
    const source = event?.evt || event;
    const point = canvasTouches(source?.touches, hostRef.current)[0] || canvasTouches(source?.changedTouches, hostRef.current)[0] || source;
    if (point?.clientX == null || point?.clientY == null) return null;
    return { x: point.clientX, y: point.clientY };
  }

  function eventToImage(event) {
    const container = stageRef.current?.container?.();
    if (!container) return null;
    const point = eventClientPoint(event);
    if (!point) return null;
    const bounds = container.getBoundingClientRect();
    const t = transformRef.current;
    return {
      x: Math.round((point.x - bounds.left - t.x) / t.scale),
      y: Math.round((point.y - bounds.top - t.y) / t.scale),
    };
  }

  function dragMovedEnough(drag, event) {
    if (!drag?.startClient) return true;
    const point = eventClientPoint(event);
    if (!point) return false;
    return Math.hypot(point.x - drag.startClient.x, point.y - drag.startClient.y) >= DRAG_COMMIT_THRESHOLD_PX;
  }

  function isFloatingEditorEvent(event) {
    const node = floatingEditorRef.current;
    // Konva 이벤트의 target은 DOM 노드가 아니라 Konva 노드라, 원래 DOM 이벤트(evt)의 target만 쓴다.
    const target = event?.evt?.target ?? event?.target ?? null;
    return Boolean(node && target instanceof Node && node.contains(target));
  }

  function setStageCursor(cursor) {
    const container = stageRef.current?.container?.();
    if (container) container.style.cursor = cursor;
  }

  function toggleEraserTool() {
    setTool?.(eraserActiveRef.current ? "select" : "eraser");
  }

  function toggleTextBoxTool() {
    setTool?.(textBoxActiveRef.current ? "select" : "textbox");
  }

  function resizeCursorForHandle(handle) {
    if (handle === "nw" || handle === "se") return "nwse-resize";
    if (handle === "ne" || handle === "sw") return "nesw-resize";
    if (handle === "n" || handle === "s") return "ns-resize";
    if (handle === "e" || handle === "w") return "ew-resize";
    return "default";
  }

  function rectFromPoints(start, end) {
    const x1 = Math.min(start.x, end.x);
    const y1 = Math.min(start.y, end.y);
    const x2 = Math.max(start.x, end.x);
    const y2 = Math.max(start.y, end.y);
    return [x1, y1, x2 - x1, y2 - y1];
  }

  function selectedSafeRect() {
    const rid = selectedRegionRef.current;
    const region = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === String(rid));
    if (!region) return null;
    return regionDisplayRect(region);
  }

  function pointInRect(point, rect) {
    if (!rect) return false;
    const [x, y, w, h] = rect;
    return point.x >= x && point.x <= x + w && point.y >= y && point.y <= y + h;
  }

  function unrotatePoint(point, rect, angleDeg) {
    const [x, y, w, h] = rect;
    const cx = x + w / 2;
    const cy = y + h / 2;
    const angle = -Number(angleDeg || 0) * Math.PI / 180;
    const dx = point.x - cx;
    const dy = point.y - cy;
    return {
      x: cx + dx * Math.cos(angle) - dy * Math.sin(angle),
      y: cy + dx * Math.sin(angle) + dy * Math.cos(angle),
    };
  }

  function pointInRotatedRect(point, rect, angleDeg = 0) {
    return pointInRect(unrotatePoint(point, rect, angleDeg), rect);
  }

  function handlePoints(rect) {
    const [x, y, w, h] = rect;
    return {
      nw: [x, y],
      n: [x + w / 2, y],
      ne: [x + w, y],
      e: [x + w, y + h / 2],
      se: [x + w, y + h],
      s: [x + w / 2, y + h],
      sw: [x, y + h],
      w: [x, y + h / 2],
    };
  }

  function rotatedPoint(point, rect, angleDeg) {
    const angle = Number(angleDeg || 0) * Math.PI / 180;
    if (!angle) return point;
    const [x, y, w, h] = rect;
    const cx = x + w / 2;
    const cy = y + h / 2;
    const dx = point[0] - cx;
    const dy = point[1] - cy;
    return [
      cx + dx * Math.cos(angle) - dy * Math.sin(angle),
      cy + dx * Math.sin(angle) + dy * Math.cos(angle),
    ];
  }

  function rotationForRegion(rid) {
    const value = Number(overlayRegionValue(overlayRef.current, rid).rotation_deg || 0);
    return Number.isFinite(value) ? Math.max(-45, Math.min(45, value)) : 0;
  }

  function rotationHandlePointOn(side, rect, angleDeg) {
    const [x, y, w, h] = rect;
    const offset = ROTATION_HANDLE_OFFSET / Math.max(0.1, transformRef.current.scale || 1);
    const handleY = side === "bottom" ? y + h + offset : side === "inside" ? y + offset : y - offset;
    return rotatedPoint([x + w / 2, handleY], rect, angleDeg);
  }

  // 회전 손잡이 자리: 박스 위가 기본이고, 캔버스 밖으로 잘리면 박스 아래, 아래도 잘리면 박스 안쪽 위에 둔다.
  // 끄는 동안에는 손잡이가 반대편으로 튀지 않게 잡은 쪽을 지킨다.
  function rotationHandleSide(rect, angleDeg = 0) {
    const drag = dragRef.current;
    if (drag?.mode === "rotate" && drag.active && drag.handleSide) return drag.handleSide;
    const host = hostRef.current;
    if (!host) return "top";
    const margin = ROTATION_HANDLE_RADIUS + 2;
    return ["top", "bottom", "inside"].find((side) => {
      const [hx, hy] = rotationHandlePointOn(side, rect, angleDeg);
      const spot = toStageRect([hx, hy, 0, 0]);
      return spot.x >= margin && spot.y >= margin && spot.x <= host.clientWidth - margin && spot.y <= host.clientHeight - margin;
    }) || "top";
  }

  function rotationHandlePoint(rect, angleDeg = 0) {
    return rotationHandlePointOn(rotationHandleSide(rect, angleDeg), rect, angleDeg);
  }

  function rotationHandleAt(point, rect, angleDeg = 0) {
    if (!rect) return false;
    const [hx, hy] = rotationHandlePoint(rect, angleDeg);
    const threshold = Math.max(8, (TOUCH_UI ? 24 : 12) / Math.max(0.1, transformRef.current.scale || 1));
    return Math.hypot(point.x - hx, point.y - hy) <= threshold;
  }

  function rotationAngleForPoint(point, rect, snap = false, side = "top") {
    const [x, y, w, h] = rect;
    const cx = x + w / 2;
    const cy = y + h / 2;
    let deg = Math.atan2(point.y - cy, point.x - cx) * 180 / Math.PI + (side === "bottom" ? -90 : 90);
    // -180〜180으로 맞춰야 45도를 넘겨 끌 때 반대쪽 끝으로 튀지 않는다.
    deg = ((deg + 540) % 360) - 180;
    if (snap) deg = Math.round(deg / ROTATION_SNAP_DEG) * ROTATION_SNAP_DEG;
    return Math.max(-45, Math.min(45, Math.round(deg)));
  }

  // 크기 조절 점을 잡는 거리(이미지 px). 손가락은 넓게 잡되, 작은 박스에서 옮길 자리가 남게 짧은 변의 1/4까지만 넓힌다.
  function grabRadius(rect, px) {
    const scale = Math.max(0.1, transformRef.current.scale);
    const base = Math.max(6, px / scale);
    return TOUCH_UI ? Math.max(base, Math.min(22 / scale, Math.min(rect[2], rect[3]) / 4)) : base;
  }

  function handleAt(point, rect) {
    if (!rect) return null;
    if (rect[2] < OVERLAY_MIN_RECT_SIZE || rect[3] < OVERLAY_MIN_RECT_SIZE) return null;
    const threshold = grabRadius(rect, 10);
    const points = handlePoints(rect);
    return OVERLAY_HANDLE_NAMES.find((name) => {
      const [x, y] = points[name];
      return Math.abs(point.x - x) <= threshold && Math.abs(point.y - y) <= threshold;
    }) || edgeHandleAt(point, rect, threshold);
  }

  function rotatedHandleAt(point, rect, angleDeg = 0) {
    if (!rect) return null;
    if (!angleDeg) return handleAt(point, rect);
    if (rect[2] < OVERLAY_MIN_RECT_SIZE || rect[3] < OVERLAY_MIN_RECT_SIZE) return null;
    const threshold = grabRadius(rect, 12);
    const points = handlePoints(rect);
    const corner = OVERLAY_HANDLE_NAMES.find((name) => {
      const [x, y] = rotatedPoint(points[name], rect, angleDeg);
      return Math.abs(point.x - x) <= threshold && Math.abs(point.y - y) <= threshold;
    });
    if (corner) return corner;
    return edgeHandleAt(unrotatePoint(point, rect, angleDeg), rect, threshold);
  }

  function edgeHandleAt(point, rect, threshold = Math.max(5, 8 / Math.max(0.1, transformRef.current.scale))) {
    if (!rect) return null;
    if (rect[2] < OVERLAY_MIN_RECT_SIZE || rect[3] < OVERLAY_MIN_RECT_SIZE) return null;
    const [x, y, w, h] = rect;
    const x2 = x + w;
    const y2 = y + h;
    const withinX = point.x >= x - threshold && point.x <= x2 + threshold;
    const withinY = point.y >= y - threshold && point.y <= y2 + threshold;
    if (Math.abs(point.x - x) <= threshold && withinY) return "w";
    if (Math.abs(point.x - x2) <= threshold && withinY) return "e";
    if (Math.abs(point.y - y) <= threshold && withinX) return "n";
    if (Math.abs(point.y - y2) <= threshold && withinX) return "s";
    return null;
  }

  function resizedRectFromHandle(startRect, handle, point) {
    const [x, y, w, h] = startRect;
    const x2 = x + w;
    const y2 = y + h;
    if (handle === "nw") return rectFromPoints({ x: x2, y: y2 }, point);
    if (handle === "n") return rectFromPoints({ x, y: y2 }, { x: x2, y: point.y });
    if (handle === "ne") return rectFromPoints({ x, y: y2 }, point);
    if (handle === "e") return rectFromPoints({ x, y }, { x: point.x, y: y2 });
    if (handle === "se") return rectFromPoints({ x, y }, point);
    if (handle === "s") return rectFromPoints({ x, y }, { x: x2, y: point.y });
    if (handle === "sw") return rectFromPoints({ x: x2, y }, point);
    if (handle === "w") return rectFromPoints({ x: x2, y }, { x: point.x, y: y2 });
    return startRect;
  }

  function regionDisplayRect(region) {
    const rid = overlayItemKey(region);
    const override = overlayRegionValue(overlayRef.current, rid);
    return override.safe_text_rect || region?.safe_text_rect || region?.bubble_rect || region?.unboxed_rect || region?.source_rect || null;
  }

  const labelSpotsRef = useRef([]); // 화면에 그린 번호표 자리(스테이지 좌표, 뒤쪽이 위)
  function findRegionAt(point) {
    const selectedKey = selectedRegionRef.current ? String(selectedRegionRef.current) : null;
    if (selectedKey) {
      const selectedRegion = overlayControlItems(imageRef.current, overlayRef.current).find((region) => overlayItemKey(region) === selectedKey);
      const selectedRect = selectedRegion ? regionDisplayRect(selectedRegion) : null;
      const selectedRotation = selectedRect ? rotationForRegion(selectedKey) : 0;
      if (
        selectedRegion
        && selectedRect
        && (
          rotationHandleAt(point, selectedRect, selectedRotation)
          || rotatedHandleAt(point, selectedRect, selectedRotation)
          || pointInRotatedRect(point, selectedRect, selectedRotation)
        )
      ) {
        return selectedRegion;
      }
    }
    // 번호표(R 번호·글자 크기)는 박스 밖에 있고 다른 박스 위에 놓일 수도 있으므로, 위에 그린 것부터 박스보다 먼저 본다.
    const { x: offsetX, y: offsetY, scale } = transformRef.current;
    const stageX = point.x * scale + offsetX;
    const stageY = point.y * scale + offsetY;
    const spot = labelSpotsRef.current.findLast((item) => stageX >= item.x && stageX <= item.x + item.w && stageY >= item.y && stageY <= item.y + item.h);
    const labeled = spot && overlayControlItems(imageRef.current, overlayRef.current).find((region) => overlayItemKey(region) === spot.key);
    if (labeled) return labeled;
    return [...overlayControlItems(imageRef.current, overlayRef.current)].reverse().find((region) => {
      const rect = regionDisplayRect(region);
      if (!rect) return false;
      const [x, y, w, h] = rect;
      return point.x >= x && point.x <= x + w && point.y >= y && point.y <= y + h;
    });
  }

  function updateRegionOverride(rid, patch, historyKey = null) {
    const key = String(rid);
    setOverlayGuidance((current) => {
      const previousRegion = ((current || {}).regions || {})[key] || {};
      const patchValue = typeof patch === "function" ? patch(previousRegion) : patch;
      return {
        ...(current || { regions: {} }),
        regions: {
          ...((current || {}).regions || {}),
          [key]: {
            ...previousRegion,
            ...(patchValue || {}),
          },
        },
      };
    }, historyKey ? { historyKey } : undefined);
  }

  function addEraserRect(rect) {
    const img = imageObjRef.current;
    const clamped = img ? clampRect(rect, img) : rect;
    if (!clamped || clamped[2] < 4 || clamped[3] < 4) return;
    setOverlayGuidance((current) => ({
      ...(current || { regions: {} }),
      eraser_rects: [
        ...overlayEraserRects(current),
        clamped.map((value) => Math.round(Number(value) || 0)),
      ],
    }));
    setStatus(`지우개 ${clamped[2]}×${clamped[3]} 적용`);
  }

  // 자유 텍스트 박스를 만들고 바로 글 편집을 연다. 글을 비워 두면 렌더에는 아무것도 그리지 않는다.
  function addFreeTextBox(rect) {
    const img = imageObjRef.current;
    const clamped = img ? clampRect(rect, img) : rect;
    if (!clamped || clamped[2] < OVERLAY_MIN_RECT_SIZE || clamped[3] < OVERLAY_MIN_RECT_SIZE) {
      setStatus("텍스트 박스가 너무 작습니다. 조금 더 크게 드래그하세요.");
      return;
    }
    const key = nextFreeBoxKey(overlayRef.current);
    setOverlayGuidance((current) => ({
      ...(current || { regions: {} }),
      regions: {
        ...((current || {}).regions || {}),
        [key]: { text_override: "", safe_text_rect: clamped.map((value) => Math.round(Number(value) || 0)) },
      },
    }));
    pendingEditKeyRef.current = key;
    setTool?.("select");
    setStatus(`텍스트 박스 T${key.slice(key.indexOf(":") + 1)} 추가: 글을 입력하세요 (Delete로 삭제)`);
  }

  function eraserIndexAt(point) {
    const rects = overlayEraserRects(overlayRef.current);
    for (let index = rects.length - 1; index >= 0; index -= 1) {
      if (pointInRect(point, rects[index])) return index;
    }
    return null;
  }

  function deleteSelectedEraser() {
    const index = selectedEraserRef.current;
    const rects = overlayEraserRects(overlayRef.current);
    if (index == null || index < 0 || index >= rects.length) {
      selectEraserIndex(null);
      return false;
    }
    setOverlayGuidance((current) => ({
      ...(current || { regions: {} }),
      eraser_rects: overlayEraserRects(current).filter((_rect, itemIndex) => itemIndex !== index),
    }));
    selectEraserIndex(null);
    setStatus(`지우개 영역 ${index + 1} 삭제`);
    return true;
  }

  // 박스 라벨 자리: 기본은 박스 위. 이미 놓인 라벨이나 다른 박스와 겹치면 박스 아래로 내리고,
  // 둘 다 겹치면 덜 겹치는 쪽에 둔다. 고른 박스의 라벨이 먼저 자리를 잡는다.
  function placeBoxLabels(labels) {
    const placed = [];
    const boxes = labels.map((item) => ({ x: item.box.x, y: item.box.y, w: item.box.width, h: item.box.height, owner: item }));
    const overlapArea = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x))
      * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
    const cost = (spot, item) => [...placed, ...boxes.filter((box) => box.owner !== item)]
      .reduce((sum, other) => sum + overlapArea(spot, other), 0);
    [...labels]
      .sort((a, b) => b.rank - a.rank)
      .forEach((item) => {
        const w = item.label.width();
        const h = item.label.height();
        const above = { x: item.box.x, y: Math.max(0, item.box.y - h - 1), w, h };
        const below = { x: item.box.x, y: item.box.y + item.box.height + 1, w, h };
        const aboveCost = cost(above, item);
        const spot = aboveCost === 0 || aboveCost <= cost(below, item) ? above : below;
        item.label.position({ x: spot.x, y: spot.y });
        placed.push(spot);
      });
  }

  // 렌더 이미지에서 글자 부분만 남긴 투명 캔버스: 글자를 지운 배경(마스크)과 다른 픽셀만 남긴다. 페이지 이미지가 바뀔 때만 다시 만든다.
  const textInkRef = useRef({ img: null, mask: null, canvas: null });
  function textInkCanvas(img) {
    const mask = maskImgRef.current;
    if (!img || !mask) return null;
    const cache = textInkRef.current;
    if (cache.img === img && cache.mask === mask) return cache.canvas;
    let canvas = null;
    try {
      const w = img.naturalWidth || img.width;
      const h = img.naturalHeight || img.height;
      canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      ctx.drawImage(mask, 0, 0, w, h);
      const base = ctx.getImageData(0, 0, w, h).data;
      ctx.clearRect(0, 0, w, h);
      ctx.drawImage(img, 0, 0, w, h);
      const page = ctx.getImageData(0, 0, w, h);
      const px = page.data;
      for (let i = 0; i < px.length; i += 4) {
        const diff = Math.max(Math.abs(px[i] - base[i]), Math.abs(px[i + 1] - base[i + 1]), Math.abs(px[i + 2] - base[i + 2]));
        if (diff < TEXT_INK_DIFF) px[i + 3] = 0;
      }
      ctx.putImageData(page, 0, 0);
    } catch {
      canvas = null;
    }
    textInkRef.current = { img, mask, canvas };
    return canvas;
  }

  // 선택 시 빨간 박스로 그리는 rect(draw()의 editableSafeRect와 같은 규칙). 편집 박스도 이 rect를 쓴다.
  function selectedBoxRect(region, override) {
    if (!region) return null;
    const regionRect = region.region_outline_rect || region.bubble_rect || region.unboxed_rect || region.source_rect;
    const safeRect = override?.safe_text_rect || region.safe_text_rect || regionRect;
    if (safeRect && (safeRect[2] < OVERLAY_MIN_RECT_SIZE || safeRect[3] < OVERLAY_MIN_RECT_SIZE)) {
      return region.safe_text_rect || regionRect || safeRect;
    }
    return safeRect || null;
  }

  // 편집 중 구워진 글자를 가릴 범위: 빨간 박스와 말풍선/영역 rect를 모두 덮는다(이미지 좌표).
  function editorCoverRect(region, override, img) {
    const entry = overlayLayoutEntry(imageRef.current, region);
    const drawn = Array.isArray(entry?.draw?.lines) ? entry.draw.lines : [];
    const pad = (Number(entry?.draw?.stroke_width) || 1) + 4;
    const lineH = Number(entry?.draw?.line_height) || Number(entry?.font_size) || 0;
    const rects = [
      selectedBoxRect(region, override),
      regionDisplayRect(region),
      region?.region_outline_rect,
      entry?.bbox,
      // 렌더가 박스 밖까지 그린 글자도 가린다.
      ...drawn.map((line) => [line.x - pad, (line.top ?? line.y) - pad, (Number(line.w) || 0) + pad * 2, Math.max(lineH, Number(line.h) || 0) + pad * 2]),
    ].filter((rect) => Array.isArray(rect) && rect.length >= 4 && rect[2] > 0 && rect[3] > 0);
    if (!rects.length) return null;
    const x1 = Math.max(0, Math.min(...rects.map((r) => r[0])));
    const y1 = Math.max(0, Math.min(...rects.map((r) => r[1])));
    const x2 = Math.min(img.width, Math.max(...rects.map((r) => r[0] + r[2])));
    const y2 = Math.min(img.height, Math.max(...rects.map((r) => r[1] + r[3])));
    if (x2 <= x1 || y2 <= y1) return null;
    return [x1, y1, x2 - x1, y2 - y1];
  }

  // 편집 중 글자 배치의 기준. 편집을 연 시점(또는 스타일을 바꾼 뒤 그 렌더가 도착한 시점)의 렌더 기록으로 고정한다.
  // 타이핑으로 서버 미리보기가 갱신돼도 기준을 바꾸지 않아, 편집 중 글자가 렌더 결과로 바뀌며 움직이지 않는다.
  function editorSnapshotFrom(img, region, rid) {
    const entry = overlayLayoutEntry(img, region);
    const draw = entry?.draw && Array.isArray(entry.draw.lines) && entry.draw.lines.length ? entry.draw : null;
    const renderedOverride = defaultOverlayGuidance(img).regions?.[String(rid)] || {};
    return {
      draw,
      fontPath: entry?.font_path || "",
      fontSize: Number(draw?.font_size) || Number(entry?.font_size) || 0,
      inner: draw?.inner_rect || entry?.inner_rect || null,
      textLayout: typeof entry?.text_layout === "string" ? entry.text_layout : null,
      renderedOverride,
      styleSig: `${editorStyleSignature(renderedOverride)}|${Number(draw?.font_size) || Number(entry?.font_size) || 0}`,
    };
  }

  // 글 내용·글자 크기를 뺀 스타일 값(+ 렌더된 글자 크기). 이것이 바뀌었을 때만 새 렌더를 배치 기준으로 다시 받는다.
  // 글만 고친 경우의 새 렌더는 기준으로 받지 않으므로 편집 중 글자가 렌더 결과로 바뀌며 움직이지 않는다.
  function editorStyleSignature(override) {
    const rest = {};
    Object.keys(override || {}).sort().forEach((key) => {
      if (key.startsWith("_") || key === "text_override" || key === "text_spans" || key === "blank_lines" || key === "font_size") return;
      const value = override[key];
      if (value === undefined || value === null || value === "" || (value === false && key !== "font_bold")) return;
      rest[key] = value;
    });
    // 구간 위치는 글을 칠 때마다 바뀌므로 부분 스타일이 있는지만 본다.
    if (override?.text_spans?.length) rest.text_spans = true;
    return JSON.stringify(rest);
  }

  // 입력창에 넣을 글. 세로쓰기는 줄 하나가 열 하나라, 예전 형식(글자마다 한 줄)은 한 열로 붙여 보여 준다.
  function editorDraftText(text, override, region) {
    const vertical = overlayWritingModeChoice(override, region ? overlayLayoutEntry(imageRef.current, region) : null) === "vertical";
    return vertical ? verticalColumnsText(text) : text;
  }

  // 편집 글자를 렌더가 그린 자리·글꼴·크기·외곽선 그대로 DOM으로 그린다(편집 중 그 영역은 항상 마스크 위의 이 글자).
  function editorTextGeometry({ snapshot, override, draft, box, innerFallback, fallbackFontImg, vertical = false, spans = [], baseStyle = "", autoBold = false }) {
    const t = transformRef.current;
    const s = t.scale || 1;
    const draw = snapshot?.draw || null;
    const rendered = snapshot?.renderedOverride || {};
    const styleFonts = editorStyleFontsForSet(fontSet);
    const isBold = regionBoldOn(override, autoBold);
    const renderedBold = regionBoldOn(rendered, autoBold);
    const isItalic = override.font_italic === true;
    let fontPath = snapshot?.fontPath;
    const customFont = override.custom_font_path || override.font_path;
    const styleChanged = Boolean(override.font_style && override.font_style !== rendered.font_style && styleFonts[override.font_style]);
    const customChanged = Boolean(customFont && customFont !== (rendered.custom_font_path || rendered.font_path));
    if (customChanged) fontPath = customFont;
    else if (styleChanged) fontPath = styleFonts[override.font_style];
    else if (!isBold && renderedBold) {
      if (customFont) fontPath = customFont;
      else if (styleFonts[override.font_style || baseStyle]) fontPath = styleFonts[override.font_style || baseStyle];
    }
    let fauxCssBold = false;
    if (isBold) {
      const needsResolveBold = customChanged || styleChanged || !renderedBold;
      const boldTarget = editorBoldNext?.[editorFontFilename(fontPath)];
      if (needsResolveBold && boldTarget) fontPath = boldTarget;
      else if (!boldTarget) fauxCssBold = true;
    }
    const family = editorFontFamily(fontPath);
    const visualScale = editorFontVisualScale(fontPath);
    const renderedSize = Number(snapshot?.fontSize) || 0;
    const fontImg = Number(override.font_size) || renderedSize || fallbackFontImg || 24;
    const sizeRatio = fontImg / (Number(draw?.font_size) || fontImg);
    // 줄 간격: 렌더가 실제로 그린 줄 사이 거리(세로쓰기는 line_height보다 촘촘하다). 점(…) 줄은 따로 붙으므로 뺀다.
    let lineImg = Math.round(fontImg * 1.14);
    if (draw) {
      const isDotLine = (text) => /^[.．・…·\s]+$/.test(String(text || ""));
      const deltas = [];
      for (let i = 1; i < draw.lines.length; i += 1) {
        if (!isDotLine(draw.lines[i - 1].text) && !isDotLine(draw.lines[i].text)) deltas.push(draw.lines[i].y - draw.lines[i - 1].y);
      }
      deltas.sort((a, b) => a - b);
      const step = deltas.length && !draw.rich ? deltas[Math.floor(deltas.length / 2)] : Number(draw.line_height);
      lineImg = step * sizeRatio;
    }
    const trackingImg = Number(draw?.tracking) || 0;
    const strokeImg = Number.isFinite(Number(override.stroke_width)) && override.stroke_width !== "" && override.stroke_width != null
      ? Number(override.stroke_width)
      : (Number.isFinite(Number(draw?.stroke_width)) ? Number(draw.stroke_width) : 0);
    const align = override.text_align || draw?.text_align || "center";
    const weight = override.font_style === "etc" && Number(override.font_weight) ? Number(override.font_weight) : null;
    const lines = String(draft ?? "").split("\n");
    const n = Math.max(1, lines.length);
    const inner = snapshot?.inner || innerFallback || [0, 0, 100, 100];

    const fontPx = fontImg * visualScale * s;
    const lhPx = lineImg * s;
    const trackPx = trackingImg * s;
    const strokePx = strokeImg * s;
    const familyCss = family ? `"${family}", sans-serif` : "sans-serif";
    const fontCss = `${weight || 400} ${fontPx}px ${familyCss}`;
    const m = measureEditorText(fontCss, trackPx, lines);
    const asc = Number.isFinite(m.ascent) && m.ascent > 0 ? m.ascent : fontPx * 0.9;
    const desc = Number.isFinite(m.descent) && m.descent >= 0 ? m.descent : fontPx * 0.25;
    const pad = Math.ceil(strokePx) + 3;
    const maxW = Math.max(1, ...m.widths);

    if (vertical) {
      // 세로쓰기: 줄 하나가 열 하나이고 첫 줄이 오른쪽 열이다(렌더러 _draw_vertical_columns와 같은 배치).
      // 입력창을 세로쓰기(vertical-rl)로 두어 Enter가 왼쪽에 새 열을 만든다. 커서는 브라우저 기본 커서를 쓴다.
      const vc = draw?.vertical_columns || null;
      // 글자 간격은 렌더가 실제로 그린 같은 열의 이웃 글자 사이 거리에서 읽는다(기록된 step은 줄 높이라 실제보다 넓다).
      const solid = (line) => line && !/^[.．・…·\s]*$/.test(String(line.text || ""));
      const steps = (draw?.lines || []).slice(1).map((line, i) => [draw.lines[i], line])
        .filter(([a, b]) => solid(a) && solid(b) && (a.column ?? 0) === (b.column ?? 0) && b.y > a.y)
        .map(([a, b]) => b.y - a.y).sort((a, b) => a - b);
      const spaceImg = (Number(vc?.step ?? draw?.line_height) * sizeRatio || fontImg * 1.05) * 0.5;
      const stepImg = (steps.length ? steps[Math.floor(steps.length / 2)] * sizeRatio : 0) || fontImg * VERTICAL_STEP_RATIO;
      const colWImg = (vc ? Number(vc.column_width) * sizeRatio : 0) || fontImg;
      const gapImg = (vc ? Number(vc.gap) * sizeRatio : 0) || Math.round(fontImg * 0.3);
      // 띄어쓰기는 렌더러처럼 반 칸으로 센다(VERTICAL_SPACE_RATIO).
      const unitCounts = lines.map((line) => Math.max(1, [...line.replace(/\s+/g, " ").trim()].reduce((sum, ch) => sum + (ch === " " ? spaceImg / stepImg : 1), 0)));
      const maxUnits = Math.max(1, ...unitCounts);
      const advance = verticalAdvances(familyCss, weight || (fauxCssBold ? 700 : 400));
      const letterPx = stepImg * s - advance.glyph * fontPx;
      const pitchPx = (colWImg + gapImg) * s;
      const stepPx = stepImg * s;
      const contentW = n * colWImg * s + (n - 1) * gapImg * s;
      const contentH = maxUnits * stepPx;
      // Hand처럼 크게 그리는 글꼴은 글자가 칸보다 커서, 넘치는 만큼 입력창을 넓혀 잘리지 않게 한다.
      const overX = Math.max(0, (fontPx - colWImg * s) / 2);
      const overY = Math.max(0, advance.glyph * fontPx - stepPx);
      const width = contentW + (pad + overX) * 2 + 2;
      const height = contentH + pad * 2 + overY;
      const left = t.x + (inner[0] + inner[2] / 2) * s - width / 2;
      const top = t.y + (inner[1] + inner[3] / 2) * s - height / 2;
      const color = /^#[0-9a-f]{6}$/i.test(String(override.font_color || "")) ? override.font_color : "#000000";
      const strokeColor = /^#[0-9a-f]{6}$/i.test(String(override.stroke_color || "")) ? override.stroke_color : "#ffffff";
      return {
        fontImg,
        caretAt: () => null,
        style: {
          position: "absolute",
          left: left + box.offsetX - box.left,
          top: top + box.offsetY - box.top,
          width,
          height,
          padding: `${pad}px ${pad + overX}px ${pad + overY}px`,
          margin: 0,
          boxSizing: "border-box",
          writingMode: "vertical-rl",
          textOrientation: "upright",
          fontFamily: familyCss,
          fontSize: fontPx,
          lineHeight: `${pitchPx}px`,
          fontWeight: weight || (fauxCssBold ? 700 : "normal"),
          fontVariationSettings: weight ? `"wght" ${weight}` : undefined,
          transform: isItalic ? "skewX(-11deg)" : undefined,
          letterSpacing: `${letterPx}px`,
          wordSpacing: `${spaceImg * s - letterPx - advance.space * fontPx}px`,
          // 세로쓰기에서 left·center·right는 열의 위·가운데·아래 맞춤이 된다(렌더러와 같다).
          textAlign: align,
          whiteSpace: "pre",
          overflow: "hidden",
          caretColor: "#ff1f5a",
          color,
          WebkitTextFillColor: color,
          WebkitTextStroke: strokePx > 0 ? `${strokePx * 2}px ${strokeColor}` : "0px transparent",
        },
      };
    }

    if (spans.length) {
      const color = /^#[0-9a-f]{6}$/i.test(String(override.font_color || "")) ? override.font_color : "#000000";
      const strokeColor = /^#[0-9a-f]{6}$/i.test(String(override.stroke_color || "")) ? override.stroke_color : "#ffffff";
      const trackingOf = (path) => Number(editorFontTrackings?.[editorFontFilename(path)]) || 0;
      const fontFor = (style) => {
        let path = fontPath;
        let faux = fauxCssBold;
        let runWeight = weight;
        if (style.font_style || style.font_bold !== undefined) {
          path = style.font_style ? styleFonts[style.font_style] || fontPath : customFont || styleFonts[baseStyle] || fontPath;
          if (style.font_style) runWeight = null;
          faux = false;
          if (style.font_bold ?? (style.font_style ? override.font_bold === true : isBold)) {
            const boldTarget = editorBoldNext?.[editorFontFilename(path)];
            if (boldTarget) path = boldTarget;
            else faux = true;
          }
        }
        const runFamily = editorFontFamily(path);
        const sizeImg = Math.max(8, Math.round(fontImg * (style.font_scale || 1)));
        const px = sizeImg * editorFontVisualScale(path) * s;
        return {
          css: `${runWeight || (faux ? 700 : 400)} ${px}px ${runFamily ? `"${runFamily}", sans-serif` : "sans-serif"}`,
          sizeRatio: sizeImg / fontImg,
          tracking: (trackingImg + trackingOf(path) - trackingOf(fontPath)) * s,
          variation: runWeight ? `"wght" ${runWeight}` : undefined,
          color: style.font_color || color,
        };
      };
      // 화면 좌표를 편집 박스 안쪽 좌표로 옮긴다.
      const dx = t.x + box.offsetX - box.left;
      const dy = t.y + box.offsetY - box.top;
      const hasCenter = draw && Number.isFinite(Number(draw.block_y)) && Number.isFinite(Number(draw.visual_top));
      const centerImg = hasCenter ? Number(draw.block_y) + (Number(draw.visual_top) + Number(draw.visual_bottom)) / 2 : inner[1] + inner[3] / 2;
      // 한 줄만 정렬한 줄은 렌더러처럼 박스 경계에서 띄운다(TEXT_ALIGN_INDENT). 박스 정렬의 여백은 inner에 이미 들어 있다.
      const anchors = {
        left: dx + (inner[0] + (align === "left" ? 0 : fontImg * 0.35)) * s,
        center: dx + (inner[0] + inner[2] / 2) * s,
        right: dx + (inner[0] + inner[2] - (align === "right" ? 0 : fontImg * 0.6)) * s,
      };
      const rich = layoutRichText({
        text: String(draft ?? ""), spans, lineHeight: lhPx, align, anchors, centerY: dy + centerImg * s, fontFor, measure: measureEditorRun,
      });
      const { bounds } = rich;
      const width = bounds.right - bounds.left + pad * 2 + 2;
      const height = bounds.bottom - bounds.top + pad * 2;
      return {
        fontImg,
        rich,
        strokePx,
        strokeColor,
        caretAt: rich.caretAt,
        skew: isItalic ? { transform: "skewX(-11deg)", transformOrigin: `${bounds.left - pad + width / 2}px ${bounds.top - pad + height / 2}px` } : undefined,
        // 글자는 아래 그림(svg)이 보여 주고, 입력창은 투명하게 두어 입력·한글 조합·실행 취소만 맡는다.
        style: {
          position: "absolute",
          left: bounds.left - pad,
          top: bounds.top - pad,
          width,
          height,
          padding: pad,
          margin: 0,
          boxSizing: "border-box",
          fontFamily: familyCss,
          fontSize: fontPx,
          lineHeight: `${(height - pad * 2) / n}px`,
          textAlign: align,
          whiteSpace: "pre",
          overflow: "hidden",
          color: "transparent",
          WebkitTextFillColor: "transparent",
          WebkitTextStroke: "0px transparent",
        },
      };
    }

    // 렌더러는 가로·세로 모두 줄(세로는 한 글자씩의 줄)을 위에서 아래로 쌓아 그린다. 입력창도 같은 줄을 그대로 쌓는다.
    // 세로 위치: 렌더처럼 글 묶음의 잉크 가운데를 같은 자리에 둔다(줄 수가 바뀌어도). 기준선은 첫 줄 y + ascent.
    let firstY;
    let ascentImg;
    if (draw) {
      const rn = draw.lines.length;
      const rSize = Number(draw.font_size) || fontImg;
      ascentImg = (Number(draw.ascent) || rSize * 0.9) * sizeRatio;
      if (Number.isFinite(Number(draw.block_y)) && Number.isFinite(Number(draw.visual_top))) {
        const vt = Number(draw.visual_top);
        const vb = Number(draw.visual_bottom);
        const rStep = rn > 1 ? (draw.lines[rn - 1].y - draw.lines[0].y) / (rn - 1) : lineImg / sizeRatio;
        const center = Number(draw.block_y) + (vt + vb) / 2;
        // 첫 줄 잉크 윗변과 마지막 줄 잉크 아랫변의 줄 기준 위치는 크기에 비례한다고 본다.
        const top0 = vt * sizeRatio;
        const bottomLast = (vb - (rn - 1) * rStep) * sizeRatio;
        firstY = center - (top0 + (n - 1) * lineImg + bottomLast) / 2;
      } else {
        const center = (draw.lines[0].y + draw.lines[rn - 1].y + rSize) / 2;
        firstY = n === rn && fontImg === rSize ? draw.lines[0].y : center - ((n - 1) * lineImg + fontImg) / 2;
      }
    } else {
      firstY = inner[1] + (inner[3] - ((n - 1) * lineImg + fontImg)) / 2;
      ascentImg = asc / s;
    }
    const baseline = t.y + (firstY + ascentImg) * s;
    const textTop = baseline - ((lhPx - (asc + desc)) / 2 + asc);
    const width = maxW + pad * 2 + 2;
    const height = n * lhPx + pad * 2;
    const top = textTop - pad;
    let left;
    if (align === "left") left = t.x + inner[0] * s - pad;
    else if (align === "right") left = t.x + (inner[0] + inner[2]) * s - width + pad;
    else left = t.x + (inner[0] + inner[2] / 2) * s - width / 2;
    const color = /^#[0-9a-f]{6}$/i.test(String(override.font_color || "")) ? override.font_color : "#000000";
    const strokeColor = /^#[0-9a-f]{6}$/i.test(String(override.stroke_color || "")) ? override.stroke_color : "#ffffff";
    const relLeft = left + box.offsetX - box.left;
    const relTop = top + box.offsetY - box.top;
    // 커서 위치 계산용: 줄마다 시작 x(입력창 안쪽 기준)와 글자 폭 측정.
    const contentW = width - pad * 2;
    const lineStartX = (index) => {
      const w = m.widths[index] || 0;
      if (align === "left") return pad;
      if (align === "right") return pad + contentW - w;
      return pad + (contentW - w) / 2;
    };
    return {
      fontImg,
      caretAt(offset) {
        const before = String(draft ?? "").slice(0, Math.max(0, offset));
        const row = before.split("\n").length - 1;
        const prefix = before.slice(before.lastIndexOf("\n") + 1);
        const prefixW = prefix ? measureEditorText(fontCss, trackPx, [prefix]).widths[0] : 0;
        return {
          left: relLeft + lineStartX(row) + prefixW,
          top: relTop + pad + row * lhPx + Math.max(0, (lhPx - (asc + desc)) / 2) - 1,
          height: Math.min(lhPx, asc + desc) + 2,
        };
      },
      style: {
        position: "absolute",
        left: relLeft,
        top: relTop,
        width,
        height,
        padding: pad,
        margin: 0,
        boxSizing: "border-box",
        fontFamily: familyCss,
        fontSize: fontPx,
        lineHeight: `${lhPx}px`,
        fontWeight: weight || (fauxCssBold ? 700 : "normal"),
        fontVariationSettings: weight ? `"wght" ${weight}` : undefined,
        transform: isItalic ? "skewX(-11deg)" : undefined,
        letterSpacing: trackPx ? `${trackPx}px` : undefined,
        textAlign: align,
        whiteSpace: "pre",
        overflow: "hidden",
        color,
        WebkitTextFillColor: color,
        WebkitTextStroke: strokePx > 0 ? `${strokePx * 2}px ${strokeColor}` : "0px transparent",
      },
    };
  }

  // 빨간 선택 박스(stage 좌표)를 그대로 텍스트 박스로 쓴다. 핸들을 잡을 수 있게 안쪽으로 살짝만 들인다.
  function focusEditorBox(stageRect) {
    const inset = 4;
    // 편집 박스는 wrap 기준 절대 위치라, 왼쪽 도구 막대만큼 밀린 stage host의 위치를 더한다.
    const host = hostRef.current;
    const wrap = host?.parentElement;
    const hostBounds = host?.getBoundingClientRect();
    const wrapBounds = wrap?.getBoundingClientRect();
    const offsetX = hostBounds && wrapBounds ? hostBounds.left - wrapBounds.left - (wrap.clientLeft || 0) : 0;
    const offsetY = hostBounds && wrapBounds ? hostBounds.top - wrapBounds.top - (wrap.clientTop || 0) : 0;
    return {
      offsetX,
      offsetY,
      left: Math.round(stageRect.x + offsetX) + inset,
      top: Math.round(stageRect.y + offsetY) + inset,
      width: Math.max(20, Math.round(stageRect.width) - inset * 2),
      height: Math.max(20, Math.round(stageRect.height) - inset * 2),
    };
  }

  function toolbarInsetTop() {
    const hostTop = hostRef.current?.getBoundingClientRect().top ?? 0;
    return Math.max(0, toolbarHeight + TOOLBAR_GAP_ABOVE + TOOLBAR_VIEWPORT_MARGIN - hostTop);
  }

  // 툴바는 캔버스와 같은 .app 안에 절대 위치로 놓는다. 화면 고정(fixed)으로 두면 iPad Safari가 화면 키보드 때문에
  // 페이지를 밀어 올릴 때 툴바만 남아 글을 가린다. 같은 상자 안에 있으면 어떻게 밀려도 박스와 함께 움직인다.
  // 터치 편집 메뉴를 놓을 수 있는 영역과 피해야 할 화면 조작들(캔버스 상자 좌표)
  function editMenuArea() {
    const wrap = hostRef.current.parentElement;
    const bounds = wrap.getBoundingClientRect();
    const nodes = [toolbarRef.current, ...wrap.querySelectorAll(".overlay-tool-column, .overlay-zoom-hud, .focus-on-click")].filter(Boolean);
    return {
      area: [wrap.clientWidth, wrap.clientHeight],
      blocks: nodes.map((node) => node.getBoundingClientRect()).map((rect) => [rect.left - bounds.left, rect.top - bounds.top, rect.right - bounds.left, rect.bottom - bounds.top]),
    };
  }

  function toolbarContainer() {
    return hostRef.current?.closest(".app") || document.body;
  }

  // 세로쓰기 툴바를 박스 옆에 둘 수 있으면 그 자리(화면 좌표). 휴대폰 폭이거나 양옆이 좁으면 null이고, 그때는 위아래에 둔다.
  function sideToolbarSpot(box, text = null) {
    const wrapBounds = hostRef.current?.parentElement?.getBoundingClientRect();
    if (!wrapBounds || window.innerWidth <= 600) return null;
    const boxLeft = wrapBounds.left + box.left;
    const extent = [boxLeft, boxLeft + box.width];
    return placeSideToolbar({
      box: extent,
      text: text ? [boxLeft + text.left, boxLeft + text.left + text.width] : extent,
      width: SIDE_TOOLBAR_WIDTH,
      area: [wrapBounds.left + LOCAL_TOOLS_WIDTH, wrapBounds.right - TOOLBAR_VIEWPORT_MARGIN],
      gap: SIDE_TOOLBAR_GAP,
    });
  }

  // 확대할 때 툴바 자리를 비워 둔다: 가로쓰기는 위쪽, 세로쓰기는 오른쪽.
  function zoomToEditorBox(rect, vertical) {
    const reserved = SIDE_TOOLBAR_WIDTH + SIDE_TOOLBAR_GAP;
    // 캔버스가 좁아 옆에 둘 수 없으면 글만 작아지므로 비우지 않는다.
    const side = vertical && window.innerWidth > 600 && (hostRef.current?.clientWidth || 0) * 0.6 >= reserved;
    vpRef.current.zoomToRect(rect, 0.72, side ? 0 : toolbarInsetTop(), side ? reserved : 0);
  }

  // 툴바 자리(컨테이너 기준): 세로쓰기는 박스 옆. 그 밖에는 박스 바로 위. 모자라면 박스 아래, 둘 다 안 되면 위·아래 끝 중 박스를 덜 가리는 쪽.
  // 화면 키보드가 떠 있으면 실제로 보이는 범위(visualViewport) 안에서 고른다.
  function toolbarPlacement(box, handleBelow = false, sideSpot = null) {
    const wrapBounds = hostRef.current?.parentElement?.getBoundingClientRect();
    if (!wrapBounds) return null;
    const visual = window.visualViewport;
    const keyboard = TOUCH_UI && visual && visual.scale <= 1.01 && Math.max(window.innerHeight, document.documentElement.clientHeight) - visual.height > KEYBOARD_MIN_HEIGHT;
    const viewTop = keyboard ? visual.offsetTop : 0;
    // 터치 화면에서는 아래 조작 막대(실행 취소·적용)를 덮지 않는다.
    const viewBottom = Math.min(TOUCH_UI && window.innerWidth > 600 ? wrapBounds.bottom : window.innerHeight, keyboard ? viewTop + visual.height : Infinity);
    const container = toolbarContainer();
    const origin = container.getBoundingClientRect();
    const boxTop = wrapBounds.top + box.top;
    if (sideSpot) {
      const min = Math.max(viewTop, wrapBounds.top) + TOOLBAR_VIEWPORT_MARGIN;
      const max = Math.min(viewBottom, wrapBounds.bottom) - TOOLBAR_VIEWPORT_MARGIN;
      const y = Math.max(min, Math.min(boxTop + (box.height - sideToolbarHeight) / 2, max - sideToolbarHeight));
      return {
        side: sideSpot.side,
        width: SIDE_TOOLBAR_WIDTH,
        maxHeight: Math.max(160, Math.round(max - min)),
        left: Math.round(sideSpot.left - origin.left + container.scrollLeft),
        top: Math.round(y - origin.top + container.scrollTop),
        typingHidden: false,
      };
    }
    const boxBottom = boxTop + box.height;
    const first = viewTop + TOOLBAR_VIEWPORT_MARGIN;
    const last = viewBottom - TOOLBAR_VIEWPORT_MARGIN - toolbarHeight;
    const above = boxTop - TOOLBAR_GAP_ABOVE - toolbarHeight;
    const below = boxBottom + (handleBelow ? TOOLBAR_GAP_ABOVE : TOOLBAR_GAP_BELOW);
    let top;
    let covers = false;
    if (above >= first) top = Math.min(above, Math.max(first, last));
    else if (below <= last) top = Math.max(below, first);
    else {
      const overlap = (y) => Math.max(0, Math.min(y + toolbarHeight, boxBottom) - Math.max(y, boxTop));
      top = last > first && overlap(last) < overlap(first) ? last : first;
      covers = overlap(top) > 0;
    }
    // 휴대폰 폭에서는 왼쪽 도구 칸이 없으므로 화면 폭을 다 쓴다
    const across = window.innerWidth <= 600 ? { left: 6, width: window.innerWidth - 12 } : { left: wrapBounds.left + LOCAL_TOOLS_WIDTH, width: Math.max(240, wrapBounds.width - LOCAL_TOOLS_WIDTH - 8) };
    return {
      width: across.width,
      left: Math.round(across.left - origin.left + container.scrollLeft),
      top: Math.round(top - origin.top + container.scrollTop),
      typingHidden: TOUCH_UI && covers,
    };
  }

  // 박스를 눌렀을 때: 그 박스로 확대하고, 같은 자리·같은 글자 크기의 편집 박스를 겹쳐 띄운다.
  // edit가 false면 확대와 툴바만 띄우고 글 편집(입력창)은 켜지 않는다. 더블클릭·Enter가 edit를 켠다.
  function openFloatingEditor(rid, edit = false) {
    if (!rid) return;
    const key = String(rid);
    const already = floatingEditorStateRef.current;
    if (already?.rid === key) {
      if (edit && !already.editing) startEditing();
      return;
    }
    const region = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === key);
    const rect = region ? regionDisplayRect(region) : null;
    if (!region || !rect) return;
    // 다른 박스를 고치던 중이면 모아 둔 입력부터 그 박스에 반영한다.
    commitEditorText();
    const override = overlayRegionValue(overlayRef.current, key);
    suppressStagePointerUntilRef.current = Date.now() + 350;
    dragRef.current = null;
    clearPreviewRect();
    selectRegionId(key);
    selectedRegionRef.current = key;
    // 한쪽 축이 거의 찰 만큼 확대한다. 캔버스 위쪽 화면(타이틀 영역)으로 모자라는 툴바 자리만큼은 캔버스 안에 비워 둔다.
    zoomToEditorBox(rect, overlayWritingModeChoice(override, overlayLayoutEntry(imageRef.current, region)) === "vertical");
    focusOpenedAtRef.current = Date.now();
    const text = editorDraftText(override.text_override ?? baseRegionText(imageRef.current, region), override, region);
    const fontImg = Number(override.font_size) || overlayItemFontSize(region) || 24;
    const fontPx = Math.max(9, Math.round(fontImg * transformRef.current.scale));
    editorSnapshotRef.current = editorSnapshotFrom(imageRef.current, region, key);
    editorPendingTextRef.current = null;
    setEditorDraft(text, override.text_spans);
    setFloatingEditor({ rid: key, stage: toStageRect(rect), fontPx, fontImg, editing: Boolean(edit) });
    onFocusRectRef.current?.(rect);
  }

  // 가장 최근 상태만 그린다. 그리는 중에 들어온 입력은 마지막 것 하나만 남겨 이어서 보낸다.
  function requestLiveText(job) {
    const queue = liveQueueRef.current;
    // 입력을 저장한 직후처럼 내용이 같으면 다시 그리지 않는다. 그 요청이 다음 입력을 기다리게 한다.
    const body = JSON.stringify(job.body);
    if (queue.sent === body) return;
    queue.sent = body;
    queue.next = { ...job, payload: body };
    if (queue.busy) return;
    queue.busy = true;
    (async () => {
      while (queue.next) {
        const current = queue.next;
        queue.next = null;
        let result = null;
        try {
          const drawn = await api("/api/overlay/live-text", { method: "POST", body: current.payload });
          const bytes = drawn.image ? Uint8Array.from(atob(drawn.image), (ch) => ch.charCodeAt(0)) : null;
          const bitmap = bytes ? await createImageBitmap(new Blob([bytes], { type: "image/png" })) : null;
          result = { ...drawn, image: undefined, bitmap, rid: current.rid, text: current.body.text, vertical: current.body.vertical };
        } catch {
          if (queue.sent === current.payload) queue.sent = null;
          // 연결이 끊기거나 그리지 못하면 브라우저 글자로 보여 준다.
        }
        if (current.serial !== queue.serial) continue;
        if (result) setLiveText(result);
        else setLiveText(null);
        setLiveFallback(result ? null : current.rid);
      }
      queue.busy = false;
    })();
  }

  // 확대만 된 박스에서 글 편집을 시작한다. 지금 렌더를 기준으로 입력창 내용과 배치를 다시 잡는다.
  function startEditing() {
    const open = floatingEditorStateRef.current;
    if (!open || open.editing) return;
    const region = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === String(open.rid));
    if (!region) return;
    const override = overlayRegionValue(overlayRef.current, open.rid);
    editorSnapshotRef.current = editorSnapshotFrom(imageRef.current, region, open.rid);
    editorPendingTextRef.current = null;
    setEditorDraft(editorDraftText(override.text_override ?? baseRegionText(imageRef.current, region), override, region), override.text_spans);
    setFloatingEditor({ ...open, editing: true });
  }

  // 편집만 끝내고 확대·툴바는 그대로 둔다.
  function stopEditing() {
    commitEditorText();
    editorComposingRef.current = false;
    setFloatingEditor((current) => (current ? { ...current, editing: false } : current));
  }

  // fit이 true면 확대를 풀고 전체 보기로 되돌린다(편집 창이 열려 있었을 때만).
  // 모아 둔 글 입력을 가이던스에 반영한다. 처음 고칠 때의 글자 크기 고정은 App의 setOverlayGuidance
  // (pinAutoLayoutOnFirstEdit)가 함께 한다.
  function commitEditorText() {
    clearTimeout(editorCommitTimerRef.current);
    editorCommitTimerRef.current = null;
    const open = floatingEditorStateRef.current;
    const value = editorPendingTextRef.current;
    editorPendingTextRef.current = null;
    if (!open || value == null) return;
    const { spans } = draftRef.current;
    updateRegionOverride(open.rid, (previous) => ({
      ...typedText(value),
      ...(spans.length || previous.text_spans ? { text_spans: spans } : {}),
    }), `text:${open.rid}`);
  }

  function selectEditorRange(el, anchor, focus) {
    el.setSelectionRange(Math.min(anchor, focus), Math.max(anchor, focus), focus < anchor ? "backward" : "forward");
  }

  // 부분 스타일이 있으면 입력창 글자와 보이는 글자의 자리가 달라, 누른 곳을 보이는 배치에서 찾아 커서와 선택을 둔다.
  function startRichPointer(event) {
    const el = editorTextareaRef.current;
    if (!richGeoRef.current || !el || event.target !== el || event.button !== 0) return;
    event.preventDefault();
    el.focus();
    const wrap = event.currentTarget.offsetParent;
    const offsetFrom = (point) => {
      const { left, top, pivot, rotation } = editorSpaceRef.current;
      const bounds = wrap.getBoundingClientRect();
      const inside = { x: point.clientX - bounds.left - wrap.clientLeft + wrap.scrollLeft - left, y: point.clientY - bounds.top - wrap.clientTop + wrap.scrollTop - top };
      const { x, y } = unrotatePoint(inside, [...pivot, 0, 0], rotation);
      return richGeoRef.current?.offsetAt(x, y) ?? el.selectionEnd;
    };
    const offset = offsetFrom(event);
    if (event.detail === 2) {
      const [start, end] = wordRangeAt(el.value, offset);
      selectEditorRange(el, start, end);
      return;
    }
    if (event.detail >= 3) {
      const end = el.value.indexOf("\n", offset);
      selectEditorRange(el, el.value.lastIndexOf("\n", offset - 1) + 1, end < 0 ? el.value.length : end);
      return;
    }
    const anchor = event.shiftKey ? (el.selectionDirection === "backward" ? el.selectionEnd : el.selectionStart) : offset;
    selectEditorRange(el, anchor, offset);
    const move = (next) => selectEditorRange(el, anchor, offsetFrom(next));
    const stop = () => {
      window.removeEventListener("mousemove", move, true);
      window.removeEventListener("mouseup", stop, true);
    };
    window.addEventListener("mousemove", move, true);
    window.addEventListener("mouseup", stop, true);
  }

  function scheduleEditorCommit() {
    clearTimeout(editorCommitTimerRef.current);
    editorCommitTimerRef.current = setTimeout(() => {
      if (!editorComposingRef.current) commitEditorText();
    }, EDITOR_COMMIT_DELAY_MS);
  }

  function closeFloatingEditor({ fit = false, discard = false } = {}) {
    setColorPopover(null);
    if (discard) {
      clearTimeout(editorCommitTimerRef.current);
      editorPendingTextRef.current = null;
    } else {
      commitEditorText();
    }
    editorComposingRef.current = false;
    const wasOpen = Boolean(floatingEditorStateRef.current);
    setFloatingEditor(null);
    setEditorDraft("", []);
    if (wasOpen) onFocusRectRef.current?.(null);
    if (fit && wasOpen) vpRef.current.fit();
  }

  // 편집 내용은 입력하는 대로 이미 반영돼 있다. 닫고 전체 보기로 돌아간다.
  function applyFloatingEditor() {
    if (!floatingEditor?.rid) return false;
    const region = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === String(floatingEditor.rid));
    closeFloatingEditor({ fit: true });
    setStatus(`${region ? overlayItemLabel(region) : floatingEditor.rid} 대사 적용`);
    return true;
  }

  // 박스를 눌렀을 때의 확대 편집 전환: 열려 있으면(같은 박스든 다른 박스든) 닫고 원래 배율로, 닫혀 있으면 연다.
  // 박스를 한 번 눌렀을 때: 확대 옵션이 켜져 있으면 그 박스로 확대(다른 박스가 열려 있으면 그쪽으로 옮김),
  // 이미 그 박스에 있으면 그대로 둔다. 옵션이 꺼져 있으면 선택만 하고 열린 확대는 닫는다.
  function toggleFocusEditorFromClick(key) {
    const open = floatingEditorStateRef.current;
    if (!focusOnClickRef.current) {
      if (open && open.rid !== key) closeFloatingEditor({ fit: true });
      return;
    }
    if (open?.rid === key) return;
    openFloatingEditor(key, false);
  }

  function selectedBoxLabel() {
    const region = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === String(selectedRegionRef.current));
    return region ? overlayItemLabel(region) : selectedRegionRef.current;
  }

  function regionRectByKey(key) {
    if (key == null) return null;
    const region = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === String(key));
    return region ? regionDisplayRect(region) : null;
  }

  useLayoutEffect(() => {
    const height = toolbarRef.current?.offsetHeight;
    const isSide = toolbarRef.current?.classList.contains("side");
    if (height && Math.abs(height - (isSide ? sideToolbarHeight : toolbarHeight)) > 1) (isSide ? setSideToolbarHeight : setToolbarHeight)(height);
    const panelHeight = focusPanelRef.current?.offsetHeight;
    if (panelHeight && panelHeight !== focusPanelHeight) setFocusPanelHeight(panelHeight);
    const bar = quickBarRef.current;
    if (bar?.offsetWidth && (bar.offsetWidth !== quickBarSize[0] || bar.offsetHeight !== quickBarSize[1])) setQuickBarSize([bar.offsetWidth, bar.offsetHeight]);
  });

  // 박스를 확대하면 미리 한 번 그려 두고(그리기 프로세스 깨우기 겸), 편집 중에는 글·스타일이 바뀔 때마다 다시 그린다.
  const liveRid = floatingEditor?.rid ?? null;
  const liveEditing = Boolean(floatingEditor?.editing);
  useEffect(() => {
    liveQueueRef.current.serial += 1;
    liveQueueRef.current.next = null;
    liveQueueRef.current.sent = null;
    setLiveText(null);
    setLiveFallback(null);
  }, [liveRid, image?.id]);
  useEffect(() => {
    const region = liveRid == null ? null : overlayControlItems(imageRef.current, overlayGuidance).find((item) => overlayItemKey(item) === String(liveRid));
    if (!region || !sessionId || !image?.id) return;
    const override = overlayRegionValue(overlayGuidance, liveRid);
    const stored = editorDraftText(override.text_override ?? baseRegionText(image, region), override, region);
    let guidance = overlayGuidance;
    if (liveEditing && (floatingDraft !== stored || JSON.stringify(floatingSpans) !== JSON.stringify(normalizeSpans(override.text_spans, floatingDraft.length)))) {
      // 저장할 때와 같은 규칙(첫 편집의 크기·방향 고정)을 거쳐야 저장한 결과와 같은 모양이 된다.
      const value = { ...override, ...typedText(floatingDraft), ...(floatingSpans.length || override.text_spans ? { text_spans: floatingSpans } : {}) };
      guidance = pinAutoLayoutOnFirstEdit(overlayGuidance, { ...overlayGuidance, regions: { ...overlayGuidance?.regions, [liveRid]: value } }, image);
    }
    requestLiveText({
      rid: liveRid,
      serial: liveQueueRef.current.serial,
      body: {
        session_id: sessionId, image_id: image.id, key: String(liveRid), overlay_guidance: overlayGuidancePayload(guidance), font_path: fontPath || null,
        text: liveEditing ? floatingDraft : stored, vertical: overlayWritingModeChoice(override, overlayLayoutEntry(image, region)) === "vertical",
      },
    });
  }, [liveRid, liveEditing, floatingDraft, floatingSpans, overlayGuidance, image?.id, image?.overlay_layout, sessionId, fontPath]);
  const liveReady = liveText != null && liveText.rid === liveRid;
  useEffect(() => {
    if (!liveEditing || liveReady) return undefined;
    const timer = setTimeout(() => setLiveFallback(liveRid), LIVE_TEXT_WAIT_MS);
    return () => clearTimeout(timer);
  }, [liveEditing, liveReady, liveRid]);
  // 첫 그림이 올 때까지는 완성본을 그대로 보여, 편집을 열 때 글자가 깜빡이지 않게 한다.
  const liveShown = liveEditing && (liveReady || liveFallback === liveRid);
  editorCoveredRef.current = liveShown;
  useLayoutEffect(() => {
    if (liveEditing) draw();
  }, [liveShown]);
  useLayoutEffect(() => {
    const canvas = liveCanvasRef.current;
    if (!canvas || !liveReady || !liveText.bitmap) return;
    canvas.width = liveText.bitmap.width;
    canvas.height = liveText.bitmap.height;
    canvas.getContext("2d").drawImage(liveText.bitmap, 0, 0);
  }, [liveText, liveShown]);

  // 화면 키보드·창 크기 변화로 보이는 범위가 달라지면 툴바를 위·아래 어디에 둘지 다시 고른다.
  const toolbarOpen = Boolean(floatingEditor);
  useEffect(() => {
    if (!toolbarOpen) return undefined;
    let frame = 0;
    const replace = () => {
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; setViewTick((tick) => tick + 1); });
    };
    const visual = window.visualViewport;
    window.addEventListener("scroll", replace, true);
    window.addEventListener("resize", replace);
    visual?.addEventListener("scroll", replace);
    visual?.addEventListener("resize", replace);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", replace, true);
      window.removeEventListener("resize", replace);
      visual?.removeEventListener("scroll", replace);
      visual?.removeEventListener("resize", replace);
    };
  }, [toolbarOpen]);

  useImperativeHandle(ref, () => ({
    fit: () => vpRef.current.fit(),
    zoom100: () => vpRef.current.zoom100(),
    zoomBy: (factor) => vpRef.current.zoomBy(factor),
    panBy: (dx, dy) => vpRef.current.panBy(dx, dy),
    zoomToSelection: () => {
      const rect = regionRectByKey(selectedRegionRef.current);
      if (!rect) {
        setStatus("확대할 박스를 먼저 고르세요");
        return false;
      }
      return vpRef.current.zoomToRect(rect);
    },
    ensureRegionVisible: (key) => {
      const open = floatingEditorStateRef.current;
      if (key != null && open && open.rid !== String(key)) {
        // 다른 대사로 넘어가면 서식 툴바와 확대도 따라간다. 이전 박스에 남으면 엉뚱한 박스를 고치게 된다.
        if (focusOnClickRef.current) { openFloatingEditor(String(key), false); return true; }
        closeFloatingEditor({ fit: true });
      }
      const rect = regionRectByKey(key);
      return rect ? vpRef.current.ensureVisible(rect) : false;
    },
    isEditorOpen: () => Boolean(floatingEditor),
    isTextEditing: () => Boolean(floatingEditorStateRef.current?.editing),
    // 입력을 잠깐 모아 두므로, 저장하기 전에 아직 반영하지 않은 글이 있는지 확인하고 반영한다.
    hasDraft: () => editorPendingTextRef.current != null,
    flushDraft: () => commitEditorText(),
    // 박스를 지우기 전에 부른다. 모아 둔 입력을 반영하지 않고 닫아, 지운 키가 글만 가진 채 되살아나지 않게 한다.
    discardEditor: () => closeFloatingEditor({ discard: true }),
    openEditorFor: (key) => { if (key == null) return false; openFloatingEditor(String(key), true); return true; },
    openEditorForSelected: () => {
      const key = selectedRegionRef.current;
      const rect = regionRectByKey(key);
      if (!rect) return false;
      openFloatingEditor(String(key), true);
      return true;
    },
    closeEditor: () => {
      if (!floatingEditor) return false;
      // 글 편집 중이면 편집만 끝내고 확대는 둔다. 한 번 더 누르면 닫고 전체 보기로 돌아간다.
      if (floatingEditor.editing) {
        stopEditing();
        setStatus("대사 편집 종료");
        return true;
      }
      closeFloatingEditor({ fit: true });
      setStatus("박스 확대 닫기");
      return true;
    },
    commitEditor: () => {
      // 초안을 먼저 overlay guidance에 반영한 뒤 Overlay 적용을 요청한다.
      if (!applyFloatingEditor()) return false;
      onRequestApply?.();
      return true;
    },
    hasSelectedEraser: () => selectedEraserRef.current != null,
    clearEraserSelection: () => {
      if (selectedEraserRef.current == null) return false;
      selectEraserIndex(null);
      return true;
    },
    deleteSelectedEraser,
  }));

  // 박스를 끄는 동안에는 빠른 크기 막대를 숨기고, 놓으면 새 자리에 다시 보인다.
  function showQuickBar(visible) {
    if (quickBarRef.current) quickBarRef.current.style.visibility = visible ? "" : "hidden";
  }

  function setPreviewRect(preview) {
    const layer = overlayLayerRef.current;
    if (!layer || !preview) return;
    const previewRect = Array.isArray(preview) ? preview : preview.rect;
    if (!previewRect || previewRect[2] < 1 || previewRect[3] < 1) return;
    const isEraserPreview = !Array.isArray(preview) && preview.tool === "eraser";
    const isMarqueePreview = !Array.isArray(preview) && preview.tool === "marquee";
    const isTextBoxPreview = !Array.isArray(preview) && preview.tool === "textbox";
    if (!previewNodeRef.current || previewNodeRef.current.isDestroyed?.()) {
      showQuickBar(false);
      previewNodeRef.current = new Konva.Rect({ listening: false });
      layer.add(previewNodeRef.current);
    }
    previewNodeRef.current.setAttrs({
      ...toStageRect(previewRect),
      fill: isEraserPreview ? "white" : (isMarqueePreview ? "#2563eb" : undefined),
      opacity: isEraserPreview ? 0.55 : (isMarqueePreview ? 0.15 : 1),
      stroke: isEraserPreview ? "#06b6d4" : (isMarqueePreview ? "#2563eb" : (isTextBoxPreview ? FREE_BOX_COLOR : "#ef4444")),
      strokeWidth: 2,
      dash: [4, 3],
    });
    previewNodeRef.current.moveToTop();
    layer.batchDraw();
  }

  function clearPreviewRect() {
    showQuickBar(true);
    if (previewNodeRef.current && !previewNodeRef.current.isDestroyed?.()) {
      previewNodeRef.current.destroy();
      previewNodeRef.current = null;
      overlayLayerRef.current?.batchDraw();
    }
  }

  function draw() {
    const host = hostRef.current;
    if (!host) return;
    const width = host.clientWidth || 800;
    const height = host.clientHeight || 600;
    const stage = stageRef.current || new Konva.Stage({ container: host, width, height });
    stageRef.current = stage;
    stage.width(width);
    stage.height(height);
    stage.destroyChildren();
    previewNodeRef.current = null;
    showQuickBar(true);
    const layer = new Konva.Layer();
    overlayLayerRef.current = layer;
    stage.add(layer);

    const img = imageObjRef.current;
    if (!img || !imageRef.current) {
      const message = canRenderOverlayImage(imageRef.current)
        ? "최종 이미지를 그리는 중입니다…"
        : "이미지를 불러오세요";
      layer.add(new Konva.Text({ text: message, x: 24, y: 24, fill: "#6b7280", fontSize: 14 }));
      layer.draw();
      return;
    }

    const view = vpRef.current.ensure(width, height, img);
    transformRef.current = { scale: view.scale, x: view.x, y: view.y };
    const percent = Math.round(view.scale * 100);
    const isFit = view.mode === "fit";
    setZoomHud((cur) => (cur.ready && cur.percent === percent && cur.isFit === isFit ? cur : { percent, isFit, ready: true }));
    setViewTick((tick) => tick + 1);
    const peekMode = peekRef.current;
    const base = peekMode === "original" && originalImgRef.current ? originalImgRef.current : img;
    layer.add(new Konva.Image({ image: base, ...toStageRect([0, 0, img.width, img.height]) }));
    if (peekMode) {
      layer.draw();
      return;
    }

    // 제자리 편집 중에는 미리보기에 구워진 그 영역의 글자를 지운 배경(마스크 이미지)으로 덮는다.
    // 그래야 편집 박스의 글자만 보이고 이중으로 겹치지 않는다.
    const editing = floatingEditorStateRef.current;
    if (editing?.rid && editing.editing && editorCoveredRef.current) {
      const editRegion = overlayControlItems(imageRef.current, overlayRef.current).find((item) => overlayItemKey(item) === String(editing.rid));
      const cover = editRegion ? editorCoverRect(editRegion, overlayRegionValue(overlayRef.current, editing.rid), img) : null;
      if (cover) {
        const stageCover = toStageRect(cover);
        const group = new Konva.Group({ clip: stageCover, listening: false });
        const mask = maskImgRef.current;
        if (mask) {
          const sx = mask.width / img.width;
          const sy = mask.height / img.height;
          group.add(new Konva.Image({
            image: mask,
            ...stageCover,
            crop: { x: cover[0] * sx, y: cover[1] * sy, width: cover[2] * sx, height: cover[3] * sy },
          }));
          // 렌더처럼 수동 지우개 rect는 흰색으로 채운다.
          overlayEraserRects(overlayRef.current).forEach((rect) => {
            if (Array.isArray(rect) && rect.length >= 4) group.add(new Konva.Rect({ ...toStageRect(rect), fill: "white" }));
          });
        } else {
          // 마스크 이미지가 없으면 흰색으로 덮는다(말풍선 대부분이 흰 바탕).
          group.add(new Konva.Rect({ ...stageCover, fill: "white" }));
        }
        layer.add(group);
      }
    }

    overlayEraserRects(overlayRef.current).forEach((rect, index) => {
      if (!Array.isArray(rect) || rect.length < 4) return;
      const isSelectedEraser = index === selectedEraserRef.current;
      layer.add(new Konva.Rect({
        ...toStageRect(rect),
        fill: "white",
        opacity: isSelectedEraser ? 0.6 : 0.42,
        stroke: isSelectedEraser ? "#0e7490" : "#06b6d4",
        strokeWidth: isSelectedEraser ? 2.5 : 1,
        dash: isSelectedEraser ? [] : [5, 4],
        listening: false,
      }));
    });

    // 고른 박스(외곽선·핸들·라벨)를 맨 위에 그린다. 함께 고른 박스는 그 아래, 나머지는 맨 아래.
    const drawRank = (region) => {
      const key = overlayItemKey(region);
      if (key === String(selectedRegionRef.current)) return 2;
      return extraSelectedRef.current.includes(key) ? 1 : 0;
    };
    const drawItems = overlayControlItems(imageRef.current, overlayRef.current)
      .map((region, index) => ({ region, index, rank: drawRank(region) }))
      .sort((a, b) => a.rank - b.rank || a.index - b.index)
      .map(({ region }) => region);
    const labels = [];
    const selectedNodes = [];
    drawItems.forEach((region) => {
      const rid = overlayItemKey(region);
      const labelText = overlayItemLabel(region);
      const selected = rid === String(selectedRegionRef.current);
      const put = (node) => {
        layer.add(node);
        if (selected) selectedNodes.push(node);
      };
      const grouped = !selected && extraSelectedRef.current.includes(rid);
      const processingBasis = regionProcessingBasis(region);
      const regionColor = overlayRegionColor(region);
      const regionRect = region.region_outline_rect || region.bubble_rect || region.unboxed_rect || region.source_rect;
      const override = overlayRegionValue(overlayRef.current, rid);
      const safeRect = selected
        ? (override.safe_text_rect || region.safe_text_rect || regionRect)
        : (override.safe_text_rect || region.safe_text_rect || region.bubble_rect || region.unboxed_rect || region.source_rect);
      const rotationDeg = Number(override.rotation_deg || 0) || 0;
      // 빈 글(text_override "")은 렌더에서 빠지는 삭제한 박스다. 다시 살릴 수 있게 흐린 점선으로 남긴다.
      const hidden = isOverlayItemHidden(override);
      const editableSafeRect = safeRect && (safeRect[2] < OVERLAY_MIN_RECT_SIZE || safeRect[3] < OVERLAY_MIN_RECT_SIZE)
        ? (region.safe_text_rect || regionRect || safeRect)
        : safeRect;
      if (editableSafeRect) {
        if (grouped) {
          put(new Konva.Rect({
            ...toStageRotatedRect(editableSafeRect, rotationDeg),
            fill: "#2563eb",
            opacity: 0.14,
            stroke: "#2563eb",
            strokeWidth: 1.5,
            listening: false,
          }));
        }
        if (selected) {
          const moveRect = new Konva.Rect({
            ...toStageRotatedRect(editableSafeRect, rotationDeg),
            fill: "#ef4444",
            opacity: 0.10,
            draggable: false,
          });
          moveRect.on("dblclick dbltap", (event) => {
            event.cancelBubble = true;
            openFloatingEditor(rid, true);
          });
          moveRect.on("mouseenter", () => setStageCursor("move"));
          moveRect.on("mouseleave", () => setStageCursor("crosshair"));
          put(moveRect);
        }
        if (
          processingBasis !== TEXT_BASED
          && regionRect
          && !rectsApproximatelyEqual(regionRect, editableSafeRect)
        ) {
          put(new Konva.Rect({
            ...toStageRotatedRect(regionRect, 0),
            stroke: regionColor,
            strokeWidth: selected ? 1.1 : 0.8,
            opacity: selected ? 0.34 : 0.20,
            dash: [3, 5],
            listening: false,
          }));
        }
        const safeBorder = new Konva.Rect({
          ...toStageRotatedRect(editableSafeRect, rotationDeg),
          stroke: selected ? "#ef4444" : hidden ? HIDDEN_BOX_COLOR : regionColor,
          strokeWidth: selected ? 2 : processingBasis === TEXT_BASED ? 1.8 : 1.1,
          opacity: selected ? 0.95 : hidden ? 0.45 : processingBasis === TEXT_BASED ? 0.82 : 0.50,
          dash: hidden ? [2, 4] : processingBasis === TEXT_BASED ? [] : [5, 4],
          hitStrokeWidth: selected ? 18 : 14,
          draggable: false,
        });
        safeBorder.on("dblclick dbltap", (event) => {
          event.cancelBubble = true;
          openFloatingEditor(rid, true);
        });
        if (selected) {
          safeBorder.on("mouseenter", () => setStageCursor("grab"));
          safeBorder.on("mouseleave", () => setStageCursor("crosshair"));
        }
        put(safeBorder);
        if (selected) {
          Object.entries(handlePoints(editableSafeRect)).forEach(([name, point]) => {
            const [hx, hy] = rotatedPoint(point, editableSafeRect, rotationDeg);
            const size = TOUCH_UI ? 16 : 10;
            const stagePoint = toStageRect([hx, hy, 0, 0]);
            const handleNode = new Konva.Rect({
              x: stagePoint.x - size / 2,
              y: stagePoint.y - size / 2,
              width: size,
              height: size,
              fill: "white",
              stroke: "#ef4444",
              strokeWidth: 1.5,
              draggable: false,
              name: `handle-${name}`,
            });
            handleNode.on("mouseenter", () => setStageCursor(resizeCursorForHandle(name)));
            handleNode.on("mouseleave", () => setStageCursor("crosshair"));
            put(handleNode);
          });
          const handleBase = handlePoints(editableSafeRect)[rotationHandleSide(editableSafeRect, rotationDeg) === "bottom" ? "s" : "n"];
          const [topX, topY] = rotatedPoint(handleBase, editableSafeRect, rotationDeg);
          const [rhx, rhy] = rotationHandlePoint(editableSafeRect, rotationDeg);
          const topStage = toStageRect([topX, topY, 0, 0]);
          const rotateStage = toStageRect([rhx, rhy, 0, 0]);
          put(new Konva.Line({
            points: [topStage.x, topStage.y, rotateStage.x, rotateStage.y],
            stroke: "#ef4444",
            strokeWidth: 1.2,
            dash: [4, 4],
            listening: false,
          }));
          const rotateNode = new Konva.Circle({
            x: rotateStage.x,
            y: rotateStage.y,
            radius: ROTATION_HANDLE_RADIUS,
            fill: "white",
            stroke: "#ef4444",
            strokeWidth: 1.8,
            draggable: false,
            name: "handle-rotate",
          });
          rotateNode.on("mouseenter", () => setStageCursor("grab"));
          rotateNode.on("mouseleave", () => setStageCursor("crosshair"));
          put(rotateNode);
        }
      }
      const labelRect = editableSafeRect || regionRect;
      if (labelRect) {
        const labelStageRect = toStageRect(labelRect);
        const lx = labelStageRect.x;
        const ly = labelStageRect.y;
        const shownFontSize = Number(override.font_size) || overlayItemFontSize(region) || 0;
        const tagText = hidden
          ? `${labelText} · 삭제됨`
          : (shownFontSize ? `${labelText} · ${pxToPt(shownFontSize, imageRef.current)}pt` : labelText);
        // 오버레이에는 R 번호와 현재 글자 크기만 간결히 둔다. 처리 기준 배지는 다른 박스 선택을 가려서 뺀다.
        const label = new Konva.Label({ x: lx, y: Math.max(0, ly - 18) });
        label.on("mouseenter", () => setStageCursor("pointer"));
        label.on("mouseleave", () => setStageCursor("crosshair"));
        label.opacity(selected ? 0.96 : 0.78);
        label.add(new Konva.Tag({ fill: selected ? "#ef4444" : hidden ? HIDDEN_BOX_COLOR : regionColor, cornerRadius: 3 }));
        label.add(new Konva.Text({ text: tagText, fill: "white", padding: 3, fontSize: 11, fontStyle: "bold" }));
        labels.push({ key: rid, label, box: labelStageRect, rank: drawRank(region), selected });
      }
    });

    placeBoxLabels(labels);
    labels.filter((item) => !item.selected).forEach((item) => layer.add(item.label));
    // 고른 박스는 다른 박스의 라벨보다도 위에 둔다.
    selectedNodes.forEach((node) => node.moveToTop());
    labels.filter((item) => item.selected).forEach((item) => layer.add(item.label));
    labelSpotsRef.current = [...labels].sort((a, b) => Number(a.selected) - Number(b.selected))
      .map(({ key, label }) => ({ key, x: label.x(), y: label.y(), w: label.width(), h: label.height() }));
    // 렌더된 글자는 상자·라벨보다 위에 보이게 한 겹 더 올린다. 제자리 편집 중에는 덮개가 글자를 가려야 하므로 올리지 않는다.
    const ink = editing?.editing ? null : textInkCanvas(img);
    if (ink) layer.add(new Konva.Image({ image: ink, ...toStageRect([0, 0, img.width, img.height]), listening: false }));

    layer.draw();
  }

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    host.innerHTML = "";
    stageRef.current = new Konva.Stage({ container: host, width: host.clientWidth || 800, height: host.clientHeight || 600 });
    pinStageToCanvasTouches(stageRef.current, hostRef.current);
    const stage = stageRef.current;
    const vp = vpRef.current;
    vp.attach();
    const onDoubleClick = (event) => {
      if (isFloatingEditorEvent(event) || peekRef.current) return;
      // 첫 클릭이 방금 확대했으면 화면이 움직인 뒤라 두 번째 클릭 자리가 다른 박스일 수 있다. 확대한 박스를 편집한다.
      const justFocused = floatingEditorStateRef.current;
      if (justFocused && Date.now() - focusOpenedAtRef.current < 600) {
        openFloatingEditor(justFocused.rid, true);
        dragRef.current = null;
        clearPreviewRect();
        return;
      }
      const point = pointerToImage(stage);
      const hit = findRegionAt(point);
      if (!hit) {
        // 빈 곳 더블클릭은 화면 맞춤
        vp.fit();
        return;
      }
      const key = overlayItemKey(hit);
      openFloatingEditor(key, true);
      dragRef.current = null;
      clearPreviewRect();
    };
    let touchAt = null; // 터치로 끄는 중이면 마지막으로 반영한 터치 이벤트(떼는 신호가 빠졌을 때 이 자리에서 끝낸다)
    const onDown = (event) => {
      touchAt = event?.evt?.type === "touchstart" ? event : null;
      // 경계선을 숨긴 동안에는 보이지 않는 박스가 눌려 움직이지 않게 한다.
      if (isFloatingEditorEvent(event) || peekRef.current) return;
      if (Date.now() < suppressStagePointerUntilRef.current) return;
      // 오른쪽·가운데 버튼으로는 박스를 고르거나 옮기지 않는다.
      if (event?.evt?.button) return;
      // 터치: 누르는 순간 선택이 바뀌어 draw()가 레이어 캔버스를 새로 만들면, 손가락을 댄 캔버스가 DOM에서 빠져
      // touchend가 Konva에 오지 않는다(마우스와 달리 터치 이벤트는 처음 닿은 요소로만 간다). 그 요소에서 직접 받아 onUp을 부른다.
      const rawTouch = event?.evt;
      if (rawTouch?.type === "touchstart" && rawTouch.target instanceof Node) {
        const target = rawTouch.target;
        const finish = (endEvent) => {
          if (isPalmEvent(endEvent)) return;
          target.removeEventListener("touchend", finish);
          target.removeEventListener("touchcancel", finish);
          if (endEvent.type === "touchend" && !target.isConnected) onUp(endEvent);
        };
        target.addEventListener("touchend", finish);
        target.addEventListener("touchcancel", finish);
      }
      const point = pointerToImage(stage);
      const img = imageObjRef.current;
      if (eraserActiveRef.current) {
        closeFloatingEditor();
        dragRef.current = {
          startClient: eventClientPoint(event),
          start: point,
          active: true,
          mode: "eraser",
          imageSize: img ? { width: img.width, height: img.height } : null,
        };
        setPreviewRect({ tool: "eraser", rect: [point.x, point.y, 1, 1] });
        return;
      }
      if (textBoxActiveRef.current) {
        closeFloatingEditor();
        dragRef.current = {
          startClient: eventClientPoint(event),
          start: point,
          active: true,
          mode: "textbox",
          imageSize: img ? { width: img.width, height: img.height } : null,
        };
        setPreviewRect({ tool: "textbox", rect: [point.x, point.y, 1, 1] });
        return;
      }
      const hit = findRegionAt(point);
      const hitKey = hit ? overlayItemKey(hit) : null;
      const domEvent = event?.evt || event;
      if (hit && (shiftOn(domEvent) || domEvent?.metaKey || domEvent?.ctrlKey) && onToggleRegionRef.current) {
        // Shift/Cmd+클릭: 여러 박스를 선택에 더하거나 뺀다(이동·크기 조절 없음).
        onToggleRegionRef.current(hitKey);
        dragRef.current = null;
        clearPreviewRect();
        return;
      }
      const previousSelectedKey = selectedRegionRef.current ? String(selectedRegionRef.current) : null;
      const wasSelectedHit = Boolean(hitKey && previousSelectedKey === String(hitKey));
      if (!hit && onSelectRegionsRef.current) {
        // 빈 곳을 끌면 사각형 안의 박스를 한꺼번에 고른다. Shift/Cmd를 누르고 시작하면 기존 선택에 더한다.
        const additive = Boolean(shiftOn(domEvent) || domEvent?.metaKey || domEvent?.ctrlKey);
        const leaveSelection = () => {
          if (!additive) {
            selectRegionId(null);
            selectedRegionRef.current = null;
          }
          closeFloatingEditor({ fit: true });
        };
        // 손가락은 두 손가락 확대의 첫 손가락일 수 있으므로, 끌거나 뗄 때까지 선택 해제와 확대 닫기를 미룬다.
        const deferred = domEvent?.type === "touchstart";
        if (!deferred) leaveSelection();
        dragSeqRef.current += 1;
        dragRef.current = {
          id: dragSeqRef.current,
          start: point,
          startClient: eventClientPoint(event),
          moved: false,
          active: true,
          mode: "marquee",
          additive,
          begin: deferred ? leaveSelection : null,
          imageSize: null,
        };
        clearPreviewRect();
        return;
      }
      if (hit) {
        selectRegionId(hitKey);
        selectedRegionRef.current = hitKey;
      } else {
        selectRegionId(null);
        selectedRegionRef.current = null;
        closeFloatingEditor({ fit: true });
      }
      const safeRect = hit ? regionDisplayRect(hit) : selectedSafeRect();
      const rotationDeg = hit ? rotationForRegion(hitKey) : 0;
      const rotateHit = wasSelectedHit ? rotationHandleAt(point, safeRect, rotationDeg) : false;
      const handle = wasSelectedHit && !rotateHit ? rotatedHandleAt(point, safeRect, rotationDeg) : null;
      const moveHit = wasSelectedHit && pointInRotatedRect(point, safeRect, rotationDeg);
      const mode = rotateHit ? "rotate" : (handle ? "resize" : (moveHit ? "move" : "select"));
      dragSeqRef.current += 1;
      dragRef.current = {
        id: dragSeqRef.current,
        start: point,
        startClient: eventClientPoint(event),
        moved: false,
        active: Boolean(wasSelectedHit && (rotateHit || handle || moveHit)),
        mode,
        handle,
        hitKey,
        startRect: safeRect,
        startRotation: rotationDeg,
        handleSide: rotateHit ? rotationHandleSide(safeRect, rotationDeg) : null,
        lastAngle: rotationDeg,
        imageSize: img ? { width: img.width, height: img.height } : null,
      };
      clearPreviewRect();
    };
    const dragRectAt = (point) => {
      if (!dragRef.current?.active) return;
      const drag = dragRef.current;
      let rect = null;
      if (drag.mode === "eraser" || drag.mode === "textbox") {
        rect = rectFromPoints(drag.start, point);
      } else if (drag.mode === "rotate") {
        return null;
      } else if (drag.mode === "resize" && drag.startRect && drag.handle) {
        rect = resizedRectFromHandle(drag.startRect, drag.handle, point);
      } else if (drag.mode === "move" && drag.startRect) {
        const dx = point.x - drag.start.x;
        const dy = point.y - drag.start.y;
        rect = [drag.startRect[0] + dx, drag.startRect[1] + dy, drag.startRect[2], drag.startRect[3]];
      } else {
        rect = rectFromPoints(drag.start, point);
      }
      if (rect && drag.imageSize) {
        rect = drag.mode === "move"
          ? clampMovedRect(rect, drag.imageSize)
          : clampEditableRect(rect, drag.imageSize, drag.startRect, drag.mode === "resize" ? drag.handle : null);
      }
      return rect;
    };
    const onMove = (event) => {
      if (event?.evt?.type === "touchmove") touchAt = event;
      // 끌고 있는 동안에는 입력창이나 툴바 위를 지나가도 계속 따라간다.
      if (isFloatingEditorEvent(event) && !dragRef.current?.active) return;
      if (Date.now() < suppressStagePointerUntilRef.current) return;
      if (dragRef.current && (event?.evt || event)?.buttons === 0) {
        // 터치로 그리다 떼는 신호가 빠졌으면 마지막으로 그린 자리에서 끝낸다.
        if (touchAt) { onUp(touchAt); return; }
        // 창 밖에서 버튼을 놓아 mouseup을 받지 못했다. 버튼 없이 따라다니지 않게 끝낸다.
        dragRef.current = null;
        clearPreviewRect();
        return;
      }
      const drag = dragRef.current;
      // move/resize/rotate는 화면 기준 3px 이상 움직인 뒤부터 반영한다.
      if (drag?.active && drag.mode !== "eraser" && drag.mode !== "textbox" && !drag.moved) {
        if (!dragMovedEnough(drag, event)) return;
        drag.moved = true;
        if (drag.begin) {
          drag.begin();
          drag.begin = null;
          dragRef.current = drag;
        }
      }
      const point = eventToImage(event) || pointerToImage(stage);
      const rect = dragRectAt(point);
      if (rect && rect[2] >= 4 && rect[3] >= 4) {
        setPreviewRect(drag?.mode === "eraser" || drag?.mode === "marquee" || drag?.mode === "textbox" ? { tool: drag.mode, rect } : rect);
      } else if (drag?.mode === "rotate" && drag.startRect && selectedRegionRef.current) {
        const angle = rotationAngleForPoint(point, drag.startRect, shiftOn(event?.evt || event), drag.handleSide);
        // window/stage mousemove가 같은 이벤트로 두 번 들어오므로 같은 각도는 다시 커밋하지 않는다.
        if (angle === drag.lastAngle) return;
        drag.lastAngle = angle;
        // 한 번의 회전 드래그는 실행 취소 기록 한 칸으로 묶는다.
        updateRegionOverride(selectedRegionRef.current, { rotation_deg: angle }, `rotate:${drag.id}`);
        setStatus(`${selectedBoxLabel()} 회전 ${angle}°`);
      }
    };
    const onUp = (event) => {
      if (isFloatingEditorEvent(event) && !dragRef.current?.active) return;
      if (Date.now() < suppressStagePointerUntilRef.current) {
        dragRef.current = null;
        clearPreviewRect();
        return;
      }
      const end = eventToImage(event) || pointerToImage(stage);
      const drag = dragRef.current;
      if (drag?.begin) {
        drag.begin();
        drag.begin = null;
      }
      const rect = drag?.active ? dragRectAt(end) : null;
      // 클릭/더블클릭(이동 없음)은 글자 상자·회전을 수동값으로 저장하지 않는다.
      const moved = Boolean(drag?.moved || (drag?.active && dragMovedEnough(drag, event)));
      if (drag?.mode === "eraser") {
        if (rect && rect[2] >= 4 && rect[3] >= 4 && moved) {
          addEraserRect(rect);
          selectEraserIndex(null);
        } else {
          // 끌지 않고 클릭하면 그 자리의 지우개 영역을 고른다 (Delete로 삭제).
          const index = eraserIndexAt(end);
          selectEraserIndex(index);
          if (index != null) setStatus(`지우개 영역 ${index + 1} 선택 (Delete로 삭제)`);
        }
      } else if (drag?.mode === "textbox") {
        if (moved && rect) addFreeTextBox(rect);
        else setStatus("드래그해서 텍스트 박스를 그리세요");
      } else if (drag?.mode === "marquee") {
        if (moved && rect && rect[2] >= 4 && rect[3] >= 4) {
          const keys = overlayControlItems(imageRef.current, overlayRef.current)
            .filter((region) => {
              const box = regionDisplayRect(region);
              return box && box[0] < rect[0] + rect[2] && box[0] + box[2] > rect[0] && box[1] < rect[1] + rect[3] && box[1] + box[3] > rect[1];
            })
            .map((region) => overlayItemKey(region));
          if (keys.length) {
            onSelectRegionsRef.current?.(keys, drag.additive);
            setStatus(`${keys.length}개 박스 선택`);
          }
        }
      } else if (drag?.hitKey && !moved && (drag.mode === "select" || drag.mode === "move")) {
        // 움직이지 않은 클릭: 박스로 확대해 편집하거나, 열려 있으면 닫고 원래 배율로 돌아간다.
        toggleFocusEditorFromClick(String(drag.hitKey));
      } else if (drag?.mode === "rotate") {
        if (moved && drag.startRect && selectedRegionRef.current) {
          const angle = rotationAngleForPoint(end, drag.startRect, shiftOn(event?.evt || event), drag.handleSide);
          if (angle !== drag.lastAngle) {
            updateRegionOverride(selectedRegionRef.current, { rotation_deg: angle }, `rotate:${drag.id}`);
            setStatus(`${selectedBoxLabel()} 회전 ${angle}°`);
          }
        }
      } else if (
        moved
        && rect
        && rect[2] >= 4
        && rect[3] >= 4
        && selectedRegionRef.current
        && !rectsApproximatelyEqual(rect, drag.startRect, 0)
      ) {
        updateRegionOverride(selectedRegionRef.current, { safe_text_rect: rect });
        setStatus(`${selectedBoxLabel()} 글자 상자 ${drag?.mode === "resize" ? "크기 조절" : drag?.mode === "move" ? "이동" : "조정"}`);
      }
      dragRef.current = null;
      clearPreviewRect();
    };
    stage.on("dblclick dbltap", onDoubleClick);
    stage.on("mousedown touchstart", onDown);
    stage.on("mousemove touchmove", onMove);
    stage.on("mouseup touchend", onUp);
    const resize = () => draw();
    const onWindowMove = (event) => {
      if (!dragRef.current?.active) return;
      onMove(event);
    };
    const onWindowUp = (event) => {
      if (!dragRef.current?.active) return;
      onUp(touchAt || event);
    };
    // 첫 클릭이 화면을 확대하고 캔버스를 새로 만들어, 캔버스의 dblclick은 첫 더블클릭에 오지 않는다. 같은 자리를 잇달아 누른 것을 직접 센다.
    let lastTap = null;
    let secondTap = false;
    const onTapDown = (event) => {
      secondTap = Boolean(lastTap && !event.button && Date.now() - lastTap.at < 500
        && Math.hypot(event.clientX - lastTap.x, event.clientY - lastTap.y) < 8
        && Date.now() - focusOpenedAtRef.current < 600);
    };
    const onTapUp = (event) => {
      const open = floatingEditorStateRef.current;
      if (secondTap && open && !open.editing && !peekRef.current) {
        openFloatingEditor(open.rid, true);
        dragRef.current = null;
        clearPreviewRect();
        lastTap = null;
      } else {
        lastTap = event.button ? null : { at: Date.now(), x: event.clientX, y: event.clientY };
      }
      secondTap = false;
    };
    host.addEventListener("pointerdown", onTapDown);
    host.addEventListener("pointerup", onTapUp);
    window.addEventListener("resize", resize);
    // 창 크기는 그대로인데 원본 창을 접거나 패널 폭이 바뀌어 캔버스 자리만 달라져도 다시 맞춘다.
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => resize());
    observer?.observe(host);
    window.addEventListener("mousemove", onWindowMove, true);
    window.addEventListener("mouseup", onWindowUp, true);
    const stopLostTouchWatch = watchLostTouchEnd(host, { active: () => (touchAt && dragRef.current?.active ? dragRef.current : null), finish: () => onUp(touchAt) });
    return () => {
      stopLostTouchWatch();
      vp.detach();
      observer?.disconnect();
      host.removeEventListener("pointerdown", onTapDown);
      host.removeEventListener("pointerup", onTapUp);
      window.removeEventListener("resize", resize);
      window.removeEventListener("mousemove", onWindowMove, true);
      window.removeEventListener("mouseup", onWindowUp, true);
      stage.destroy();
      stageRef.current = null;
    };
  }, []);

  useEffect(() => {
    // 다른 페이지로 바뀐 뒤라 모아 둔 입력을 새 페이지에 쓰지 않는다.
    closeFloatingEditor({ discard: true });
    selectEraserIndex(null);
  }, [image?.id, image?.input_url]);

  useEffect(() => {
    // 도구가 바뀌면 커서와 지우개 선택을 정리한다.
    setStageCursor(tool === "eraser" ? "cell" : tool === "hand" ? "" : "crosshair");
    if (tool !== "eraser") selectEraserIndex(null);
    vpRef.current.refreshCursor();
  }, [tool]);

  useEffect(() => {
    // 실행 취소 등으로 eraser rect가 줄면 범위를 벗어난 선택을 지운다.
    const index = selectedEraserRef.current;
    if (index != null && index >= overlayEraserRects(overlayGuidance).length) selectEraserIndex(null);
  }, [overlayGuidance]);

  useEffect(() => {
    const pageKey = imageKey();
    // 다른 페이지면 이전 이미지를 바로 내리고, 같은 페이지의 새 preview 버전이면 로드될 때까지 이전 이미지를 유지한다.
    if (loadedPageKeyRef.current !== pageKey) imageObjRef.current = null;
    const url = image?.final_url || (canRenderOverlayImage(image) ? "" : image?.input_url);
    if (!url) {
      imageObjRef.current = null;
      draw();
      return undefined;
    }
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      imageObjRef.current = img;
      loadedPageKeyRef.current = pageKey;
      draw();
    };
    img.src = url;
    return () => {
      cancelled = true;
      img.onload = null;
    };
  }, [image?.final_url, image?.has_integrated_json, image?.input_url, image?.id]);

  const maskUrl = image?.restore_preview_url || image?.masked_url || "";
  useEffect(() => {
    maskImgRef.current = null;
    if (!maskUrl) return undefined;
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      maskImgRef.current = img;
      // 글자 층(textInkCanvas)과 편집 덮개가 마스크를 쓰므로 다시 그린다.
      draw();
    };
    img.src = maskUrl;
    return () => {
      cancelled = true;
      img.onload = null;
    };
  }, [maskUrl]);

  const originalUrl = image?.input_url || "";
  useEffect(() => {
    originalImgRef.current = null;
    if (!originalUrl) return undefined;
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      originalImgRef.current = img;
      if (peekRef.current === "original") draw();
    };
    img.src = originalUrl;
    return () => {
      cancelled = true;
      img.onload = null;
    };
  }, [originalUrl]);

  // \ 를 누르는 동안 경계선을 숨기고, Shift를 함께 누르면 원본을 보여 준다. 글을 입력하는 중에는 글자로 들어간다.
  useEffect(() => {
    let held = false;
    const release = () => {
      held = false;
      setPeek(null);
    };
    const onKeyDown = (event) => {
      if (held && event.key === "Shift") { setPeek("original"); return; }
      if (event.code !== "Backslash" || event.repeat || event.metaKey || event.ctrlKey || event.altKey) return;
      if (typesText(event.target) || dragRef.current) return;
      held = true;
      setPeek(event.shiftKey ? "original" : "clean");
    };
    const onKeyUp = (event) => {
      if (!held) return;
      if (event.code === "Backslash") release();
      else if (event.key === "Shift") setPeek("clean");
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    window.addEventListener("blur", release);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
      window.removeEventListener("blur", release);
    };
  }, []);

  const drawnGuidanceRef = useRef(null);
  const drawDepsRef = useRef(null);
  useEffect(() => {
    // 편집 중 그 영역의 글·글자 스타일만 바뀐 경우에는 캔버스(영역 상자·덮개)가 그대로라 전체 재구성을 건너뛴다.
    const deps = [image, selectedRegionId, extraSelectedIds, eraserActive, selectedEraser, floatingEditor, peek];
    const sameOthers = drawDepsRef.current && deps.every((value, index) => value === drawDepsRef.current[index]);
    const rid = floatingEditorStateRef.current?.rid;
    drawDepsRef.current = deps;
    const prevGuidance = drawnGuidanceRef.current;
    drawnGuidanceRef.current = overlayGuidance;
    if (sameOthers && rid != null && onlyEditorTextStyleChanged(prevGuidance, overlayGuidance, rid)) return;
    draw();
  }, [image, overlayGuidance, selectedRegionId, extraSelectedIds, eraserActive, selectedEraser, floatingEditor, peek]);

  useEffect(() => () => clearTimeout(editorCommitTimerRef.current), []);

  // 박스를 골랐거나 확대한 동안 캔버스 바깥(오른쪽 패널을 포함한 빈 곳, 왼쪽 도구)을 눌러도 캔버스의 빈 곳처럼 선택을 풀고,
  // 확대했다면 전체 보기로 돌아간다. 원본 창을 끌어 옮기는 동작과 구분하려고, 거의 움직이지 않고 뗐을 때만 푼다.
  useEffect(() => {
    if (!floatingEditor && !selectedRegionId) return undefined;
    let down = null;
    const onDown = (event) => {
      down = event.isPrimary && event.button === 0 && releasesZoom(event.target) ? { x: event.clientX, y: event.clientY } : null;
    };
    const onUp = (event) => {
      const start = down;
      if (!event.isPrimary) return;
      down = null;
      if (!start || Math.hypot(event.clientX - start.x, event.clientY - start.y) > 5) return;
      closeFloatingEditor({ fit: true });
      selectRegionId(null);
      selectedRegionRef.current = null;
    };
    const onCancel = () => { down = null; };
    document.addEventListener("pointerdown", onDown, true);
    document.addEventListener("pointerup", onUp, true);
    document.addEventListener("pointercancel", onCancel, true);
    return () => {
      document.removeEventListener("pointerdown", onDown, true);
      document.removeEventListener("pointerup", onUp, true);
      document.removeEventListener("pointercancel", onCancel, true);
    };
  }, [floatingEditor, selectedRegionId]);

  const editorRegion = floatingEditor
    ? overlayControlItems(image, overlayGuidance).find((region) => overlayItemKey(region) === String(floatingEditor.rid))
    : null;

  // 확대한 채로 쓰기 방향을 바꾸면 툴바가 위와 옆 사이를 옮겨 가므로, 그 자리가 비도록 다시 맞춘다.
  const editorVertical = floatingEditor && editorRegion
    ? overlayWritingModeChoice(overlayRegionValue(overlayGuidance, floatingEditor.rid), overlayLayoutEntry(image, editorRegion)) === "vertical"
    : null;
  const editorModeRef = useRef({ rid: null, vertical: null });
  useEffect(() => {
    const last = editorModeRef.current;
    const rid = floatingEditor?.rid ?? null;
    editorModeRef.current = { rid, vertical: editorVertical };
    if (rid == null || last.rid !== rid || last.vertical == null || editorVertical == null || last.vertical === editorVertical) return;
    const rect = selectedBoxRect(editorRegion, overlayRegionValue(overlayGuidance, rid));
    if (rect) zoomToEditorBox(rect, editorVertical);
  }, [floatingEditor?.rid, editorVertical]);

  let sourcePeekRect = null; // 이번 렌더에서 원문 조각이 놓인 자리. 빠른 크기 막대가 피한다.

  return (
    <div className={`overlay-canvas-wrap${eraserActive ? " eraser-active" : ""}${peek ? " peeking" : ""}`}>
      <div className="overlay-tool-column">
      {readOnly ? null : <div className="overlay-local-toolbar" role="group" aria-label="글자 입히기 도구">
        {OVERLAY_TOOLS.map(([id, name, hint]) => (
          <button key={id} type="button" data-overlay-tool={id} className={tool === id ? "active" : ""} aria-pressed={tool === id} aria-label={name} title={`${name}. ${hint}`}
            onClick={(event) => {
              event.preventDefault();
              if (id === "eraser") toggleEraserTool();
              else if (id === "textbox") toggleTextBoxTool();
              else setTool?.(id);
            }}>
            <GuidanceToolIcon tool={id === "textbox" ? "ubox" : id} />
            {TOUCH_UI ? <em>{OVERLAY_TOOL_SHORT[id]}</em> : null}
          </button>
        ))}
      </div>}
      {originalUrl ? (
        <div className="overlay-peek-hold" role="group" aria-label="누르는 동안 보기">
          {[["clean", "선 숨김", "경계선 숨기기", "누르고 있는 동안 경계선·번호표·조절 점을 숨기고 완성된 모습만 봅니다 (\\ 키)"], ["original", "원본", "원본 보기", "누르고 있는 동안 같은 자리에 원본 이미지를 봅니다 (Shift+\\ 키)"]]
            .filter(([id]) => id === "original" || !readOnly)
            .map(([id, label, name, title]) => (
              <button
                key={id}
                type="button"
                className={peek === id ? "holding" : ""}
                aria-label={name}
                title={`${name}. ${title}`}
                onMouseDown={(event) => event.preventDefault()}
                onPointerDown={() => setPeek(id)}
                onPointerUp={() => setPeek(null)}
                onPointerLeave={() => setPeek(null)}
                onPointerCancel={() => setPeek(null)}
              >{label}</button>
            ))}
        </div>
      ) : null}
      </div>
      <div id="overlayStageHost" ref={hostRef} />
      {zoomHud.ready ? (
        <div className="canvas-zoom-hud overlay-zoom-hud" role="group" aria-label="캔버스 배율 조작">
          <button type="button" onClick={() => vpRef.current?.zoomBy(1 / 1.25)} title="축소 (⌘-)">−</button>
          <button type="button" className="zoom-readout" onClick={() => (zoomHud.isFit ? vpRef.current?.zoom100() : vpRef.current?.fit())} title={zoomHud.isFit ? "100% 실제 크기로 보기 (Shift+0)" : "화면 맞춤 (Shift+1 / ⌘0)"}>
            {zoomHud.percent}%
          </button>
          <button type="button" onClick={() => vpRef.current?.zoomBy(1.25)} title="확대 (⌘+)">+</button>
          {!zoomHud.isFit ? <button type="button" className="zoom-fit-btn" onClick={() => vpRef.current?.fit()} title="화면 맞춤 (Shift+1 / ⌘0)">맞춤</button> : null}
        </div>
      ) : null}
      {focusLayout ? null : <><label className="focus-on-click" title="켜면 박스를 한 번 눌렀을 때 그 박스로 확대합니다. 끄면 선택만 합니다. 글 편집은 더블클릭이나 Enter입니다.">
        <input
          type="checkbox"
          checked={focusOnClick}
          onChange={(event) => {
            const next = event.target.checked;
            setFocusOnClick(next);
            try { window.localStorage.setItem(FOCUS_ON_CLICK_KEY, next ? "1" : "0"); } catch { /* 저장 실패는 무시 */ }
            if (!next && floatingEditorStateRef.current && !floatingEditorStateRef.current.editing) closeFloatingEditor({ fit: true });
          }}
        />
        클릭 시 박스 확대
      </label>
      <label className="focus-on-click source-peek-toggle" title="켜면 선택한 박스 옆에 그 영역의 원문(일본어)을 같은 배율로 띄웁니다.">
        <input
          type="checkbox"
          checked={sourcePeek}
          onChange={(event) => {
            const next = event.target.checked;
            setSourcePeek(next);
            try { window.localStorage.setItem(SOURCE_PEEK_KEY, next ? "1" : "0"); } catch { /* 저장 실패는 무시 */ }
          }}
        />
        원문 함께 보기
      </label></>}
      {sourcePeek && !focusLayout ? (() => {
        // OCR에 보낸 조각(인덱스 시트에서 그 영역 칸, 왼쪽 R 번호 라벨 칸은 뺌)을 선택한 박스 옆에 원본과 같은 배율로 보여 준다.
        // 시트가 없거나 영역 칸 정보가 없으면 원본 페이지에서 영역 사각형+여백을 잘라 보여 준다.
        if (selectedRegionId == null || !hostRef.current) return null;
        const region = overlayControlItems(image, overlayGuidance).find((item) => overlayItemKey(item) === String(selectedRegionId));
        const boxRect = region ? selectedBoxRect(region, overlayRegionValue(overlayGuidance, selectedRegionId)) : null;
        if (!region || !boxRect) return null;
        void viewTick; // 확대·이동 때마다 다시 계산한다
        const host = hostRef.current;
        const wrapW = host.parentElement?.clientWidth || 0;
        const wrapH = host.parentElement?.clientHeight || 0;
        const box = toStageRect(boxRect);
        const indexed = region.indexed_sheet_rect;
        const sheetRect = region.sheet_rect;
        // 원래 영역 크기(박스 항목의 bubble_rect는 글자 박스로 덮여 있어 원래 값은 region_outline_rect에 있다).
        // 통합 OCR 타일·지우기 보정으로 crop 범위가 넓어진 경우 ocr_crop_rect가 시트 조각의 실제 원본 크기다.
        const outline = region.ocr_crop_rect || region.region_outline_rect || region.unboxed_rect || null;
        let srcUrl;
        let src;
        let fullW;
        let fullH;
        let pagePx; // 조각 1px이 원본 페이지 몇 px인지
        if (image?.indexed_sheet_url && sheetDims?.url === image.indexed_sheet_url && Array.isArray(indexed) && Array.isArray(sheetRect) && sheetRect[2] > 0 && sheetRect[3] > 0) {
          const labelW = Math.max(0, indexed[2] - sheetRect[2]);
          src = [indexed[0] + labelW, indexed[1], sheetRect[2], sheetRect[3]];
          srcUrl = image.indexed_sheet_url;
          fullW = sheetDims.w;
          fullH = sheetDims.h;
          pagePx = outline && outline[2] > 0 ? outline[2] / sheetRect[2] : 1;
        } else {
          const rawSrc = outline || regionDisplayRect(region);
          const pageW = imageObjRef.current?.width;
          const pageH = imageObjRef.current?.height;
          if (!image?.input_url || !rawSrc || !pageW || !pageH || rawSrc[2] <= 0 || rawSrc[3] <= 0) return null;
          const pad = Math.max(SOURCE_PEEK_PAD_MIN, Math.round(Math.max(rawSrc[2], rawSrc[3]) * SOURCE_PEEK_PAD_RATIO));
          const x0 = Math.max(0, rawSrc[0] - pad);
          const y0 = Math.max(0, rawSrc[1] - pad);
          src = [x0, y0, Math.min(pageW, rawSrc[0] + rawSrc[2] + pad) - x0, Math.min(pageH, rawSrc[1] + rawSrc[3] + pad) - y0];
          srcUrl = image.input_url;
          fullW = pageW;
          fullH = pageH;
          pagePx = 1;
        }
        let k = (transformRef.current.scale || 1) * pagePx;
        // 화면에 비해 너무 크면 줄인다(가로 40%, 세로 85%까지).
        k = Math.min(k, (wrapW * 0.4) / src[2], (wrapH * 0.85) / src[3]);
        const rightLeft = host.offsetLeft + box.x + box.width + SOURCE_PEEK_GAP;
        // 박스 양옆 중 넓은 쪽에도 안 들어가면 그 폭에 맞춰 줄여 글을 덮지 않게 한다(너무 좁으면 읽을 수 있는 폭까지만).
        // 세로쓰기 툴바가 박스 옆에 있으면 그 반대쪽에 둔다.
        const toolbarSide = editorVertical ? sideToolbarSpot(focusEditorBox(box))?.side : null;
        const roomRight = toolbarSide === "right" ? 0 : wrapW - 4 - rightLeft;
        const roomLeft = toolbarSide === "left" ? 0 : host.offsetLeft + box.x - SOURCE_PEEK_GAP - 4;
        const sideRoom = Math.max(roomRight, roomLeft);
        k = Math.min(k, Math.max(SOURCE_PEEK_MIN_WIDTH, sideRoom) / src[2]);
        const w = src[2] * k;
        const h = src[3] * k;
        const left = w <= roomRight || toolbarSide === "left" ? Math.min(rightLeft, Math.max(4, wrapW - 4 - w)) : Math.max(4, host.offsetLeft + box.x - SOURCE_PEEK_GAP - w);
        const top = Math.min(Math.max(4, host.offsetTop + box.y), Math.max(4, wrapH - h - 4));
        sourcePeekRect = [left, top, w, h];
        return (
          <div
            className="source-peek"
            aria-label="원문"
            style={{
              left, top, width: w, height: h,
              backgroundImage: `url("${srcUrl}")`,
              backgroundSize: `${fullW * k}px ${fullH * k}px`,
              backgroundPosition: `${-src[0] * k}px ${-src[1] * k}px`,
            }}
          />
        );
      })() : null}
      {TOUCH_UI && quickStyle && !readOnly && !floatingEditor && !eraserActive && !textBoxActive && selectedRegionId != null && hostRef.current ? (() => {
        // 터치 화면: 확대하지 않아도 고른 박스 옆에 크기·글꼴 막대를 띄운다. 자세한 설정은 확대 툴바와 오른쪽 패널에 있다.
        void viewTick; // 확대·이동 때마다 다시 계산한다
        const items = overlayControlItems(image, overlayGuidance);
        const region = items.find((item) => overlayItemKey(item) === String(selectedRegionId));
        const rect = region ? selectedBoxRect(region, overlayRegionValue(overlayGuidance, selectedRegionId)) : null;
        if (!rect) return null;
        const host = hostRef.current;
        const wrap = host.parentElement;
        const wrapBounds = wrap.getBoundingClientRect();
        const toWrap = (imageRect, angle) => {
          const box = toStageRect(imageRect);
          return rotatedBounds([box.x + host.offsetLeft, box.y + host.offsetTop, box.width, box.height], angle);
        };
        const angle = rotationForRegion(selectedRegionId);
        const handleBelow = rotationHandleSide(rect, angle) === "bottom";
        const spot = placeQuickBar({
          box: toWrap(rect, angle),
          size: quickBarSize,
          area: [wrap.clientWidth, wrap.clientHeight],
          gaps: { top: handleBelow ? 28 : TOOLBAR_GAP_ABOVE + 4, bottom: handleBelow ? TOOLBAR_GAP_ABOVE + 4 : 18, side: 18 },
          blocks: [
            sourcePeekRect,
            ...[...wrap.querySelectorAll(".overlay-local-toolbar, .overlay-peek-hold, .overlay-zoom-hud, .focus-on-click")].map((node) => {
              const bounds = node.getBoundingClientRect();
              return [bounds.left - wrapBounds.left, bounds.top - wrapBounds.top, bounds.width, bounds.height];
            }),
          ].filter(Boolean),
          others: items.filter((item) => overlayItemKey(item) !== String(selectedRegionId) && !isOverlayItemHidden(overlayRegionValue(overlayGuidance, overlayItemKey(item))))
            .map((item) => [selectedBoxRect(item, overlayRegionValue(overlayGuidance, overlayItemKey(item))), rotationForRegion(overlayItemKey(item))])
            .filter(([itemRect]) => itemRect)
            .map(([itemRect, itemAngle]) => toWrap(itemRect, itemAngle)),
        });
        return (
          <div ref={quickBarRef} className="quick-size-bar" role="group" aria-label={`${quickStyle.label} 글자 크기·글꼴`} style={spot}>
            <button type="button" className="step" onClick={() => quickStyle.onStep(-1)} aria-label="글자 크기 줄이기">−</button>
            <output>{quickStyle.pt ? <>{quickStyle.pt}<small>pt</small></> : "혼합"}</output>
            <button type="button" className="step" onClick={() => quickStyle.onStep(1)} aria-label="글자 크기 키우기">+</button>
            {quickStyle.basePt ? (
              <button type="button" className="to-base" onClick={quickStyle.onBase} disabled={quickStyle.pt === quickStyle.basePt} aria-label={`프로젝트 기준 크기 ${quickStyle.basePt}pt로`}><small>기준</small>{quickStyle.basePt}</button>
            ) : null}
            <select value={quickStyle.fontStyle || ""} onChange={(event) => quickStyle.onFontStyle(event.target.value)} aria-label="글꼴 스타일">
              {quickStyle.fontStyle ? null : <option value="" disabled>혼합</option>}
              {FONT_STYLES.map(([id, _short, label]) => <option key={id} value={id}>{label}</option>)}
            </select>
            {quickStyle.emphasis}
          </div>
        );
      })() : null}
      {focusPanel && !floatingEditor && !eraserActive && !textBoxActive && selectedRegionId != null && hostRef.current && imageObjRef.current ? (() => {
        void viewTick; // 확대·이동 때마다 다시 계산한다
        const region = overlayControlItems(image, overlayGuidance).find((item) => overlayItemKey(item) === String(selectedRegionId));
        const rect = region ? selectedBoxRect(region, overlayRegionValue(overlayGuidance, selectedRegionId)) : null;
        if (!rect) return null;
        const host = hostRef.current;
        const wrap = host.parentElement;
        const { width: pageW, height: pageH } = imageObjRef.current;
        const toWrap = (imageRect) => {
          const box = toStageRect(imageRect);
          return [box.x + host.offsetLeft, box.y + host.offsetTop, box.width, box.height];
        };
        const spot = placeFocusPanel({
          box: toWrap(rect),
          page: toWrap([0, 0, pageW, pageH]),
          area: [wrap.clientWidth, wrap.clientHeight],
          width: FOCUS_PANEL_WIDTH,
          height: focusPanelHeight,
          insetLeft: FOCUS_PANEL_INSET_LEFT,
          insetBottom: FOCUS_PANEL_INSET_BOTTOM,
        });
        const outline = region.ocr_crop_rect || region.region_outline_rect || region.unboxed_rect || regionDisplayRect(region);
        let crop = null;
        if (focusSource && image?.input_url && outline?.[2] > 0 && outline?.[3] > 0) {
          const pad = Math.max(SOURCE_PEEK_PAD_MIN, Math.round(Math.max(outline[2], outline[3]) * SOURCE_PEEK_PAD_RATIO));
          crop = [outline[0] - pad, outline[1] - pad, outline[2] + pad * 2, outline[3] + pad * 2];
        }
        const beside = crop && spot.sourceWidth > 0;
        const left = beside && spot.side === "left" ? spot.left - spot.sourceWidth : spot.left;
        return (
          <div ref={focusPanelRef} className={`overlay-focus-panel ${spot.side}${beside ? " beside" : ""}`} role="group" aria-label={`${overlayItemLabel(region)} 글자 도구`}
            style={{ left, top: spot.top, maxHeight: wrap.clientHeight - 12 }}>
            {crop ? (
              <svg className="overlay-focus-source" viewBox={crop.join(" ")} preserveAspectRatio="xMidYMid meet" style={beside ? { width: spot.sourceWidth } : undefined} role="img" aria-label="원본">
                <image href={image.input_url} width={pageW} height={pageH} />
              </svg>
            ) : null}
            <div className="overlay-focus-tools">{focusPanel}</div>
          </div>
        );
      })() : null}
      {floatingEditor && editorRegion ? (() => {
        const override = overlayRegionValue(overlayGuidance, floatingEditor.rid);
        const choice = overlayWritingModeChoice(override, overlayLayoutEntry(image, editorRegion));
        const liveRect = selectedBoxRect(editorRegion, override);
        const box = focusEditorBox(liveRect ? toStageRect(liveRect) : floatingEditor.stage);
        const style = override.font_style || inferredRegionFontStyle(image, editorRegion, fontSet);
        // 스타일(가로·세로, 글꼴, 크기 등)을 바꾼 뒤 그 렌더가 도착했을 때만 배치 기준을 새 렌더로 바꾼다.
        // 글만 고친 렌더는 받지 않는다. 직접 고친 글이 없으면 입력창 내용도 새 렌더의 줄로 맞춘다(세로 전환 등).
        if (editorPendingTextRef.current == null && !editorComposingRef.current) {
          const fresh = editorSnapshotFrom(image, editorRegion, floatingEditor.rid);
          if (fresh.styleSig !== editorSnapshotRef.current?.styleSig && overridesMatch(fresh.renderedOverride, override)) {
            editorSnapshotRef.current = fresh;
            const renderedDraft = fresh.textLayout ? editorDraftText(fresh.textLayout.trim(), override, editorRegion) : "";
            if (override.text_override == null && renderedDraft && renderedDraft !== floatingDraft) setEditorDraft(renderedDraft, []);
          }
          // 실행 취소·쓰기 방향 전환 등으로 저장된 글이 바뀌면 입력창도 따라간다(입력 중인 글이 없을 때만).
          const storedDraft = typeof override.text_override === "string" ? editorDraftText(override.text_override, override, editorRegion) : null;
          const storedSpans = normalizeSpans(override.text_spans, (storedDraft ?? "").length);
          if (storedDraft != null && (storedDraft !== floatingDraft || JSON.stringify(storedSpans) !== JSON.stringify(floatingSpans))) setEditorDraft(storedDraft, storedSpans);
        }
        const geo = editorTextGeometry({ snapshot: editorSnapshotRef.current, override, draft: floatingDraft, box, innerFallback: liveRect, fallbackFontImg: floatingEditor.fontImg, vertical: choice === "vertical", spans: floatingSpans, baseStyle: style, autoBold: inferredRegionBold(image, editorRegion) });
        // 글자는 렌더러가 그린 그림이 보여 주고, 입력창은 투명하게 두어 입력·한글 조합·선택만 맡는다.
        const live = floatingEditor.editing && liveReady ? liveText : null;
        const waiting = floatingEditor.editing && !live && !liveShown;
        const toEditor = { scale: transformRef.current.scale || 1, dx: transformRef.current.x + box.offsetX - box.left, dy: transformRef.current.y + box.offsetY - box.top };
        const liveGeo = live?.vertical && (live.carets || liveRect)
          // 글을 다 지우면 그림도 커서 자리도 없으므로 박스 가운데에 커서를 둔다.
          ? liveVerticalGeometry(live.carets ? live : { carets: [[liveRect[0] + liveRect[2] / 2, liveRect[1] + (liveRect[3] - geo.fontImg) / 2]] }, toEditor, geo.fontImg)
          : !live?.vertical && live?.carets ? liveHorizontalGeometry(live, toEditor) : null;
        const caretAt = liveGeo?.caretAt || geo.caretAt;
        richGeoRef.current = liveGeo || geo.rich || null;
        // 터치 화면은 누름을 TouchTextSelect가 받는다. 입력창이 완전히 투명해야 iPad가 입력창 배치로 그리는 선택 표시와 메뉴가 나오지 않는다.
        const touchGeo = TOUCH_UI && floatingEditor.editing ? liveGeo : null;
        const rotation = Number(override.rotation_deg || 0) || 0;
        const pivotRect = liveRect ? toStageRect(liveRect) : null;
        // 회전한 박스는 커서와 입력창도 보이는 글자와 같은 각도로 돌린다. 그림은 이미 돌아가 있어 이 상자 밖에 둔다.
        const pivot = live?.center
          ? [live.center[0] * toEditor.scale + toEditor.dx, live.center[1] * toEditor.scale + toEditor.dy]
          : pivotRect ? [pivotRect.x + pivotRect.width / 2 + box.offsetX - box.left, pivotRect.y + pivotRect.height / 2 + box.offsetY - box.top] : [box.width / 2, box.height / 2];
        editorSpaceRef.current = { left: box.left, top: box.top, pivot, rotation };
        const ghost = live || waiting ? { color: "transparent", WebkitTextFillColor: "transparent", WebkitTextStroke: "0px transparent", caretColor: "transparent" } : null;
        // 글자를 골라 두면 글꼴·크기·굵기·글자색이 고른 글자에만 적용된다(가로쓰기만).
        const selected = floatingEditor.editing && choice !== "vertical" && editorCaret.start < Math.min(editorCaret.end, floatingDraft.length)
          ? { start: editorCaret.start, end: Math.min(editorCaret.end, floatingDraft.length) }
          : null;
        const selectedStyle = selected ? stylesFromSpans(floatingSpans, floatingDraft.length)[selected.start] : {};
        const selectedRange = selected;
        // 정렬은 줄 단위다. 글자를 골라 두었으면 그 글자가 있는 줄만 바꾼다.
        const alignRange = selected ? lineRangeAt(floatingDraft, selected.start, selected.end) : null;
        const align = (alignRange && stylesFromSpans(floatingSpans, floatingDraft.length)[alignRange[0]]?.text_align) || override.text_align || "center";
        const boxFontImg = geo.fontImg;
        const fontImg = Math.round(boxFontImg * (selectedStyle.font_scale || 1));
        const autoBold = inferredRegionBold(image, editorRegion);
        const boxBold = regionBoldOn(override, autoBold);
        const spanBold = selectedStyle.font_style ? override.font_bold === true : boxBold; // 고른 글자에 B를 따로 주지 않았을 때의 굵기
        const boldNow = selectedStyle.font_bold ?? spanBold;
        const styleNow = selectedStyle.font_style || style;
        const patch = (value, key) => {
          commitEditorText();
          updateRegionOverride(floatingEditor.rid, value, key);
          // 글꼴·색·외곽선을 바꾸면 그 조합을 기억해 둔다(비운 값은 기억하지 않는다).
          const picked = {};
          for (const name of LAST_STYLE_KEYS) {
            if (name in (value || {}) && value[name] !== "" && value[name] != null) picked[name] = value[name];
          }
          // 외곽선 두께는 pt(세로 1920px 기준)로 기억해 해상도가 다른 권에 붙여도 같은 굵기로 보이게 한다.
          if (picked.stroke_width != null) picked.stroke_width = strokePxToPt(picked.stroke_width, image);
          if (Object.keys(picked).length) {
            const merged = { ...(readLastStyle() || {}), ...picked };
            writeLastStyle(merged);
            setLastStyle(merged);
          }
        };
        // 고른 글자가 있으면 그 글자에만(spanStyle), 없으면 박스 전체에(boxValue) 적용한다. 글 전체를 고른 것은 박스 전체와 같다.
        const patchText = (boxValue, spanStyle, key, selected = selectedRange) => {
          if (!selected) { patch(boxValue, key); return; }
          const { text, spans } = draftRef.current;
          const whole = !text.slice(0, selected.start).trim() && !text.slice(selected.end).trim();
          const cleared = Object.fromEntries(Object.keys(spanStyle).map((name) => [name, null]));
          const next = whole
            ? applySpanStyle(spans, text.length, 0, text.length, cleared)
            : applySpanStyle(spans, text.length, selected.start, selected.end, spanStyle);
          setEditorDraft(text, next);
          patch({ ...(whole ? boxValue : {}), ...typedText(text), text_spans: next }, key ? `${key}:${selected.start}-${selected.end}` : key);
        };
        const patchSize = (px) => patchText({ font_size: px }, { font_scale: px / boxFontImg }, `size:${floatingEditor.rid}`);
        const patchColor = (hex, key) => (colorKey === "font_color"
          ? patchText({ font_color: hex }, { font_color: hex || null }, key)
          : patch({ [colorKey]: hex }, key));
        const clearPartialStyles = () => {
          const { text, spans } = draftRef.current;
          const [from, to] = selected ? [selected.start, selected.end] : [0, text.length];
          const next = applySpanStyle(spans, text.length, from, to, { font_style: null, font_scale: null, font_bold: null, font_color: null, text_align: null });
          setEditorDraft(text, next);
          patch({ ...typedText(text), text_spans: next });
        };
        // 직전 스타일을 붙일 때는 글꼴 관련 값을 한꺼번에 맞춘다(스타일 버튼과 같은 규칙: 폰트 경로·굵기는 비움).
        const applyLastStyle = () => {
          const last = readLastStyle();
          if (!last) return;
          const value = {};
          if (last.font_style) Object.assign(value, { font_style: last.font_style, font_path: last.font_path || "", custom_font_path: last.custom_font_path || "", font_weight: last.font_weight || "" });
          if (last.font_bold !== undefined) value.font_bold = last.font_bold === true;
          if (last.font_italic !== undefined) value.font_italic = last.font_italic === true;
          for (const name of ["font_color", "stroke_color", "stroke_width", "text_tremble", "char_size_jitter"]) if (last[name] !== undefined && last[name] !== "") value[name] = last[name];
          if (value.stroke_width != null) value.stroke_width = strokePtToPx(value.stroke_width, image);
          if (Object.keys(value).length) patch(value);
        };
        const colorKey = colorPopover === "stroke" ? "stroke_color" : "font_color";
        const hexOr = (value, fallback) => (/^#[0-9a-f]{6}$/i.test(String(value || "")) ? value : fallback);
        const textColor = hexOr(selectedStyle.font_color || override.font_color, "#000000");
        const outlineColor = hexOr(override.stroke_color, "#ffffff");
        const strokeNow = Number.isFinite(Number(override.stroke_width)) && override.stroke_width !== "" && override.stroke_width != null
          ? Number(override.stroke_width)
          : (Number.isFinite(Number(editorSnapshotRef.current?.draw?.stroke_width)) ? Number(editorSnapshotRef.current.draw.stroke_width) : 1);
        // 화면 값은 pt(세로 1920px 기준). 저장은 이 페이지 px.
        const strokePt = strokePxToPt(strokeNow, image);
        const fontPt = pxToPt(fontImg, image);
        const fontRatio = sourceRatioText(fontImg, overlayLayoutEntry(image, editorRegion));
        const syncCaret = (el, focused = document.activeElement === el) => {
          setEditorCaret((current) => (
            current.start === el.selectionStart && current.end === el.selectionEnd && current.focused === focused
              ? current
              : { start: el.selectionStart, end: el.selectionEnd, dir: el.selectionDirection, focused }
          ));
        };
        const caretOffset = editorCaret.dir === "backward" ? editorCaret.start : editorCaret.end;
        const caret = editorCaret.focused && editorCaret.start === editorCaret.end && !waiting ? caretAt(caretOffset) : null;
        const stop = (event) => event.stopPropagation();
        const guard = {
          onPointerDownCapture: (event) => {
            event.stopPropagation();
            suppressStagePointerUntilRef.current = Date.now() + 800;
            dragRef.current = null;
            if (colorPopover && !(event.target instanceof Element && event.target.closest(".inplace-popover-anchor"))) setColorPopover(null);
          },
          onMouseDownCapture: (event) => { event.stopPropagation(); suppressStagePointerUntilRef.current = Date.now() + 800; dragRef.current = null; },
          onMouseUpCapture: stop,
          onPointerDown: (event) => { event.stopPropagation(); suppressStagePointerUntilRef.current = Date.now() + 800; },
          onMouseDown: stop,
          onMouseUp: stop,
          onClick: stop,
          onDoubleClick: stop,
        };
        const placement = toolbarPlacement(box, Boolean(liveRect) && rotationHandleSide(liveRect, rotationForRegion(floatingEditor.rid)) === "bottom", choice === "vertical" ? sideToolbarSpot(box, floatingEditor.editing ? geo.style : null) : null);
        return (
          <>
          {createPortal(<div
            className={`inplace-toolbar-dock${peek ? " peeking" : ""}${placement?.typingHidden && editorCaret.focused && editorCaret.start === editorCaret.end ? " typing" : ""}`}
            style={placement ? { left: placement.left, width: placement.width, top: placement.top } : undefined}
            {...guard}
            onMouseDownCapture={(event) => {
              guard.onMouseDownCapture(event);
              // 고른 글자가 있을 때 버튼을 눌러도 입력창의 선택과 초점을 지킨다.
              if (selected && event.target instanceof Element && event.target.closest("button")) event.preventDefault();
            }}
          >
            <div ref={toolbarRef} className={`inplace-toolbar${placement?.side ? " side" : ""}`} style={placement?.side ? { maxHeight: placement.maxHeight } : undefined}>
              <div className="inplace-row">
                <strong className="inplace-name">{overlayItemLabel(editorRegion)}</strong>
                {selected ? <span className="inplace-selected" title="글자 크기·굵게·글자색·글꼴이 고른 글자에만 적용됩니다">고른 {selected.end - selected.start}자</span> : null}
                <span className="inplace-group inplace-size" title="글자 크기">
                  <button type="button" onClick={() => patchSize(stepFontPx(fontImg, -1, image))}>−</button>
                  <LiveNumberInput min={8} max={160} value={fontPt} onCommit={(value) => patchSize(fontInputPx(fontImg, value, image))} />
                  <button type="button" onClick={() => patchSize(stepFontPx(fontImg, 1, image))}>+</button>
                  <span className="inplace-mini-label">pt</span>
                  {fontRatio ? <span className="inplace-ratio" title="원문 글자 크기 대비 배율">{fontRatio}</span> : null}
                  {onMatchAllFontSize ? (
                    <button
                      type="button"
                      className="inplace-match-all"
                      onClick={() => onMatchAllFontSize(fontImg)}
                      title={`이 페이지의 모든 박스를 ${fontPt}pt로 맞춥니다 (실행 취소 가능)`}
                    >전체 맞춤</button>
                  ) : null}
                  {quickStyle?.basePt ? (
                    <button
                      type="button"
                      className="inplace-match-all"
                      disabled={fontPt === quickStyle.basePt}
                      onClick={() => patch({ font_size: ptToPx(quickStyle.basePt, image) })}
                      title={`이 박스를 프로젝트 기준 크기 ${quickStyle.basePt}pt로 맞춥니다`}
                    >기준 {quickStyle.basePt}</button>
                  ) : null}
                </span>
                <span className="inplace-sep" />
                <span className="inplace-group" role="group" aria-label="정렬">
                  {ALIGN_OPTIONS.map(([id, label]) => (
                    <button key={id} type="button" className={`icon ${align === id ? "active" : ""}`} title={selected ? `고른 줄 ${label}` : label} aria-label={label} onClick={() => patchText({ text_align: id }, { text_align: id }, undefined, alignRange && { start: alignRange[0], end: alignRange[1] })}><AlignIcon kind={id} /></button>
                  ))}
                </span>
                <span className="inplace-sep" />
                <span className="inplace-group" role="group" aria-label="굵게·기울임">
                  <button type="button" className={`icon ${boldNow ? "active" : ""}`} title="굵게 (B)" aria-label="굵게 (B)" aria-pressed={boldNow} onClick={() => patchText(boldPatch(override, autoBold, !boldNow), { font_bold: boldNow === spanBold ? !boldNow : null })}><strong style={{ fontWeight: 800 }}>B</strong></button>
                  <button type="button" className={`icon ${override.font_italic === true ? "active" : ""}`} title="기울임 (I)" aria-label="기울임 (I)" aria-pressed={override.font_italic === true} onClick={() => patch({ font_italic: override.font_italic !== true })}><em style={{ fontStyle: "italic", fontFamily: "Georgia, serif" }}>I</em></button>
                </span>
                <span className="inplace-sep" />
                <span className="inplace-group writing-group" role="group" aria-label="쓰기 방향">
                  <button type="button" className={choice === "horizontal" ? "active" : ""} title="가로쓰기 (H)" aria-label="가로쓰기 (H)" onClick={() => patch({ force_horizontal: true, force_vertical: false })}><WritingIcon /><span className="writing-label">가로쓰기</span></button>
                  <button type="button" className={choice === "vertical" ? "active" : ""} title="세로쓰기 (V)" aria-label="세로쓰기 (V)" onClick={() => patch({ force_vertical: true, force_horizontal: false })}><WritingIcon vertical /><span className="writing-label">세로쓰기</span></button>
                </span>
                <span className="inplace-sep" />
                <span className="inplace-group inplace-popover-anchor">
                  <button type="button" className={`icon wide ${colorPopover === "font" ? "active" : ""}`} title="글자색" aria-label="글자색" onClick={() => setColorPopover((cur) => (cur === "font" ? null : "font"))}><ColorLetterIcon color={textColor} /></button>
                  <button type="button" className={`icon wide ${colorPopover === "stroke" ? "active" : ""}`} title="외곽선색" aria-label="외곽선색" onClick={() => setColorPopover((cur) => (cur === "stroke" ? null : "stroke"))}><ColorLetterIcon color={outlineColor} outlined /></button>
                  {colorPopover ? (
                    <div className="color-popover" role="dialog" aria-label={colorPopover === "font" ? "글자색" : "외곽선색"}>
                      <div className="color-popover-title">{colorPopover === "font" ? "글자색" : "외곽선색"}</div>
                      <div className="color-popover-row">
                        {COLOR_PRESETS.map(([hex, label]) => (
                          <button key={hex} type="button" className="swatch" style={{ background: hex }} title={label} aria-label={label} onClick={() => { patchColor(hex); setColorPopover(null); }} />
                        ))}
                        {"EyeDropper" in window ? (
                          <button type="button" title="화면에서 색 찍기" onClick={async () => {
                            try { const r = await new window.EyeDropper().open(); if (r?.sRGBHex) patchColor(r.sRGBHex); } catch (_e) { /* 취소 */ }
                            setColorPopover(null);
                          }}>스포이드</button>
                        ) : null}
                        <label className="color-custom" title="직접 선택">
                          <input type="color" value={colorPopover === "font" ? textColor : outlineColor} onChange={(event) => patchColor(event.target.value, `${colorKey}:${floatingEditor.rid}`)} />
                        </label>
                        <button type="button" title="기본색으로" onClick={() => { patchColor(""); setColorPopover(null); }}>기본</button>
                      </div>
                    </div>
                  ) : null}
                </span>
                <span className="inplace-group inplace-size" title="외곽선 두께">
                  <span className="inplace-mini-label">외곽선</span>
                  <button type="button" onClick={() => patch({ stroke_width: strokeInputPx(strokeNow, Math.max(0, strokePt - 1), image) }, `stroke:${floatingEditor.rid}`)}>−</button>
                  <LiveNumberInput min={0} max={16} value={strokePt} onCommit={(value) => patch({ stroke_width: strokeInputPx(strokeNow, value, image) }, `stroke:${floatingEditor.rid}`)} />
                  <button type="button" onClick={() => patch({ stroke_width: strokeInputPx(strokeNow, Math.min(16, strokePt + 1), image) }, `stroke:${floatingEditor.rid}`)}>+</button>
                </span>
                <button type="button" className="icon-button inplace-close" onClick={() => closeFloatingEditor({ fit: true })} title="닫고 원래 배율로 (Esc)">×</button>
              </div>
              <div className="inplace-row presets" role="group" aria-label="스타일 프리셋">
                <span className="inplace-mini-label">프리셋</span>
                {STYLE_PRESETS.map((preset) => {
                  // 프리셋 두께는 pt(세로 1920px 기준)다.
                  const active = textColor.toLowerCase() === preset.style.font_color && outlineColor.toLowerCase() === preset.style.stroke_color && strokePt === preset.style.stroke_width;
                  return (
                    <button key={preset.id} type="button" className={`preset-chip ${active ? "active" : ""}`} title={`${preset.hint} (글자색·외곽선색·두께를 한 번에 맞춥니다)`} onClick={() => patch({ ...preset.style, stroke_width: strokePtToPx(preset.style.stroke_width, image) })}>{preset.label}</button>
                  );
                })}
                <button type="button" className="preset-chip" disabled={!lastStyle} title={describeLastStyle(lastStyle)} onClick={applyLastStyle}>직전 스타일</button>
                <button
                  type="button"
                  className={`preset-chip ${Number(override.text_tremble || 0) > 0.01 ? "active" : ""}`}
                  title="선택한 박스의 글자 윤곽에 미세 떨림 효과를 줍니다 (끔 → 약 → 중 → 강)"
                  onClick={() => patch({ text_tremble: nextEffectStep(TREMBLE_STEPS, override.text_tremble).value })}
                >{currentEffectLabel(TREMBLE_STEPS, override.text_tremble)}</button>
                <button
                  type="button"
                  className={`preset-chip ${Number(override.char_size_jitter || 0) > 0.01 ? "active" : ""}`}
                  title="선택한 박스의 글자 크기를 글자마다 살짝 다르게 변주합니다 (끔 → 약 → 강)"
                  onClick={() => patch({ char_size_jitter: nextEffectStep(JITTER_STEPS, override.char_size_jitter).value })}
                >{currentEffectLabel(JITTER_STEPS, override.char_size_jitter)}</button>
                {floatingSpans.length && choice !== "vertical" ? (
                  <button type="button" className="preset-chip" title={selected ? "고른 글자를 박스 스타일로 되돌립니다" : "일부 글자에만 준 글꼴·크기·굵기·색을 모두 지웁니다"} onClick={clearPartialStyles}>부분 스타일 지우기</button>
                ) : null}
              </div>
              <div className="inplace-row styles" role="group" aria-label="글꼴 스타일">
                {FONT_STYLES.filter(([id]) => id !== "etc").map(([id, _short, label]) => {
                  const activeStyleFonts = editorStyleFontsForSet(fontSet);
                  const family = editorFontFamily(activeStyleFonts?.[id]);
                  return (
                    <button key={id} type="button" className={`style-sample ${styleNow === id ? "active" : ""}`} title={label} aria-label={label} onClick={() => patchText({ font_style: id, font_path: "", custom_font_path: "", font_weight: "" }, { font_style: id === style ? null : id })}>
                      <span style={family ? { fontFamily: `"${family}", sans-serif` } : undefined}>가</span>
                      <small>{label}</small>
                    </button>
                  );
                })}
                {onOpenFontCandidates ? (
                  <button type="button" className="style-sample" title="이 박스의 대사를 다른 글꼴로 그려 비교합니다 (박스 전체에 적용)" onClick={() => { commitEditorText(); onOpenFontCandidates(); }}>
                    <span aria-hidden="true">가…</span>
                    <small>후보</small>
                  </button>
                ) : null}
              </div>
            </div>
          </div>, toolbarContainer())}
          {live?.bitmap ? (
            <canvas
              ref={liveCanvasRef}
              className="inplace-live"
              aria-hidden="true"
              style={{ left: live.rect[0] * toEditor.scale + toEditor.dx + box.left, top: live.rect[1] * toEditor.scale + toEditor.dy + box.top, width: live.rect[2] * toEditor.scale, height: live.rect[3] * toEditor.scale }}
            />
          ) : null}
          {floatingEditor.editing ? <div ref={floatingEditorRef} className="inplace-editor" style={{ left: box.left, top: box.top, width: box.width, height: box.height, ...(rotation ? { transform: `rotate(${rotation}deg)`, transformOrigin: `${pivot[0]}px ${pivot[1]}px` } : {}) }} {...guard} onMouseDownCapture={(event) => { guard.onMouseDownCapture(event); startRichPointer(event); }}>
            {liveGeo ? liveGeo.selectionRects(editorCaret.start, editorCaret.end).map((rect, index) => (
              <div key={`v${index}`} className="inplace-selection" style={rect} />
            )) : null}
            {selected && !liveGeo && (geo.rich || !editorCaret.focused) ? selectionRects(floatingDraft, selected.start, selected.end, geo.caretAt).map((rect, index) => (
              <div key={index} className="inplace-selection" style={rect} />
            )) : null}
            {geo.rich && !ghost ? (
              <svg className="inplace-rich" aria-hidden="true" style={geo.skew}>
                {["stroke", "fill"].map((pass) => (pass === "stroke" && !(geo.strokePx > 0) ? null : (
                  <g key={pass}>
                    {geo.rich.lines.flatMap((line) => line.runs.map((run) => (
                      <text
                        key={`${pass}:${run.start}`}
                        x={line.x + run.x}
                        y={line.baseline}
                        fill={pass === "fill" ? run.font.color : geo.strokeColor}
                        stroke={pass === "fill" ? "none" : geo.strokeColor}
                        strokeWidth={pass === "fill" ? 0 : geo.strokePx * 2}
                        strokeLinejoin="round"
                        style={{ font: run.font.css, letterSpacing: `${run.font.tracking}px`, fontVariationSettings: run.font.variation, whiteSpace: "pre" }}
                      >{run.text}</text>
                    )))}
                  </g>
                )))}
              </svg>
            ) : null}
            {/* 입력하는 대로 바로 반영된다. Esc는 닫기, Cmd/Ctrl+Enter는 렌더 후 다음 대사로(App의 전역 디스패처). */}
            <textarea
              ref={editorTextareaRef}
              key={floatingEditor.rid}
              autoFocus
              wrap="off"
              spellCheck={false}
              value={floatingDraft}
              className={`inplace-text${geo.rich || liveGeo ? " rich" : ""}`}
              style={{ ...geo.style, ...ghost, ...(touchGeo ? { opacity: 0, pointerEvents: "none" } : {}) }}
              onFocus={(event) => {
                if (!event.target.dataset.focusedOnce) {
                  event.target.dataset.focusedOnce = "1";
                  const end = event.target.value.length;
                  event.target.setSelectionRange(end, end);
                }
                syncCaret(event.target, true);
              }}
              onBlur={(event) => { syncCaret(event.target, false); commitEditorText(); }}
              onSelect={(event) => syncCaret(event.target)}
              onKeyUp={(event) => syncCaret(event.target)}
              onMouseUp={(event) => syncCaret(event.target)}
              onCompositionStart={() => { editorComposingRef.current = true; }}
              onCompositionEnd={() => { editorComposingRef.current = false; scheduleEditorCommit(); }}
              onKeyDown={(event) => {
                // 투명한 입력창은 글자 크기가 섞인 줄을 모르므로 위아래 이동은 보이는 배치로 계산한다.
                const moveRow = richGeoRef.current?.offsetVertical;
                if (!moveRow || editorComposingRef.current || event.metaKey || event.ctrlKey || event.altKey) return;
                if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
                const el = event.target;
                const backward = el.selectionDirection === "backward";
                const next = moveRow(backward ? el.selectionStart : el.selectionEnd, event.key === "ArrowUp" ? -1 : 1);
                if (next == null) return;
                event.preventDefault();
                selectEditorRange(el, event.shiftKey ? (backward ? el.selectionEnd : el.selectionStart) : next, next);
              }}
              onChange={(event) => {
                // 화면(입력창 글자)은 바로 바꾸고, 가이던스 반영·미리보기 요청은 잠깐 모아서 한다.
                const value = event.target.value;
                setEditorDraft(value, shiftSpans(draftRef.current.spans, draftRef.current.text, value, event.target.selectionEnd));
                syncCaret(event.target);
                editorPendingTextRef.current = value;
                if (!editorComposingRef.current) scheduleEditorCommit();
              }}
              placeholder="번역문을 입력하세요"
            />
            {caret ? (
              <div
                key={`${caretOffset}:${floatingDraft.length}`}
                className="inplace-caret"
                style={caret.width ? { left: caret.left, top: Math.round(caret.top) - 2, width: caret.width, height: 4 } : { left: Math.round(caret.left) - 2, top: caret.top, height: caret.height }}
              />
            ) : null}
          </div> : null}
          {touchGeo ? (
            <TouchTextSelect
              key={`touch:${floatingEditor.rid}`}
              textareaRef={editorTextareaRef}
              geo={touchGeo}
              caret={editorCaret}
              text={floatingDraft}
              space={{ ...editorSpaceRef.current, textRect: { left: 12, top: 12, width: Math.max(0, box.width - 24), height: Math.max(0, box.height - 24) }, ...editMenuArea() }}
              guard={guard}
              syncCaret={syncCaret}
              setStatus={setStatus}
            />
          ) : null}
          </>
        );
      })() : null}
    </div>
  );
});

export default OverlayCanvas;
