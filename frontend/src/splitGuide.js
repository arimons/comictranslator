// 반영 완료된 수동 split_guides 판별 헬퍼.
// 사용자가 그은 수동 split line이 분석에 반영되어 최적의 주황색 split_line으로 그려졌다면
// 원래 그은 수동선은 중복 노출하지 않고, 주황색 분할선을 지울 때 해당 수동선도 함께 정리한다.

function pointToSegmentDistance(point, a, b) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const lenSq = dx * dx + dy * dy;
  if (lenSq <= 0) return Math.hypot(point[0] - a[0], point[1] - a[1]);
  const t = Math.max(0, Math.min(1, ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / lenSq));
  return Math.hypot(point[0] - (a[0] + t * dx), point[1] - (a[1] + t * dy));
}

function lineAngleDeltaDeg(a1, a2, b1, b2) {
  const angA = Math.atan2(a2[1] - a1[1], a2[0] - a1[0]) * (180 / Math.PI);
  const angB = Math.atan2(b2[1] - b1[1], b2[0] - b1[0]) * (180 / Math.PI);
  let diff = Math.abs(((angA - angB) % 180 + 180) % 180);
  if (diff > 90) diff = 180 - diff;
  return diff;
}

function segmentNearRect(p1, p2, rect, pad = 12) {
  if (!Array.isArray(rect) || rect.length < 4) return false;
  const x1 = Number(rect[0]) - pad;
  const y1 = Number(rect[1]) - pad;
  const x2 = Number(rect[0]) + Number(rect[2]) + pad;
  const y2 = Number(rect[1]) + Number(rect[3]) + pad;
  const minX = Math.min(p1[0], p2[0]);
  const maxX = Math.max(p1[0], p2[0]);
  const minY = Math.min(p1[1], p2[1]);
  const maxY = Math.max(p1[1], p2[1]);
  return maxX >= x1 && minX <= x2 && maxY >= y1 && minY <= y2;
}

function guideLinePoints(guide) {
  const pts = guide?.line || guide?.polyline;
  if (!Array.isArray(pts) || pts.length < 2) return null;
  const a = pts[0];
  const b = pts[pts.length - 1];
  if (!Array.isArray(a) || !Array.isArray(b) || a.length < 2 || b.length < 2) return null;
  return [[Number(a[0]), Number(a[1])], [Number(b[0]), Number(b[1])]];
}

export function splitGuideMatchesRegion(guide, region) {
  const splitLine = region?.split_line;
  if (!Array.isArray(splitLine) || splitLine.length < 2) return false;
  // 같은 말풍선에 겹쳐 그은 초안: 실제로 쓰인 선은 하나지만 모두 이 분할에 속한다(지울 때 함께 지운다).
  if (guide?.id && (region?.split_guide_ids || []).some((id) => String(id) === String(guide.id))) return true;
  if (guide?.id && region?.split_guide_id) {
    return String(region.split_guide_id) === String(guide.id);
  }
  // 예전 분석 결과(split_guide_id 없음) 호환: 수동 분할 플래그가 있고 같은 부모 영역·근처 각도/위치면 반영된 것으로 본다.
  if (region?.split_guide_id) return false;
  const flags = Array.isArray(region?.quality_flags) ? region.quality_flags : [];
  if (!flags.some((flag) => String(flag).startsWith("manual_split"))) return false;
  const guidePts = guideLinePoints(guide);
  if (!guidePts) return false;
  const [g1, g2] = guidePts;
  const [s1, s2] = [splitLine[0], splitLine[splitLine.length - 1]];
  if (!Array.isArray(s1) || !Array.isArray(s2) || s1.length < 2 || s2.length < 2) return false;
  const parentRect = region.split_parent_rect || region.bubble_rect || region.source_rect;
  if (parentRect && !segmentNearRect(g1, g2, parentRect, 16)) return false;
  if (lineAngleDeltaDeg(g1, g2, s1, s2) > 42) return false;
  const gMid = [(g1[0] + g2[0]) / 2, (g1[1] + g2[1]) / 2];
  const sMid = [(Number(s1[0]) + Number(s2[0])) / 2, (Number(s1[1]) + Number(s2[1])) / 2];
  const splitLen = Math.hypot(Number(s2[0]) - Number(s1[0]), Number(s2[1]) - Number(s1[1]));
  const maxDist = Math.max(60, splitLen * 0.65);
  return Math.hypot(gMid[0] - sMid[0], gMid[1] - sMid[1]) <= maxDist
    || pointToSegmentDistance(gMid, s1, s2) <= Math.max(40, splitLen * 0.45);
}

export function isSplitGuideApplied(guide, visibleRegions) {
  return (visibleRegions || []).some((region) => splitGuideMatchesRegion(guide, region));
}

export function matchingSplitGuideIds(splitGuides, regions) {
  const ids = new Set();
  (regions || []).forEach((region) => {
    if (region?.split_guide_id) ids.add(String(region.split_guide_id));
    (region?.split_guide_ids || []).forEach((id) => ids.add(String(id)));
  });
  (splitGuides || []).forEach((guide) => {
    if (!guide?.id) return;
    if ((regions || []).some((region) => splitGuideMatchesRegion(guide, region))) {
      ids.add(String(guide.id));
    }
  });
  return Array.from(ids);
}
