import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const {pendingRegionExclusions,pruneDeletedSeedAndSplitGuides,regionIsExcluded,tgIsExcluded} = await import(`data:text/javascript;base64,${Buffer.from(readFileSync('frontend/src/regionExclusion.js','utf8').replace('./regionTypes.js', `data:text/javascript;base64,${readFileSync('frontend/src/regionTypes.js').toString('base64')}`)).toString('base64')}`);
const exclusion={id:'off1',rect:[10,10,50,50]};
const guidance={suppressed_regions:[exclusion]};
assert.equal(pendingRegionExclusions({},guidance).length,1);
assert.equal(pendingRegionExclusions({guidance},guidance).length,0);
assert.equal(regionIsExcluded({unboxed_rect:[20,20,20,20]},guidance),true);
assert.equal(regionIsExcluded({bubble_rect:[120,120,20,20]},guidance),false);
assert.equal(pendingRegionExclusions({guidance},{suppressed_regions:[]}).length,0);
console.log('Region 제외: 미적용 표시·적용 후 숨김·삭제 영역 즉시 숨김·다른 영역 유지 통과');

const region={anchor_ids:[3,4],unboxed_rect:[20,20,20,20]};
assert.equal(regionIsExcluded(region,{disabled_tg_ids:[3]}),false);
assert.equal(regionIsExcluded(region,{disabled_tg_ids:[3,4]}),true);
assert.equal(regionIsExcluded(region,{disabled_tg_ids:[]}),false);
assert.equal(regionIsExcluded({...region,source_method:'manual_bubble_guide'},{disabled_tg_ids:[3,4]}),false);
const group={text_group_id:3,fallback_rect:[20,20,20,20]};
assert.equal(tgIsExcluded(group,{disabled_tg_ids:[3]}),true);
assert.equal(tgIsExcluded(group,{disabled_tg_ids:[]}),false);
assert.equal(tgIsExcluded(group,{suppressed_regions:[{rect:[10,10,50,50],anchor_ids:[3]}]}),true);
assert.equal(tgIsExcluded({...group,text_group_id:4},{suppressed_regions:[{rect:[10,10,50,50],anchor_ids:[3]}]}),false);
console.log('삭제/Undo 미리보기: 일부 TG는 R 유지, 모든 TG 제외 시 R 숨김, 지시 복원 시 재표시, 수동 영역 유지, R 제외 시 연결 TG 숨김 통과');
const {regionBindingKey} = await import(`data:text/javascript;base64,${readFileSync('frontend/src/regionTypes.js').toString('base64')}`);
const direct={type:'bubble',source_method:'flood',bubble_rect:[10,10,80,80],anchor_ids:[3]};
const exact={suppressed_regions:[{target_key:regionBindingKey(direct),rect:direct.bubble_rect,anchor_ids:[3]}]};
assert.equal(regionIsExcluded(direct,exact),true);
assert.equal(regionIsExcluded({...direct,bubble_rect:[20,20,30,30]},exact),false);
assert.equal(tgIsExcluded({text_group_id:3,fallback_rect:[25,25,20,20]},exact),false);
console.log('정확한 R 제외: 대상만 숨김, 겹친 R/TG 유지 통과');

// split된 수동 seed 영역: 한쪽만 삭제하면 seed·split 유지, 둘 다 삭제하면 seed·split·제외 기록 함께 정리
const seedRegions = [
  { region_id: 2, type: 'bubble', source_method: 'manual_bubble_seed_rescue', region_origin: 'seed_1', region_instance_ref: 'seed_1|guide:seed_1/s0', bubble_rect: [1001, 152, 108, 241], split_parent_rect: [899, 152, 210, 358] },
  { region_id: 3, type: 'bubble', source_method: 'manual_bubble_seed_rescue', region_origin: 'seed_1', region_instance_ref: 'seed_1|guide:seed_1/s1', bubble_rect: [899, 285, 121, 225], split_parent_rect: [899, 152, 210, 358] },
  { region_id: 10, type: 'bubble', source_method: 'manual_bubble_seed_rescue', region_origin: 'seed_2', region_instance_ref: 'seed_2|guide:seed_2', bubble_rect: [922, 1718, 117, 251] },
];
const oneDeleted = {
  manual_seed_points: [{ id: 'seed_1', point: [979, 386] }, { id: 'seed_2', point: [982, 1846] }, { id: 'seed_new', point: [300, 300] }],
  split_guides: [{ id: 'split_1', line: [[989, 281], [1031, 393]] }],
  suppressed_regions: [
    { id: 'sup_s0', instance_ref: 'seed_1|guide:seed_1/s0', rect: [1001, 152, 108, 241] },
    { id: 'sup_auto', instance_ref: 'auto|tg:10', rect: [865, 1678, 62, 64] },
  ],
};
assert.equal(pruneDeletedSeedAndSplitGuides(oneDeleted, seedRegions), null);

const bothDeleted = {
  ...oneDeleted,
  suppressed_regions: [
    ...oneDeleted.suppressed_regions,
    { id: 'sup_s1', instance_ref: 'seed_1|guide:seed_1/s1', rect: [899, 285, 121, 225] },
  ],
};
const pruned = pruneDeletedSeedAndSplitGuides(bothDeleted, seedRegions);
assert.ok(pruned);
assert.equal(pruned.seedCount, 1);
assert.equal(pruned.splitCount, 1);
assert.deepEqual(pruned.next.manual_seed_points.map((s) => s.id), ['seed_2', 'seed_new']);
assert.deepEqual(pruned.next.split_guides, []);
assert.deepEqual(pruned.next.suppressed_regions.map((s) => s.id), ['sup_auto']);
console.log('Seed/Split 자동 정리: 일부 삭제 시 유지, 모두 삭제 시 seed·분리선·제외 기록 동시 정리(신규/타 seed 보존) 통과');
