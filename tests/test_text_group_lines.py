"""글자 묶음끼리 겹친 줄 정리와, 따로 놓인 대사를 나눠 그리는 판정."""
from pipeline.render_text_overlay import attach_text_group_lines, merge_unseparated_shared_segments
from pipeline.text_group_lines import exclusive_line_rects, groups_are_apart, reading_order

TOP = [[883, 949, 24, 103]]
BOTTOM = [[885, 1115, 28, 161], [844, 1115, 28, 108], [806, 1116, 25, 158]]


def _group(cid, rects):
    return {"cluster_id": cid, "lines": [{"bbox": r} for r in rects]}


def _cluster(anchor, segment, text, rects):
    return {"matched_cluster": [anchor], "source_region_id": 7, "source_segment_index": segment, "text_translated": text,
            "overlay_ref": "tg:1,2", "matched_cluster_details": [{"tight_rect": [800, 940, 120, 340], "lines": [{"bbox": r} for r in rects]}]}


def _info():
    base = {"region_id": 7, "bubble_rect": [758, 919, 204, 416], "safe_text_rect": [769, 955, 193, 352]}
    return {1: dict(base), 2: dict(base)}


def test_shared_line_belongs_to_the_smaller_group():
    lines = exclusive_line_rects([_group(1, TOP), _group(2, BOTTOM + TOP)])
    assert lines[1] == [tuple(TOP[0])] and lines[2] == [tuple(r) for r in BOTTOM]


def test_gap_decides_whether_lines_are_apart():
    assert groups_are_apart([TOP, BOTTOM])
    assert not groups_are_apart([[[100, 100, 30, 200]], [[100, 320, 30, 100]]])  # 바로 아래로 이어지는 줄
    side = [[[300, 100, 30, 200]], [[100, 110, 30, 200]]]  # 좌우로 나란한 글은 칸이 넉넉해야 나눈다
    assert not groups_are_apart(side, 260) and groups_are_apart(side, 400)


def test_reading_order_is_right_to_left_then_top_to_bottom():
    assert reading_order({1: [[100, 0, 30, 100]], 2: [[300, 50, 30, 100]]}) == [2, 1]
    assert reading_order({1: [[105, 300, 30, 100]], 2: [[100, 0, 30, 100]]}) == [2, 1]


def test_separate_lines_in_one_balloon_keep_their_own_boxes_and_order():
    groups = [_group(1, BOTTOM + TOP), _group(2, TOP)]
    clusters = [_cluster(1, 1, "요즘 들어", BOTTOM + TOP), _cluster(2, 2, "나무 열매 맛이", TOP)]
    info, shared = _info(), {1: [1, 2], 2: [1, 2]}
    attach_text_group_lines(clusters, shared, info, groups)
    assert [c["matched_cluster"] for c in clusters] == [[2], [1]]  # 첫 조각이 위쪽 묶음으로
    assert len(merge_unseparated_shared_segments(clusters, shared, info)) == 2


def test_hand_edited_balloon_stays_whole():
    groups = [_group(1, TOP), _group(2, BOTTOM)]
    clusters = [_cluster(1, 1, "가", TOP), _cluster(2, 2, "나", BOTTOM)]
    info = _info()
    attach_text_group_lines(clusters, {1: [1, 2], 2: [1, 2]}, info, groups, {"regions": {"tg:1,2": {"text_override": "가 나"}}})
    assert "segments_apart" not in info[1]
