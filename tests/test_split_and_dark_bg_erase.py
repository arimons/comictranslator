"""2026-11-30 모브사제 14화-2 점검에서 나온 자동 분할·검은 배경 지우기 계약."""
import numpy as np
from PIL import Image

from pipeline import bubble_detector as detector
from pipeline import dialogue_extractor as extract


def test_single_tg_orphan_split_is_disabled():
    # 글자 묶음 1개 말풍선을 빈 조각과 함께 나누던 규칙은 꺼져 있어야 한다.
    assert detector.ENABLE_SINGLE_TG_ORPHAN_SPLIT is False
    mask = np.zeros((200, 200), dtype=np.uint8)
    mask[20:180, 20:180] = 255
    result = detector._split_single_tg_bubble(
        mask, anchor_id=1, anchor_center=(60, 100), anchor_rect=[40, 40, 40, 120], quality_flags=["shape=0.95"]
    )
    assert result is None


def test_dark_bg_white_text_is_erased_and_protected_area_kept(monkeypatch):
    image = np.zeros((120, 120, 3), dtype=np.uint8)
    image[30:90, 50:60] = 255  # 검은 바탕 위 흰 세로획
    masked = image.copy()
    protected = np.zeros((120, 120), dtype=np.uint8)
    protected[30:40, 50:60] = 255  # 말풍선 보호 범위는 지우지 않는다

    class FakeLama:
        def __call__(self, roi, mask):
            return Image.fromarray(np.zeros_like(np.array(roi)))

    monkeypatch.setattr(extract, "_get_lama", lambda: FakeLama())
    group = {"tight_rect": [48, 28, 14, 64]}
    assert extract._erase_dark_bg_cluster(image, masked, protected, [group])
    assert masked[60, 55].max() == 0
    assert masked[35, 55].min() == 255


def test_textless_split_sliver_is_dropped_but_small_bubble_kept():
    # 2026-12-05 사망플래그 2권 00060: 글자 없는 폭 수 px 띠가 영역(R4·R5)으로 남았다.
    clusters = {1: {"lines": [{"bbox": [0, 0, 26, 190]}, {"bbox": [30, 0, 26, 120]}]}}
    char_size = detector._text_group_char_size(clusters, [1])
    assert char_size == 26

    sliver = np.zeros((300, 300), dtype=np.uint8)
    sliver[20:280, 100:108] = 255  # 두께 8px
    assert detector._is_textless_split_sliver({"anchor_ids": [], "sub_mask": sliver}, char_size)

    small_bubble = np.zeros((300, 300), dtype=np.uint8)
    small_bubble[100:160, 100:150] = 255  # 글자 1-2자가 들어가는 작은 말풍선
    assert not detector._is_textless_split_sliver({"anchor_ids": [], "sub_mask": small_bubble}, char_size)

    # 글자가 있는 조각이나 글자 크기를 모르는 경우는 건드리지 않는다.
    assert not detector._is_textless_split_sliver({"anchor_ids": [1], "sub_mask": sliver}, char_size)
    assert not detector._is_textless_split_sliver({"anchor_ids": [], "sub_mask": sliver}, None)
