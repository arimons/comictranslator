import json

import cv2
import numpy as np

from scripts import running_title as rt


def make_page(number: int, title_at: tuple[int, int] | None) -> np.ndarray:
    rng = np.random.default_rng(number)
    page = np.full((1600, 1100, 3), 255, np.uint8)
    # 쪽마다 다른 그림과, 모든 쪽에 똑같이 있는 칸 테두리
    for _ in range(40):
        a, b = rng.integers([60, 170], [1040, 1560], (2, 2))
        cv2.line(page, tuple(map(int, a)), tuple(map(int, b)), (40, 40, 40), 3)
    cv2.rectangle(page, (50, 160), (1050, 1570), (0, 0, 0), 4)
    if title_at:
        cv2.putText(page, "RUNNING TITLE", title_at, cv2.FONT_HERSHEY_TRIPLEX, 1.6, (0, 0, 0), 3)
        cv2.putText(page, "a smaller subtitle here", (title_at[0], title_at[1] + 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2)
    return page


def make_project(tmp_path, places: dict[int, tuple[int, int]]):
    folder = tmp_path / "input"
    folder.mkdir()
    for number in range(12):
        cv2.imwrite(str(folder / f"{number:05d}.png"), make_page(number, places.get(number)))
    return tmp_path


def test_finds_title_on_every_page_even_when_shifted(tmp_path):
    places = {1: (120, 80), 4: (120, 80), 7: (120, 80), 9: (131, 86)}
    blocks = rt.find_blocks(make_project(tmp_path, places))
    assert len(blocks) == 1
    assert list(blocks[0]["places"]) == ["00001", "00004", "00007", "00009"]
    first, shifted = blocks[0]["places"]["00001"], blocks[0]["places"]["00009"]
    assert (shifted[0] - first[0], shifted[1] - first[1]) == (11, 6)


def test_pages_without_repeated_title_give_nothing(tmp_path):
    # 칸 테두리가 같은 자리에 있어도 제목으로 보지 않는다
    assert rt.find_blocks(make_project(tmp_path, {3: (120, 80)})) == []


def test_lines_follow_measured_rows_not_model_boxes():
    page = make_page(1, (120, 80))
    rect = [110, 30, 700, 105]
    raws = [{"korean": "부제", "font": "sans", "heavy": [], "box_2d": [500, 0, 700, 1000]},
            {"korean": "큰 제목", "font": "serif", "heavy": ["큰", "없음"], "box_2d": [0, 0, 400, 1000]}]
    lines = rt.fit_lines(page, rect, raws)
    assert [line["korean"] for line in lines] == ["큰 제목", "부제"]
    assert lines[0]["rect"][1] + lines[0]["rect"][3] <= lines[1]["rect"][1]
    assert lines[0]["heavy"] == ["큰"]
    # 줄 수가 다르면 엉뚱한 곳을 덮지 않도록 포기한다
    assert rt.fit_lines(page, rect, raws[:1]) == []


def test_heavy_flags_mark_every_occurrence():
    assert rt.heavy_flags("날 두고 날", ["날"]) == [True, False, False, False, False, True]


def test_next_volume_reuses_wording_even_for_a_single_page(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    first = make_project(tmp_path / "a", {2: (120, 80)})
    second = make_project(tmp_path / "b", {5: (140, 86)})
    lines = [{"text": "RUNNING TITLE", "korean": "제목", "font": "serif", "heavy": [], "rect": [120, 46, 400, 36], "color": [0, 0, 0], "background": [255, 255, 255]}]
    block = {"rect": [117, 43, 406, 42], "seed": "00002", "places": {"00002": [117, 43]}, "kind": "work_title", "what": "제목", "lines": lines}
    (first / "work/running_title").mkdir(parents=True)
    (first / "work/running_title/title.json").write_text(json.dumps({"blocks": [block]}), encoding="utf-8")
    found = rt.carry_over(first, second)
    assert [b["places"] for b in found] == [{"00005": [137, 49]}]
    assert found[0]["lines"][0]["rect"] == [140, 52, 400, 36] and found[0]["lines"][0]["korean"] == "제목"
