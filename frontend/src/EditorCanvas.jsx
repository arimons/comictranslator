import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import Konva from "konva";
import { createPortal } from "react-dom";
import { rectOf, tgId, imageGroups, defaultGuidance, regionId, imageRegions, regionDisplayRect, overlayRegionColor } from "./lib.js";
import { createViewport } from "./viewportControls.js";
import { TOUCH_UI, altOn, pinStageToCanvasTouches, shiftOn, watchLostTouchEnd } from "./touch.js";
import { placeCanvasLabels, promotedTgIds } from "./canvasLabels.js";
import { instanceRefIsWeak, pruneDeletedManualGuides, pruneDeletedSeedAndSplitGuides, pruneSupersededResizeGuides, recordTargetsRegion, regionIsExcluded, tgIsExcluded } from "./regionExclusion.js";
import { TEXT_BASED, isPreserveOriginal, regionProcessingBasis, regionTypeLabel, regionBindingKey, usesEdgeBarrier } from "./regionTypes.js";
import { edgeWallRect, rectsOverlap, removeOverlappingEdgeBoxes } from "./edgeBox.js";
import { isSplitGuideApplied, matchingSplitGuideIds } from "./splitGuide.js";
import { placeQuickBar } from "./quickBarPlace.js";

// 선택한 영역 표시: TG가 빨간 점선이라 겹치지 않게 검정 굵은 선으로 그린다.
const SELECTED_REGION_COLOR = "#111827";
// TG(원본 글자 묶음) 상자: 영역 색(파랑·초록·주황·보라)과 다른 계열인 빨간 점선. 영역은 실선 윤곽, TG는 보조선으로 읽힌다.
// (회색 점선은 파랑과 같은 계열로 보여 구분이 약했다. 사용자 선택 2026-12-13)
const TG_COLOR = "#dc2626";
const TG_SELECTED_COLOR = "#991b1b";
// 여러 사각형으로 그린 텍스트 박스(T자 등)의 바깥 윤곽: 사각형 합집합의 경계선 [x1, y1, x2, y2] 목록(이미지 좌표).
// 꼭짓점 좌표로 격자를 만들어 덮인 칸과 안 덮인 칸 사이 변만 남긴다.
export function rectUnionOutline(rects) {
  const list = (rects || []).filter((r) => Array.isArray(r) && r.length >= 4 && r[2] > 0 && r[3] > 0);
  if (!list.length) return [];
  const xs = [...new Set(list.flatMap((r) => [r[0], r[0] + r[2]]))].sort((a, b) => a - b);
  const ys = [...new Set(list.flatMap((r) => [r[1], r[1] + r[3]]))].sort((a, b) => a - b);
  const covered = (i, j) => {
    if (i < 0 || j < 0 || i >= xs.length - 1 || j >= ys.length - 1) return false;
    const cx = (xs[i] + xs[i + 1]) / 2, cy = (ys[j] + ys[j + 1]) / 2;
    return list.some((r) => cx > r[0] && cx < r[0] + r[2] && cy > r[1] && cy < r[1] + r[3]);
  };
  const segments = [];
  for (let i = 0; i < xs.length - 1; i += 1) {
    for (let j = 0; j < ys.length - 1; j += 1) {
      if (!covered(i, j)) continue;
      if (!covered(i, j - 1)) segments.push([xs[i], ys[j], xs[i + 1], ys[j]]);
      if (!covered(i, j + 1)) segments.push([xs[i], ys[j + 1], xs[i + 1], ys[j + 1]]);
      if (!covered(i - 1, j)) segments.push([xs[i], ys[j], xs[i], ys[j + 1]]);
      if (!covered(i + 1, j)) segments.push([xs[i + 1], ys[j], xs[i + 1], ys[j + 1]]);
    }
  }
  return segments;
}

// 고른 요소 옆 삭제 버튼이 가리지 말아야 할 화면 요소
const DELETE_POP_AVOID = ".guidance-mask-peek, .guidance-zoom-hud, .guidance-quick-layers, .guidance-hold-flip, .floating-toolbox, .guidance-inspector, .guidance-canvas-banners > *";

// 겹치거나 이 거리(px) 안으로 맞닿은 수동 텍스트 박스는 한 영역으로 이어 붙인다.
const UBOX_JOIN_GAP = 4;

// 한 말풍선을 나눈 분할선: 파랑(경계 기반)·초록(Edge) 윤곽 위에서 구분되게 주황으로 덧그린다.
const SPLIT_LINE_COLOR = "#f97316";
// Edge는 검출 결과(초록)와 같은 계열로 벽선도 초록으로 그린다. 선택 강조색(빨강)과 겹치지 않게 한다.
const EDGE_WALL_COLOR = "#16a34a";
// 지우기 보정 색. R에 붙인 기록은 자홍, R 지정 없이 칠한 기록(가장 많이 겹치는 영역에 자동 배정)은 주황이다.
const CUSTOM_MASK_COLOR = "#d946ef";
// 주변 채우기 도장 모드: 원본 자리 표시 색
const CLONE_SOURCE_COLOR = "#0284c7";
const CUSTOM_MASK_PAGE_COLOR = "#f97316";
// 다각형 칠하기: 첫 점에서 이 거리(화면 px) 안을 누르면 닫는다. 이보다 덜 움직인 누름은 클릭(꼭짓점)으로 본다.
const MASK_POLYGON_CLOSE_PX = 10;
const MASK_CLICK_PX = 3;

// 예전에는 수동 Edge 영역을 삭제해도 제외 기록만 남고 벽 box는 그대로 남았다. 그런 가이드를 열 때
// 제외한 Edge 영역을 만든 벽 box(제외보다 먼저 그린 것)와 쓸모없어진 제외 기록을 함께 정리한다.
// styles.css의 휴대폰 세로 배치(@media max-width: 600px)와 같은 기준
function isPhoneWidth() {
  return typeof window !== "undefined" && Boolean(window.matchMedia?.("(max-width: 600px)").matches);
}

function pruneDeletedEdgeBoxes(guidance) {
  const suppressed = guidance?.suppressed_regions || [];
  const walls = guidance?.virtual_walls || [];
  const stamp = (id, prefix) => Number(String(id || "").startsWith(prefix) ? String(id).slice(prefix.length).split("_")[0] : NaN);
  const dead = suppressed.filter((item) => String(item.source_method || "").startsWith("manual_edge") && Array.isArray(item.rect));
  if (!dead.length || !walls.length) return null;
  const byBox = new Map();
  walls.forEach((item) => { if (item.box_id) byBox.set(item.box_id, [...(byBox.get(item.box_id) || []), item]); });
  const removeBoxes = new Set();
  const usedSuppress = new Set();
  byBox.forEach((items, boxId) => {
    const xs = items.flatMap((w) => (w.line || w.polyline || []).map((pt) => Number(pt[0])));
    const ys = items.flatMap((w) => (w.line || w.polyline || []).map((pt) => Number(pt[1])));
    if (!xs.length || !ys.length) return;
    const box = [Math.min(...xs), Math.min(...ys), Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys)];
    dead.forEach((item) => {
      const [rx, ry, rw, rh] = item.rect;
      const w = Math.min(box[0] + box[2], rx + rw) - Math.max(box[0], rx);
      const h = Math.min(box[1] + box[3], ry + rh) - Math.max(box[1], ry);
      const boxTime = stamp(boxId, "edge_box_");
      const suppressTime = stamp(item.id, "suppress_");
      if (w > 0 && h > 0 && (w * h) / Math.max(1, rw * rh) >= 0.5 && boxTime < suppressTime) {
        removeBoxes.add(boxId);
        usedSuppress.add(item.id);
      }
    });
  });
  if (!removeBoxes.size) return null;
  return {
    next: {
      ...guidance,
      virtual_walls: walls.filter((item) => !removeBoxes.has(item.box_id)),
      suppressed_regions: suppressed.filter((item) => !usedSuppress.has(item.id)),
    },
    count: removeBoxes.size,
  };
}

const DRAWING_COLOR = "#2563eb"; // AI가 그리거나 지운 그림(NB 층)

