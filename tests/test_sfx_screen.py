from __future__ import annotations

import json

import cv2
import numpy as np

from pipeline import sfx_suggest
from scripts import sfx_screen
from scripts.sfx_screen import clean_items, join_pieces, page_path


def test_box_2d_is_read_as_y_first_and_bad_items_are_dropped():
    data = {"items": [
        {"group": 1, "kind": "sfx", "reading": "ン", "full": "ギン", "korean": "ㅇ", "box_2d": [500, 750, 600, 1000]},
        {"reading": "좌표 없음"},
        {"reading": "넓이 없음", "box_2d": [10, 10, 10, 10]},
    ]}
    items = clean_items(data, 800, 1200)
    assert [item["rect"] for item in items] == [[600, 600, 200, 120]]
    assert items[0]["full"] == "ギン"


def test_page_without_dialogue_falls_back_to_original(tmp_path):
    (tmp_path / "input").mkdir()
    (tmp_path / "output/final").mkdir(parents=True)
    for name in ("input/p1.png", "input/p2.png", "output/final/p1_final.jpg"):
        cv2.imwrite(str(tmp_path / name), np.zeros((8, 8, 3), np.uint8))
    assert page_path(tmp_path, "p1").name == "p1_final.jpg"
    assert page_path(tmp_path, "p2").name == "p2.png"


def test_detached_final_consonant_joins_previous_syllable():
    assert join_pieces(["까", "ㅇ"]) == "깡"
    assert join_pieces(["철", "퍼덕"]) == "철퍼덕"
    assert join_pieces(["쌕…"]) == "쌕"


def test_learn_adds_only_reviewed_pages_once(tmp_path, monkeypatch):
    lexicon = tmp_path / "lexicon.json"
    monkeypatch.setattr(sfx_screen, "LEXICON_PATH", lexicon)
    monkeypatch.setattr(sfx_suggest, "LEXICON_PATH", lexicon)
    folder = tmp_path / "work/json"
    folder.mkdir(parents=True)
    items = [{"group": 1, "kind": "sfx", "full": "ギィン", "korean": "까", "scene": "칼"}, {"group": 1, "kind": "sfx", "full": "ギィン", "korean": "ㅇ"},
             {"group": 2, "kind": "text", "full": "次回", "korean": "다음"}]
    (folder / "p1_sfx.json").write_text(json.dumps({"items": items, "reviewed_by": "me"}), encoding="utf-8")
    (folder / "p2_sfx.json").write_text(json.dumps({"items": items}), encoding="utf-8")
    assert sfx_screen.learn(tmp_path, "작품") == (1, 1)
    assert sfx_screen.learn(tmp_path, "작품") == (0, 1)
    assert sfx_suggest.load_lexicon()[0] == {"reading": "ギィン", "korean": "깡", "scene": "칼", "tags": [], "seen": ["작품 p1"]}


def test_lexicon_comes_before_presets_without_duplicates():
    presets = {"ド": [("쿵", "낙하"), ("쾅", "폭발")]}
    sfx_suggest.merge_lexicon(presets, [{"reading": "ドッ", "korean": "쿵", "scene": "부딪침", "seen": ["a"]}, {"reading": "ドッ", "korean": "쿠웅", "scene": "쏠림", "seen": ["a", "b"]}])
    assert presets["ド"] == [("쿠웅", "쏠림"), ("쿵", "부딪침"), ("쾅", "폭발")]


