// 저장 형식과 화면 용어의 호환 경계. 기존 type / tool ID / rect 키는 바꾸지 않는다.
export const BOUNDARY_BASED = "boundary_based";
export const TEXT_BASED = "text_based";
export const REGION_BASIS_LABELS = {
  [BOUNDARY_BASED]: "경계 기반",
  [TEXT_BASED]: "텍스트 기반",
};
const LEGACY_TYPE_TO_BASIS = { bubble: BOUNDARY_BASED, unboxed: TEXT_BASED };

export function regionProcessingBasis(region) {
  // 실제 처리에 쓰는 과거 type을 우선해 새 파생 필드가 낡았을 때도 같은 의미로 읽는다.
  const legacy = typeof region?.type === "string" && Object.hasOwn(LEGACY_TYPE_TO_BASIS, region.type) ? LEGACY_TYPE_TO_BASIS[region.type] : null;
  if (legacy) return legacy;
  const basis = region?.processing_basis;
  return typeof basis === "string" && Object.hasOwn(REGION_BASIS_LABELS, basis) ? basis : null;
}

export function isPreserveOriginal(region, cluster = null) {
  return Boolean(region?.preserve_original === true || cluster?.preserve_original === true);
}

export function regionTypeLabel(region) {
  if (isPreserveOriginal(region)) return "원본 유지";
  return REGION_BASIS_LABELS[regionProcessingBasis(region)] || "미분류";
}

export function usesEdgeBarrier(region) {
  // Edge는 타입이 아니라 검출 방법이다. 색상 구분이 필요한 경우에만 별도로 조회한다.
  const methods = [region?.source_method, region?.method, region?.source_region_type,
    region?.region_type_guess, ...(Array.isArray(region?.quality_flags) ? region.quality_flags : [])].join(" ").toLowerCase();
  return regionProcessingBasis(region) !== TEXT_BASED && (methods.includes("edge_barrier") || methods.includes("manual_edge"));
}

// 처리 기준은 두 가지, 화면의 색은 Edge 검출 방법과 원본 유지(preserve_original)까지 함께 구분한다.
export function regionDetectionLabel(region) {
  if (isPreserveOriginal(region)) return "원본 유지 · 번역 제외";
  if (regionProcessingBasis(region) === TEXT_BASED) return "텍스트 기반 · Unboxed";
  if (usesEdgeBarrier(region)) return "경계 기반 · Edge";
  if (regionProcessingBasis(region) === BOUNDARY_BASED) return "경계 기반 · Bubble";
  return "미분류";
}

// R 번호/TG anchor가 바뀌어도 같은 검출 경로·범위에 화자와 직접 제외 기록을 연결한다.
export function regionBindingKey(region) {
  const rect = region?.bubble_rect || region?.unboxed_rect || region?.erase_rect || region?.source_rect || [];
  return JSON.stringify([regionProcessingBasis(region), region?.source_method || region?.method || "", rect.slice(0,4).map(Math.trunc)]);
}
