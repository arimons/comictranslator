import assert from "node:assert/strict";
import test from "node:test";
import { isSplitGuideApplied, matchingSplitGuideIds } from "../../frontend/src/splitGuide.js";

const used = { id: "split_2", line: [[735, 262], [737, 280]] };
const older = { id: "split_1", line: [[720, 208], [989, 1136]] };
const redrawn = { id: "split_3", line: [[700, 150], [790, 340]] };
const region = {
  split_line: [[725, 217], [752, 328]],
  split_parent_rect: [557, 158, 247, 420],
  split_guide_id: "split_2",
  split_guide_ids: ["split_2", "split_1"],
};

test("같은 말풍선에 겹쳐 그은 초안은 모두 반영된 것으로 보고 함께 지운다", () => {
  assert.equal(isSplitGuideApplied(used, [region]), true);
  assert.equal(isSplitGuideApplied(older, [region]), true);
  assert.deepEqual(matchingSplitGuideIds([used, older, redrawn], [region]).sort(), ["split_1", "split_2"]);
});

test("분할한 뒤 새로 그은 초안은 적용 전까지 초안으로 남는다", () => {
  assert.equal(isSplitGuideApplied(redrawn, [region]), false);
});
