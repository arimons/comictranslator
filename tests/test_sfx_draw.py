from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from scripts import sfx_draw
from scripts.sfx_draw import art_texts, blend_erased, build_prompt, change_masks, erase_zones, typed_boxes


def test_changes_go_to_nearest_box_and_far_changes_are_dropped():
    before = np.full((1200, 800, 3), 255, np.uint8)
    after = before.copy()
    after[100:180, 100:180] = 0    # 첫 상자 안
    after[330:400, 600:680] = 0    # 둘째 상자 바로 아래(상자가 조금 어긋난 경우)
    after[900:980, 100:180] = 0    # 어느 상자와도 멀다
    first, second = change_masks(before, after, [[90, 90, 100, 100], [600, 220, 90, 90]])
    assert first[140, 140] and not first[360, 640]
    assert second[360, 640] and not second[140, 140]
    assert not first[940, 140] and not second[940, 140]


def test_prompt_keeps_pieces_of_one_word_apart():
    text = build_prompt([
        {"group": 1, "reading": "ギィ", "korean": "까", "rect": [0, 0, 80, 120], "big": True},
        {"group": 1, "reading": "ン", "korean": "ㅇ", "rect": [600, 600, 200, 120]},
    ], 800, 1200)
    assert "word 1: ギィ -> 까 (around 5% from the left, 5% from the top" in text
    assert "word 1: ン -> ㅇ (around 88% from the left, 55% from the top" in text


def test_small_change_beside_box_is_kept_but_ignored_elsewhere():
    before = np.full((1200, 800, 3), 255, np.uint8)
    after = before.copy()
    for left in (100, 500):
        for step in (0, 9, 18):
            after[100:125, left + step:left + step + 2] = 0  # 작은 글자의 가는 획
    mask, = change_masks(before, after, [[95, 110, 36, 67]])
    assert mask[110, 105]
    assert not mask[110, 505]


def test_prompt_tells_hollow_letters_apart_from_solid_ones():
    base = {"group": 1, "reading": "ニコッ", "korean": "방긋", "rect": [0, 0, 80, 120]}
    hollow = build_prompt([{**base, "style": {"fill": "white", "outline": "thick black", "look": "hollow"}}], 800, 1200)
    solid = build_prompt([{**base, "style": {"fill": "black", "outline": "none", "look": "solid brush"}}], 800, 1200)
    assert "HOLLOW letters" in hollow and "HOLLOW letters" not in solid


def art_page(tmp_path):
    """그림 위의 글, 흰 바탕의 글, 효과음 목록과 겹치는 글, 옆 말풍선이 하나씩 있는 쪽."""
    original = np.full((1200, 800, 3), 255, np.uint8)
    original[600:1200] = 120
    rects = {1: [300, 800, 60, 200], 2: [300, 200, 60, 200], 3: [600, 800, 60, 200]}
    for x, y, w, h in rects.values():
        cv2.rectangle(original, (x + 10, y + 10), (x + w - 10, y + h - 10), (0, 0, 0), 4)
    regions = [{"type": "unboxed", "region_ref": f"tg:{n}", "anchor_ids": [n], "unboxed_rect": rect} for n, rect in rects.items()]
    regions.append({"type": "bubble", "region_ref": "tg:4", "anchor_ids": [4], "polygon": [[362, 780], [480, 780], [480, 1000], [362, 1000]]})
    files = {
        "regions_json": {"regions": regions},
        "text_groups_json": [{"cluster_id": str(n), "lines": [{"bbox": rect}]} for n, rect in rects.items()],
        "integrated_json": {"clusters": [{"source_region_ref": "tg:1", "text": "いや\n確かに"}]},
    }
    record = {"restore_state_json": str(tmp_path / "none.json")}
    for name, data in files.items():
        record[name] = str(tmp_path / f"{name}.json")
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    return record, original


def test_only_text_on_artwork_is_sent_for_erasing(tmp_path):
    record, original = art_page(tmp_path)
    texts = art_texts(record, original, [{"rect": [595, 790, 70, 220]}])
    assert [(text["reading"], text["rect"]) for text in texts] == [("いや確かに", [300, 800, 60, 200])]
    prompt = build_prompt([], 800, 1200, texts)
    assert "ERASE ONLY" in prompt and "「いや確かに」" in prompt and "Only replace" not in prompt


def test_erase_zone_leaves_the_next_balloon_alone(tmp_path):
    record, original = art_page(tmp_path)
    zone, = erase_zones(record, art_texts(record, original, [{"rect": [600, 800, 60, 200]}]), original.shape[:2])
    assert zone[900, 330] and zone[900, 292]
    assert not zone[900, 366]


