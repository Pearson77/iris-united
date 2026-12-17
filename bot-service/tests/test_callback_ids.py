from src.channels.telegram.callback_ids import decode, encode


def test_round_trip():
    ref = decode(encode("q1", -100123, 42))
    assert ref.query_id == "q1"
    assert ref.chat_id == -100123
    assert ref.message_id == 42


def test_plain_query_id_decodes_without_a_message_ref():
    ref = decode("q1")
    assert ref.query_id == "q1"
    assert ref.chat_id is None
    assert ref.message_id is None


def test_missing_parts_decode_to_none():
    ref = decode(encode("q1", None, None))
    assert ref.query_id == "q1"
    assert ref.chat_id is None
    assert ref.message_id is None


def test_garbage_parts_decode_to_none_instead_of_raising():
    ref = decode("q1:abc:def")
    assert ref.query_id == "q1"
    assert ref.chat_id is None
    assert ref.message_id is None


def test_empty_input():
    ref = decode("")
    assert ref.query_id == ""
    assert ref.chat_id is None
