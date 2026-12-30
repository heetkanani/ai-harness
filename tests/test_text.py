from ai_harness.text import printable


def test_hidden_characters_are_marked():
    assert printable("a\u200bb\u3164c\ufe01d\x1b[2J") == "a?b?c?d?[2J"


def test_normal_text_and_emoji_are_left_alone():
    text = "caf\u00e9 \u65e5\u672c\n\tI \u2764\ufe0f tea"
    assert printable(text) == text


def test_a_run_of_style_marks_is_not_hidden():
    assert printable("\u2764\ufe0f\ufe0f\ufe0f") == "\u2764\ufe0f??"
