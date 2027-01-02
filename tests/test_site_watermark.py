import cv2
import numpy as np

from scripts import site_watermark as sw

COLOR = np.array([133, 131, 246], np.float32)
PLACE = (560, 740, 200, 40)  # x, y, w, h


def backdrop(number: int) -> np.ndarray:
    """쪽마다 밝기가 다른 바탕과 선. 글자 자리에도 선이 지나간다."""
    rng = np.random.default_rng(number)
    page = np.full((800, 800, 3), [255, 255, 200, 120, 40, 0][number % 6], np.uint8)
    line = 0 if number % 6 < 3 else 255
    if number % 6:
        x = int(rng.integers(600, 720))
        cv2.line(page, (x, 700), (x, 799), (line,) * 3, 2)
    return page


def stamp(page: np.ndarray, opacity: float = 0.35) -> np.ndarray:
    ink = np.zeros(page.shape[:2], np.uint8)
    cv2.putText(ink, "D L R A W", (PLACE[0], PLACE[1] + 30), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 255, 6, cv2.LINE_AA)
    alpha = ink[..., None] / 255 * opacity
    return np.clip(page * (1 - alpha) + COLOR * alpha + 0.5, 0, 255).astype(np.uint8)


def test_recovers_artwork_under_translucent_letters():
    plain = [backdrop(n) for n in range(24)]
    pages = [stamp(page) for page in plain]
    marks = sw.find_marks(pages)
    assert len(marks) == 1
    mark = marks[0]
    assert abs(float(mark["alpha"].max()) - 0.35) < 0.04
    assert np.abs(mark["color"] - COLOR).max() < 15
    x, y, w, h = mark["rect"]
    for before, page in zip(plain, pages):
        assert sw.has_mark(page, mark) and not sw.has_mark(before, mark)
        error = np.abs(sw.restore(page[y:y + h, x:x + w], mark).astype(int) - before[y:y + h, x:x + w])
        assert error.mean() < 3


def test_nothing_to_find_without_repeated_colored_letters():
    assert sw.find_marks([backdrop(n) for n in range(24)]) == []


def test_marks_survive_saving(tmp_path):
    marks = sw.find_marks([stamp(backdrop(n)) for n in range(24)])
    sw.save_marks(tmp_path / "marks.npz", (800, 800), marks)
    size, loaded = sw.load_marks(tmp_path / "marks.npz")
    assert size == (800, 800) and loaded[0]["rect"] == marks[0]["rect"]
    assert np.array_equal(loaded[0]["alpha"], marks[0]["alpha"])


def shadow_stamp(page):
    """어두운 그림자가 딸린 글자: 화소마다 색이 다르다."""
    for shift, color in ((2, np.array([40, 40, 40], np.float32)), (0, COLOR)):
        ink = np.zeros(page.shape[:2], np.uint8)
        cv2.putText(ink, "D L R A W", (PLACE[0] + shift, PLACE[1] + 30 + shift), cv2.FONT_HERSHEY_SIMPLEX, 1.0, 255, 5, cv2.LINE_AA)
        alpha = ink[..., None] / 255 * 0.5
        page = np.clip(page * (1 - alpha) + color * alpha + 0.5, 0, 255).astype(np.uint8)
    return page


def test_recovers_artwork_under_letters_with_shadow():
    plain = [backdrop(n) for n in range(60)]
    pages = [shadow_stamp(page) for page in plain]
    marks = sw.find_marks(pages)
    assert len(marks) == 1 and marks[0]["color"].ndim == 3
    x, y, w, h = marks[0]["rect"]
    for before, page in zip(plain, pages):
        error = np.abs(sw.restore(page[y:y + h, x:x + w], marks[0]).astype(int) - before[y:y + h, x:x + w])
        assert error.mean() < 4


def test_clean_folder_makes_copies_without_touching_the_source(tmp_path):
    source, target = tmp_path / "v01", tmp_path / "clean"
    source.mkdir()
    for number in range(24):
        page = backdrop(number) if number == 5 else stamp(backdrop(number))
        cv2.imwrite(str(source / f"{number:05d}.png"), page)
    before = {path.name: path.read_bytes() for path in source.iterdir()}
    sw.clean_folder(source, target)
    assert {path.name: path.read_bytes() for path in source.iterdir()} == before
    assert (target / "00005.png").is_symlink() and not (target / "00000.png").is_symlink()
    x, y, w, h = PLACE
    cleaned = cv2.imread(str(target / "00000.png"))[y:y + h, x:x + w].astype(int)
    assert np.abs(cleaned - backdrop(0)[y:y + h, x:x + w]).mean() < 3


def test_region_read_from_the_watermark_is_found_by_its_letters(tmp_path):
    (tmp_path / "1_text_groups.json").write_text('[{"text_group_id": 1, "tight_rect": [98, 6, 200, 40]}, {"text_group_id": 2, "tight_rect": [500, 90, 40, 200]}]')
    path = tmp_path / "1_regions.json"  # 흰 칸 전체가 영역이 된 경우와, 대사까지 묶인 경우
    path.write_text('{"regions": [{"region_ref": "tg:1", "flood_rect": [0, 0, 900, 700]}, {"region_ref": "tg:2"}, {"region_ref": "tg:1,2"}]}')
    assert sw.read_as_text({"regions_json": str(path)}, [88, 6, 218, 52]) == {"tg:1": [98, 6, 200, 40]}


def test_panel_border_that_always_crosses_the_letters():
    """칸 선이 늘 같은 자리를 지나 글자 둘레가 통째로 흰 쪽이 없어도 찾는다."""
    def bordered(number):
        page = backdrop(number)
        cv2.line(page, (620 + number % 5 * 8, 700), (620 + number % 5 * 8, 799), (0, 0, 0), 4)
        return page
    plain = [bordered(n) for n in range(40)]
    pages = [stamp(page) for page in plain]
    mark = sw.find_marks(pages)[0]
    x, y, w, h = mark["rect"]
    for before, page in zip(plain, pages):
        assert np.abs(sw.restore(page[y:y + h, x:x + w], mark).astype(int) - before[y:y + h, x:x + w]).mean() < 4


def test_flat_black_around_the_letters_leaves_no_outline():
    alpha = np.zeros((40, 120), np.float32)
    alpha[12:28, 20:26] = alpha[12:28, 60:66] = 0.5
    mark = {"alpha": alpha, "color": np.array([90, 90, 230], np.float32), "rect": [0, 0, 120, 40]}
    # 압축으로 글자 값이 어긋난 새까만 바탕
    crop = np.full((40, 120, 3), 2, np.float32)
    crop = crop * (1 - alpha[..., None]) + (mark["color"] + 25) * alpha[..., None]
    assert np.abs(sw.restore(crop.astype(np.uint8), mark).astype(int) - 2).max() <= 3
