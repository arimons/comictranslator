import { BOUNDARY_BASED, TEXT_BASED, isPreserveOriginal, regionProcessingBasis, usesEdgeBarrier } from "./regionTypes.js";
export { BOUNDARY_BASED, TEXT_BASED, regionProcessingBasis, regionTypeLabel } from "./regionTypes.js";
import { isAiTranslatedFinal } from "./ocrStatus.js";

// 글자 입히기 글자 크기 프리셋(프로젝트 설정). 서버 pipeline/source_font_size.py의 FONT_SCALE_PRESETS와 같은 id를 쓴다.
export const FONT_SCALE_PRESETS = [
  { id: "compact", label: "작게", scale: 0.9, note: "원본 글자 크기의 0.9배. 말풍선 여백이 넉넉합니다." },
  { id: "commercial", label: "상용본 느낌", scale: 1.1, note: "원본 글자 크기의 1.1배. 여백이 원본과 비슷합니다." },
  { id: "mobile", label: "모바일 최적화", scale: 1.3, note: "원본 글자 크기의 1.3배. 작은 화면에서 읽기 편합니다." },
  { id: "fill", label: "말풍선 채우기", note: "예전 방식. 말풍선에 들어가는 가장 큰 크기로 그립니다." },
];
export const DEFAULT_FONT_SCALE_PRESET = "commercial";

// 프로젝트 폰트 세트 프리셋. 서버 pipeline/font_sets.py의 FONT_SETS와 같은 id를 쓴다.
export const FONT_SET_PRESETS = [
  { id: "editorial_light", label: "정발 얇은 톤", note: "에스코어 3 Light → 4 Regular → 5 Medium · 공식 정발 만화 굵기" },
  { id: "editorial_regular", label: "진한 고딕 톤", note: "에스코어 4 Regular → 5 Medium → 6 Bold · 액션·굵은 대사 톤" },
  { id: "legacy_freesentation", label: "기존 Freesentation", note: "Freesentation 5 Medium → 7 Bold → Pretendard Black · 이전 기본 세트" },
  { id: "editorial_kopub", label: "정발 KoPub 톤 (기본)", note: "KoPub돋움 Light(B는 Medium) → Bold, Shout 모바일 POP, 내레이션·Serif KoPub바탕 · 자간이 좁은 정발 톤" },
];
export const DEFAULT_FONT_SET = "editorial_kopub";

export const TOOL_LABELS = [
  ["select", "선택"],
  ["hand", "화면 이동"],
  ["tg-delete", "선택한 TG/R 제외"],
  ["tg-split", "TG 분할"],
  ["wall", "Edge 장벽"],
  ["bubble", "경계 기반 시작점"],
  ["region-split", "영역 분할"],
  ["ubox", "텍스트 기반 영역"],
  ["mask", "지우기 보정"],
  ["dots", "주변 채우기"],
];

// 단축키는 keymap.js가 단일 정의다.
export const TOOL_ICONS = {
  select: "⌖",
  hand: "✋",
  "tg-delete": "T×",
  "tg-split": "T/",
  wall: "▱",
  "region-split": "╱",
  ubox: "□",
  bubble: "●",
  mask: "✎",
  dots: "▦",
};

export const OVERLAY_HANDLE_NAMES = ["nw", "n", "ne", "e", "se", "s", "sw", "w"];
export const OVERLAY_MIN_RECT_SIZE = 12;
export const HIDDEN_BOX_COLOR = "#9ca3af";

// 글자 입히기에서 삭제한 박스: 렌더가 번역문을 그리지 않고 그 자리를 원본으로 되돌린다(render_text_overlay.py).
// 글만 지운 박스(빈 text_override)는 빈칸으로 두는 것이라 삭제와 다르다.
export function isOverlayItemHidden(override) {
  return override?.restore_original === true;
}
export const OVERLAY_REGION_COLORS = {
  [BOUNDARY_BASED]: "#1d4ed8",
  edge_barrier: "#22c55e",
  [TEXT_BASED]: "#eab308",
  preserve_original: "#7c3aed",
};

export const WORKFLOW_TABS = [
  ["guidance", "영역 분석", "1"],
  ["overlay", "글자 입히기", "2"],
  ["export", "내보내기", "3"],
];

export const FONT_STYLES = [
  ["normal", "N", "Normal", "가"],
  ["bold", "B", "Bold", "가"],
  ["impact", "S", "Shout", "가"],
  ["gungseo", "G", "궁서", "가"],
  ["memory_serif", "R", "Round", "가"],
  ["serif_bold", "M", "Serif", "가"],
  ["handwritten", "H", "Hand", "가"],
  ["serif_emphasis", "E", "EFX", "가"],
  ["etc", "T", "Etc", "가"],
];
export const FONT_STYLE_IDS = FONT_STYLES.map(([id]) => id);
export const ETC_DEFAULT_FONT_NAME = "Cafe24Dongdong";

// 서버 오류 응답 본문을 화면에 보일 문장으로 바꾼다. FastAPI는 {"detail": "..."}로 보낸다.
export function serverErrorMessage(text, status) {
  let detail = "";
  try { detail = JSON.parse(text)?.detail ?? ""; } catch { /* JSON이 아니면 본문을 그대로 본다 */ }
  if (Array.isArray(detail)) detail = detail.map((item) => item?.msg).filter(Boolean).join(", ");
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  const plain = String(text || "").trim();
  if (!plain || plain.startsWith("<") || plain.startsWith("{") || plain === "Internal Server Error") return `서버 오류 (HTTP ${status})`;
  return plain;
}

// fetch 자체가 실패하면(서버 꺼짐·연결 끊김) 브라우저 문구가 영어라 한국어로 바꾼다.
function request(path, options) {
  return fetch(path, options).catch((err) => {
    if (err?.name === "AbortError") throw err;
    throw Object.assign(new Error("서버에 연결하지 못했습니다. 서버가 켜져 있는지, 네트워크가 연결됐는지 확인하세요."), { cause: err });
  });
}

