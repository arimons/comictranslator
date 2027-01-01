import pytest

from pipeline.gemini_ocr_translate_v5 import _normalize_text_for_rendering as normalize


@pytest.mark.parametrize("text, expected", [
    ("기초를\n쌓아 올렸\n는데……", "기초를\n쌓아 올렸는데……"),
    ("금서고의 열쇠\n니라", "금서고의 열쇠니라"),
    ("고왔단\n다", "고왔단다"),
    ("엄마들\n보다 먼저", "엄마들보다 먼저"),
    ("감사\n했습니다", "감사했습니다"),
    ("물론\n입니다!", "물론입니다!"),
])
def test_word_broken_across_lines_is_joined(text, expected):
    assert normalize(text) == expected


@pytest.mark.parametrize("text", ["그런 소리를\n다 하고", "도우려고\n했다", "너무하긴\n했던", "그리고\n이 세계", "……\n는 몰라", "맑은\n도시"])
def test_separate_words_keep_their_line_break(text):
    assert normalize(text) == text