const EditorCanvas = forwardRef(function EditorCanvas({ image, baseUrl, guidance, setGuidance, tool, layers, selectedTg, setSelectedTg, selectedRegionId, setSelectedRegionId, onToolComplete, setStatus, maskBrushWidth = 12, maskSink = null, stale = false, onRegionDeleted = null, onViewChange = null, cleaningUrl = null, cleaningOpacity = 0, maskPeekMode = "text_based", reserveRightPanel = true, onUndo = null, drawings = null, selectedDrawingId = null, onSelectDrawing = null }, ref) {
  const hostRef = useRef(null);
  const stageRef = useRef(null);
  const imageObjRef = useRef(null);
  const cleaningImgRef = useRef(null);
  const cleaningOpacityRef = useRef(cleaningOpacity);
  cleaningOpacityRef.current = cleaningOpacity;
  const reserveRightRef = useRef(reserveRightPanel);
  reserveRightRef.current = reserveRightPanel;
  const [viewTick, setViewTick] = useState(0);
  const transformRef = useRef({ scale: 1, x: 0, y: 0, w: 1, h: 1 });
  const dragRef = useRef(null);
  // 포인터가 캔버스 위에 있을 때만 Delete 키가 포인터 아래 항목을 지운다.
  const pointerInsideRef = useRef(false);
  const toolRef = useRef(tool);
  const imageRef = useRef(image);
  const guidanceRef = useRef(guidance);
  // 가이드를 고쳤지만 아직 적용하지 않아, 화면의 영역 표시가 이전 분석 결과일 때 true
  const staleRef = useRef(stale);
  staleRef.current = stale;
  const layersRef = useRef(layers);
  const selectedTgRef = useRef(selectedTg);
  const selectedRegionRef = useRef(selectedRegionId);
  const selectRegionCallbackRef = useRef(setSelectedRegionId);
  const completeToolRef = useRef(onToolComplete);
  const lastSelectionClick = useRef(null);
  const skipClickRef = useRef(false);
  selectedRegionRef.current = selectedRegionId;
  selectRegionCallbackRef.current = setSelectedRegionId;
  completeToolRef.current = onToolComplete;
  const drawingsRef = useRef(drawings);
  drawingsRef.current = drawings;
  const selectedDrawingRef = useRef(selectedDrawingId);
  selectedDrawingRef.current = selectedDrawingId;
  const selectDrawingCallbackRef = useRef(onSelectDrawing);
  selectDrawingCallbackRef.current = onSelectDrawing;
  // region_id → 화자 이름. 라벨에 붙여 지정 상태를 캔버스에서 바로 본다.
  const maskBrushRef = useRef(maskBrushWidth);
  maskBrushRef.current = maskBrushWidth;
  // 주변 채우기 도구: 칠한 모양을 가이드에 쌓지 않고 바로 이 함수로 넘긴다.
  const maskSinkRef = useRef(maskSink);
  maskSinkRef.current = maskSink;
  // 영역을 지우면(제외·수동 가이드 삭제) 지우기 전 가이드를 넘긴다. App이 바로 적용하고 실행 취소에 쓴다.
  const onRegionDeletedRef = useRef(onRegionDeleted);
  onRegionDeletedRef.current = onRegionDeleted;
  const dragPreviewRef = useRef(null);
  // stage 핸들러는 mount 시점 클로저라 baseUrl은 ref로 읽어야 현재 페이지 key가 나온다.
  const baseUrlRef = useRef(baseUrl);
  baseUrlRef.current = baseUrl;
  const [dragPreview, setDragPreview] = useState(null);
  // 지우기 보정 다각형: 클릭으로 찍는 중인 꼭짓점(원본 좌표)과 대상 R. 닫으면 보정 기록에 들어간다.
  const [maskPolygon, setMaskPolygon] = useState(null);
  const maskPolygonRef = useRef(null);
  maskPolygonRef.current = maskPolygon;
  // 고른 자동 분할선(주황). D·Delete로 "분할 합치기" 기록을 남긴다. { key, parent_rect, anchor_ids, region_ids }
  const [selectedSplit, setSelectedSplit] = useState(null);
  const selectedSplitRef = useRef(null);
  selectedSplitRef.current = selectedSplit;
  function selectSplit(next) {
    selectedSplitRef.current = next;
    setSelectedSplit(next);
    if (next) selectGuide(null);
  }
  const splitLinesRef = useRef([]); // 화면에 그린 적용된 분할선 목록(고르기 판정용)
  // 고른 가이드(아직 적용하지 않은 분할 초안·TG 분할선·seed·Edge 벽·수동 박스). { kind, item }
  const [selectedGuide, setSelectedGuide] = useState(null);
  const selectedGuideRef = useRef(null);
  selectedGuideRef.current = selectedGuide;
  function selectGuide(next) {
    selectedGuideRef.current = next;
    setSelectedGuide(next);
  }
  // 실행 취소 등으로 이미 사라진 가이드는 고른 것으로 치지 않는다.
  function activeGuide() {
    const hit = selectedGuideRef.current;
    if (!hit) return null;
    const item = (guidanceRef.current?.[hit.kind] || []).find((entry) => entry === hit.item || (entry.id && entry.id === hit.item?.id));
    return item ? { kind: hit.kind, item } : null;
  }
  // 주변 채우기 도장 모드(maskSink가 있을 때만): Alt+클릭으로 지정한 원본 자리(source)와, 지정 뒤 첫 칠에서 정한
  // 칠한 자리 → 원본 자리 거리(offset). 포토샵 도장의 "정렬" 방식처럼 offset은 다시 지정할 때까지 유지한다.
  const [cloneSource, setCloneSource] = useState(null);
  const cloneSourceRef = useRef(null);
  cloneSourceRef.current = cloneSource;
  function updateCloneSource(next) {
    cloneSourceRef.current = next;
    setCloneSource(next);
  }
  const [contextMenu, setContextMenu] = useState(null);
  const menuRef = useRef(null);
  useEffect(() => { setContextMenu(null); }, [image?.id, image?.input_url, guidance, tool]);
  useEffect(() => {
    if (!contextMenu) return;
    const previous = document.activeElement;
    menuRef.current?.querySelector('button:not(:disabled)')?.focus();
    const outside = event => { if (!menuRef.current?.contains(event.target)) setContextMenu(null); };
    const escape = event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setContextMenu(null); } };
    window.addEventListener("pointerdown", outside, true);
    window.addEventListener("keydown", escape, true);
    return () => {
      window.removeEventListener("pointerdown", outside, true);
      window.removeEventListener("keydown", escape, true);
      previous?.isConnected && previous.focus();
    };
  }, [contextMenu]);
  const setStatusRef = useRef(setStatus);
  setStatusRef.current = setStatus;
  const onUndoRef = useRef(onUndo);
  onUndoRef.current = onUndo;
  const detachedTouchRef = useRef(null);
  const touchInputRef = useRef(false); // 마지막 누름이 손가락이었는지(붓 자국 표시를 남기지 않으려고 본다)
  const discardResizeRef = useRef(false);
  const onViewChangeRef = useRef(onViewChange);
  onViewChangeRef.current = onViewChange;
  const [zoomHud, setZoomHud] = useState({ percent: 100, isFit: true, ready: false });
  const lastViewReportRef = useRef("");
  const vpRef = useRef(null);
  if (!vpRef.current) {
    vpRef.current = createViewport({
      getHost: () => hostRef.current,
      getImage: () => imageObjRef.current,
      getKey: () => imageKey(),
      fitPadding: 0.98,
      // 휴대폰 폭에서는 도구 모음이 캔버스 아래로, 영역 패널이 화면 아래로 가므로 왼쪽 자리와 오른쪽 패널 자리를 비우지 않는다.
      // 오른쪽 여백은 이미지 밖에 붙는 R·TG 표시 자리로 남긴다.
      alignLeft: () => (isPhoneWidth() ? 6 : TOUCH_UI ? 86 : 70), // 왼쪽 도구 모음(12+46px, 터치 화면은 12+62px) 바로 옆
      rightMargin: () => (isPhoneWidth() ? 48 : 70),
      reserveRight: () => (isPhoneWidth() || !reserveRightRef.current ? 0 : 324), // 플로팅 패널(300px)일 때만 비우고 우측 도킹일 때는 캔버스를 꽉 채운다
      redraw: () => redraw(),
      onStatus: (text) => setStatusRef.current?.(text),
      isPanTool: () => toolRef.current === "hand",
      onGestureStart: () => cancelTouchDrag(),
      // 우클릭 자리: 두 손가락 탭과 길게 누르기. 그리는 도구에서는 누른 채 멈추는 일이 잦아 길게 누르기는 선택 도구에서만 쓴다.
      onMultiTap: (count, point) => {
        if (count === 2) openContextMenuAt(point);
        else if (count === 3) onUndoRef.current?.();
      },
      canLongPress: () => toolRef.current === "select",
      onLongPress: (point) => openContextMenuAt(point),
      onDetachedTouch: (event) => detachedTouchRef.current?.(event),
    });
  }

  useEffect(() => {
    if (!image || image.processing_excluded || !guidance) return;
    const edge = pruneDeletedEdgeBoxes(guidance);
    const afterEdge = edge ? edge.next : guidance;
    const manual = pruneDeletedManualGuides(afterEdge);
    const afterManual = manual ? manual.next : afterEdge;
    const resized = pruneSupersededResizeGuides(afterManual);
    const afterResized = resized ? resized.next : afterManual;
    const seedSplit = pruneDeletedSeedAndSplitGuides(afterResized, imageRegions(image));
    if (!edge && !manual && !resized && !seedSplit) return;
    const next = seedSplit ? seedSplit.next : afterResized;
    guidanceRef.current = next;
    setGuidance(next);
    const parts = [
      edge ? `Edge의 남은 벽 ${edge.count}개` : "",
      manual ? `지운 R의 남은 가이드 ${manual.count}개` : "",
      resized ? `크기 조절로 겹쳐 쌓인 옛 가이드 ${resized.count}개` : "",
      seedSplit?.seedCount ? `남은 seed ${seedSplit.seedCount}개` : "",
      seedSplit?.splitCount ? `남은 분리선 ${seedSplit.splitCount}개` : "",
    ].filter(Boolean);
    setStatus(`삭제한 ${parts.join(", ")} 정리 · 변경사항 적용 시 반영`);
  }, [image?.id, guidance]);

  // 페이지가 바뀌면 찍던 다각형과 도장 원본을 버린다.
  useEffect(() => { maskPolygonRef.current = null; setMaskPolygon(null); updateCloneSource(null); selectSplit(null); selectGuide(null); }, [image?.id]);
  // 주변 채우기 모드를 끄면 도장 원본도 푼다.
  useEffect(() => { if (!maskSink) updateCloneSource(null); }, [Boolean(maskSink)]);

  // 지우기 보정 도구를 끄면 붓 미리보기 원을 지운다.
  useEffect(() => {
    if (tool !== "mask") {
      setDragPreview((value) => (value?.tool === "mask-cursor" ? null : value));
      maskPolygonRef.current = null;
      setMaskPolygon(null);
    }
  }, [tool]);

  useEffect(() => {
    toolRef.current = tool;
    imageRef.current = image;
    guidanceRef.current = guidance;
    layersRef.current = layers;
    selectedTgRef.current = selectedTg;
    dragPreviewRef.current = dragPreview;
    vpRef.current.refreshCursor();
  }, [tool, image, guidance, layers, selectedTg, dragPreview]);

  function toStageRect(rect) {
    const t = transformRef.current;
    return {
      x: t.x + rect[0] * t.scale,
      y: t.y + rect[1] * t.scale,
      width: rect[2] * t.scale,
      height: rect[3] * t.scale,
    };
  }

  function toStagePoint(pt) {
    const t = transformRef.current;
    return [t.x + pt[0] * t.scale, t.y + pt[1] * t.scale];
  }

  function stageRectFromPoints(start, end) {
    const x1 = Math.min(start.x, end.x);
    const y1 = Math.min(start.y, end.y);
    const x2 = Math.max(start.x, end.x);
    const y2 = Math.max(start.y, end.y);
    return toStageRect([x1, y1, x2 - x1, y2 - y1]);
  }

  function pointerToImage(stage) {
    const p = stage.getPointerPosition();
    const t = transformRef.current;
    return {
      x: Math.round((p.x - t.x) / t.scale),
      y: Math.round((p.y - t.y) / t.scale),
    };
  }

  // 보기(확대·위치)를 유지할 페이지 key. 표시 이미지 주소(baseUrl)는 넣지 않는다: 주변 채우기·분석 뒤 미리보기 파일의
  // 버전 꼬리(&v=수정시각)가 바뀌거나 보기 모드에 따라 다른 이미지로 바뀌어도 같은 페이지면 확대를 유지한다.
  // 원본(input_url)이 바뀌면(페이지 자르기 등) 크기가 달라질 수 있어 맞춤으로 되돌린다.
  function imageKey() {
    return `${imageRef.current?.id || ""}:${imageRef.current?.input_url || ""}`;
  }

  function findTgAt(point) {
    if (layersRef.current?.tg === false) return null;
    return [...imageGroups(imageRef.current)].reverse().find((group) => {
      if (tgIsExcluded(group, guidanceRef.current)) return false;
      const [x, y, w, h] = rectOf(group);
      return point.x >= x && point.x <= x + w && point.y >= y && point.y <= y + h;
    });
  }

  function imageHitRadius() {
    const scale = transformRef.current?.scale || 1;
    return Math.max(6, 12 / scale);
  }

  function rectContains(rect, point) {
    if (!Array.isArray(rect) || rect.length < 4) return false;
    return point.x >= rect[0] && point.x <= rect[0] + rect[2] && point.y >= rect[1] && point.y <= rect[1] + rect[3];
  }

  function distanceToSegment(point, a, b) {
    if (!Array.isArray(a) || !Array.isArray(b)) return Infinity;
    const ax = Number(a[0]);
    const ay = Number(a[1]);
    const bx = Number(b[0]);
    const by = Number(b[1]);
    if (![ax, ay, bx, by].every(Number.isFinite)) return Infinity;
    const dx = bx - ax;
    const dy = by - ay;
    const lenSq = dx * dx + dy * dy;
    if (!lenSq) return Math.hypot(point.x - ax, point.y - ay);
    const t = Math.max(0, Math.min(1, ((point.x - ax) * dx + (point.y - ay) * dy) / lenSq));
    return Math.hypot(point.x - (ax + t * dx), point.y - (ay + t * dy));
  }

  function guideLabel(hit) {
    if (hit.kind === "manual_seed_points") return "경계 기반 seed";
    if (hit.kind === "manual_regions") return `${regionTypeLabel(hit.item)} 가이드`;
    if (hit.kind === "suppressed_regions") return "Auto region suppress";
    if (hit.kind === "virtual_walls") return "Edge barrier";
    if (hit.kind === "split_guides") return "분할 초안";
    if (hit.kind === "tg_splits") return `TG${hit.item?.text_group_id || ""} split`;
    return "Guidance";
  }

  function findGuideAt(point) {
    if (imageRef.current?.processing_excluded || layersRef.current?.guidance === false) return null;
    const current = guidanceRef.current || defaultGuidance(null);
    const radius = imageHitRadius();
    const seeds = [...(current.manual_seed_points || [])].reverse();
    for (const item of seeds) {
      const rawPoint = item.point || item.seed || item;
      if (!Array.isArray(rawPoint) || rawPoint.length < 2) continue;
      if (Math.hypot(point.x - rawPoint[0], point.y - rawPoint[1]) <= radius) return { kind: "manual_seed_points", item };
    }

    const regions = [...(current.manual_regions || [])].reverse();
    for (const item of regions) {
      const rect = item.unboxed_rect || item.bubble_rect || item.rect;
      if (rectContains(rect, point)) return { kind: "manual_regions", item };
    }

    const visibleRegions = imageRegions(imageRef.current).filter((region) => !regionIsExcluded(region, current));
    const lineKinds = [
      ["virtual_walls", current.virtual_walls || []],
      ["split_guides", (current.split_guides || []).filter((item) => !isSplitGuideApplied(item, visibleRegions))],
      ["tg_splits", current.tg_splits || []],
    ];
    for (const [kind, items] of lineKinds) {
      for (const item of [...items].reverse()) {
        const line = item.line || item.polyline;
        if (!Array.isArray(line) || line.length < 2) continue;
        if (distanceToSegment(point, line[0], line[line.length - 1]) <= radius) return { kind, item };
      }
    }
    return null;
  }

  function chooseSplit({ key, line, parent_rect, siblings }) {
    chooseTg(null);
    const regionIds = siblings.map((item) => regionId(item)).sort((x, y) => x - y);
    selectSplit({ key, line, parent_rect, region_ids: regionIds,
      split_guide_ids: matchingSplitGuideIds(guidanceRef.current?.split_guides || [], siblings),
      anchor_ids: [...new Set(siblings.flatMap((item) => (item.anchor_ids || []).map(Number)))].sort((x, y) => x - y) });
    setStatus(`${regionIds.map((id) => `R${id}`).join("·")} 분할선 선택 · 옆의 삭제 버튼이나 D·Delete로 분할을 지우고 한 영역으로 합칩니다`);
  }

  // 누른 자리에 가까운 선(적용된 분할선, 아직 적용하지 않은 초안·TG 분할선)을 가까운 순서로 돌려준다.
  function lineHitsAt(point) {
    const current = guidanceRef.current || defaultGuidance(null);
    const radius = (touchInputRef.current ? 20 : 12) / (transformRef.current?.scale || 1);
    const hits = splitLinesRef.current.map((split) => ({ kind: "split", split, line: split.line }));
    if (layersRef.current?.guidance !== false) {
      const visibleRegions = imageRegions(imageRef.current).filter((region) => !regionIsExcluded(region, current));
      (current.split_guides || []).filter((item) => !isSplitGuideApplied(item, visibleRegions)).forEach((item) => hits.push({ kind: "guide", guide: { kind: "split_guides", item }, line: item.line || item.polyline }));
      (current.tg_splits || []).forEach((item) => hits.push({ kind: "guide", guide: { kind: "tg_splits", item }, line: item.line || item.polyline }));
    }
    return hits
      .filter((hit) => Array.isArray(hit.line) && hit.line.length >= 2)
      .map((hit) => ({ ...hit, distance: distanceToSegment(point, hit.line[0], hit.line[hit.line.length - 1]) }))
      .filter((hit) => hit.distance <= radius)
      .sort((x, y) => x.distance - y.distance);
  }

  function chooseGuide(hit) {
    chooseTg(null);
    selectGuide(hit);
    setStatus(`${guideLabel(hit)} 선택 · 옆의 삭제 버튼이나 D·Delete로 지웁니다`);
  }

  // AI 그림(파란 박스)은 가이드가 아니라 서버의 패치라서, 고른 것만 App에 알리고 지우기도 App이 맡는다.
  function chooseDrawing(drawing) {
    chooseTg(null);
    selectDrawing(drawing.id);
    setStatus(`AI 그림${drawing.text ? ` 「${drawing.text}」` : ""} 선택 · Delete로 지우면 원본이 나옵니다`);
  }

  function selectDrawing(id) {
    if (selectedDrawingRef.current === id) return;
    selectedDrawingRef.current = id;
    selectDrawingCallbackRef.current?.(id);
  }

  function chooseTg(id) {
    selectDrawing(null);
    if (selectedSplitRef.current) selectSplit(null);
    if (selectedGuideRef.current) selectGuide(null);
    selectedRegionRef.current = null; selectRegionCallbackRef.current(null);
    selectedTgRef.current = id; setSelectedTg(id);
    if (id != null) setStatus(`TG${id} 선택`);
  }

  // 라벨(R 번호·TG 번호)을 누르면 그 영역·TG를 고른다. 캔버스 클릭 처리(겹친 상자 순환)로 넘기지 않는다.
  function selectFromLabel(evt, label) {
    if (toolRef.current !== "select") return;
    evt.cancelBubble = true;
    skipClickRef.current = true; setTimeout(() => { skipClickRef.current = false; }, 0);
    if (label.kind === "region") {
      const region = imageRegions(imageRef.current).find(r => `R${regionId(r)}` === label.id);
      if (region) chooseRegion(region);
    } else chooseTg(Number(label.id.replace("TG", "")));
  }

  function chooseRegion(region) {
    selectDrawing(null);
    if (selectedSplitRef.current) selectSplit(null);
    if (selectedGuideRef.current) selectGuide(null);
    selectedTgRef.current = null; setSelectedTg(null);
    selectedRegionRef.current = region ? regionId(region) : null;
    selectRegionCallbackRef.current(selectedRegionRef.current);
    if (region) setStatus(`R${regionId(region)} 선택`);
  }

  function completeTool() {
    toolRef.current = "select";
    completeToolRef.current?.();
  }

  function findRegionAt(point) {
    if (layersRef.current?.regions === false) return null;
    return [...imageRegions(imageRef.current)].reverse().find((region) => {
      if (regionIsExcluded(region, guidanceRef.current)) return false;
      const rect = regionDisplayRect(region);
      return rectContains(rect, point);
    });
  }

  function removeGuide(hit) {
    const current = guidanceRef.current || defaultGuidance(null);
    if (hit.kind === "virtual_walls" && hit.item?.box_id) {
      return { ...current, virtual_walls: (current.virtual_walls || []).filter((item) => item.box_id !== hit.item.box_id) };
    }
    return {
      ...current,
      [hit.kind]: (current[hit.kind] || []).filter((item) => item.id !== hit.item?.id),
    };
  }

  function setGuidanceWithRightClickUndo(next, statusText) {
    guidanceRef.current = next;
    setGuidance(next, statusText);
    setStatus(statusText);
  }

  // 수동 가이드가 만든 영역이면 그 가이드. Step 3가 영역에 남기는 가이드 id(region_origin·guide_id)로 찾고,
  // id가 없는 예전 결과는 텍스트 기반 박스의 사각형이 같을 때만 같은 가이드로 본다.
  function manualGuideForRegion(currentGuidance, region) {
    const method = String(region?.source_method || region?.method || "");
    if (!method.startsWith("manual_") || method.startsWith("manual_edge")) return null;
    const guides = currentGuidance.manual_regions || [];
    const guideId = region.guide_id || region.region_origin;
    if (guideId && guideId !== "auto") {
      const byId = guides.find((item) => item.id && String(item.id) === String(guideId));
      if (byId) return byId;
    }
    if (regionProcessingBasis(region) !== TEXT_BASED) return null;
    const rect = region.unboxed_rect || region.erase_rect || [];
    return guides.find((item) => {
      if (regionProcessingBasis(item) !== TEXT_BASED) return false;
      const itemRect = item.unboxed_rect || item.rect || [];
      return itemRect.length >= 4 && rect.length >= 4 && itemRect.slice(0, 4).every((value, index) => Math.abs(value - rect[index]) <= 1);
    }) || null;
  }

  function suppressRegion(region) {
    const before = guidanceRef.current || defaultGuidance(null);
    const done = suppressRegionGuidance(region);
    if (done) onRegionDeletedRef.current?.(before);
    return done;
  }

  function suppressRegionGuidance(region) {
    const rect = regionDisplayRect(region);
    if (!region || !rect) {
      setStatus("삭제할 region 없음");
      return false;
    }
    const latest = guidanceRef.current || defaultGuidance(null);
    // 수동 Edge 영역은 벽 박스가 만든 것이다. 제외 기록만 남기면 벽이 그대로 남으므로 박스를 지운다.
    if (usesEdgeBarrier(region) && String(region.source_method || region.method || "").startsWith("manual_edge")) {
      const box = edgeBoxForRegion(latest, region);
      if (box) {
        const next = { ...latest, virtual_walls: (latest.virtual_walls || []).filter((item) => item.box_id !== box.boxId) };
        setGuidanceWithRightClickUndo(next, `R${regionId(region)} Edge 삭제`);
        chooseRegion(null);
        return true;
      }
    }
    // 수동 가이드(텍스트 기반 박스·말풍선 박스)가 만든 영역도 같다. 가이드를 지워야 캔버스의 가이드 박스가 사라진다.
    const guide = manualGuideForRegion(latest, region);
    if (guide) {
      const manual_regions = (latest.manual_regions || []).filter((item) => item !== guide);
      let next = { ...latest, manual_regions };
      // 자동 영역 크기를 바꿔 생긴 가이드면, 가이드만 지우면 원래 자동 영역이 되살아난다. 그 자동 영역은 제외로 막는다.
      if (guide.resize_source_key && !(latest.suppressed_regions || []).some((item) => item.target_key === guide.resize_source_key)) {
        next = { ...next, suppressed_regions: [...(latest.suppressed_regions || []), {
          id: `suppress_${Date.now()}`,
          target_key: guide.resize_source_key,
          type: "region_suppress",
          display_region_id: region.region_id,
          source_method: "resize_source",
          source_region_type: "unboxed",
          anchor_ids: region.anchor_ids || [],
          rect,
        }] };
      }
      setGuidanceWithRightClickUndo(next, `R${regionId(region)} ${regionTypeLabel(guide)} 가이드 삭제`);
      chooseRegion(null);
      return true;
    }
    const targetKey = regionBindingKey(region);
    const sourceRegionId = region.source_order ?? region.source_region_id ?? region.region_id;
    const duplicate = (latest.suppressed_regions || []).some((item) => {
      if (item.instance_ref && region.region_instance_ref && !instanceRefIsWeak(item.instance_ref)) return recordTargetsRegion(item, region);
      if (targetKey) return item.target_key === targetKey;
      if (item.target_key) return false;
      const itemSourceId = item.source_region_id ?? item.source_order;
      return itemSourceId != null && sourceRegionId != null && Number(itemSourceId) === Number(sourceRegionId);
    });
    if (duplicate) {
      setStatus(`R${regionId(region)} suppress 이미 있음`);
      return false;
    }
    const nextItem = {
      id: `suppress_${Date.now()}`,
      ...(targetKey ? {target_key: targetKey} : {}),
      // 같은 TG라도 자동 영역과 수동 영역은 서로 다른 처리 인스턴스다. 제외는 이 인스턴스에만 건다.
      ...(region.region_instance_ref ? {instance_ref: region.region_instance_ref} : {}),
      type: "region_suppress",
      source_region_id: sourceRegionId,
      display_region_id: region.region_id,
      source_method: region.source_method || region.method || "",
      source_region_type: region.source_region_type || region.type || "",
      anchor_ids: region.anchor_ids || [],
      rect,
    };
    // 크기를 바꿔 둔 뒤 적용 전에 자동 R을 지우면, 그 크기 조절 가이드도 함께 지운다(남으면 가이드 박스가 흔적으로 보인다).
    const manual_regions = (latest.manual_regions || []).filter((item) => !(targetKey && item.resize_source_key === targetKey));
    const candidate = { ...latest, manual_regions, suppressed_regions: [...(latest.suppressed_regions || []), nextItem] };
    // 수동 seed로 만든 영역(분할 자식 포함)이 모두 삭제되면 연결된 seed·분리선·제외 기록까지 한 번에 정리한다.
    const pruned = pruneDeletedSeedAndSplitGuides(candidate, imageRegions(imageRef.current));
    const next = pruned ? pruned.next : candidate;
    const suffix = pruned
      ? ` · 연결된 ${[pruned.seedCount ? "seed" : "", pruned.splitCount ? "분리선" : ""].filter(Boolean).join("·")} 함께 정리`
      : "";
    setGuidanceWithRightClickUndo(next, `R${regionId(region)} 처리 영역 제외${suffix}`);
    chooseRegion(null);
    return true;
  }

  function openContextMenuAt({ clientX, clientY }) {
    if (!imageObjRef.current || !stageRef.current) return;
    openContextMenu(stageRef.current, { evt: { clientX, clientY, preventDefault() {}, stopPropagation() {} } });
  }

  // 두 손가락 확대나 길게 누르기가 시작되면 첫 손가락이 긋던 선·칠·영역 크기 조절을 없던 일로 한다.
  function cancelTouchDrag() {
    const drag = dragRef.current;
    // 진행 중인 것이 없으면 다시 그리지 않는다. 다시 그리면 방금 댄 펜의 캔버스가 DOM에서 빠져 탭 선택이 끊긴다.
    if (!drag && !Konva.isDragging() && !Konva.isTransforming()) return;
    if (drag?.cloneBefore) updateCloneSource(drag.cloneBefore);
    dragRef.current = null;
    setDragPreview(null);
    discardResizeRef.current = true;
    redraw();
    discardResizeRef.current = false;
  }

  function openContextMenu(stage, evt) {
    evt.evt?.preventDefault();
    evt.evt?.stopPropagation?.();
    evt.cancelBubble = true;
    const bounds = hostRef.current.getBoundingClientRect(), t = transformRef.current;
    const point = {x:Math.round((evt.evt.clientX-bounds.left-t.x)/t.scale), y:Math.round((evt.evt.clientY-bounds.top-t.y)/t.scale)};
    const excluded = imageRef.current?.processing_excluded;
    setContextMenu({x:Math.max(8,Math.min(window.innerWidth-258,evt.evt.clientX)),
      y:Math.max(8,Math.min(window.innerHeight-220,evt.evt.clientY)),
      group:excluded ? null : findTgAt(point), region:excluded ? null : findRegionAt(point),
      guide:excluded ? null : findGuideAt(point)});
  }

  function disableTg(id) {
    const latest = guidanceRef.current || defaultGuidance(null);
    const disabled = new Set(latest.disabled_tg_ids || []);
    if (disabled.has(id)) return false;
    disabled.add(id);
    const next = { ...latest, disabled_tg_ids: Array.from(disabled).sort((a, b) => a - b) };
    if (Number(selectedTgRef.current) === id) {
      selectedTgRef.current = null;
      setSelectedTg(null);
    }
    setGuidanceWithRightClickUndo(next, `TG${id} 삭제`);
    return true;
  }

  // Delete의 포인터 우선순위: guide → TG → 자동 region
  function deleteAtPoint(point) {
    const guideHit = findGuideAt(point);
    if (guideHit) {
      setGuidanceWithRightClickUndo(removeGuide(guideHit), `${guideLabel(guideHit)} 삭제`);
      return;
    }
    const group = findTgAt(point);
    if (!group) {
      const region = findRegionAt(point);
      if (!region) {
        setStatus("삭제할 TG/guidance/region 없음");
        return;
      }
      suppressRegion(region);
      return;
    }
    disableTg(tgId(group));
  }

  // D와 Delete는 선택한 TG/R에 적용하며 선택이 없으면 D는 아무것도 지우지 않는다.
  // 고른 분할선을 지운다: 나뉜 조각을 다시 한 영역으로 합치는 기록을 남기고 바로 적용한다(영역 삭제와 같은 흐름).
  function mergeSelectedSplit() {
    const split = selectedSplitRef.current;
    if (!split) return false;
    const before = guidanceRef.current || defaultGuidance(null);
    const label = `${split.region_ids.map((id) => `R${id}`).join("·")} 분할 합치기`;
    const guideIdsToRemove = new Set(split.split_guide_ids || []);
    const remainingSplitGuides = guideIdsToRemove.size
      ? (before.split_guides || []).filter((item) => !guideIdsToRemove.has(String(item?.id || "")))
      : (before.split_guides || []);
    const next = {
      ...before,
      split_guides: remainingSplitGuides,
      split_merges: [...(before.split_merges || []), {
        id: `split_merge_${Date.now()}`,
        parent_rect: split.parent_rect,
        anchor_ids: split.anchor_ids,
        display_region_ids: split.region_ids,
      }],
    };
    selectSplit(null);
    setGuidanceWithRightClickUndo(next, label);
    onRegionDeletedRef.current?.(before);
    return true;
  }

  function excludeSelection() {
    if (imageRef.current?.processing_excluded) return false;
    if (selectedSplitRef.current) return mergeSelectedSplit();
    const guide = activeGuide();
    if (guide) {
      selectGuide(null);
      setGuidanceWithRightClickUndo(removeGuide(guide), `${guideLabel(guide)} 삭제`);
      return true;
    }
    if (selectedRegionRef.current != null) {
      const region = imageRegions(imageRef.current).find(r => regionId(r) === Number(selectedRegionRef.current));
      return region ? suppressRegion(region) : false;
    }
    if (selectedTgRef.current != null) return disableTg(Number(selectedTgRef.current));
    setStatus("제외할 TG 또는 R을 먼저 선택하세요");
    return false;
  }

  // Delete/Backspace: 선택한 TG/R을 제외하고, 없으면 포인터 아래 항목을 지운다.
  function deleteSelection() {
    if (imageRef.current?.processing_excluded) return false;
    if (selectedRegionRef.current != null || selectedTgRef.current != null || selectedSplitRef.current || activeGuide()) return excludeSelection();
    const stage = stageRef.current;
    if (!stage || !pointerInsideRef.current || !stage.getPointerPosition()) {
      setStatus("삭제할 선택 없음 (TG를 선택하거나 지울 항목 위에 포인터를 두세요)");
      return false;
    }
    deleteAtPoint(pointerToImage(stage));
    return true;
  }

  function selectedBounds() {
    if (selectedRegionRef.current != null) {
      const region = imageRegions(imageRef.current).find(r => regionId(r) === Number(selectedRegionRef.current));
      return region ? regionDisplayRect(region) : null;
    }
    const id = Number(selectedTgRef.current);
    if (selectedTgRef.current == null || !Number.isFinite(id)) return null;
    const group = imageGroups(imageRef.current).find((item) => tgId(item) === id);
    return group ? rectOf(group) : null;
  }

  useImperativeHandle(ref, () => ({
    fit: () => vpRef.current.fit(),
    zoom100: () => vpRef.current.zoom100(),
    zoomBy: (factor) => vpRef.current.zoomBy(factor),
    panBy: (dx, dy) => vpRef.current.panBy(dx, dy),
    ensureTgVisible: (id) => {
      const group = imageGroups(imageRef.current).find((item) => tgId(item) === Number(id));
      const rect = group ? rectOf(group) : null;
      return rect ? vpRef.current.ensureVisible(rect) : false;
    },
    zoomToSelection: () => {
      const rect = selectedBounds();
      if (!rect) {
        setStatus("확대할 선택 TG 없음");
        return false;
      }
      return vpRef.current.zoomToRect(rect);
    },
    deleteSelection,
    excludeSelection,
    closeMaskPolygon,
    cancelMaskPolygon,
    hasMaskPolygon: () => Boolean(maskPolygonRef.current),
    clearSplitSelection: () => { if (activeGuide()) { selectGuide(null); setStatus("가이드 선택 해제"); return true; } if (!selectedSplitRef.current) return false; selectSplit(null); setStatus("분할선 선택 해제"); return true; },
    clearCloneSource: () => { if (!cloneSourceRef.current) return false; updateCloneSource(null); return true; },
    regionScreenRect: region => {
      const rect = regionDisplayRect(region);
      const container = stageRef.current?.container();
      if (!rect || !container) return null;
      const box = container.getBoundingClientRect();
      const s = toStageRect(rect);
      return { left: box.left + s.x, top: box.top + s.y, right: box.left + s.x + s.width, bottom: box.top + s.y + s.height };
    },
    ensureRegionVisible: region => vpRef.current.ensureVisible(regionDisplayRect(region)),
  }));

  function addLine(kind, start, end, tg) {
    if (Math.hypot(end.x - start.x, end.y - start.y) < 8) return;
    const latest = guidanceRef.current || defaultGuidance(null);
    const id = `${kind}_${Date.now()}`;
    if (kind === "tg_split") {
      const target = tg || selectedTgRef.current;
      if (!target) {
        setStatus("TG split 대상 TG를 먼저 선택하세요.");
        return;
      }
      const next = {
        ...latest,
        tg_splits: [
          ...(latest.tg_splits || []),
          { id, text_group_id: target, line: [[start.x, start.y], [end.x, end.y]], axis: "manual" },
        ],
      };
      guidanceRef.current = next;
      setGuidance(next);
      setStatus(`TG${target} split 추가`);
      return;
    }
    const key = kind === "wall" ? "virtual_walls" : "split_guides";
    const next = {
      ...latest,
      [key]: [...(latest[key] || []), { id, line: [[start.x, start.y], [end.x, end.y]], polyline: [[start.x, start.y], [end.x, end.y]] }],
    };
    guidanceRef.current = next;
    setGuidance(next);
    setStatus(kind === "wall" ? "Edge barrier 추가" : "분할 초안 추가 · 적용하면 가까운 잘록한 목에 맞춰 나눕니다");
  }

  function addEdgeBarrierBox(start, end) {
    const x1 = Math.min(start.x, end.x);
    const y1 = Math.min(start.y, end.y);
    const x2 = Math.max(start.x, end.x);
    const y2 = Math.max(start.y, end.y);
    if (x2 - x1 < 8 || y2 - y1 < 8) return;
    setEdgeBarrierBox([x1, y1, x2 - x1, y2 - y1]);
  }

  // Edge 박스를 가상 벽 4개로 저장한다. 크기 조절 시 자기 박스는 항상 교체하고,
  // 다른 박스는 모서리 살짝 겹침은 허용하되 크게 겹칠 때만 교체한다.
  function setEdgeBarrierBox(nextRect, replaceMessage = "겹친 Edge 교체", addMessage = "Edge barrier box 추가", options = {}) {
    const [x1, y1, w, h] = nextRect;
    const x2 = x1 + w;
    const y2 = y1 + h;
    const latest = guidanceRef.current || defaultGuidance(null);
    const id = `edge_box_${Date.now()}`;
    const keptWalls = removeOverlappingEdgeBoxes(latest.virtual_walls || [], nextRect, options);
    const walls = [
      [[x1, y1], [x2, y1]],
      [[x2, y1], [x2, y2]],
      [[x2, y2], [x1, y2]],
      [[x1, y2], [x1, y1]],
    ].map((line, index) => ({
      id: `${id}_${index + 1}`,
      box_id: id,
      line,
      polyline: line,
      source_method: "manual_edge_barrier_box",
    }));
    const next = {
      ...latest,
      virtual_walls: [...keptWalls, ...walls],
    };
    guidanceRef.current = next;
    setGuidance(next);
    setStatus(keptWalls.length < (latest.virtual_walls || []).length ? replaceMessage : addMessage);
  }

  function addManualRegion(kind, start, end) {
    const x1 = Math.min(start.x, end.x);
    const y1 = Math.min(start.y, end.y);
    const x2 = Math.max(start.x, end.x);
    const y2 = Math.max(start.y, end.y);
    if (x2 - x1 < 8 || y2 - y1 < 8) return;
    const latest = guidanceRef.current || defaultGuidance(null);
    const rect = [x1, y1, x2 - x1, y2 - y1];
    const isTextBased = kind === "ubox";
    if (isTextBased) {
      // 이미 그린 수동 텍스트 박스와 겹치거나 맞닿으면 한 영역으로 이어 붙인다(T자·ㄱ자 같은 모양).
      const touches = (a, b) => a[0] <= b[0] + b[2] + UBOX_JOIN_GAP && b[0] <= a[0] + a[2] + UBOX_JOIN_GAP
        && a[1] <= b[1] + b[3] + UBOX_JOIN_GAP && b[1] <= a[1] + a[3] + UBOX_JOIN_GAP;
      const partsOf = (item) => (Array.isArray(item.unboxed_rects) && item.unboxed_rects.length ? item.unboxed_rects : [item.unboxed_rect || item.rect]).filter(Boolean);
      const joined = (latest.manual_regions || []).filter((item) => regionProcessingBasis(item) === TEXT_BASED && partsOf(item).some((part) => touches(part, rect)));
      if (joined.length) {
        const parts = [...joined.flatMap(partsOf), rect];
        const bx1 = Math.min(...parts.map((r) => r[0])), by1 = Math.min(...parts.map((r) => r[1]));
        const bx2 = Math.max(...parts.map((r) => r[0] + r[2])), by2 = Math.max(...parts.map((r) => r[1] + r[3]));
        const merged = { ...joined[0], unboxed_rects: parts, unboxed_rect: [bx1, by1, bx2 - bx1, by2 - by1] };
        const next = {
          ...latest,
          manual_regions: (latest.manual_regions || []).flatMap((item) => (item === joined[0] ? [merged] : joined.includes(item) ? [] : [item])),
        };
        guidanceRef.current = next;
        setGuidance(next, "텍스트 기반 영역 이어 붙이기");
        setStatus(`텍스트 기반 영역 이어 붙임 (사각형 ${parts.length}개, 겹치거나 맞닿은 박스는 한 영역)`);
        return;
      }
    }
    const item = isTextBased
      ? { id: `manual_ubox_${Date.now()}`, type: "unboxed", unboxed_rect: rect, source_method: "manual_ubox_guide" }
      : { id: `manual_bubble_${Date.now()}`, type: "bubble", bubble_rect: rect, source_method: "manual_bubble_guide" };
    const next = {
      ...latest,
      manual_regions: [
        ...(latest.manual_regions || []),
        item,
      ],
    };
    guidanceRef.current = next;
    setGuidance(next);
    setStatus(isTextBased ? "텍스트 기반 영역 추가" : "경계 기반 영역 추가");
  }

  function addBoundarySeed(point) {
    const latest = guidanceRef.current || defaultGuidance(null);
    const next = {
      ...latest,
      manual_seed_points: [
        ...(latest.manual_seed_points || []),
        { id: `manual_seed_${Date.now()}`, type: "bubble_seed", point: [point.x, point.y], source_method: "manual_bubble_seed" },
      ],
    };
    guidanceRef.current = next;
    setGuidance(next);
    setStatus("경계 기반 seed 추가");
  }

  // 칠할 대상: 선택한 R(제외하지 않은 것). 없으면 R 지정 없는 기록이 되어 분석 때 가장 많이 겹치는 영역에 붙는다.
  function maskTargetRegion() {
    if (selectedRegionRef.current == null) return null;
    const region = imageRegions(imageRef.current).find((r) => regionId(r) === Number(selectedRegionRef.current));
    return region && !regionIsExcluded(region, guidanceRef.current) ? region : null;
  }

  function isRegionMaskRecord(item) {
    return Boolean(item?.instance_ref || item?.region_ref || item?.target_key);
  }

  // 칠한 획·Shift+드래그 사각형·클릭 다각형을 보정 기록에 덧붙인다. R마다 기록 하나, R 지정 없는 기록 하나.
  // 칠한 곳은 결과 이미지에서 흰칠되고, 붙는 영역의 OCR 시트 crop에도 들어간다.
  function addCustomMaskShape(drag, end) {
    const sink = maskSinkRef.current;
    if (sink) {
      const offset = cloneSourceRef.current?.offset;
      const clone = offset ? { clone_offset: offset } : {};
      if (drag.polygon) sink({ polygons: [drag.polygon], ...clone });
      else if (drag.rect) {
        const x1 = Math.min(drag.start.x, end.x), y1 = Math.min(drag.start.y, end.y);
        const w = Math.abs(end.x - drag.start.x), h = Math.abs(end.y - drag.start.y);
        if (w < 2 || h < 2) return false;
        sink({ rects: [[x1, y1, w, h]], ...clone });
      } else sink({ strokes: [{ points: drag.points, width: drag.width }], ...clone });
      return true;
    }
    const latest = guidanceRef.current || defaultGuidance(null);
    const list = [...(latest.custom_masks || [])];
    const region = maskTargetRegion();
    const index = list.findIndex((item) => (item.mode || "add") === "add" && (region ? isRegionMaskRecord(item) && recordTargetsRegion(item, region) : !isRegionMaskRecord(item)));
    const entry = index >= 0 ? { ...list[index] } : {
      id: `custom_mask_${Date.now()}`,
      mode: "add",
      ...(region ? {
        target_key: regionBindingKey(region),
        ...(region.region_instance_ref ? { instance_ref: region.region_instance_ref } : {}),
        ...(region.region_ref ? { region_ref: region.region_ref } : {}),
        snapshot: { rect: regionDisplayRect(region), tg_ids: region.anchor_ids || [] },
      } : {}),
      strokes: [],
      rects: [],
      polygons: [],
    };
    if (drag.polygon) {
      entry.polygons = [...(entry.polygons || []), drag.polygon];
    } else if (drag.rect) {
      const x1 = Math.min(drag.start.x, end.x), y1 = Math.min(drag.start.y, end.y);
      const w = Math.abs(end.x - drag.start.x), h = Math.abs(end.y - drag.start.y);
      if (w < 2 || h < 2) return false;
      entry.rects = [...(entry.rects || []), [x1, y1, w, h]];
    } else {
      entry.strokes = [...(entry.strokes || []), { points: drag.points, width: drag.width }];
    }
    if (region) entry.display_region_id = regionId(region);
    if (index >= 0) list[index] = entry; else list.push(entry);
    const next = { ...latest, custom_masks: list };
    guidanceRef.current = next;
    const label = region ? `R${regionId(region)} 지우기 보정` : "지우기 보정(자동 배정)";
    setGuidance(next, label);
    const count = (entry.strokes || []).length + (entry.rects || []).length + (entry.polygons || []).length;
    setStatus(`${label} ${count}개 · 변경사항 적용 시 흰칠·OCR 반영`);
    return true;
  }

  function drawCustomMaskShapes(layer, entry, opacity, color = CUSTOM_MASK_COLOR) {
    const scale = transformRef.current.scale;
    const group = new Konva.Group({ opacity, listening: false });
    (entry.strokes || []).forEach((stroke) => {
      const points = (stroke.points || []).filter((pt) => Array.isArray(pt) && pt.length >= 2);
      const width = Math.max(1, Number(stroke.width) || 1) * scale;
      if (points.length === 1) {
        const [x, y] = toStagePoint(points[0]);
        group.add(new Konva.Circle({ x, y, radius: width / 2, fill: color }));
      } else if (points.length > 1) {
        group.add(new Konva.Line({ points: points.flatMap((pt) => toStagePoint(pt)), stroke: color, strokeWidth: width, lineCap: "round", lineJoin: "round" }));
      }
    });
    (entry.rects || []).forEach((rect) => {
      if (Array.isArray(rect) && rect.length >= 4) group.add(new Konva.Rect({ ...toStageRect(rect), fill: color }));
    });
    (entry.polygons || []).forEach((polygon) => {
      if (Array.isArray(polygon) && polygon.length >= 3) group.add(new Konva.Line({ points: polygon.flatMap((pt) => toStagePoint(pt)), closed: true, fill: color }));
    });
    layer.add(group);
  }

  function cancelMaskPolygon() {
    if (!maskPolygonRef.current) return false;
    maskPolygonRef.current = null;
    setMaskPolygon(null);
    setStatus("다각형 칠하기 취소");
    return true;
  }

  // 찍은 꼭짓점으로 다각형을 닫아 보정에 더한다. 꼭짓점이 셋 미만이면 닫지 않는다.
  function closeMaskPolygon() {
    const polygon = maskPolygonRef.current;
    if (!polygon) return false;
    if (polygon.points.length < 3) { setStatus("다각형은 꼭짓점이 3개 이상이어야 합니다"); return true; }
    maskPolygonRef.current = null;
    setMaskPolygon(null);
    addCustomMaskShape({ polygon: polygon.points }, null);
    return true;
  }

  // 클릭 한 번: 다각형 꼭짓점을 더한다. 첫 점 가까이를 누르면 닫는다.
  function addMaskPolygonPoint(point) {
    const current = maskPolygonRef.current;
    const scale = transformRef.current.scale || 1;
    if (current) {
      const first = current.points[0];
      if (current.points.length >= 3 && Math.hypot(point.x - first[0], point.y - first[1]) * scale <= MASK_POLYGON_CLOSE_PX) {
        closeMaskPolygon();
        return;
      }
      const next = { points: [...current.points, [point.x, point.y]] };
      maskPolygonRef.current = next;
      setMaskPolygon(next);
      setStatus(`다각형 꼭짓점 ${next.points.length}개 · 첫 점을 누르거나 Enter로 닫기, Esc 취소`);
      return;
    }
    const next = { points: [[point.x, point.y]] };
    maskPolygonRef.current = next;
    setMaskPolygon(next);
    setStatus("다각형 칠하기 시작 · 경계를 따라 클릭하세요");
  }

  function redraw() {
    const host = hostRef.current;
    const stage = stageRef.current;
    const img = imageObjRef.current;
    if (!host || !stage) return;
    const currentImage = imageRef.current;
    const currentGuidance = guidanceRef.current || defaultGuidance(null);
    const currentLayers = layersRef.current || { tg: true, regions: true, guidance: true };
    const currentDragPreview = dragPreviewRef.current;
    const width = host.clientWidth || 800;
    const height = host.clientHeight || 600;
    stage.width(width);
    stage.height(height);
    stage.destroyChildren();
    splitLinesRef.current = [];

    const base = new Konva.Layer();
    const overlay = new Konva.Layer();
    stage.add(base);
    stage.add(overlay);

    if (!currentImage || !img) {
      overlay.add(new Konva.Text({ text: "이미지를 불러오세요", x: 24, y: 24, fill: "#6b7280", fontSize: 14 }));
      stage.draw();
      return;
    }

    const view = vpRef.current.ensure(width, height, img);
    transformRef.current = { scale: view.scale, x: view.x, y: view.y, w: img.width, h: img.height };
    const percent = Math.round(view.scale * 100);
    const isFit = view.mode === "fit";
    setZoomHud((cur) => (cur.ready && cur.percent === percent && cur.isFit === isFit ? cur : { percent, isFit, ready: true }));
    const viewSig = `${Math.round(view.scale * 1000)}|${Math.round(view.x)}|${Math.round(view.y)}|${img.width}x${img.height}|${width}x${height}|${view.mode}`;
    if (viewSig !== lastViewReportRef.current) {
      lastViewReportRef.current = viewSig;
      setViewTick((t) => t + 1);
      onViewChangeRef.current?.({ scale: view.scale, x: view.x, y: view.y, imageWidth: img.width, imageHeight: img.height, hostWidth: width, hostHeight: height, mode: view.mode });
    }
    base.add(new Konva.Image({ image: img, x: view.x, y: view.y, width: img.width * view.scale, height: img.height * view.scale }));
    const cleanImg = cleaningImgRef.current;
    const cleanAlpha = Math.max(0, Math.min(1, Number(cleaningOpacityRef.current) || 0));
    if (cleanImg && cleanAlpha > 0 && !maskSinkRef.current && !currentImage.processing_excluded) {
      base.add(new Konva.Image({ image: cleanImg, x: view.x, y: view.y, width: img.width * view.scale, height: img.height * view.scale, opacity: cleanAlpha }));
    }

    const visibleRegions = currentLayers.regions && !currentImage.processing_excluded ? (currentImage?.regions?.regions || []).filter(region => !regionIsExcluded(region, currentGuidance)) : [];
    const promoted = promotedTgIds(visibleRegions);
    const labels = [];
    const labelWidth = (text, bold = false) => Math.ceil(new Konva.Text({text, fontSize:11, fontStyle:bold ? "bold" : "normal"}).getTextWidth()) + 10;
    const obstacles = [];
    const imageBounds = {x:view.x, y:view.y, width:img.width * view.scale, height:img.height * view.scale};
    if (currentLayers.tg && !currentImage.processing_excluded) {
      imageGroups(currentImage).forEach((group) => {
        const id = tgId(group);
        if (tgIsExcluded(group, currentGuidance)) return;
        const r = toStageRect(rectOf(group));
        const selected = Number(selectedTgRef.current) === id;
        const rect = new Konva.Rect({
          ...r,
          stroke: selected ? TG_SELECTED_COLOR : TG_COLOR,
          strokeWidth: selected ? 2.5 : 1.6,
          dash: selected ? [] : [4, 3],
          opacity: selected ? 1 : promoted.has(id) ? .45 : .8,
          fill: "rgba(100,116,139,0.02)",
          listening: true,
        });
        overlay.add(rect);
        obstacles.push(r);
        // Region에 연결된 TG 번호는 중복 표시하지 않고, 선택한 TG만 따로 확인한다.
        if (!promoted.has(id) || selected) labels.push({id:`TG${id}`, text:`TG${id}`, kind:"tg", rect:r,
          color:TG_COLOR, selected, width:labelWidth(`TG${id}`), height:18});
      });
    }

    if (currentLayers.regions) {
      const preservedRefs = new Set(
        (currentImage?.integrated?.clusters || [])
          .filter((cluster) => cluster?.preserve_original === true)
          .map((cluster) => cluster.resolved_region_ref || cluster.source_region_ref)
          .filter(Boolean)
      );
      visibleRegions.forEach((region) => {
        const rect = region.bubble_rect || region.unboxed_rect || region.erase_rect;
        if (!rect) return;
        const r = toStageRect(rect);
        const isTextBased = regionProcessingBasis(region) === TEXT_BASED;
        const isPreserved = isPreserveOriginal(region) || Boolean(region.region_ref && preservedRefs.has(region.region_ref));
        const regionSelected = selectedRegionRef.current != null && regionId(region) === Number(selectedRegionRef.current);
        // 선택한 R은 종류 색 대신 어느 종류에도 쓰지 않는 강조색으로 그려 같은 종류 옆에서도 바로 보이게 한다
        const color = regionSelected ? SELECTED_REGION_COLOR : overlayRegionColor(isPreserved ? { ...region, preserve_original: true } : region);
        const hasContour = Array.isArray(region.contour) && region.contour.length > 1;
        const tint = `${color}${regionSelected ? "2b" : "17"}`;
        const shapeRects = Array.isArray(region.unboxed_rects) && region.unboxed_rects.length > 1 ? region.unboxed_rects : null;
        if (shapeRects) {
          // 여러 사각형으로 그린 텍스트 영역: 사각형마다 옅게 칠하고 합집합 윤곽만 선으로 그린다(클릭은 바깥 사각형으로).
          shapeRects.forEach((part) => overlay.add(new Konva.Rect({ ...toStageRect(part), fill: tint, listening: false })));
          rectUnionOutline(shapeRects).forEach(([ax, ay, bx, by]) => overlay.add(new Konva.Line({
            points: [...toStagePoint([ax, ay]), ...toStagePoint([bx, by])], stroke: color, strokeWidth: regionSelected ? 3 : 1.8,
            dash: [6, 4], opacity: (regionSelected ? 1 : .9) * (staleRef.current ? .6 : 1), listening: false,
          })));
        }
        if (!shapeRects) overlay.add(new Konva.Rect({
          ...r,
          stroke: color,
          // 윤곽(폴리곤)이 있으면 실제 모양을 실선으로 그리고, 사각형은 클릭 영역용으로 옅게만 남긴다
          strokeWidth: hasContour ? 1 : regionSelected ? 3 : 1.8,
          opacity: (hasContour ? (regionSelected ? .6 : .22) : regionSelected ? 1 : .9) * (staleRef.current ? .6 : 1),
          fill: hasContour ? "transparent" : tint,
          dash: isTextBased || isPreserved || staleRef.current ? [6, 4] : undefined,
        }));
        const anchors = (region.anchor_ids || []).map(id => `TG${id}`);
        const id = `R${regionId(region)}`;
        const text = id;
        const anchorSummary = anchors.length ? `${anchors.slice(0,3).join(",")}${anchors.length > 3 ? "…" : ""}` : "";
        const gutterParts = [text, ...(isPreserved ? ["원본 유지"] : []), ...(anchorSummary ? [anchorSummary] : [])];
        const gutterText = gutterParts.join(" · ");
        // 번호 글자는 그림 위에서 잘 보이게 종류별 진한 색(파랑/초록/주황/보라)으로 따로 칠한다
        const labelColor = regionSelected ? color : isPreserved ? "#6d28d9" : usesEdgeBarrier(region) ? "#15803d" : isTextBased ? "#c2410c" : "#1d4ed8";
        labels.push({id, text, gutterText, selected:regionSelected,
          kind:"region", rect:r, color:labelColor, inlineWidth:labelWidth(text, true), width:Math.min(180, labelWidth(gutterText, true)), height:18});
        obstacles.push(r);
        if (region.safe_text_rect && !isPreserved) {
          overlay.add(new Konva.Rect({ ...toStageRect(region.safe_text_rect), stroke: "#111827", strokeWidth: 1, opacity:.3, dash: [4, 3] }));
        }
        if (hasContour) {
          const points = region.contour.flatMap((pt) => toStagePoint(pt));
          // 분할 결과가 바로 보이도록 굵게 긋고, 어두운 그림 위에서도 보이게 흰 테두리를 깐다
          const width = regionSelected ? 3.5 : 2.5;
          overlay.add(new Konva.Line({ points, closed: true, stroke: "#ffffff", strokeWidth: width + 2.5, opacity: .7, lineJoin: "round", listening: false }));
          overlay.add(new Konva.Line({ points, closed: true, stroke: color, strokeWidth: width, fill: tint, opacity: (regionSelected ? 1 : .9) * (staleRef.current ? .6 : 1), dash: isPreserved || staleRef.current ? [6, 4] : undefined, lineJoin: "round" }));
        }
      });
      // 분할선: 나뉜 형제 영역이 같은 선을 가지므로 한 번만 그린다. 윤곽 위에 올라오도록 영역을 다 그린 뒤 긋는다.
      // 고른 선은 D·Delete나 옆의 삭제 버튼으로 지운다(조각을 다시 합침).
      // 고르기는 stage 클릭 처리에서 선까지의 거리로 판정한다. 도형 이벤트로 받으면 위에 겹친 seed 글자·안내선이 누름을 가로챈다.
      const drawnSplits = new Set();
      visibleRegions.forEach((region) => {
        const line = region.split_line;
        if (regionProcessingBasis(region) === TEXT_BASED || !Array.isArray(line) || line.length < 2) return;
        const [a, b] = line;
        if (!Array.isArray(a) || !Array.isArray(b)) return;
        const key = [a, b].map((pt) => pt.map(Math.round).join(",")).sort().join("|");
        if (drawnSplits.has(key)) return;
        drawnSplits.add(key);
        const parentRect = region.split_parent_rect;
        const siblings = parentRect
          ? visibleRegions.filter((item) => JSON.stringify(item.split_parent_rect) === JSON.stringify(parentRect))
          : [region];
        const chosen = selectedSplitRef.current?.key === key;
        const points = [...toStagePoint(a), ...toStagePoint(b)];
        overlay.add(new Konva.Line({ points, stroke: "#ffffff", strokeWidth: chosen ? 8 : 5.5, opacity: .8, lineCap: "round", listening: false }));
        const hit = new Konva.Line({ points, stroke: chosen ? "#111827" : SPLIT_LINE_COLOR, strokeWidth: chosen ? 4.5 : 3, dash: chosen ? [8, 4] : undefined,
          opacity: staleRef.current ? .6 : 1, lineCap: "round", listening: Boolean(parentRect), hitStrokeWidth: 14 });
        if (parentRect) {
          splitLinesRef.current.push({ key, line: [a, b], parent_rect: parentRect, siblings });
          hit.on("mouseenter", () => { stage.container().style.cursor = "pointer"; });
          hit.on("mouseleave", () => { vpRef.current.refreshCursor(); });
        }
        overlay.add(hit);
      });
    }

    const splitGuidesToDraw = [];
    if (currentLayers.guidance && !currentImage.processing_excluded) {
      (currentGuidance.tg_splits || []).forEach((item) => splitGuidesToDraw.push({
        line: item.line,
        color: "#7c2d12",
        label: `TG${item.text_group_id}`,
        chosen: activeGuide()?.item === item,
      }));
      const labeledEdgeBoxes = new Set();
      (currentGuidance.virtual_walls || []).forEach((item) => {
        // 박스는 벽 4개라 벽마다 라벨을 달면 사방에 "edge"가 찍힌다. 박스당 한 번만 단다.
        const labeled = Boolean(item.box_id) && labeledEdgeBoxes.has(item.box_id);
        if (item.box_id) labeledEdgeBoxes.add(item.box_id);
        // 벽 box는 점선으로 그려, 그 안쪽의 실제 지워진 영역(실선) 테두리와 겹쳐 보여도 구분되게 한다.
        drawGuideLine(overlay, item.line || item.polyline, EDGE_WALL_COLOR, labeled ? "" : "edge", { dash: [9, 6] });
      });
      (currentGuidance.split_guides || []).forEach((item) => {
        // 반영되어 최적의 주황색 split_line이 그려진 수동선은 중복 노출하지 않는다.
        if (isSplitGuideApplied(item, visibleRegions)) return;
        splitGuidesToDraw.push({
          line: item.line,
          color: "#f59e0b",
          label: "초안",
          dash: [10, 7],
          chosen: activeGuide()?.item === item,
        });
      });
      (currentGuidance.manual_regions || []).forEach((item) => {
        const isTextBased = regionProcessingBasis(item) === TEXT_BASED;
        const rect = isTextBased ? item.unboxed_rect || item.rect : item.bubble_rect || item.rect;
        if (!rect) return;
        if (isTextBased && Array.isArray(item.unboxed_rects) && item.unboxed_rects.length > 1) {
          item.unboxed_rects.forEach((part) => overlay.add(new Konva.Rect({ ...toStageRect(part), fill: "rgba(180,83,9,0.08)", listening: false })));
          rectUnionOutline(item.unboxed_rects).forEach(([ax, ay, bx, by]) => overlay.add(new Konva.Line({
            points: [...toStagePoint([ax, ay]), ...toStagePoint([bx, by])], stroke: "#b45309", strokeWidth: 2, dash: [7, 4], listening: false,
          })));
          return;
        }
        overlay.add(new Konva.Rect({
          ...toStageRect(rect),
          stroke: isTextBased ? "#b45309" : "#111827",
          strokeWidth: 2,
          dash: [7, 4],
          fill: isTextBased ? "rgba(180,83,9,0.08)" : "rgba(17,24,39,0.06)",
        }));
      });
      (currentGuidance.manual_seed_points || []).forEach((item) => {
        const point = item.point || item.seed || item;
        if (!Array.isArray(point) || point.length < 2) return;
        const [x, y] = toStagePoint(point);
        overlay.add(new Konva.Circle({ x, y, radius: 5, fill: "#ec4899", stroke: "#111827", strokeWidth: 1.5 }));
        overlay.add(new Konva.Text({ text: "seed", x: x + 7, y: y + 5, fontSize: 12, fill: "#ec4899" }));
      });
      // 지우기 보정은 흰칠이 페이지 좌표라 늘 그린다. R에 붙인 기록과 자동 배정 기록은 색으로 구분한다.
      (currentGuidance.custom_masks || []).forEach((entry) => drawCustomMaskShapes(overlay, entry, .45, isRegionMaskRecord(entry) ? CUSTOM_MASK_COLOR : CUSTOM_MASK_PAGE_COLOR));
      // 지난 분석에서 지우기 보정으로 넓어진 OCR crop 범위. OCR에 들어간 범위를 눈으로 확인한다.
      visibleRegions.forEach((region) => {
        if (Array.isArray(region.ocr_crop_rect) && region.custom_mask_ocr) {
          overlay.add(new Konva.Rect({ ...toStageRect(region.ocr_crop_rect), stroke: CUSTOM_MASK_COLOR, strokeWidth: 1.2, dash: [3, 3], opacity: .85, listening: false }));
        }
      });
    }

    if (toolRef.current === "mask" && !currentImage.processing_excluded) {
      const polygon = maskPolygonRef.current;
      if (polygon?.points.length) {
        const cursor = currentDragPreview?.tool === "mask-cursor" ? [[currentDragPreview.end.x, currentDragPreview.end.y]] : [];
        const points = [...polygon.points, ...cursor].flatMap((pt) => toStagePoint(pt));
        overlay.add(new Konva.Line({ points, closed: true, fill: CUSTOM_MASK_COLOR, opacity: .25, listening: false }));
        overlay.add(new Konva.Line({ points, stroke: CUSTOM_MASK_COLOR, strokeWidth: 1.5, listening: false }));
        polygon.points.forEach((pt, index) => {
          const [px, py] = toStagePoint(pt);
          overlay.add(new Konva.Circle({ x: px, y: py, radius: index === 0 ? 5 : 3, fill: index === 0 ? "#ffffff" : CUSTOM_MASK_COLOR, stroke: CUSTOM_MASK_COLOR, strokeWidth: 1.5, listening: false }));
        });
      } else if (currentDragPreview?.tool === "mask-cursor" || (currentDragPreview?.tool === "mask" && !currentDragPreview.rect)) {
        const [cx, cy] = toStagePoint([currentDragPreview.end.x, currentDragPreview.end.y]);
        overlay.add(new Konva.Circle({ x: cx, y: cy, radius: Math.max(1, maskBrushRef.current * view.scale / 2), stroke: CUSTOM_MASK_COLOR, strokeWidth: 1, listening: false }));
      }
      // 도장 원본 표시: 첫 칠 전에는 지정한 자리, 그 뒤에는 붓을 따라 같은 거리만큼 떨어진 자리(지금 가져올 곳)
      const clone = cloneSourceRef.current;
      if (maskSinkRef.current && clone) {
        const cursor = currentDragPreview?.end;
        const at = clone.offset && cursor ? [cursor.x + clone.offset[0], cursor.y + clone.offset[1]] : clone.source;
        const [sx, sy] = toStagePoint(at);
        const r = Math.max(4, maskBrushRef.current * view.scale / 2);
        overlay.add(new Konva.Circle({ x: sx, y: sy, radius: r, stroke: "#ffffff", strokeWidth: 3, listening: false }));
        overlay.add(new Konva.Circle({ x: sx, y: sy, radius: r, stroke: CLONE_SOURCE_COLOR, strokeWidth: 1.5, listening: false }));
        overlay.add(new Konva.Line({ points: [sx - r - 5, sy, sx + r + 5, sy], stroke: CLONE_SOURCE_COLOR, strokeWidth: 1.5, listening: false }));
        overlay.add(new Konva.Line({ points: [sx, sy - r - 5, sx, sy + r + 5], stroke: CLONE_SOURCE_COLOR, strokeWidth: 1.5, listening: false }));
      }
    }

    if (currentDragPreview?.tool === "mask") {
      const previewColor = maskTargetRegion() ? CUSTOM_MASK_COLOR : CUSTOM_MASK_PAGE_COLOR;
      if (currentDragPreview.rect) drawCustomMaskShapes(overlay, { rects: [[Math.min(currentDragPreview.start.x, currentDragPreview.end.x), Math.min(currentDragPreview.start.y, currentDragPreview.end.y), Math.abs(currentDragPreview.end.x - currentDragPreview.start.x), Math.abs(currentDragPreview.end.y - currentDragPreview.start.y)]] }, .55, previewColor);
      else drawCustomMaskShapes(overlay, { strokes: [{ points: currentDragPreview.points, width: currentDragPreview.width }] }, .55, previewColor);
    } else if (currentDragPreview && currentDragPreview.tool !== "mask-cursor") {
      const isRectRegion = currentDragPreview.tool === "ubox";
      const isTextBased = currentDragPreview.tool === "ubox";
      const isWall = currentDragPreview.tool === "wall";
      const color = isTextBased ? "#b45309" : currentDragPreview.tool === "bubble" ? "#111827" : isWall ? EDGE_WALL_COLOR : "#b45309";
      if (isRectRegion || isWall) {
        overlay.add(new Konva.Rect({
          ...stageRectFromPoints(currentDragPreview.start, currentDragPreview.end),
          stroke: color,
          strokeWidth: 2.5,
          dash: [8, 4],
          fill: isTextBased ? "rgba(180,83,9,0.10)" : isWall ? "rgba(185,28,28,0.08)" : "rgba(17,24,39,0.10)",
        }));
      } else {
        drawGuideLine(overlay, [[currentDragPreview.start.x, currentDragPreview.start.y], [currentDragPreview.end.x, currentDragPreview.end.y]], color, isWall ? "wall" : "split", { prominent: currentDragPreview.tool === "region-split" || currentDragPreview.tool === "tg-split" });
      }
    }

    splitGuidesToDraw.forEach((item) => drawGuideLine(overlay, item.line, item.chosen ? "#111827" : item.color, item.label, { prominent: true, dash: item.dash }));

    if (staleRef.current && currentLayers.regions) {
      const badge = new Konva.Label({ x: imageBounds.x + 6, y: imageBounds.y + 6, listening: false });
      badge.add(new Konva.Tag({ fill: "#c2410c", opacity: .92, cornerRadius: 4 }));
      badge.add(new Konva.Text({ text: "미적용 변경 · 영역 표시는 이전 분석 결과", fontSize: 12, fontStyle: "bold", fill: "#ffffff", padding: 5 }));
      overlay.add(badge);
    }

    placeCanvasLabels(labels, obstacles, imageBounds, {width, height}).forEach(label => {
      if (label.outside) {
        // 상자 오른쪽 가운데에서 수평으로 가다 이미지 오른쪽 끝보다 미리 라벨 높이로 꺾고, 끝은 수평으로 들어가
        // 라벨 앞에서 선끼리 겹치지 않게 한다. 가는 점선으로 그림을 덜 가린다.
        const boxX = Math.max(0, Math.min(width, label.rect.x + label.rect.width));
        const boxY = Math.max(0, Math.min(height, label.rect.y + label.rect.height / 2));
        const labelY = label.y + label.height / 2;
        const edgeX = Math.max(boxX, Math.min(width, imageBounds.x + imageBounds.width + 2));
        const bendX = Math.max(boxX, edgeX - 36);
        const lineOpacity = label.selected ? .9 : .55;
        overlay.add(new Konva.Line({points:[boxX,boxY,bendX,boxY,edgeX,labelY,label.x-4,labelY],
          stroke:label.color, strokeWidth:label.selected ? 1.4 : 1, dash:[4, 3], opacity:lineOpacity,
          lineJoin:"round", listening:false}));
        overlay.add(new Konva.Circle({x:boxX, y:boxY, radius:2.5, fill:label.color, opacity:lineOpacity, listening:false}));
        if (label.kind === "region") {
          // 상자 위의 R 번호도 누르면 그 영역을 고른다. 상자 경계가 TG와 겹쳐 클릭이 빗나갈 때 쓴다.
          // R 번호는 색 바탕에 흰 글씨(반전 배지)로 그려 그림·TG 위에서도 잘 보이게 한다.
          const inline = new Konva.Label({x:label.rect.x, y:Math.max(2,label.rect.y-17), opacity:.92, listening:true});
          inline.add(new Konva.Tag({fill:label.color, cornerRadius:3}));
          inline.add(new Konva.Text({text:label.text, fontSize:11, fontStyle:"bold", padding:2, fill:"#ffffff"}));
          inline.on("click tap", evt => selectFromLabel(evt, label));
          inline.on("mouseenter", () => { stage.container().style.cursor = "pointer"; });
          inline.on("mouseleave", () => { vpRef.current.refreshCursor(); });
          overlay.add(inline);
        }
      }
      const text = label.outside ? label.gutterText || label.text : label.text;
      const node = new Konva.Label({x:label.x, y:label.y, listening:true, name:"annotation-label",
        opacity:label.outside || label.selected || label.kind === "region" ? .95 : .46});
      // R 라벨은 색 바탕에 흰 글씨(반전 배지), TG 라벨은 흰 바탕에 색 글씨로 둬 서로 구분한다.
      const badge = label.kind === "region";
      node.add(new Konva.Tag({fill:badge ? label.color : label.outside ? "#f8fafc" : "#ffffff",
        opacity:badge ? .95 : label.outside ? .95 : .35, cornerRadius:3}));
      node.add(new Konva.Text({text, fontSize:badge ? 12 : 11, fontStyle:badge ? "bold" : "normal",
        fill:badge ? "#ffffff" : label.color, padding:3, width:label.width, height:label.height, ellipsis:true, wrap:"none"}));
      node.on("click tap", evt => selectFromLabel(evt, label));
      overlay.add(node);
    });
    addTextRegionResizer(overlay, visibleRegions, currentGuidance);
    if (!maskSinkRef.current && !currentImage.processing_excluded) (drawingsRef.current || []).forEach((drawing) => {
      const r = toStageRect(drawing.rect);
      const chosen = selectedDrawingRef.current === drawing.id;
      overlay.add(new Konva.Rect({ ...r, stroke: DRAWING_COLOR, strokeWidth: chosen ? 2.5 : 1.6, dash: chosen ? [] : [6, 4], fill: chosen ? "rgba(37,99,235,0.10)" : undefined, listening: false }));
      const tag = new Konva.Label({ x: r.x, y: r.y + r.height, opacity: .92 });
      tag.add(new Konva.Tag({ fill: DRAWING_COLOR, cornerRadius: 3 }));
      tag.add(new Konva.Text({ text: drawing.text ? "AI 그림" : "AI 지움", fontSize: 11, fontStyle: "bold", padding: 2, fill: "#ffffff" }));
      tag.on("click tap", (evt) => {
        if (toolRef.current !== "select") return;
        evt.cancelBubble = true;
        chooseDrawing(drawing);
      });
      overlay.add(tag);
    });
    stage.draw();
  }

  // 선택한 텍스트 기반 영역(R)에 크기 조절 손잡이를 단다. 크기를 바꾸면 같은 자리의 수동 텍스트 영역 가이드로
  // 저장하고(이미 있으면 그 가이드를 고친다), 변경사항 적용 때 수동 영역이 같은 TG의 자동 영역을 대신한다.
  function manualResizeIndex(currentGuidance, region, key) {
    // 수동 가이드가 만든 R이면 그 가이드를 고친다. 사각형 비교만으로는 분석 뒤 R 사각형이 조금 달라지면
    // 못 찾아 새 가이드가 하나씩 쌓였다(옛 가이드가 흔적으로 남음).
    const guide = manualGuideForRegion(currentGuidance, region);
    if (guide) return (currentGuidance.manual_regions || []).indexOf(guide);
    const rect = region.unboxed_rect || region.erase_rect || [];
    return (currentGuidance.manual_regions || []).findIndex((item) => {
      if (regionProcessingBasis(item) !== TEXT_BASED) return false;
      if (item.resize_source_key && item.resize_source_key === key) return true;
      const itemRect = item.unboxed_rect || item.rect || [];
      return region.source_method === "manual_ubox_guide" && itemRect.length >= 4
        && itemRect.slice(0, 4).every((value, index) => Math.abs(value - (rect[index] ?? NaN)) <= 1);
    });
  }

  // 화면에 그려진 Edge 벽선을 눌렀을 때 그 박스가 만든 Edge 영역. 영역이 벽 박스보다 작아도 벽선으로 고를 수 있다.
  function edgeRegionAtWall(point) {
    const current = guidanceRef.current || defaultGuidance(null);
    if (layersRef.current?.guidance === false || layersRef.current?.regions === false) return null;
    const radius = imageHitRadius();
    const walls = (current.virtual_walls || []).filter((item) => item.box_id);
    const hit = walls.find((item) => {
      const line = item.line || item.polyline;
      return Array.isArray(line) && line.length >= 2 && distanceToSegment(point, line[0], line[line.length - 1]) <= radius;
    });
    if (!hit) return null;
    const boxRect = edgeWallRect(walls.filter((item) => item.box_id === hit.box_id));
    if (!boxRect) return null;
    let best = null;
    let bestArea = 0;
    imageRegions(imageRef.current).forEach((region) => {
      if (!usesEdgeBarrier(region) || regionIsExcluded(region, current)) return;
      const rect = region.bubble_rect || region.erase_rect || region.source_rect;
      if (!rect) return;
      const w = Math.min(boxRect[0] + boxRect[2], rect[0] + rect[2]) - Math.max(boxRect[0], rect[0]);
      const h = Math.min(boxRect[1] + boxRect[3], rect[1] + rect[3]) - Math.max(boxRect[1], rect[1]);
      if (w > 0 && h > 0 && w * h > bestArea) { best = region; bestArea = w * h; }
    });
    return best;
  }

  // 영역과 가장 많이 겹치는 수동 Edge 박스(벽 4개)와 그 사각형.
  function edgeBoxForRegion(currentGuidance, region) {
    const regionRect = (region.bubble_rect || region.erase_rect || region.source_rect || []).slice(0, 4);
    if (regionRect.length < 4) return null;
    const byBox = new Map();
    (currentGuidance.virtual_walls || []).forEach((item) => {
      if (!item.box_id) return;
      if (!byBox.has(item.box_id)) byBox.set(item.box_id, []);
      byBox.get(item.box_id).push(item);
    });
    let best = null;
    let bestArea = 0;
    byBox.forEach((items, boxId) => {
      const boxRect = edgeWallRect(items);
      if (!boxRect || !rectsOverlap(boxRect, regionRect)) return;
      const w = Math.min(boxRect[0] + boxRect[2], regionRect[0] + regionRect[2]) - Math.max(boxRect[0], regionRect[0]);
      const h = Math.min(boxRect[1] + boxRect[3], regionRect[1] + regionRect[3]) - Math.max(boxRect[1], regionRect[1]);
      if (w * h > bestArea) { best = { boxId, rect: boxRect }; bestArea = w * h; }
    });
    return best;
  }

  // Edge 영역의 크기 조절 기준 상자. 수동 Edge 박스가 영역과 겹치면 그 박스를, 자동 검출이면 영역 사각형을 쓴다.
  function edgeBoxRectForRegion(currentGuidance, region) {
    const regionRect = (region.bubble_rect || region.erase_rect || region.source_rect || []).slice(0, 4);
    if (regionRect.length < 4) return null;
    return edgeBoxForRegion(currentGuidance, region)?.rect || regionRect;
  }

  function addTextRegionResizer(overlay, visibleRegions, currentGuidance) {
    // 상자 위에서 도구를 바꾸면 상자만 사라지고 mouseleave가 오지 않아 이동 커서가 남으므로 다시 그릴 때마다 지운다
    const container = stageRef.current?.container();
    if (container?.style.cursor === "move") container.style.cursor = "";
    if (toolRef.current !== "select" || selectedRegionRef.current == null || imageRef.current?.processing_excluded) return;
    const region = visibleRegions.find((item) => regionId(item) === Number(selectedRegionRef.current));
    if (!region) return;
    const isEdge = usesEdgeBarrier(region);
    if (regionProcessingBasis(region) !== TEXT_BASED && !isEdge) return;
    const key = regionBindingKey(region);
    let rect;
    if (isEdge) {
      rect = edgeBoxRectForRegion(currentGuidance, region);
    } else {
      const index = manualResizeIndex(currentGuidance, region, key);
      const manual = index >= 0 ? currentGuidance.manual_regions[index] : null;
      // 여러 사각형으로 그린 영역은 바깥 사각형 하나로 크기를 바꿀 수 없다(사각형을 더 그려 늘리고, 줄이려면 지우고 다시 그린다).
      if ((manual && Array.isArray(manual.unboxed_rects) && manual.unboxed_rects.length > 1) || (Array.isArray(region.unboxed_rects) && region.unboxed_rects.length > 1)) return;
      rect = manual ? manual.unboxed_rect || manual.rect : region.unboxed_rect || region.erase_rect;
    }
    if (!rect) return;
    const box = new Konva.Rect({ ...toStageRect(rect), stroke: "#b45309", strokeWidth: 1, draggable: true, name: "text-region-resize" });
    const transformer = new Konva.Transformer({
      nodes: [box], rotateEnabled: false, keepRatio: false, ignoreStroke: true, flipEnabled: false,
      anchorSize: TOUCH_UI ? 16 : 9, ...(TOUCH_UI ? { anchorStyleFunc: (anchor) => anchor.hitStrokeWidth(28) } : {}), anchorStroke: "#b45309", borderStroke: "#b45309", borderDash: [4, 3],
      boundBoxFunc: (oldBox, nextBox) => (nextBox.width < 8 || nextBox.height < 8 ? oldBox : nextBox),
    });
    box.on("mouseenter", () => { stageRef.current.container().style.cursor = "move"; });
    box.on("mouseleave", () => { stageRef.current.container().style.cursor = ""; });
    box.on("dragend transformend", () => commitTextRegionResize(region, key, box));
    overlay.add(box);
    overlay.add(transformer);
  }

  function commitTextRegionResize(region, key, box) {
    if (discardResizeRef.current) return;
    const t = transformRef.current;
    const x1 = Math.max(0, Math.round((box.x() - t.x) / t.scale));
    const y1 = Math.max(0, Math.round((box.y() - t.y) / t.scale));
    const x2 = Math.min(t.w, Math.round((box.x() + box.width() * box.scaleX() - t.x) / t.scale));
    const y2 = Math.min(t.h, Math.round((box.y() + box.height() * box.scaleY() - t.y) / t.scale));
    skipClickRef.current = true;
    setTimeout(() => { skipClickRef.current = false; }, 0);
    if (x2 - x1 < 8 || y2 - y1 < 8) { redraw(); return; }
    const rect = [x1, y1, x2 - x1, y2 - y1];
    if (usesEdgeBarrier(region)) {
      const existingBox = edgeBoxForRegion(guidanceRef.current || defaultGuidance(null), region);
      setEdgeBarrierBox(
        rect,
        `R${regionId(region)} Edge 크기 변경 · 변경사항 적용 시 반영`,
        `R${regionId(region)} Edge 크기 변경 · 변경사항 적용 시 반영`,
        { replaceBoxId: existingBox?.boxId || null },
      );
      return;
    }
    const latest = guidanceRef.current || defaultGuidance(null);
    const list = [...(latest.manual_regions || [])];
    const index = manualResizeIndex(latest, region, key);
    if (index >= 0) list[index] = { ...list[index], unboxed_rect: rect };
    else list.push({ id: `manual_ubox_${Date.now()}`, type: "unboxed", unboxed_rect: rect, source_method: "manual_ubox_guide", resize_source_key: key });
    const next = { ...latest, manual_regions: list };
    guidanceRef.current = next;
    setGuidance(next);
    setStatus(`R${regionId(region)} 크기 변경 · 변경사항 적용 시 반영`);
  }

  function drawGuideLine(layer, rawLine, color, label, options = {}) {
    if (!rawLine || rawLine.length < 2) return;
    const [a, b] = rawLine;
    const [x1, y1] = toStagePoint(a);
    const [x2, y2] = toStagePoint(b);
    if (options.prominent) {
      layer.add(new Konva.Line({ points: [x1, y1, x2, y2], stroke: "#ffffff", strokeWidth: 8, opacity: 0.92, lineCap: "round" }));
    }
    layer.add(new Konva.Line({
      points: [x1, y1, x2, y2],
      stroke: color,
      strokeWidth: options.prominent ? 4.5 : 3,
      opacity: options.prominent ? 1 : 0.86,
      lineCap: "round",
      dash: options.dash,
    }));
    if (!label) return;
    layer.add(new Konva.Text({
      text: label,
      x: x2 + 6,
      y: y2 + 6,
      fontSize: options.prominent ? 14 : 12,
      fill: color,
      fontStyle: options.prominent ? "bold" : "normal",
    }));
  }

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    const stage = new Konva.Stage({ container: host, width: host.clientWidth, height: host.clientHeight });
    pinStageToCanvasTouches(stage, host);
    stageRef.current = stage;
    const preventContextMenu = (event) => openContextMenu(stage, {evt:event});
    host.addEventListener("contextmenu", preventContextMenu);
    const observer = new ResizeObserver(() => redraw());
    observer.observe(host);

    const vp = vpRef.current;
    vp.attach();
    const onEnter = () => { pointerInsideRef.current = true; };
    const onLeave = () => {
      pointerInsideRef.current = false;
      if (dragPreviewRef.current?.tool === "mask-cursor") setDragPreview(null);
    };
    host.addEventListener("mouseenter", onEnter);
    host.addEventListener("mouseleave", onLeave);
    stage.on("contentContextmenu", (evt) => {
      evt.evt.preventDefault();
    });
    // 빈 곳 더블클릭만 화면 맞춤. TG나 guide 위 더블클릭은 그대로 둔다.
    stage.on("dblclick dbltap", () => {
      if (toolRef.current === "mask") return;
      if (!imageObjRef.current || !stage.getPointerPosition()) return;
      const point = pointerToImage(stage);
      if (findGuideAt(point) || findTgAt(point) || findRegionAt(point)) return;
      vp.fit();
    });
    // 캔버스 밖으로 끌고 나가도 그리기가 끝나게, 끝점은 이미지 안으로 맞춘다.
    const drawPoint = () => {
      const point = pointerToImage(stage);
      const img = imageObjRef.current;
      if (!img) return point;
      return { x: Math.min(Math.max(0, point.x), img.width), y: Math.min(Math.max(0, point.y), img.height) };
    };
    stage.on("mousedown touchstart", (evt) => {
      touchInputRef.current = evt.evt?.type === "touchstart";
      const button = evt.evt?.button;
      if (button === 2) {
        evt.evt?.preventDefault();
        return;
      }
      if (button === 1) return;
      const currentTool = toolRef.current;
      if (currentTool === "mask" && !imageRef.current?.processing_excluded) {
        const point = pointerToImage(stage);
        if (maskSinkRef.current && altOn(evt.evt)) {
          // 도장 원본 지정. 다음에 칠하는 자리와의 거리를 그때 정한다.
          evt.evt.preventDefault();
          updateCloneSource({ source: [Math.round(point.x), Math.round(point.y)], offset: null });
          setStatus("도장 원본 지정: 이제 칠하는 곳에 이 자리를 그대로 복사합니다 (첫 칠 위치 기준으로 거리 고정, Alt+클릭으로 다시 지정)");
          setDragPreview({ tool: "mask-cursor", end: point });
          return;
        }
        const clone = cloneSourceRef.current;
        const cloneBefore = maskSinkRef.current && clone && !clone.offset ? clone : null;
        if (cloneBefore) {
          updateCloneSource({ ...clone, offset: [Math.round(clone.source[0] - point.x), Math.round(clone.source[1] - point.y)] });
        }
        dragRef.current = { mode: "mask", cloneBefore, rect: shiftOn(evt.evt) && !maskPolygonRef.current, polygonOnly: Boolean(maskPolygonRef.current),
          start: point, startStage: stage.getPointerPosition(), points: [[point.x, point.y]], width: maskBrushRef.current };
        setDragPreview({ tool: "mask", ...dragRef.current, end: point });
        return;
      }
      if (imageRef.current?.processing_excluded || !["tg-split", "wall", "region-split", "ubox"].includes(currentTool)) return;
      const point = pointerToImage(stage);
      const group = findTgAt(point);
      dragRef.current = { mode: "draw", start: point, tg: group ? tgId(group) : selectedTgRef.current };
      setDragPreview({ tool: currentTool, start: point, end: point });
    });
    const onDrawMove = (evt) => {
      // 손가락·펜으로 시작한 그리기가 떼는 신호를 못 받았는데 띄운 펜(hover)이 마우스 움직임으로 들어오면, 따라가지 않고 마지막 자리에서 끝낸다.
      if (evt?.evt?.type === "mousemove" && dragRef.current && touchInputRef.current) { onDrawEnd(); return; }
      if (toolRef.current === "mask" && imageObjRef.current && stage.getPointerPosition()) {
        const point = pointerToImage(stage);
        const drag = dragRef.current;
        if (drag?.mode !== "mask") { setDragPreview({ tool: "mask-cursor", end: point }); return; }
        drag.last = point; drag.lastStage = stage.getPointerPosition();
        const last = drag.points[drag.points.length - 1];
        // 획이 너무 촘촘해지지 않게 붓 굵기의 1/4 이상 움직였을 때만 점을 더한다
        if (drag.polygonOnly) { setDragPreview({ tool: "mask-cursor", end: point }); return; }
        if (!drag.rect && Math.hypot(point.x - last[0], point.y - last[1]) >= Math.max(1, drag.width / 4)) drag.points = [...drag.points, [point.x, point.y]];
        setDragPreview({ tool: "mask", ...drag, end: point });
        return;
      }
      if (!dragRef.current) return;
      const currentTool = toolRef.current;
      if (imageRef.current?.processing_excluded || !["tg-split", "wall", "region-split", "ubox"].includes(currentTool)) return;
      dragRef.current.last = drawPoint();
      setDragPreview({ tool: currentTool, start: dragRef.current.start, end: dragRef.current.last });
    };
    const onDrawEnd = () => {
      if (!dragRef.current) return;
      if (dragRef.current.mode === "mask") {
        const drag = dragRef.current;
        const end = touchInputRef.current ? drag.last || drag.start : pointerToImage(stage);
        dragRef.current = null;
        setDragPreview(touchInputRef.current ? null : { tool: "mask-cursor", end });
        skipClickRef.current = true; setTimeout(() => { skipClickRef.current = false; }, 0);
        // 클릭은 붓 굵기의 점, Shift+클릭은 다각형 꼭짓점(찍는 중에는 클릭마다 꼭짓점), 드래그는 붓 획, Shift+드래그는 사각형.
        // 칠한 뒤에도 도구를 유지한다(변경사항 적용 때 선택 도구로 돌아간다).
        const now = touchInputRef.current ? drag.lastStage || drag.startStage : stage.getPointerPosition();
        const moved = now && drag.startStage ? Math.hypot(now.x - drag.startStage.x, now.y - drag.startStage.y) : 0;
        if (drag.polygonOnly || (drag.rect && moved < MASK_CLICK_PX)) addMaskPolygonPoint(drag.start);
        else if (moved < MASK_CLICK_PX) addCustomMaskShape({ ...drag, rect: false, points: [[drag.start.x, drag.start.y]] }, end);
        else addCustomMaskShape(drag, end);
        return;
      }
      // 터치는 마지막으로 화면에 보인 자리가 끝점이다. 떼는 신호의 좌표는 쓰지 않는다(신호가 빠지면 다른 버튼을 누른 자리가 들어온다).
      const end = touchInputRef.current ? dragRef.current.last || dragRef.current.start : drawPoint();
      const { start, tg } = dragRef.current;
      dragRef.current = null;
      setDragPreview(null);
      const currentTool = toolRef.current;
      const before = guidanceRef.current;
      if (currentTool === "tg-split") addLine("tg_split", start, end, tg);
      if (currentTool === "wall") addEdgeBarrierBox(start, end);
      if (currentTool === "region-split") addLine("split", start, end);
      if (currentTool === "ubox") addManualRegion("ubox", start, end);
      if (guidanceRef.current !== before) { skipClickRef.current = true; setTimeout(() => { skipClickRef.current = false; }, 0); completeTool(); }
    };
    stage.on("mousemove touchmove", onDrawMove);
    stage.on("mouseup touchend", onDrawEnd);
    const onWindowMove = (event) => {
      if (!dragRef.current || touchInputRef.current || host.contains(event.target)) return;
      stage.setPointersPositions(event);
      onDrawMove();
    };
    const onWindowUp = (event) => {
      if (!dragRef.current || touchInputRef.current || host.contains(event.target)) return;
      stage.setPointersPositions(event);
      onDrawEnd();
    };
    detachedTouchRef.current = (event) => {
      if (!dragRef.current) return;
      stage.setPointersPositions(event);
      if (event.type === "touchmove") {
        if (event.cancelable) event.preventDefault();
        onDrawMove();
      } else if (event.type === "touchend") onDrawEnd();
      else cancelTouchDrag();
    };
    window.addEventListener("mousemove", onWindowMove);
    window.addEventListener("mouseup", onWindowUp);
    const stopLostTouchWatch = watchLostTouchEnd(host, { active: () => (touchInputRef.current ? dragRef.current : null), finish: () => onDrawEnd() });
    stage.on("click tap", (evt) => {
      if (evt.evt?.button === 2) {
        evt.evt.preventDefault();
        evt.cancelBubble = true;
        return;
      }
      if (skipClickRef.current) { skipClickRef.current = false; return; }
      const currentTool = toolRef.current;
      if (imageRef.current?.processing_excluded) return;
      const point = pointerToImage(stage);
      if (currentTool === "bubble") {
        addBoundarySeed(point);
        completeTool();
        return;
      }
      if (currentTool !== "select") return;
      const lineHits = lineHitsAt(point);
      const wallRegion = lineHits.length ? null : edgeRegionAtWall(point);
      if (wallRegion) { chooseRegion(wallRegion); lastSelectionClick.current = null; return; }
      const groups = layersRef.current?.tg === false ? [] : [...imageGroups(imageRef.current)].reverse().filter(g => !tgIsExcluded(g,guidanceRef.current) && rectContains(rectOf(g),point));
      const regions = layersRef.current?.regions === false ? [] : [...imageRegions(imageRef.current)].reverse().filter(r => !regionIsExcluded(r,guidanceRef.current) && rectContains(regionDisplayRect(r),point));
      const hits = [...groups.map(group=>({kind:"tg",id:tgId(group),group})),...regions.map(region=>({kind:"region",id:regionId(region),region}))];
      // 분할선·초안은 맨 먼저, 넓은 가이드(seed·박스·벽)는 TG·R 다음 차례로 고른다.
      const drawn = maskSinkRef.current ? [] : (drawingsRef.current || []).filter((drawing) => rectContains(drawing.rect, point));
      hits.unshift(...lineHits, ...drawn.map((drawing) => ({ kind: "drawing", id: drawing.id, drawing })));
      const guideHit = findGuideAt(point);
      if (guideHit && !["split_guides","tg_splits"].includes(guideHit.kind)) hits.push({kind:"guide",guide:guideHit});
      if (!hits.length) { chooseTg(null); lastSelectionClick.current = null; return; }
      const last = lastSelectionClick.current;
      const repeat = last && Math.hypot(point.x-last.x,point.y-last.y)*(transformRef.current?.scale||1)<5 && Date.now()-last.time<1800;
      const chosenGuide = activeGuide();
      const current = hits.findIndex(hit => hit.kind === "drawing" ? selectedDrawingRef.current === hit.id : hit.kind === "split" ? selectedSplitRef.current?.key === hit.split.key : hit.kind === "guide" ? chosenGuide?.item === hit.guide.item : hit.kind === "tg" ? selectedTgRef.current != null && hit.id===Number(selectedTgRef.current) : selectedRegionRef.current != null && hit.id===Number(selectedRegionRef.current));
      const hit = altOn(evt.evt) && regions.length ? {kind:"region",region:regions[0]} : hits[repeat ? (current+1)%hits.length : 0];
      if (hit.kind === "drawing") chooseDrawing(hit.drawing); else if (hit.kind === "split") chooseSplit(hit.split); else if (hit.kind === "guide") chooseGuide(hit.guide); else if (hit.kind === "tg") chooseTg(hit.id); else chooseRegion(hit.region);
      lastSelectionClick.current = {...point,time:Date.now()};
    });

    return () => {
      vp.detach();
      host.removeEventListener("mouseenter", onEnter);
      host.removeEventListener("mouseleave", onLeave);
      host.removeEventListener("contextmenu", preventContextMenu);
      stopLostTouchWatch();
      window.removeEventListener("mousemove", onWindowMove);
      window.removeEventListener("mouseup", onWindowUp);
      observer.disconnect();
      stage.destroy();
      stageRef.current = null;
    };
  }, []);

  const loadedImageIdRef = useRef(null);
  useEffect(() => {
    // 같은 페이지에서 주소만 바뀔 때(주변 채우기 결과 반영 등)는 새 이미지가 올 때까지 이전 이미지를 그대로 둬 깜박임을 막는다.
    if (loadedImageIdRef.current !== image?.id) imageObjRef.current = null;
    loadedImageIdRef.current = image?.id;
    const sourceUrl = baseUrl || image?.input_url;
    if (!sourceUrl) {
      redraw();
      return undefined;
    }
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      // 이전 페이지 이미지가 늦게 도착하면 현재 페이지를 덮어쓰지 않는다.
      if (cancelled) return;
      imageObjRef.current = img;
      redraw();
    };
    img.src = sourceUrl;
    return () => {
      cancelled = true;
      img.onload = null;
    };
  }, [image?.id, image?.input_url, baseUrl]);

  const loadedCleaningPageRef = useRef(null);
  useEffect(() => {
    if (loadedCleaningPageRef.current !== image?.id) cleaningImgRef.current = null;
    loadedCleaningPageRef.current = image?.id;
    if (!cleaningUrl) {
      cleaningImgRef.current = null;
      redraw();
      return undefined;
    }
    let cancelled = false;
    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      cleaningImgRef.current = img;
      redraw();
    };
    img.src = cleaningUrl;
    return () => {
      cancelled = true;
      img.onload = null;
    };
  }, [image?.id, cleaningUrl]);

  useEffect(() => {
    if (vpRef.current?.view?.mode === "fit") vpRef.current.fit();
    else redraw();
  }, [reserveRightPanel]);

  useEffect(() => {
    redraw();
  }, [image, guidance, tool, layers, selectedTg, selectedRegionId, dragPreview, maskBrushWidth, maskPolygon, stale, cloneSource, selectedSplit, selectedGuide, cleaningOpacity, drawings, selectedDrawingId]);

  const menuAction = action => { setContextMenu(null); action(); };
  const automaticRegion = contextMenu?.region;

  // 선택 영역 옆 Mask Peek: 텍스트 기반(LaMa 등) 영역의 마스킹 결과를 같은 배율로 바로 옆에 띄운다(호버=원본 비교).
  const maskPeekNode = (() => {
    void viewTick;
    if (maskPeekMode === "off" || !cleaningUrl || !image || image.processing_excluded || maskSink || selectedRegionId == null) return null;
    const host = hostRef.current;
    const baseImg = imageObjRef.current;
    if (!host || !baseImg || !baseImg.width || !baseImg.height) return null;
    const region = imageRegions(image).find((item) => regionId(item) === Number(selectedRegionId) && !regionIsExcluded(item, guidance));
    if (!region) return null;
    const isTextBased = regionProcessingBasis(region) === TEXT_BASED;
    if (maskPeekMode === "text_based" && !isTextBased) return null;
    const rect = regionDisplayRect(region);
    if (!Array.isArray(rect) || rect.length < 4 || rect[2] <= 0 || rect[3] <= 0) return null;
    const pad = Math.max(12, Math.round(Math.max(rect[2], rect[3]) * 0.14));
    const sx = Math.max(0, rect[0] - pad);
    const sy = Math.max(0, rect[1] - pad);
    const sw = Math.min(baseImg.width, rect[0] + rect[2] + pad) - sx;
    const sh = Math.min(baseImg.height, rect[1] + rect[3] + pad) - sy;
    if (sw <= 0 || sh <= 0) return null;
    const wrapW = host.clientWidth || 0;
    const wrapH = host.clientHeight || 0;
    if (!wrapW || !wrapH) return null;
    const t = transformRef.current;
    const box = { x: t.x + rect[0] * t.scale, y: t.y + rect[1] * t.scale, width: rect[2] * t.scale, height: rect[3] * t.scale };
    // 최소 가독 폭을 보장하되 캔버스의 36% 폭·55% 높이를 넘지 않게 배율을 맞춘다.
    const desiredScale = Math.max(t.scale || 1, 130 / sw);
    const k = Math.min(desiredScale, (wrapW * 0.36) / sw, (wrapH * 0.55) / sh);
    const pw = Math.round(sw * k);
    const ph = Math.round(sh * k);
    const cardW = Math.max(146, pw + 12);
    const cardH = ph + 36;
    const gap = 14;
    const hostTop = host.offsetTop || 0;
    const hostLeft = host.offsetLeft || 0;
    const rightX = hostLeft + box.x + box.width + gap;
    const leftX = hostLeft + box.x - gap - cardW;
    const left = rightX + cardW <= hostLeft + wrapW - 8 ? rightX : Math.max(hostLeft + 62, leftX);
    const top = Math.min(Math.max(hostTop + 8, hostTop + box.y - 8), Math.max(hostTop + 8, hostTop + wrapH - cardH - 12));
    const engineLabel = isTextBased ? (region.inpaint_engine_used ? String(region.inpaint_engine_used).toUpperCase() : "LaMa") : "경계";
    return (
      <div className="guidance-mask-peek" style={{ left, top, width: cardW }} aria-label={`R${regionId(region)} 마스킹 결과`}>
        <div className="guidance-mask-peek-head">
          <strong>R{regionId(region)} 마스킹 · {engineLabel}</strong>
          <span>호버=원본</span>
        </div>
        <div className="guidance-mask-peek-body" style={{ width: pw, height: ph }} title="마우스를 올리면 원본과 바로 비교됩니다">
          <div
            className="guidance-mask-peek-img"
            style={{
              width: pw, height: ph,
              backgroundImage: `url("${cleaningUrl}")`,
              backgroundSize: `${baseImg.width * k}px ${baseImg.height * k}px`,
              backgroundPosition: `${-sx * k}px ${-sy * k}px`,
            }}
          />
          {image.input_url ? (
            <div
              className="guidance-mask-peek-orig"
              style={{
                width: pw, height: ph,
                backgroundImage: `url("${image.input_url}")`,
                backgroundSize: `${baseImg.width * k}px ${baseImg.height * k}px`,
                backgroundPosition: `${-sx * k}px ${-sy * k}px`,
              }}
            />
          ) : null}
        </div>
      </div>
    );
  })();

  // 고른 요소 옆에 따라다니는 삭제 버튼. TG·R은 오른쪽 패널에 버튼이 있으므로 터치 화면에서만 띄운다.
  const deleteTarget = (() => {
    if (tool !== "select" || !image || image.processing_excluded || dragPreview || contextMenu) return null;
    const boundsOf = (points) => {
      const xs = points.map((pt) => Number(pt[0])), ys = points.map((pt) => Number(pt[1]));
      return [Math.min(...xs), Math.min(...ys), Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys)];
    };
    if (selectedSplit) return { label: "분할 삭제", rect: boundsOf(selectedSplit.line) };
    const guide = activeGuide();
    if (guide) {
      const { kind, item } = guide;
      const box = kind === "virtual_walls" && item.box_id ? edgeWallRect((guidance?.virtual_walls || []).filter((wall) => wall.box_id === item.box_id)) : null;
      const rect = box || item.unboxed_rect || item.bubble_rect || item.rect;
      const points = item.line || item.polyline || [item.point || item.seed || item];
      return { label: `${guideLabel(guide)} 삭제`, rect: rect || boundsOf(points) };
    }
    if (!TOUCH_UI) return null;
    const rect = selectedBounds();
    if (!rect) return null;
    return { label: selectedRegionId != null ? `R${selectedRegionId} 삭제` : `TG${selectedTg} 제외`, rect };
  })();
  const deletePopRef = useRef(null);
  const [deletePopSize, setDeletePopSize] = useState([120, 48]);
  useLayoutEffect(() => {
    const node = deletePopRef.current;
    if (node && (node.offsetWidth !== deletePopSize[0] || node.offsetHeight !== deletePopSize[1])) setDeletePopSize([node.offsetWidth, node.offsetHeight]);
  });
  const deletePopNode = (() => {
    void viewTick;
    const host = hostRef.current;
    const wrap = host?.parentElement;
    if (!deleteTarget || !wrap || !imageObjRef.current) return null;
    const box = toStageRect(deleteTarget.rect);
    const placed = [box.x + host.offsetLeft, box.y + host.offsetTop, box.width, box.height];
    // 고른 요소가 화면 밖이면 띄우지 않는다
    if (placed[0] > host.offsetLeft + host.clientWidth || placed[1] > host.offsetTop + host.clientHeight || placed[0] + placed[2] < host.offsetLeft || placed[1] + placed[3] < host.offsetTop) return null;
    const wrapBounds = wrap.getBoundingClientRect();
    const spot = placeQuickBar({
      box: placed,
      size: deletePopSize,
      area: [wrap.clientWidth, wrap.clientHeight],
      gaps: { top: 16, bottom: 16, side: 16 },
      blocks: [...document.querySelectorAll(DELETE_POP_AVOID)].map((node) => {
        const bounds = node.getBoundingClientRect();
        return [bounds.left - wrapBounds.left, bounds.top - wrapBounds.top, bounds.width, bounds.height];
      }),
      others: imageRegions(image).filter((item) => !regionIsExcluded(item, guidance)).map(regionDisplayRect).filter(Boolean).map((rect) => {
        const other = toStageRect(rect);
        return [other.x + host.offsetLeft, other.y + host.offsetTop, other.width, other.height];
      }),
    });
    return <button ref={deletePopRef} type="button" className="canvas-delete-pop" style={spot} onClick={() => excludeSelection()} title={`${deleteTarget.label} (D 또는 Delete)`}>{deleteTarget.label}</button>;
  })();

  return <><div id="stageHost" tabIndex="0" className={["tg-split", "wall", "region-split", "ubox", "bubble", "mask"].includes(tool) ? "drawing" : ""} ref={hostRef} />
    {maskPeekNode}
    {deletePopNode}
    {zoomHud.ready ? (
      <div className="canvas-zoom-hud guidance-zoom-hud" role="group" aria-label="캔버스 배율 조작">
        <button type="button" onClick={() => vpRef.current?.zoomBy(1 / 1.25)} title="축소 (⌘-)">−</button>
        <button type="button" className="zoom-readout" onClick={() => (zoomHud.isFit ? vpRef.current?.zoom100() : vpRef.current?.fit())} title={zoomHud.isFit ? "100% 실제 크기로 보기 (Shift+0)" : "화면 맞춤 (Shift+1 / ⌘0)"}>
          {zoomHud.percent}%
        </button>
        <button type="button" onClick={() => vpRef.current?.zoomBy(1.25)} title="확대 (⌘+)">+</button>
        {!zoomHud.isFit ? <button type="button" className="zoom-fit-btn" onClick={() => vpRef.current?.fit()} title="화면 맞춤 (Shift+1 / ⌘0)">맞춤</button> : null}
      </div>
    ) : null}
    {contextMenu && createPortal(<div role="menu" aria-label="영역 편집 메뉴" ref={menuRef} className="canvas-context-menu"
      style={{left:contextMenu.x,top:contextMenu.y}} onContextMenu={event => event.preventDefault()} onKeyDown={event => {
        if (event.key === "Tab") { setContextMenu(null); return; }
        if (!["ArrowDown","ArrowUp","Home","End"].includes(event.key)) return;
        event.preventDefault(); event.stopPropagation();
        const items = Array.from(menuRef.current.querySelectorAll('button:not(:disabled)'));
        const index = items.indexOf(document.activeElement);
        const next = event.key === "Home" ? 0 : event.key === "End" ? items.length-1 : (index + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
        items[next]?.focus();
      }}>
      <div className="canvas-context-heading">{contextMenu.region ? `R${regionId(contextMenu.region)}` : "캔버스"}{contextMenu.group ? ` · TG${tgId(contextMenu.group)}` : ""}</div>
      {contextMenu.guide && <button role="menuitem" onClick={() => menuAction(() => setGuidanceWithRightClickUndo(removeGuide(contextMenu.guide), `${guideLabel(contextMenu.guide)} 삭제`))}>이 가이드 삭제</button>}
      {contextMenu.group && <button role="menuitem" onClick={() => menuAction(() => chooseTg(tgId(contextMenu.group)))}>이 TG 선택</button>}
      {contextMenu.region && <button role="menuitem" onClick={() => menuAction(() => chooseRegion(contextMenu.region))}>이 처리 영역 선택</button>}
      {contextMenu.group && <button role="menuitem" onClick={() => menuAction(() => disableTg(tgId(contextMenu.group)))}>이 TG 제외</button>}
      <button role="menuitem" disabled={!automaticRegion} title="이 처리 영역 제외" onClick={() => menuAction(() => suppressRegion(contextMenu.region))}>이 처리 영역 제외</button>
      <button role="menuitem" onClick={() => menuAction(() => vpRef.current.fit())}>화면 맞춤</button>
    </div>, document.body)}
  </>;
});

export default EditorCanvas;