export function api(path, options = {}) {
  const headers = options.body instanceof FormData ? {} : { "Content-Type": "application/json" };
  return request(path, { ...options, headers: { ...headers, ...(options.headers || {}) } }).then(async (res) => {
    if (!res.ok) {
      // 404(없는 프로젝트 등)를 구분할 수 있게 상태 코드를 붙인다
      throw Object.assign(new Error(serverErrorMessage(await res.text(), res.status)), { status: res.status });
    }
    return res.json();
  });
}

export async function apiStream(path, options, onEvent) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  const res = await request(path, { ...options, headers });
  if (!res.ok || !res.body) {
    throw Object.assign(new Error(serverErrorMessage(await res.text(), res.status)), { status: res.status });
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finished = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        finished = true;
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (!line.trim()) continue;
        onEvent(JSON.parse(line));
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) onEvent(JSON.parse(buffer));
  } finally {
    // onEvent가 throw해 중간에 빠져나오면 스트림 연결을 닫는다.
    if (!finished) reader.cancel().catch(() => {});
  }
}

// 세션별 OCR 설정(추가 프롬프트, 모델)을 localStorage에 보관한다. 접근 불가 환경에서는 조용히 무시한다.
function sessionSettingsKey(sessionId) {
  return `comic-translator.session-settings.${sessionId}`;
}

