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