def test_tiles_cover_page_and_map_back_without_duplicates():
    from scripts.sfx_screen import tile_items, tile_rects

    tiles = tile_rects(1000, 1500)
    covered = np.zeros((1500, 1000), bool)
    for x, y, w, h in tiles:
        covered[y:y + h, x:x + w] = True
    assert covered.all() and len(tiles) == 6
    x, _y, w, h = tiles[1]
    # 쪽 좌표 (480, 100, 50, 30)의 같은 글이 왼쪽·오른쪽 조각에서 모두 나온 경우
    def box(tile):
        tx, ty, tw, th = tile
        return [(100 - ty) * 1000 / th, (480 - tx) * 1000 / tw, (130 - ty) * 1000 / th, (530 - tx) * 1000 / tw]
    found = tile_items({"items": [{"image": 1, "reading": "父", "korean": "아빠", "box_2d": box(tiles[0])},
                                  {"image": 2, "reading": "父", "korean": "아빠", "box_2d": box(tiles[1])},
                                  {"image": 9, "reading": "x", "box_2d": [0, 0, 9, 9]}]}, tiles)
    assert len(found) == 1
    assert all(abs(a - b) <= 1 for a, b in zip(found[0]["rect"], [480, 100, 50, 30]))


def test_typed_texts_skip_hidden_and_shared_regions(tmp_path):
    from scripts.sfx_screen import typed_texts

    folder = tmp_path / "work/json"
    folder.mkdir(parents=True)
    def save(name, data):
        (folder / f"p_{name}.json").write_text(json.dumps(data), encoding="utf-8")
    cluster = lambda ref, text: {"source_region_ref": ref, "text": text, "text_translated": "글"}  # noqa: E731
    save("regions", {"regions": [{"region_ref": "tg:1", "type": "unboxed", "unboxed_rect": [1, 2, 3, 4]}, {"region_ref": "tg:2", "type": "bubble", "anchor_ids": [2]},
                                 {"region_ref": "tg:3", "type": "unboxed", "unboxed_rect": [5, 5, 5, 5]}, {"region_ref": "tg:4", "type": "unboxed", "unboxed_rect": [9, 9, 9, 9]}]})
    save("text_groups", [{"cluster_id": 2, "lines": [{"bbox": [10, 10, 5, 20]}, {"bbox": [20, 15, 5, 25]}]}])
    save("integrated", {"clusters": [cluster("tg:1", "a"), cluster("tg:2", "b"), cluster("tg:3", "c"), cluster("tg:4", "d"), cluster("tg:4", "e")]})
    save("overlay_guidance", {"regions_by_ref": {"tg:3": {"text_override": ""}}})
    assert [(t["hide"], t["rect"]) for t in typed_texts(tmp_path, "p")] == [("tg:1", [1, 2, 3, 4]), ("tg:2", [10, 10, 15, 30])]


def test_only_textured_asides_need_ai(monkeypatch, tmp_path):
    original = np.full((200, 200, 3), 216, np.uint8)
    original[:, 100:] = np.random.default_rng(1).integers(0, 255, (200, 100, 1), np.uint8)
    texts = [{"hide": f"tg:{n}", "reading": "あ", "korean": "아", "rect": [x + 20, 20, 30, 60], "balloon": [x, 0, 100, 200], "polygon": [[x, 0], [x + 99, 0], [x + 99, 199], [x, 199]]} for n, x in ((1, 0), (2, 100))]
    monkeypatch.setattr(sfx_screen, "typed_texts", lambda *_: texts)
    monkeypatch.setattr(sfx_screen, "ask_model", lambda *_: {"items": [{"n": 1, "korean": "툭"}]})
    found = sfx_screen.find_typed(tmp_path, "p", original, "m", [])
    assert [(item["kind"], item.get("own"), item.get("hide"), item["korean"]) for item in found] == [("sfx", None, "tg:1", "툭"), ("aside", "tg:2", None, "")]