def test_unchanged_pixels_of_an_erased_area_come_from_the_original():
    before = np.full((100, 100, 3), 90, np.uint8)
    after = np.full((100, 100, 3), 110, np.uint8)
    changed, zone = np.zeros((100, 100), np.uint8), np.zeros((100, 100), np.uint8)
    changed[40:60, 40:60] = 255
    zone[20:80, 20:80] = 255
    blend_erased(before, after, [changed], [zone])
    assert after[50, 50, 0] == 110 and after[25, 25, 0] == 90
    assert after[5, 5, 0] == 110


def test_faint_lettering_inside_listed_box_is_kept():
    before = np.full((960, 700, 3), 215, np.uint8)
    after = before.copy()
    after[300:340, 200:230] = 240  # 회색 바탕의 흰 글씨
    after[700:740, 200:230] = 240  # 목록에 없는 옅은 변화
    mask = change_masks(before, after, [[190, 290, 60, 70]])[0]
    assert mask[320, 215] == 255 and mask[720, 215] == 0


def test_lettering_on_balloon_outline_is_not_cut(tmp_path):
    from pipeline.background_restore import apply_restore_patches
    from scripts.sfx_draw import lettering_ink

    before = np.full((400, 400, 3), 255, np.uint8)
    after = before.copy()
    after[100:200, 90:130] = 0  # 말풍선(x>=100) 경계에 걸친 글씨
    mask = np.zeros((400, 400), np.uint8)
    mask[80:220, 70:200] = 255
    ink = lettering_ink(before, after, mask, [90, 100, 40, 100])
    for name, data in (("p.png", after), ("m.png", mask), ("i.png", ink)):
        cv2.imwrite(str(tmp_path / name), data)
    patch = {"id": "a_1", "engine": "ai-erase", "mode": "redraw", "scope": "area", "rect": [0, 0, 400, 400], "patch_png": "p.png", "mask_png": "m.png"}
    balloon = [[[100, 20], [380, 20], [380, 380], [100, 380]]]
    for extra, expected in (({}, 255), ({"ink_png": "i.png"}, 0)):
        (tmp_path / "state.json").write_text(json.dumps({"patches": [{**patch, **extra}]}), encoding="utf-8")
        page = before.copy()
        page[150, 180] = 7  # 말풍선 안 대사는 그대로 남아야 한다
        apply_restore_patches(page, tmp_path / "state.json", bubbles=balloon)
        assert page[150, 115, 0] == expected and page[150, 95, 0] == 0 and page[150, 180, 0] == 7


def test_missed_handwritten_line_becomes_an_editable_box():
    """앱이 놓친 손글씨 대사는 그림이 아니라 고칠 수 있는 글상자로 들어가고, 지운 자리는 영역을 다시 적용해도 남는다."""
    from pipeline.background_restore import is_page_fixture

    boxes = typed_boxes([{"rect": [1, 2, 30, 90], "korean": ""}, {"rect": [5, 6, 120, 300], "korean": "", "typed": "적어도 북커버는 씌워"}], 1860)
    assert list(boxes) == ["free:901"]
    assert boxes["free:901"]["text_override"] == "적어도\n북커버는\n씌워" and boxes["free:901"]["safe_text_rect"] == [5, 6, 120, 300]
    assert is_page_fixture({"job_id": "1_ai-erase_sfx00048", "fixed": True}) and not is_page_fixture({"job_id": "1_ai-erase_sfx00048"})


def test_room_share_follows_letter_count_but_keeps_big_and_split_effects():
    from scripts.sfx_draw import HANGUL_SCALE, room_share

    short = {"group": 1, "reading": "よっこらしょ…", "korean": "영차…"}
    assert room_share(short, [short]) == 0.35
    same = {"group": 2, "reading": "すみません", "korean": "죄송합니다"}
    assert room_share(same, [same]) == HANGUL_SCALE
    assert room_share({**short, "big": True}, [short]) == 1.0
    assert room_share(short, [short, dict(short)]) == 1.0


