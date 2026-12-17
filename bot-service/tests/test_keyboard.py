from src.channels.telegram.keyboard import (
    CALLBACK_DATA_LIMIT,
    build_markup,
    should_clear_markup,
)


def _max_keyboard(rows):
    return [{"type": "inline_keyboard", "payload": {"buttons": rows}}]


def _button(text, payload):
    return {"type": "callback", "text": text, "payload": payload, "intent": "default"}


def test_converts_the_max_shape():
    markup = build_markup(
        _max_keyboard(
            [
                [
                    _button("Подтвердить", "login:confirm:7"),
                    _button("Отмена", "login:cancel"),
                ]
            ]
        )
    )
    row = markup.inline_keyboard[0]
    assert [b.text for b in row] == ["Подтвердить", "Отмена"]
    assert [b.callback_data for b in row] == ["login:confirm:7", "login:cancel"]


def test_accepts_bare_rows_too():
    markup = build_markup([[_button("Да", "yes")]])
    assert markup.inline_keyboard[0][0].callback_data == "yes"


def test_multiple_rows_are_preserved():
    markup = build_markup(
        _max_keyboard([[_button("a", "1")], [_button("b", "2"), _button("c", "3")]])
    )
    assert [len(row) for row in markup.inline_keyboard] == [1, 2]


def test_link_buttons_become_url_buttons():
    markup = build_markup(
        _max_keyboard([[{"type": "link", "text": "Сайт", "url": "https://x.ru"}]])
    )
    button = markup.inline_keyboard[0][0]
    assert button.url == "https://x.ru"
    assert button.callback_data is None


def test_callback_data_is_truncated_to_the_telegram_limit():
    long_payload = "p" * 200
    markup = build_markup(_max_keyboard([[_button("t", long_payload)]]))
    assert len(markup.inline_keyboard[0][0].callback_data) == CALLBACK_DATA_LIMIT


def test_no_keyboard_yields_none():
    assert build_markup(None) is None
    assert build_markup([]) is None
    assert build_markup(_max_keyboard([])) is None

    assert (
        build_markup(_max_keyboard([[{"type": "callback", "text": "нет payload"}]]))
        is None
    )


def test_should_clear_markup_only_for_an_explicit_empty_list():
    assert should_clear_markup([]) is True
    assert should_clear_markup(None) is False
    assert should_clear_markup([{"type": "image"}]) is False
