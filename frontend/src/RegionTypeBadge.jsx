import { isPreserveOriginal, regionProcessingBasis, regionTypeLabel } from "./regionTypes.js";

export default function RegionTypeBadge({ region }) {
  // 글자 입히기에서 직접 추가한 텍스트 박스는 영역이 없어 처리 기준도 없다.
  if (region?.free_box) return <span className="region-type-badge free_box" aria-label="직접 추가한 텍스트 박스">텍스트 박스</span>;
  const kind = isPreserveOriginal(region) ? "preserve_original" : (regionProcessingBasis(region) || "unknown");
  return <span className={`region-type-badge ${kind}`} aria-label={`처리 기준: ${regionTypeLabel(region)}`}>{regionTypeLabel(region)}</span>;
}