def test_earlier_effects_survive_lettering_drawn_next_to_them(tmp_path):
    import threading

    from scripts.sfx_draw import drawn_elsewhere, keep_other_patches

    state_path = tmp_path / "state.json"
    mask = np.zeros((40, 40), np.uint8)
    mask[5:15, 5:15] = 255
    cv2.imwrite(str(tmp_path / "m.png"), mask)
    old = {"id": "old_1", "job_id": "old", "scope": "area", "redraw_text": "쿵", "rect": [0, 0, 40, 40], "mask_png": "m.png"}
    state_path.write_text(json.dumps({"patches": [old]}), encoding="utf-8")
    record = {"restore_state_json": str(state_path)}
    assert (drawn_elsewhere(record, "new", (40, 40)) == mask).all()
    assert not drawn_elsewhere(record, "old", (40, 40)).any()

    class App:
        _RESTORE_STATE_LOCK = threading.Lock()
        _restore_state = staticmethod(lambda rec: json.loads(Path(rec["restore_state_json"]).read_text(encoding="utf-8")))
        write_json = staticmethod(lambda path, data: Path(path).write_text(json.dumps(data), encoding="utf-8"))

    App.write_json(state_path, {"patches": [{"id": "new_1", "job_id": "new"}]})
    keep_other_patches(App, record, [old], "new")
    assert [patch["id"] for patch in App._restore_state(record)["patches"]] == ["old_1", "new_1"]


def _page_with_text(paper=255):
    image = np.full((2160, 1530, 3), paper, np.uint8)
    cv2.rectangle(image, (500, 500), (560, 700), (0, 0, 0), -1)
    return image


def test_lettering_on_flat_paper_is_shrunk_around_its_center():
    small, mask = sfx_draw.shrink_lettering(_page_with_text(200), [450, 470, 160, 260])
    ys, _xs = np.nonzero(small[..., 0] < 100)
    assert 165 <= ys.max() - ys.min() <= 176 and abs((ys.max() + ys.min()) / 2 - 600) <= 2
    assert abs(int(small[505, 530, 0]) - 200) <= 2 and mask[600, 530] == 255


def test_lettering_is_not_shrunk_twice_or_on_dots_or_color():
    image, rect = _page_with_text(), [450, 470, 160, 260]
    small, mask = sfx_draw.shrink_lettering(image, rect)
    assert sfx_draw.shrink_lettering(small, rect, mask) is None
    dotted = image.copy()
    for y in range(480, 730, 20):
        for x in (480, 585):
            cv2.circle(dotted, (x, y), 4, (0, 0, 0), -1)
    assert sfx_draw.shrink_lettering(dotted, rect) is None
    colored = image.copy()
    colored[image[..., 0] == 255] = (60, 160, 250)
    assert sfx_draw.shrink_lettering(colored, rect) is None


def test_big_effects_titles_objects_and_scattered_pieces_keep_their_size():
    item = {"korean": "흥", "place": "머리 옆", "group": 1}
    assert sfx_draw.shrinkable(item, [item])
    assert not sfx_draw.shrinkable(item, [item, {**item}])
    for change in ({"big": True}, {"korean": "제3화 / 제목"}, {"place": "스마트폰 화면"}, {"place": "왼쪽 책 띠지"}, {"korean": "~끝~"}, {"korean": ""}):
        other = {**item, **change}
        assert not sfx_draw.shrinkable(other, [other])


def test_artwork_whitened_by_a_mistaken_balloon_comes_back(tmp_path):
    """그림 글씨가 말풍선으로 잡혀 앱 글자를 숨기면, 글씨 상자 밖이라도 그 말풍선 모양 안은 되살릴 자리다."""
    regions = [{"region_ref": "tg:1", "type": "bubble", "polygon": [[100, 100], [500, 100], [500, 600], [100, 600]]}]
    (tmp_path / "r.json").write_text(json.dumps({"regions": regions}))
    record = {"regions_json": str(tmp_path / "r.json"), "restore_state_json": str(tmp_path / "none.json")}
    text = {"rect": [200, 200, 40, 40], "korean": "쿵", "hide": "tg:1", "pad": 5}
    hidden, plain = erase_zones(record, [text, {**text, "hide": None, "own": "tg:1"}], (800, 800))
    assert hidden[500, 450] and not plain[500, 450]


def test_drawn_refs_cover_split_pieces_of_one_text():
    """한 문장이 두 조각으로 나뉘어도 그림이 둘을 모두 대신한다. 글씨 자리 밖의 조각과 다른 글은 그대로 둔다."""
    from scripts.sfx_draw import drawn_refs

    regions = [{"region_ref": ref, "type": "bubble", "bubble_rect": rect} for ref, rect in (
        ("tg:5", [857, 830, 85, 170]), ("tg:5/s1", [851, 901, 78, 216]), ("tg:5/s2", [300, 900, 80, 200]), ("tg:6", [860, 840, 50, 100]))]
    text = {"hide": "tg:5", "rect": [855, 835, 66, 267]}
    assert drawn_refs(text, regions) == {"tg:5", "tg:5/s1"}
    assert drawn_refs({"rect": [0, 0, 10, 10]}, regions) == set()
