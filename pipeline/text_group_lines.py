"""글자 묶음(TG)끼리 겹친 줄을 한 묶음에만 남기고, 묶음 사이의 거리를 잰다.

글자 검출기(CTD)는 큰 블록과 그 안의 작은 블록을 함께 내놓을 때가 있다. 그러면 작은 블록의 줄이 큰 블록에도 들어가
두 묶음이 겹쳐 보이고, 떨어져 있는 대사를 가까운 것으로 잘못 잰다.
"""
from __future__ import annotations

from statistics import median

# 이어지는 대사의 줄 사이는 글자 폭의 1.1배 이하, 따로 놓인 대사는 1.2배 이상이었다
# (2027-01-02, 저장 작품 8개의 묶음이 둘 이상인 말풍선 78개를 눈으로 대조).
APART_GAP = 1.2
# 간격이 조금 좁아도 글의 시작 높이가 크게 다르면 따로 놓인 대사다.
APART_GAP_STAGGERED = 1.0
APART_STAGGER = 6.0
# 좌우로 나란한 글은 말풍선이 넉넉할 때만 나눈다. 가로로 쓰는 한글은 좁은 칸에서 서로 겹친다
# (칸마다 원문 글자 폭의 4.3배면 겹쳤고 6배부터 괜찮았다).
SIDE_BY_SIDE_OVERLAP = 0.5
SIDE_BY_SIDE_MIN_WIDTH = 5.5


def _line_rects(group: dict) -> list[tuple[int, int, int, int]]:
    return [tuple(int(v) for v in line["bbox"][:4]) for line in group.get("lines") or [] if len(line.get("bbox") or []) >= 4]


def exclusive_line_rects(groups: list[dict]) -> dict[int, list[tuple[int, int, int, int]]]:
    """묶음 번호별 자기 줄. 여러 묶음에 든 줄은 줄 수가 가장 적은 묶음의 것이다."""
    lines = {int(group.get("cluster_id") or index): _line_rects(group) for index, group in enumerate(groups, 1)}
    owner: dict[tuple[int, int, int, int], int] = {}
    for key in sorted(lines, key=lambda item: (len(lines[item]), item)):
        for rect in lines[key]:
            owner.setdefault(rect, key)
    return {key: [rect for rect in rects if owner[rect] == key] for key, rects in lines.items()}


def union_rect(rects: list) -> list[int]:
    x, y = min(r[0] for r in rects), min(r[1] for r in rects)
    return [x, y, max(r[0] + r[2] for r in rects) - x, max(r[1] + r[3] for r in rects) - y]


def reading_order(rects: dict[int, list]) -> list[int]:
    """묶음 번호를 읽는 순서(오른쪽→왼쪽, 같은 세로줄이면 위→아래)로 늘어놓는다."""
    boxes = {key: union_rect(value) for key, value in rects.items()}
    order = sorted(boxes, key=lambda key: -(boxes[key][0] + boxes[key][2] / 2))
    for i in range(len(order)):
        for j in range(len(order) - 1 - i):
            a, b = boxes[order[j]], boxes[order[j + 1]]
            if min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) >= 0.3 * min(a[2], b[2]) and b[1] < a[1]:
                order[j], order[j + 1] = order[j + 1], order[j]
    return order


def groups_are_apart(groups: list[list], inner_width: float = 0) -> bool:
    """줄 목록들이 모두 떨어져 있어 따로 놓인 대사로 볼 수 있는지. inner_width는 말풍선 안쪽 너비다."""
    if len(groups) < 2 or not all(groups):
        return False
    size = max(1.0, float(median(min(r[2], r[3]) for rects in groups for r in rects)))
    boxes = sorted((union_rect(rects) for rects in groups), key=lambda box: -(box[0] + box[2] / 2))
    for index, a in enumerate(boxes):
        for b in boxes[index + 1:]:
            gap = max(max(a[0], b[0]) - min(a[0] + a[2], b[0] + b[2]), max(a[1], b[1]) - min(a[1] + a[3], b[1] + b[3])) / size
            side = (min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])) / max(1, min(a[3], b[3]))
            if side >= SIDE_BY_SIDE_OVERLAP and inner_width / len(groups) / size < SIDE_BY_SIDE_MIN_WIDTH:
                return False
            if gap < APART_GAP and not (gap >= APART_GAP_STAGGERED and abs(a[1] - b[1]) / size >= APART_STAGGER):
                return False
    return True
