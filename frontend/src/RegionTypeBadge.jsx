import { isPreserveOriginal, regionProcessingBasis, regionTypeLabel } from "./regionTypes.js";

export default function RegionTypeBadge({ region }) {
  const kind = isPreserveOriginal(region) ? "preserve_original" : (regionProcessingBasis(region) || "unknown");
  return <span className={`region-type-badge ${kind}`} aria-label={`처리 기준: ${regionTypeLabel(region)}`}>{regionTypeLabel(region)}</span>;
}