def test_typed_texts_keep_auto_split_pieces(tmp_path):
    """자동으로 나뉜 조각에는 글자 줄이 없어도 번역 쪽 자리로 목록에 넣는다(2권 155쪽 `ふ……`)."""
    from scripts.sfx_screen import typed_texts

    folder = tmp_path / "work/json"
    folder.mkdir(parents=True)
    (folder / "p_regions.json").write_text(json.dumps({"regions": [{"region_ref": "tg:3/s0", "type": "bubble", "anchor_ids": []}]}), encoding="utf-8")
    (folder / "p_integrated.json").write_text(json.dumps({"clusters": [{"source_region_ref": "tg:3/s0", "text": "ふ……", "text_translated": "후……", "union_bbox": [9, 8, 7, 6]}]}), encoding="utf-8")
    assert [(t["reading"], t["rect"]) for t in typed_texts(tmp_path, "p")] == [("ふ……", [9, 8, 7, 6])]


def test_typed_texts_cover_strokes_missing_from_lines(tmp_path):
    """글자 줄이 일부 획만 잡혀도 묶음 전체를 글씨 자리로 쓴다(2권 31쪽 `ブーーッ`에서 `ッ`만 잡혀 `부우웅`이 잘림)."""
    from scripts.sfx_screen import typed_texts

    folder = tmp_path / "work/json"
    folder.mkdir(parents=True)
    (folder / "p_regions.json").write_text(json.dumps({"regions": [{"region_ref": "tg:3", "type": "bubble", "anchor_ids": [3]}]}), encoding="utf-8")
    (folder / "p_text_groups.json").write_text(json.dumps([{"cluster_id": 3, "lines": [{"bbox": [1129, 1964, 33, 59]}], "tight_rect": [1110, 1677, 135, 354]}]), encoding="utf-8")
    (folder / "p_integrated.json").write_text(json.dumps({"clusters": [{"source_region_ref": "tg:3", "text": "ブーーッ", "text_translated": "뿌ーー"}]}), encoding="utf-8")
    assert typed_texts(tmp_path, "p")[0]["rect"] == [1110, 1677, 135, 354]


def test_lettering_typed_by_the_app_is_linked_for_hiding():
    item = {"group": 1, "kind": "sfx", "reading": "ザワ…", "full": "ザワ…", "korean": "술렁…", "rect": [100, 100, 60, 90]}
    far = {**item, "group": 2, "rect": [500, 500, 60, 90]}
    inside_balloon = {**item, "group": 3, "reading": "もう!", "rect": [300, 300, 20, 30]}
    typed = [{"hide": "tg:1", "reading": "ザワ", "korean": "웅성", "rect": [95, 95, 70, 100]},
             {"hide": "tg:2", "reading": "そんなに急がなくても", "korean": "그렇게", "rect": [250, 250, 200, 300]}]
    rest, linked = sfx_screen.link_typed([item, far, inside_balloon], typed)
    assert [i["group"] for i in rest] == [2, 3]
    assert [(i["hide"], i["typed_korean"], i["korean"]) for i in linked] == [("tg:1", "웅성", "술렁…")]


def test_leftover_summary_lists_pages_with_japanese_or_untranslated_regions(tmp_path):
    import json

    from scripts.sfx_screen import leftover_summary

    folder = tmp_path / "work/json"
    folder.mkdir(parents=True)

    def put(name, data):
        (folder / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")

    regions = {"regions": [{"region_id": 1, "region_ref": "tg:1"}, {"region_id": 2, "region_ref": "tg:2"}]}
    both = {"clusters": [{"sentence_id": 1, "text_translated": "가"}, {"sentence_id": 201, "source_region_id": 2, "text_translated": "나"}]}
    for page in ("00001", "00002", "00003"):
        put(f"{page}_regions", regions)
        put(f"{page}_integrated", both)
    put("00001_sfx_left", {"items": [{"reading": "木戸"}]})
    put("00002_integrated", {"clusters": both["clusters"][:1]})
    put("00003_integrated", {"clusters": both["clusters"][:1]})
    put("00003_overlay_guidance", {"regions_by_ref": {"tg:2": {"text_override": "나"}}})
    lines = leftover_summary(tmp_path, ["00001", "00002", "00003"]).split("\n")
    assert lines[0] == "남은 일본어 1쪽: 00001"
    assert lines[1].endswith(": 00002")
