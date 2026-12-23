import test from "node:test";
import assert from "node:assert/strict";
import { EDGE_BOX_REPLACE_OVERLAP, removeOverlappingEdgeBoxes, rectMinOverlapRatio } from "../../frontend/src/edgeBox.js";
import { isSplitGuideApplied, matchingSplitGuideIds } from "../../frontend/src/splitGuide.js";

function makeBoxWalls(boxId, [x, y, w, h]) {
  return [
    { id: `${boxId}_1`, box_id: boxId, line: [[x, y], [x + w, y]] },
    { id: `${boxId}_2`, box_id: boxId, line: [[x + w, y], [x + w, y + h]] },
    { id: `${boxId}_3`, box_id: boxId, line: [[x + w, y + h], [x, y + h]] },
    { id: `${boxId}_4`, box_id: boxId, line: [[x, y + h], [x, y]] },
  ];
}

test("Edge 박스가 살짝 겹치면 기존 박스를 유지한다", () => {
  const existing = makeBoxWalls("edge_box_1", [100, 100, 100, 100]);
  // 오른쪽 아래 모서리가 20x20 (4%)만 겹침
  const nextRect = [180, 180, 100, 100];
  assert.ok(rectMinOverlapRatio([100, 100, 100, 100], nextRect) < EDGE_BOX_REPLACE_OVERLAP);

  const kept = removeOverlappingEdgeBoxes(existing, nextRect);
  assert.equal(kept.length, 4);
  assert.equal(kept[0].box_id, "edge_box_1");
});

test("Edge 박스가 크게 겹치면 기존 박스를 교체 대상으로 제거한다", () => {
  const existing = makeBoxWalls("edge_box_1", [100, 100, 100, 100]);
  // 60x100 (60%) 겹침
  const nextRect = [140, 100, 100, 100];
  assert.ok(rectMinOverlapRatio([100, 100, 100, 100], nextRect) >= EDGE_BOX_REPLACE_OVERLAP);

  const kept = removeOverlappingEdgeBoxes(existing, nextRect);
  assert.equal(kept.length, 0);
});

test("Edge 크기 조절 시 자기 boxId는 겹침이 적어도 교체하고 살짝 겹친 이웃 박스는 유지한다", () => {
  const existing = [
    ...makeBoxWalls("edge_box_top", [100, 0, 100, 100]),
    ...makeBoxWalls("edge_box_self", [20, 110, 100, 100]),
  ];
  // 자기 박스를 위·오른쪽으로 옮겨 edge_box_top과 15x15만 겹치고, 원래 자기 자리와는 거의 안 겹침
  const resizedRect = [10, 85, 105, 40];
  const kept = removeOverlappingEdgeBoxes(existing, resizedRect, { replaceBoxId: "edge_box_self" });

  const keptIds = [...new Set(kept.map((item) => item.box_id))];
  assert.deepEqual(keptIds, ["edge_box_top"]);
});

test("반영되어 최적 split_line이 생긴 수동 split_guide는 숨김 대상으로 판별된다", () => {
  const guideApplied = { id: "split_1", line: [[100, 100], [200, 160]] };
  const guidePending = { id: "split_2", line: [[300, 300], [400, 320]] };
  const regions = [
    {
      region_id: 10,
      split_line: [[104, 102], [198, 156]],
      split_guide_id: "split_1",
      split_parent_rect: [80, 40, 160, 220],
      quality_flags: ["manual_split_defect_snap"],
    },
  ];

  assert.equal(isSplitGuideApplied(guideApplied, regions), true);
  assert.equal(isSplitGuideApplied(guidePending, regions), false);
  assert.deepEqual(matchingSplitGuideIds([guideApplied, guidePending], regions), ["split_1"]);
});

test("split_guide_id가 없는 기존 분석 결과에서도 수동 분할선과 일치하면 숨김 대상으로 판별된다", () => {
  const legacyGuide = { id: "split_old", line: [[100, 100], [200, 160]] };
  const otherGuide = { id: "split_new", line: [[100, 220], [200, 220]] };
  const legacyRegions = [
    {
      region_id: 10,
      split_line: [[105, 98], [195, 152]],
      split_parent_rect: [80, 40, 160, 240],
      quality_flags: ["manual_split_defect_snap"],
    },
  ];

  assert.equal(isSplitGuideApplied(legacyGuide, legacyRegions), true);
  assert.equal(isSplitGuideApplied(otherGuide, legacyRegions), false);
  assert.deepEqual(matchingSplitGuideIds([legacyGuide, otherGuide], legacyRegions), ["split_old"]);
});
