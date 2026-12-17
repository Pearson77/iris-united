from src.channels.max.parser import build_update_key, get_source_chat_id, get_target


def test_get_target_prefers_callback_user():
    update = {
        "update_type": "message_callback",
        "callback": {"user": {"user_id": 42}},
        "message": {"recipient": {"chat_id": "999", "chat_type": "chat"}},
    }
    assert get_target(update) == {"user_id": 42}


def test_get_target_uses_group_chat_over_sender():
    update = {
        "update_type": "message_created",
        "message": {
            "recipient": {"chat_id": "999", "chat_type": "chat"},
            "sender": {"user_id": 7, "is_bot": False},
        },
    }
    assert get_target(update) == {"chat_id": "999"}


def test_get_target_falls_back_to_sender_in_dialog():
    update = {
        "update_type": "message_created",
        "message": {
            "recipient": {"chat_id": "999", "chat_type": "dialog"},
            "sender": {"user_id": 7, "is_bot": False},
        },
    }
    assert get_target(update) == {"user_id": 7}


def test_build_update_key_dedupes_same_message_by_mid():
    update = {"update_type": "message_created", "message": {"body": {"mid": "abc123"}}}
    assert build_update_key(update) == "msg_abc123"


def test_build_update_key_distinguishes_callbacks():
    update_a = {
        "update_type": "message_callback",
        "callback": {
            "user": {"user_id": 1},
            "timestamp": 100,
            "payload": "yes",
            "callback_id": "cb1",
        },
        "message": {"body": {"mid": "m1"}},
    }
    update_b = {**update_a, "callback": {**update_a["callback"], "payload": "no"}}
    assert build_update_key(update_a) != build_update_key(update_b)


def test_source_chat_id_is_empty_for_a_dialog():
    """Личная переписка тоже несёт chat_id — беседой она от этого не становится."""
    update = {
        "update_type": "message_callback",
        "callback": {"user": {"user_id": 42}, "payload": "btn:1"},
        "message": {"recipient": {"chat_id": "999", "chat_type": "dialog"}},
    }
    assert get_source_chat_id(update) == ""


def test_source_chat_id_of_a_callback_pressed_in_a_chat():
    update = {
        "update_type": "message_callback",
        "callback": {"user": {"user_id": 42}, "payload": "btn:1"},
        "message": {"recipient": {"chat_id": -70, "chat_type": "chat"}},
    }
    assert get_source_chat_id(update) == "-70"


def test_source_chat_id_is_empty_without_a_message():
    assert get_source_chat_id({"update_type": "bot_started"}) == ""


def test_source_chat_id_without_chat_type_is_treated_as_a_dialog():
    """Незнакомая форма апдейта не должна превращать личную переписку в беседу."""
    update = {
        "update_type": "message_callback",
        "callback": {"user": {"user_id": 42}, "payload": "btn:1"},
        "message": {"recipient": {"chat_id": 999}},
    }
    assert get_source_chat_id(update) == ""
