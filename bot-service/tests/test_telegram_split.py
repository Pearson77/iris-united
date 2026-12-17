from src.channels.telegram.client import CAPTION_LIMIT, MESSAGE_LIMIT, split_text


def test_short_text_is_one_chunk():
    assert split_text("привет") == ["привет"]
    assert split_text("") == [""]


def test_splits_at_the_message_limit():
    text = "x" * (MESSAGE_LIMIT + 100)
    chunks = split_text(text)
    assert len(chunks) == 2
    assert all(len(chunk) <= MESSAGE_LIMIT for chunk in chunks)
    assert "".join(chunks) == text


def test_prefers_a_line_break_as_the_cut_point():
    text = "a" * 4000 + "\n" + "b" * 200
    chunks = split_text(text)
    assert chunks[0] == "a" * 4000
    assert chunks[1] == "b" * 200


def test_falls_back_to_a_space_then_a_hard_cut():
    with_space = "a" * 4000 + " " + "b" * 200
    assert split_text(with_space)[0] == "a" * 4000

    unbreakable = "a" * (MESSAGE_LIMIT + 50)
    chunks = split_text(unbreakable)
    assert len(chunks[0]) == MESSAGE_LIMIT


def test_caption_limit_is_the_stricter_one():
    assert CAPTION_LIMIT < MESSAGE_LIMIT
    chunks = split_text("y" * 3000, CAPTION_LIMIT)
    assert all(len(chunk) <= CAPTION_LIMIT for chunk in chunks)