export function readSessionSettings(sessionId) {
  if (!sessionId) return {};
  try {
    const parsed = JSON.parse(window.localStorage.getItem(sessionSettingsKey(sessionId)) || "{}");
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

export function writeSessionSettings(sessionId, patch) {
  if (!sessionId) return;
  try {
    const next = { ...readSessionSettings(sessionId), ...patch };
    window.localStorage.setItem(sessionSettingsKey(sessionId), JSON.stringify(next));
  } catch {
    // 저장 실패는 무시
  }
}

// 새 프로젝트의 AI 경로 기본값: 마지막으로 고른 모델 id
const LAST_OCR_MODEL_KEY = "comic-translator-last-ocr-model";
export function readLastOcrModel() {
  try { return window.localStorage.getItem(LAST_OCR_MODEL_KEY) || ""; } catch { return ""; }
}
export function writeLastOcrModel(value) {
  try { window.localStorage.setItem(LAST_OCR_MODEL_KEY, value || ""); } catch { /* 저장 실패는 무시 */ }
}

export function removeSessionSettings(sessionId) {
  if (!sessionId) return;
  try {
    window.localStorage.removeItem(sessionSettingsKey(sessionId));
  } catch {
    // 삭제 실패는 무시
  }
}

export function rectOf(group) {
  return group?.tight_rect || group?.fallback_rect || group?.bounding_rect || [0, 0, 0, 0];
}

export function tgId(group) {
  return Number(group?.text_group_id ?? group?.cluster_id ?? -1);
}

export function imageGroups(image) {
  if (image?.processing_excluded) return [];
  return image?.has_effective_text_groups ? (image?.effective_text_groups || []) : (image?.text_groups || []);
}

export function defaultGuidance(image) {
  return {
    disabled_tg_ids: image?.guidance?.disabled_tg_ids || [],
    tg_splits: image?.guidance?.tg_splits || [],
    virtual_walls: image?.guidance?.virtual_walls || [],
    split_guides: image?.guidance?.split_guides || [],
    manual_regions: image?.guidance?.manual_regions || [],
    manual_seed_points: image?.guidance?.manual_seed_points || [],
    suppressed_regions: image?.guidance?.suppressed_regions || [],
    inpaint_engine_overrides: image?.guidance?.inpaint_engine_overrides || [],
    custom_masks: image?.guidance?.custom_masks || [],
    split_merges: image?.guidance?.split_merges || [],
  };
}

// 글자 입히기 수동값은 R 번호가 아니라 영역 참조(region_ref, 예 "tg:3", 세그먼트는 "tg:3#2")로 저장·편집한다.
// 서버가 현재 영역 기준으로 재조정한 overlay_guidance_v1.regions_by_ref를 받는다. 서버가 구버전이면 번호 키를 그대로 쓴다.
export function defaultOverlayGuidance(image) {
  const byRef = image?.overlay_guidance_v1?.regions_by_ref;
  return {
    regions: byRef && typeof byRef === "object" ? cloneJson(byRef) : image?.overlay_guidance?.regions || {},
    eraser_rects: image?.overlay_guidance?.eraser_rects || [],
  };
}

// 서버에 보내는 수동값에는 영역 참조 키 방식 표시를 단다. 빈 regions로 replace해도 구 번들 요청과 구별하기 위함이다.
export function overlayGuidancePayload(guidance) {
  return guidance ? { ...guidance, key_scheme: "region_ref_v1" } : guidance;
}

// 자유 텍스트 박스: 번역·영역과 무관하게 글자 입히기에서 직접 그린 박스. 수동값 키가 "free:1"처럼 시작한다.
// 서버(region_refs.py)는 영역을 다시 분석해도 이 키를 옮기거나 보관하지 않고, 렌더는 safe_text_rect에 text_override를 그린다.
export const FREE_BOX_PREFIX = "free:";
export const FREE_BOX_COLOR = "#db2777";

export function isFreeBoxKey(key) {
  return String(key ?? "").startsWith(FREE_BOX_PREFIX);
}

export function nextFreeBoxKey(overlayGuidance) {
  const used = Object.keys(overlayGuidance?.regions || {})
    .filter(isFreeBoxKey)
    .map((key) => Number(key.slice(FREE_BOX_PREFIX.length)))
    .filter(Number.isFinite);
  return `${FREE_BOX_PREFIX}${used.length ? Math.max(...used) + 1 : 1}`;
}

export function overlayRefKey(ref, segment = null) {
  if (!ref) return null;
  return segment != null && Number.isFinite(Number(segment)) ? `${ref}#${Number(segment)}` : String(ref);
}

export function cloneJson(value) {
  return JSON.parse(JSON.stringify(value || {}));
}

export function regionId(region) {
  return Number(region?.region_id ?? -1);
}

export function overlayItemKey(item) {
  if (item?.overlay_key != null) return String(item.overlay_key);
  return String(regionId(item));
}

export function overlayItemLabel(item) {
  if (item?.free_box) return `T${String(item.overlay_key).slice(FREE_BOX_PREFIX.length)}`;
  const rid = Number(item?.region_id ?? -1);
  // display_segment는 지금 영역 안에서의 조각 순번이다(조각이 하나뿐이면 null).
  // 번역 당시 조각 번호(source_segment_index)는 영역을 나눈 뒤에는 맞지 않아 "R7-2"처럼 보였다.
  const segment = item && "display_segment" in item ? item.display_segment : item?.source_segment_index;
  return segment ? `R${rid}-${segment}` : `R${rid}`;
}

export function guidanceEdgeNotices(report) {
  const boxes = report?.manual_guidance?.edge_boxes || [];
  return boxes
    .filter((item) => item && (!item.ok || item.used_box_fallback))
    .map((item) => {
      const reason = String(item.reason || "unknown");
      const reasonText = {
        no_target_group: "겹치는 TG가 없어",
        edge_barrier_no_safe_mask: "안전한 flood mask를 만들지 못해",
        edge_barrier_auto_no_safe_mask: "안전한 flood mask를 만들지 못해",
        empty_edge_box: "edge box 크기가 비어 있어",
        empty_edge_region: "edge box 안 region이 비어 있어",
      }[reason] || `${reason} 때문에`;
      return {
        key: `${item.box_id || "edge"}-${item.box_index || 0}-${reason}`,
        title: `Edge ${item.box_index || ""}`.trim(),
        message: item.used_box_fallback
          ? `${reasonText} rescue에 실패했습니다. 지정한 box를 region으로 적용했습니다.`
          : `${reasonText} region을 만들지 못했습니다.`,
        detail: `rect ${JSON.stringify(item.rect || [])} · TG ${(item.anchor_ids || []).join(",") || "-"}`,
      };
    });
}

export function imageRegions(image) {
  if (image?.processing_excluded) return [];
  return image?.regions?.regions || [];
}

export function rectFromClusterDetails(cluster) {
  const rects = [];
  (cluster?.matched_cluster_details || []).forEach((detail) => {
    const rect = detail?.bounding_rect;
    if (Array.isArray(rect) && rect.length >= 4) rects.push(rect.slice(0, 4).map(Number));
  });
  if (!rects.length) return null;
  const x1 = Math.min(...rects.map((rect) => rect[0]));
  const y1 = Math.min(...rects.map((rect) => rect[1]));
  const x2 = Math.max(...rects.map((rect) => rect[0] + rect[2]));
  const y2 = Math.max(...rects.map((rect) => rect[1] + rect[3]));
  return [x1, y1, Math.max(1, x2 - x1), Math.max(1, y2 - y1)];
}

export function segmentRenderRect(cluster, siblings, baseRegion) {
  if (!cluster || cluster?.source_segment_index == null || !baseRegion) return null;
  const safeRect = baseRegion.safe_text_rect || baseRegion.bubble_rect || baseRegion.unboxed_rect || baseRegion.source_rect;
  if (!Array.isArray(safeRect) || safeRect.length < 4) return null;
  const detailItems = siblings
    .map((item) => ({ cluster: item, rect: rectFromClusterDetails(item) }))
    .filter((item) => item.rect && item.cluster?.source_segment_index != null);
  if (detailItems.length < 2) return null;
  const currentIndex = detailItems.findIndex((item) => Number(item.cluster.source_segment_index) === Number(cluster.source_segment_index));
  if (currentIndex < 0) return null;

  const [sx, sy, sw, sh] = safeRect.slice(0, 4).map(Number);
  const center = (item, axis) => {
    const [x, y, w, h] = item.rect;
    return axis === "x" ? x + w / 2 : y + h / 2;
  };
  const xSpread = Math.max(...detailItems.map((item) => center(item, "x"))) - Math.min(...detailItems.map((item) => center(item, "x")));
  const ySpread = Math.max(...detailItems.map((item) => center(item, "y"))) - Math.min(...detailItems.map((item) => center(item, "y")));
  const axis = xSpread >= ySpread ? "x" : "y";
  const ordered = [...detailItems].sort((a, b) => center(a, axis) - center(b, axis));
  const index = ordered.findIndex((item) => Number(item.cluster.source_segment_index) === Number(cluster.source_segment_index));
  const current = center(ordered[index], axis);
  const previous = index > 0 ? center(ordered[index - 1], axis) : null;
  const next = index + 1 < ordered.length ? center(ordered[index + 1], axis) : null;
  const clampValue = (value, min, max) => Math.min(max, Math.max(min, value));
  const centeredSpan = (centerValue, rawStart, rawEnd, minSize, maxSize, boundStart, boundEnd) => {
    const rawSize = rawEnd - rawStart;
    if (rawSize < minSize) return null;
    const size = Math.max(minSize, Math.min(rawSize, maxSize, boundEnd - boundStart));
    const start = clampValue(Math.round(centerValue - size / 2), boundStart, boundEnd - size);
    return [start, start + size];
  };

  if (axis === "x") {
    const left = clampValue(previous == null ? sx : Math.round((previous + current) / 2), sx, sx + sw);
    const right = clampValue(next == null ? sx + sw : Math.round((current + next) / 2), sx, sx + sw);
    const [_rx, ry, rw, rh] = ordered[index].rect;
    const minW = Math.max(32, Math.round(sw * 0.18));
    const maxW = Math.max(minW, Math.round(Math.max(rw * 4.2, sw * 0.34)));
    const xSpan = centeredSpan(current, left, right, minW, maxW, sx, sx + sw);
    if (!xSpan) return null;
    const padY = Math.max(30, Math.round(rh * 0.16));
    let top = clampValue(ry - padY, sy, sy + sh);
    let bottom = clampValue(ry + rh + padY, sy, sy + sh);
    const minH = Math.max(40, Math.round(sh * 0.28));
    const maxH = Math.max(minH, Math.round(Math.max(rh * 1.65, sh * 0.72)));
    const ySpan = centeredSpan(ry + rh / 2, top, bottom, minH, maxH, sy, sy + sh);
    if (!ySpan) return null;
    return [xSpan[0], ySpan[0], xSpan[1] - xSpan[0], ySpan[1] - ySpan[0]];
  }

  const top = clampValue(previous == null ? sy : Math.round((previous + current) / 2), sy, sy + sh);
  const bottom = clampValue(next == null ? sy + sh : Math.round((current + next) / 2), sy, sy + sh);
  const [rx, _ry, rw, rh] = ordered[index].rect;
  const minH = Math.max(32, Math.round(sh * 0.18));
  const maxH = Math.max(minH, Math.round(Math.max(rh * 4.2, sh * 0.34)));
  const ySpan = centeredSpan(current, top, bottom, minH, maxH, sy, sy + sh);
  if (!ySpan) return null;
  const padX = Math.max(24, Math.round(rw * 0.22));
  let left = clampValue(rx - padX, sx, sx + sw);
  let right = clampValue(rx + rw + padX, sx, sx + sw);
  const minW = Math.max(40, Math.round(sw * 0.28));
  const maxW = Math.max(minW, Math.round(Math.max(rw * 1.65, sw * 0.72)));
  const xSpan = centeredSpan(rx + rw / 2, left, right, minW, maxW, sx, sx + sw);
  if (!xSpan) return null;
  return [xSpan[0], ySpan[0], xSpan[1] - xSpan[0], ySpan[1] - ySpan[0]];
}

export function overlayControlItems(image, overlayGuidanceOverride = null) {
  // AI 통번역 이미지가 최종 출력인 페이지에는 기존 분석·번역의 글자 박스를 얹지 않는다.
  if (image?.processing_excluded || isAiTranslatedFinal(image)) return [];
  const layoutRegions = image?.overlay_layout?.regions;
  const guidanceRegions = (overlayGuidanceOverride || defaultOverlayGuidance(image))?.regions || {};
  const baseRegions = imageRegions(image);
  // 번호가 아니라 영역 참조로 현재 영역을 찾는다. 번역 번호와 현재 R 번호는 서로 다른 번호 공간이다.
  const byRef = new Map(baseRegions.filter((region) => region?.region_ref).map((region) => [region.region_ref, region]));
  const clusters = integratedClusters(image);
  const clusterRef = (cluster) => cluster?.resolved_region_ref || null;
  const segmentedClusters = clusters
    .filter((cluster) => cluster?.source_region_id != null && cluster?.source_segment_index != null && clusterRef(cluster));
  // 레이아웃 키("5", "5:2")는 같은 integrated의 번역 번호다. 같은 파일 안에서 번역 조각을 찾는 데만 쓴다.
  const bySegmentKey = new Map(segmentedClusters.map((cluster) => [`${Number(cluster.source_region_id)}:${Number(cluster.source_segment_index)}`, cluster]));
  const refByNumber = new Map();
  clusters.forEach((cluster) => {
    if (cluster?.source_region_id != null && clusterRef(cluster) && !refByNumber.has(Number(cluster.source_region_id))) {
      refByNumber.set(Number(cluster.source_region_id), clusterRef(cluster));
    }
  });
  const siblingsByRef = new Map();
  segmentedClusters.forEach((cluster) => {
    const ref = clusterRef(cluster);
    siblingsByRef.set(ref, [...(siblingsByRef.get(ref) || []), cluster]);
  });
  const segmentedRefs = new Set(segmentedClusters.map(clusterRef));
  const layoutRef = (key, layout) => (
    layout?.region_ref
    || refByNumber.get(Number(String(key).split(":")[0]))
    || null
  );
  const layoutMergedRefs = new Set();
  const layoutSegmentRefs = new Set();
  if (layoutRegions && typeof layoutRegions === "object") {
    Object.entries(layoutRegions).forEach(([key, layout]) => {
      const ref = layoutRef(key, layout);
      if (ref) (String(key).includes(":") ? layoutSegmentRefs : layoutMergedRefs).add(ref);
    });
  }
  const items = [];
  const seen = new Set();

  function segmentModeForRef(ref) {
    const value = guidanceRegions?.[String(ref)]?.segment_mode;
    return value === "merge" || value === "split" ? value : "auto";
  }

  function pushItem(key, layout, cluster = null, baseRegion = null) {
    const rawKey = String(key);
    const segmentCluster = cluster || bySegmentKey.get(rawKey) || null;
    // 번역 조각은 그 조각이 실제로 붙은 현재 영역(resolved_region_ref)을 먼저 쓴다. 번역 번호로 찾는 layoutRef는
    // 영역을 나눈 뒤 다른 영역을 가리킬 수 있다(사망플래그 2권 22p: 옛 R5의 2번 조각 「칫」이 지금 R7인데 R5에도 생김).
    const ref = baseRegion?.region_ref
      || (layout ? layoutRef(rawKey, layout) : null)
      || clusterRef(segmentCluster)
      || layoutRef(rawKey, layout);
    if (!ref) return;
    const segment = layout?.source_segment_index ?? segmentCluster?.source_segment_index ?? null;
    const overlayKey = overlayRefKey(ref, segment);
    if (seen.has(overlayKey)) return;
    const base = baseRegion || byRef.get(ref) || {};
    const segmentRect = segmentRenderRect(segmentCluster, siblingsByRef.get(ref) || [], base);
    const layoutRect = layout?.bbox;
    const isManualLayoutRect = layout?.bbox_source === "manual_overlay_safe_text_rect";
    const rect = (
      (isManualLayoutRect ? layoutRect : null)
      || segmentRect
      || layoutRect
      || segmentCluster?.safe_text_rect
      || segmentCluster?.union_bbox
      || segmentCluster?.bounding_rect
      || base.safe_text_rect
      || base.bubble_rect
      || base.unboxed_rect
      || base.source_rect
      || null
    );
    seen.add(overlayKey);
    const outlineRect = base.unboxed_rect || base.bubble_rect || base.source_rect || rect;
    items.push({
      ...base,
      overlay_key: overlayKey,
      overlay_base_key: ref,
      overlay_legacy_key: layout || segmentCluster ? rawKey : null,
      // 화면에 보이는 R 번호는 현재 영역 번호다.
      region_id: base.region_id ?? layout?.region_id ?? null,
      source_segment_index: segment,
      sentence_id: layout?.sentence_id ?? segmentCluster?.sentence_id ?? null,
      matched_cluster: layout?.matched_cluster || segmentCluster?.matched_cluster || base.anchor_ids || [],
      safe_text_rect: rect,
      align_reference_rect: base.bubble_rect || base.unboxed_rect || base.source_rect || rect,
      region_outline_rect: outlineRect,
      bubble_rect: rect || base.bubble_rect,
      source_rect: rect || base.source_rect,
      overlay_layout: layout || {
        text_source: segmentCluster?.text_translated || segmentCluster?.text || segmentCluster?.ocr_text || "",
        text_layout: segmentCluster?.text_translated || segmentCluster?.text || segmentCluster?.ocr_text || "",
        bbox: rect,
      },
    });
  }

  if (layoutRegions && typeof layoutRegions === "object" && Object.keys(layoutRegions).length) {
    Object.entries(layoutRegions).forEach(([key, layout]) => {
      const ref = layoutRef(key, layout);
      if (isFreeBoxKey(ref)) return;
      // 번역 조각이 여럿이어도 렌더러가 한 상자로 합쳐 그렸으면 그 상자를 보인다(전생 엘프 1권 10p R9:
      // 글은 그려졌는데 편집 상자가 없었다). 나누기를 골랐거나 조각별로 그려진 영역만 합친 상자를 뺀다.
      if (!String(key).includes(":") && ref && segmentedRefs.has(ref)
        && (segmentModeForRef(ref) === "split" || layoutSegmentRefs.has(ref))) return;
      pushItem(key, layout, bySegmentKey.get(String(key)) || null);
    });
  }

  segmentedClusters.forEach((cluster) => {
    const ref = clusterRef(cluster);
    const mode = segmentModeForRef(ref);
    if (mode === "merge") return;
    if (mode === "auto" && layoutMergedRefs.has(ref)) return;
    pushItem(`${Number(cluster.source_region_id)}:${Number(cluster.source_segment_index)}`, null, cluster);
  });

  const shownRefs = new Set(items.map((item) => item.overlay_base_key));
  baseRegions.forEach((region) => {
    if (region?.region_ref && !shownRefs.has(region.region_ref)) pushItem(String(regionId(region)), null, null, region);
  });

  // 자유 텍스트 박스: 수동값에 있는 것만 보인다(지우면 키가 사라진다). 위치는 수동값 사각형이다.
  const freeLayouts = new Map(Object.values(layoutRegions && typeof layoutRegions === "object" ? layoutRegions : {})
    .filter((layout) => isFreeBoxKey(layout?.region_ref))
    .map((layout) => [String(layout.region_ref), layout]));
  Object.entries(guidanceRegions).forEach(([key, value]) => {
    if (!isFreeBoxKey(key) || seen.has(key)) return;
    const rect = value?.safe_text_rect;
    if (!Array.isArray(rect) || rect.length < 4) return;
    const layout = freeLayouts.get(key) || null;
    items.push({
      overlay_key: key,
      overlay_base_key: key,
      overlay_legacy_key: null,
      free_box: true,
      region_ref: key,
      region_id: null,
      source_segment_index: null,
      sentence_id: null,
      matched_cluster: [],
      anchor_ids: [],
      safe_text_rect: rect,
      align_reference_rect: rect,
      region_outline_rect: rect,
      bubble_rect: rect,
      source_rect: rect,
      overlay_layout: layout || { text_source: "", text_layout: "", bbox: rect },
    });
    seen.add(key);
  });

  // 라벨용 조각 순번: 지금 같은 영역에 조각이 둘 이상일 때만 1, 2, …를 붙인다.
  const itemsByRegion = new Map();
  items.forEach((item) => {
    if (item.free_box) return;
    const key = String(item.region_id);
    itemsByRegion.set(key, [...(itemsByRegion.get(key) || []), item]);
  });
  itemsByRegion.forEach((group) => {
    const ordered = [...group].sort((a, b) => Number(a.source_segment_index || 0) - Number(b.source_segment_index || 0));
    ordered.forEach((item, index) => { item.display_segment = ordered.length > 1 ? index + 1 : null; });
  });
  return items.sort((a, b) => {
    // 자유 텍스트 박스는 영역 뒤에 만든 순서대로 둔다.
    if (a.free_box || b.free_box) {
      if (!a.free_box) return -1;
      if (!b.free_box) return 1;
      return Number(String(a.overlay_key).slice(FREE_BOX_PREFIX.length)) - Number(String(b.overlay_key).slice(FREE_BOX_PREFIX.length));
    }
    const ra = Number(a.region_id ?? 0);
    const rb = Number(b.region_id ?? 0);
    if (ra !== rb) return ra - rb;
    return Number(a.source_segment_index || 0) - Number(b.source_segment_index || 0);
  });
}

export function overlayRegionColor(region) {
  if (region?.free_box) return FREE_BOX_COLOR;
  if (isPreserveOriginal(region)) return OVERLAY_REGION_COLORS.preserve_original;
  const basis = regionProcessingBasis(region);
  return OVERLAY_REGION_COLORS[usesEdgeBarrier(region) ? "edge_barrier" : basis] || OVERLAY_REGION_COLORS[BOUNDARY_BASED];
}

export function rectsApproximatelyEqual(a, b, tolerance = 3) {
  if (!Array.isArray(a) || !Array.isArray(b) || a.length < 4 || b.length < 4) return false;
  return a.slice(0, 4).every((value, index) => Math.abs(Number(value) - Number(b[index])) <= tolerance);
}

// 영역 모드 AI 지우기 패치가 이 영역 것인지. 영역 참조가 같거나, 패치 대상 사각형이 영역과 절반 이상 겹치면 같은 영역으로 본다.
export function patchTargetsRegion(patch, region) {
  if (!patch || !region) return false;
  const ref = region.region_instance_ref || region.region_ref;
  if (patch.region_ref && ref && patch.region_ref === ref) return true;
  const target = patch.region_rect;
  if (!Array.isArray(target) || target.length < 4) return false;
  return [region.unboxed_rect, region.erase_rect, region.bubble_rect].some((rect) => {
    if (!Array.isArray(rect) || rect.length < 4) return false;
    const x1 = Math.max(target[0], rect[0]);
    const y1 = Math.max(target[1], rect[1]);
    const x2 = Math.min(target[0] + target[2], rect[0] + rect[2]);
    const y2 = Math.min(target[1] + target[3], rect[1] + rect[3]);
    return Math.max(0, x2 - x1) * Math.max(0, y2 - y1) / Math.max(1, target[2] * target[3]) >= 0.5;
  });
}

export function regionDisplayRect(region) {
  return region?.bubble_rect || region?.unboxed_rect || region?.source_rect || region?.safe_text_rect || null;
}

export function integratedClusters(image) {
  const data = image?.integrated;
  if (Array.isArray(data)) return data;
  if (data?.clusters && Array.isArray(data.clusters)) return data.clusters;
  return [];
}

export function canRenderOverlayImage(image) {
  // AI 통번역 이미지가 최종 출력이면 글자를 다시 입히지 않고 그 이미지를 그대로 쓴다.
  return Boolean(
    !isAiTranslatedFinal(image)
    && image?.has_integrated_json
    && !image?.integrated_skipped
    && !image?.integrated?.skipped
    && image?.ocr_status?.status !== "skipped"
  );
}

// 세션 목록은 요약(summary)만 담고, 선택한 페이지의 큰 JSON은 /api/session/{id}/page/{image}로 받는다.
export const PAGE_DETAIL_FIELDS = [
  "text_groups",
  "effective_text_groups",
  "regions",
  "guidance",
  "guidance_report",
  "overlay_guidance",
  "overlay_layout",
  "integrated",
];

export function imageSummaryOf(record) {
  if (!record) return record;
  const summary = { ...record };
  PAGE_DETAIL_FIELDS.forEach((key) => {
    delete summary[key];
  });
  summary.detail_loaded = false;
  return summary;
}

export function hasAnalysisResult(image) {
  if (Array.isArray(image?.regions?.regions)) return true;
  return Boolean(image?.has_analysis);
}

export function imageNeedsAnalysis(image) {
  return Boolean(image && !image.processing_excluded && !hasAnalysisResult(image));
}

export function regionCluster(image, region) {
  const clusters = integratedClusters(image);
  const ref = region?.overlay_base_key || region?.region_ref;
  if (ref) {
    // 영역 참조로 찾는다. 번역 번호와 현재 R 번호는 다르므로 번호로 찾지 않는다.
    const segment = region?.source_segment_index;
    if (segment != null) {
      const bySegment = clusters.find((cluster) => cluster.resolved_region_ref === ref && Number(cluster.source_segment_index) === Number(segment));
      if (bySegment) return bySegment;
    }
    const byRef = clusters.find((cluster) => cluster.resolved_region_ref === ref);
    if (byRef) return byRef;
  } else {
    // 영역 참조를 주지 않는 구버전 서버 응답: 예전 번호 기준
    const key = overlayItemKey(region);
    if (String(key).includes(":")) {
      const [ridText, segmentText] = String(key).split(":");
      const bySegment = clusters.find((cluster) => (
        Number(cluster.source_region_id) === Number(ridText) && Number(cluster.source_segment_index) === Number(segmentText)
      ));
      if (bySegment) return bySegment;
    }
    const rid = regionId(region);
    const byRegionId = clusters.find((cluster) => Number(cluster.source_region_id) === rid);
    if (byRegionId) return byRegionId;
  }
  const anchors = new Set((region?.anchor_ids || []).map((id) => Number(id)));
  if (!anchors.size) return null;
  return clusters.find((cluster) => (cluster.matched_cluster || []).some((id) => anchors.has(Number(id)))) || null;
}

export function regionSegmentSiblingCount(image, region) {
  const ref = region?.overlay_base_key || region?.region_ref;
  if (ref) {
    return integratedClusters(image).filter((cluster) => (
      cluster?.resolved_region_ref === ref && cluster?.source_segment_index != null
    )).length;
  }
  const rid = regionId(region);
  if (!Number.isFinite(rid)) return 0;
  return integratedClusters(image).filter((cluster) => (
    Number(cluster?.source_region_id) === rid
    && cluster?.source_segment_index != null
  )).length;
}

// 레이아웃 항목: 새 레이아웃은 overlay_ref_key로, 구형은 번역 번호 키로 찾는다.
export function overlayLayoutEntry(image, region) {
  const layouts = image?.overlay_layout?.regions;
  if (!layouts || typeof layouts !== "object") return null;
  const key = overlayItemKey(region);
  const byRefKey = Object.values(layouts).find((layout) => layout?.overlay_ref_key === key);
  if (byRefKey) return byRefKey;
  const legacyKey = region?.overlay_legacy_key;
  return legacyKey != null ? layouts[legacyKey] || null : (region?.overlay_base_key ? null : layouts[key] || null);
}

export function baseRegionText(image, region) {
  const layoutText = overlayLayoutEntry(image, region)?.text_layout;
  if (typeof layoutText === "string" && layoutText.trim()) return layoutText.trim();
  const sourceText = region?.overlay_layout?.text_source;
  if (typeof sourceText === "string" && sourceText.trim()) return sourceText.trim();
  const cluster = regionCluster(image, region);
  return (cluster?.text_translated || cluster?.text || cluster?.ocr_text || "").trim();
}

// KoPub 세트는 자동 내레이션을 Round가 아니라 Serif로 그린다(서버 font_sets.py의 auto_styles와 같은 기준).
export function inferredRegionFontStyle(image, region, fontSet = "") {
  const cluster = regionCluster(image, region);
  const hint = cluster?.render_hint_final || cluster?.render_hint || cluster?.render_hint_raw || "";
  if (hint === "sfx" || hint === "efx") return "serif_emphasis";
  if (hint === "semibold") return "bold";
  if (hint === "serif_bold") return "serif_bold";
  if (hint === "memory_serif" && fontSet === "editorial_kopub") return "serif_bold";
  return FONT_STYLE_IDS.includes(hint) ? hint : "normal";
}

// 원본이 중간 굵기 고딕이면 자동 글꼴이 "Normal에 B를 켠 것"이다(서버 resolve_overlay_font와 같은 기준).
export function inferredRegionBold(image, region) {
  const cluster = regionCluster(image, region);
  return (cluster?.render_hint_final || cluster?.render_hint || "") === "medium";
}

// 박스의 B가 켜져 있는지. 글꼴을 직접 고르지 않았고 B도 만지지 않았으면 자동값을 따른다.
export function regionBoldOn(override, autoBold) {
  return override?.font_bold ?? Boolean(autoBold && !override?.font_style);
}

// B를 next로 바꿀 때 저장할 값. 자동값과 같으면 비운다.
export function boldPatch(override, autoBold, next) {
  return { font_bold: next === Boolean(autoBold && !override?.font_style) ? null : next };
}

export function inferredRegionWritingMode(image, region) {
  const cluster = regionCluster(image, region);
  const orientation = String(cluster?.orientation || region?.orientation || "").toLowerCase();
  if (orientation === "horizontal") return "horizontal";
  if (orientation === "vertical") return "vertical";
  return "";
}

// 쓰기 방향은 가로/세로 둘 중 하나로만 보여 준다. 저장된 값이 없으면 렌더가 정해 layout에 적은 방향(writing_mode)을 쓴다.
export function overlayWritingModeChoice(override, layoutEntry = null) {
  if (override?.force_horizontal) return "horizontal";
  if (override?.force_vertical) return "vertical";
  return layoutEntry?.writing_mode === "vertical" ? "vertical" : "horizontal";
}

// 해상도 정규화(2026-12-06): 글자 크기·외곽선은 px로 저장하고, 화면에서는 세로 1920px 페이지 기준 값(pt)으로 보여 주고 받는다.
// 그래서 해상도가 다른 권에서도 같은 숫자가 같은 크기로 보인다(렌더러 REFERENCE_PAGE_HEIGHT와 같은 기준).
export const REFERENCE_PAGE_HEIGHT = 1920;

export function pageScale(image) {
  const height = Number(image?.height);
  return Number.isFinite(height) && height > 0 ? height / REFERENCE_PAGE_HEIGHT : 1;
}

// 표시값은 그 px가 되는 가장 작은 pt다. 저해상도에서는 여러 pt가 같은 px가 되는데(예: 3권 37·38pt → 21px),
// 입력한 값과 다시 보이는 값이 엇갈리지 않게 한 값으로 정한다.
export function pxToPt(px, image) {
  const value = Number(px);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.max(1, Math.ceil((value - 0.5) / pageScale(image) - 1e-9));
}

export function ptToPx(pt, image) {
  const value = Number(pt);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.max(1, Math.round(value * pageScale(image)));
}

// 외곽선 두께: 0은 0으로 둔다(외곽선 없음). 가장자리 안티앨리어싱으로 해상도와 상관없이 약 1px가 덜 굵어 보이므로
// 1px는 고정하고 그 위만 비율로 바꾼다: px = 배율 × (pt − 1) + 1 (렌더러 scaled_stroke_px와 같은 식).
export function strokePxToPt(px, image) {
  const value = Number(px);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.max(1, Math.ceil((value - 1.5) / pageScale(image) + 1 - 1e-9));
}

export function strokePtToPx(pt, image) {
  const value = Number(pt);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.max(1, Math.round(pageScale(image) * (value - 1) + 1));
}

// pt로 deltaPt만큼 키우거나 줄인 px. 저해상도에서 반올림 때문에 그대로면 1px이라도 움직인다.
export function stepFontPx(px, deltaPt, image) {
  const current = Number(px) || 0;
  let next = ptToPx(Math.max(1, pxToPt(current, image) + deltaPt), image);
  if (deltaPt > 0 && next <= current) next = current + 1;
  if (deltaPt < 0 && next >= current) next = Math.max(1, current - 1);
  return next;
}

// 입력한 pt를 지금 값에서 그 방향으로 실제로 움직이는 px로 바꾼다. 저해상도에서는 이웃한 pt가 같은 px가 되어
// (3권: 외곽선 2·3pt → 2px) 그대로 두면 +/− 나 숫자 입력이 같은 값에 잠긴다. 그럴 때는 1px 움직인다.
function inputPx(currentPx, targetPt, toPx, toPt, minPx) {
  const current = Number(currentPx) || 0;
  const target = Number(targetPt);
  if (!Number.isFinite(target)) return current;
  if (target <= 0) return minPx;
  const currentPt = current > 0 ? toPt(current) : 0;
  let next = toPx(target);
  if (target > currentPt && next <= current) next = current + 1;
  if (target < currentPt && next >= current) next = Math.max(minPx, current - 1);
  return next;
}

export function fontInputPx(currentPx, targetPt, image) {
  return inputPx(currentPx, targetPt, (pt) => ptToPx(pt, image), (px) => pxToPt(px, image), 1);
}

export function strokeInputPx(currentPx, targetPt, image) {
  return inputPx(currentPx, targetPt, (pt) => strokePtToPx(pt, image), (px) => strokePxToPt(px, image), 0);
}

// 원문 글자 크기 대비 배율 표시("원문 ×1.1"). 렌더가 layout에 적은 source_glyph_px를 쓴다.
export function sourceRatioText(px, layoutEntry) {
  const glyph = Number(layoutEntry?.source_glyph_px);
  const value = Number(px);
  if (!(glyph > 0) || !(value > 0)) return "";
  return `원문 ×${(Math.round((value / glyph) * 100) / 100).toFixed(2).replace(/0$/, "")}`;
}

export function overlayItemFontSize(item) {
  const raw = item?.overlay_layout?.font_size;
  const parsed = Number(raw);
  return Number.isFinite(parsed) && parsed > 0 ? Math.round(parsed) : 0;
}

export function overlayRegionValue(overlayGuidance, rid) {
  return overlayGuidance?.regions?.[String(rid)] || {};
}

export function overlayRegionBaseKey(region) {
  if (region?.overlay_base_key) return String(region.overlay_base_key);
  const rid = regionId(region);
  return Number.isFinite(rid) && rid >= 0 ? String(rid) : overlayItemKey(region).split(":")[0];
}

export function overlayEraserRects(overlayGuidance) {
  return Array.isArray(overlayGuidance?.eraser_rects) ? overlayGuidance.eraser_rects : [];
}

// ── 첫 편집 때 자동 배치 고정 ─────────────────────────────────────────────
// 글자 크기·줄바꿈 자동 계산은 처음 배치 때 한 번만 한다. 영역을 처음 고치는 순간(글·스타일·정렬·외곽선·박스 등)
// 그때 렌더가 정한 글자 크기와 줄을 수동값(font_size, text_override)으로 함께 저장해, 이후 렌더가 다시 고르지 않게 한다.
// 글자색·외곽선색만 바꾸는 것은 배치와 무관하므로 고정하지 않는다.
const AUTO_LAYOUT_PIN_EXEMPT_KEYS = new Set(["font_color", "stroke_color"]);
const WRITING_MODE_KEYS = ["force_vertical", "force_horizontal"];

function overrideValueEqual(a, b) {
  const norm = (value) => (value === undefined || value === null || value === "" || value === false ? null : value);
  return JSON.stringify(norm(a)) === JSON.stringify(norm(b));
}

function changedOverrideKeys(before, after) {
  const keys = new Set([...Object.keys(before || {}), ...Object.keys(after || {})]);
  return [...keys].filter((key) => !key.startsWith("_") && !overrideValueEqual(before?.[key], after?.[key]));
}

// 예전 세로쓰기 저장 형식: 모든 줄이 한 글자(또는 점·종결부호만). 렌더러 vertical_text_columns와 같은 기준이다.
export function isLegacyVerticalText(text) {
  const rows = String(text ?? "").split("\n").map((line) => line.replace(/\s+/g, "")).filter(Boolean);
  return rows.length >= 2 && rows.every((row) => [...row].length <= 1 || /^[.．・…‥·!?！？]+$/.test(row));
}

// 세로쓰기 글의 편집·저장 표기: 줄 하나가 열 하나. 예전 형식(글자마다 한 줄)은 한 열(한 줄)로 붙인다.
export function verticalColumnsText(text) {
  const raw = String(text ?? "");
  if (!isLegacyVerticalText(raw)) return raw;
  // 공백만 있는 줄은 띄어쓰기 칸이다(렌더러 vertical_units와 같이 " " 하나로 남긴다).
  return raw.split("\n")
    .map((line) => (line && !line.trim() ? " " : line.replace(/\s+/g, "")))
    .filter(Boolean)
    .join("")
    .replace(/ {2,}/g, " ")
    .trim();
}

export function pinAutoLayoutOnFirstEdit(previous, next, image) {
  const prevRegions = previous?.regions || {};
  const nextRegions = next?.regions || {};
  let items = null;
  let changed = false;
  const regions = { ...nextRegions };
  Object.entries(nextRegions).forEach(([key, region]) => {
    const before = prevRegions[key] || {};
    if (!region || region === before) return;
    const diff = changedOverrideKeys(before, region);
    if (!diff.length) return;
    const meaningful = Object.keys(region).some((field) => !field.startsWith("_") && !overrideValueEqual(region[field], null));
    if (!meaningful) return;
    // 쓰기 방향을 바꾸면 그 방향으로 한 번 다시 배치한다(고정된 글은 방향에 맞는 줄로 바꾸고 크기 고정은 푼다).
    if (diff.some((field) => WRITING_MODE_KEYS.includes(field))) {
      const text = region.text_override;
      if (typeof text !== "string" || !text.trim()) return;
      const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
      let converted = null;
      // 세로쓰기는 줄 하나가 열 하나다(첫 줄이 오른쪽 열). 가로 줄은 그대로 열이 되고, 예전 글자당 한 줄 형식은 한 열로 붙인다.
      if (region.force_vertical) converted = verticalColumnsText(text);
      else if (isLegacyVerticalText(text)) converted = lines.join("");
      if (converted == null) return;
      const { font_size: _size, font_size_delta: _delta, ...rest } = region;
      // 줄을 붙여 글자 위치가 달라지면 부분 스타일은 맞지 않으므로 버린다.
      if (converted !== text) delete rest.text_spans;
      regions[key] = { ...rest, text_override: converted };
      changed = true;
      return;
    }
    if (diff.every((field) => AUTO_LAYOUT_PIN_EXEMPT_KEYS.has(field))) return;
    items = items || overlayControlItems(image, next);
    const modeItem = items.find((candidate) => overlayItemKey(candidate) === String(key));
    const modeEntry = modeItem ? overlayLayoutEntry(image, modeItem) : null;
    // 쓰기 방향은 "자동"으로 두지 않는다. 처음 배치 때 렌더가 정한 방향을 첫 편집과 함께 저장해, 상자를 키워도 바뀌지 않게 한다.
    const modePatch = !region.force_vertical && !region.force_horizontal && modeEntry?.writing_mode
      ? (modeEntry.writing_mode === "vertical" ? { force_vertical: true, force_horizontal: false } : { force_horizontal: true, force_vertical: false })
      : null;
    if (modePatch) { regions[key] = { ...region, ...modePatch }; changed = true; }
    const hasSize = Number(region.font_size) > 0;
    const hasText = typeof region.text_override === "string";
    if (hasSize && hasText) return;
    const entry = modeEntry;
    if (!entry) return;
    const patch = {};
    // 사용자가 이번에 크기를 직접 바꾼 경우에는 그 값을 쓴다.
    const sizeEdited = diff.includes("font_size") || diff.includes("font_size_delta");
    if (!hasSize && !sizeEdited && Number(entry.font_size) > 0) {
      patch.font_size = Math.round(Number(entry.font_size));
      // 렌더 크기에는 예전 상대 조절(font_size_delta)이 이미 들어 있다. 남기면 렌더가 한 번 더 적용한다.
      patch.font_size_delta = 0;
    }
    if (!hasText && typeof entry.text_layout === "string" && entry.text_layout.trim()) patch.text_override = entry.text_layout.trim();
    if (!Object.keys(patch).length) return;
    regions[key] = { ...regions[key], ...patch };
    changed = true;
  });
  return changed ? { ...next, regions } : next;
}
