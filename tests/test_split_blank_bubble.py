# 번역 뒤에 나눈 말풍선: 원문이 형제 번역에 들어 있으면 빈 말풍선으로 두고, 정말 빠진 영역만 원본을 되살린다.
import json

import numpy as np
import pytest

from pipeline import render_text_overlay as rto

PARENT = [0, 0, 200, 100]


@pytest.mark.parametrize("left_line, translated, restored", [
    ([20, 10, 20, 60], "두 말풍선 몫", 0),  # 왼쪽 줄도 형제 번역에 들어 있다
    (None, "오른쪽 몫", 1),  # 왼쪽 칸의 원문은 읽은 적이 없다
    ([20, 10, 20, 60], "", 1),  # 형제도 번역되지 않았다
])
def test_split_piece_without_translation(tmp_path, left_line, translated, restored):
    regions = [
        {"region_id": 1, "type": "bubble", "bubble_rect": [100, 0, 100, 100], "anchor_ids": [1], "split_parent_rect": PARENT},
        {"region_id": 2, "type": "bubble", "bubble_rect": [0, 0, 110, 100], "anchor_ids": [], "split_parent_rect": PARENT},
    ]
    path = tmp_path / "p_regions.json"
    path.write_text(json.dumps({"regions": regions}), encoding="utf-8")
    lines = [{"bbox": box} for box in ([150, 10, 20, 60], left_line) if box]
    clusters = [{"matched_cluster": [1], "source_region_id": 1, "location": "bubble", "text_translated": translated, "matched_cluster_details": [{"lines": lines}]}]
    context = rto.build_ref_context(clusters, path, {})
    image, original = np.full((100, 200, 3), 255, np.uint8), np.zeros((100, 200, 3), np.uint8)
    assert rto.restore_untranslated_regions(image, original, path, context["clusters"]) == restored
    assert (image[50, 50] == (0 if restored else 255)).all()
