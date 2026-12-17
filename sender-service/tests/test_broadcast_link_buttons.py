"""Кнопка-ссылка: чем она отличается от кнопки-ответа, и где это должно быть видно.

Ссылка не возвращается в бота — мессенджер просто открывает URL. Отсюда всё остальное:
у неё нет payload (генерировать его некому), нет автоответа (отвечать не на что) и её
нажатия принципиально не попадают в «Ответы на кнопки». Проверяется и то, что клавиатура
собирается в форму, которую понимают оба мессенджера: sender-service строит её в
MAX-виде, а Telegram-плечо переводит `{"type": "link"}` в url-кнопку у себя.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from src.bot.keyboards import build_keyboard
from src.core.utils import normalize_button_url
from src.db.models import Broadcast, BroadcastButton
from src.repositories.broadcast_repository import BroadcastRepository
from src.services.template_engine import TemplateEngine


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("https://example.ru/page", "https://example.ru/page"),
        ("  http://example.ru  ", "http://example.ru"),
        ("HTTPS://example.ru", "HTTPS://example.ru"),
    ],
)
def test_valid_urls_are_normalized(raw, expected):
    assert normalize_button_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        None,
        "example.ru",
        "ftp://example.ru",
        # Не ссылка, а попытка выполнить что-то у получателя: адрес пишет автор рассылки,
        # поэтому схема проверяется белым списком, а не «лишь бы не пусто».
        "javascript:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "https://" + "a" * 1000,
    ],
)
def test_invalid_urls_are_rejected(raw):
    with pytest.raises(ValueError):
        normalize_button_url(raw)


@pytest.mark.parametrize(
    "raw",
    ["{chat_link}", "  {chat_link}?from=bot  ", "https://max.ru/join/{token}"],
)
def test_urls_with_placeholders_are_allowed_when_saving(raw):
    """Схему такого адреса видно только после подстановки — её проверит клавиатура."""
    assert normalize_button_url(raw, allow_placeholders=True) == raw.strip()


@pytest.mark.parametrize("raw", ["javascript:{payload}", "example.ru/{code}", "{}"])
def test_placeholders_do_not_open_a_hole_in_url_validation(raw):
    with pytest.raises(ValueError):
        normalize_button_url(raw, allow_placeholders=True)


async def _broadcast(db_session) -> Broadcast:
    broadcast = Broadcast(title="Опрос", content="текст")
    db_session.add(broadcast)
    await db_session.flush()
    return broadcast


async def _buttons(db_session, broadcast_id: int) -> list[BroadcastButton]:
    result = await db_session.scalars(
        select(BroadcastButton)
        .filter(BroadcastButton.broadcast_id == broadcast_id)
        .order_by(BroadcastButton.sort_order)
    )
    return list(result)


@pytest.mark.asyncio
async def test_a_link_button_gets_no_payload_and_no_reply(db_session):
    repo = BroadcastRepository(db_session)
    broadcast = await _broadcast(db_session)

    await repo.set_buttons(
        broadcast.id,
        [
            {
                "text": "Подробнее",
                "kind": "link",
                "url": "https://example.ru/page",
                # Пришло из формы, где кнопка раньше была callback-овой: обнуляем, иначе
                # мёртвый payload утащил бы ссылку в сводку ответов.
                "reply_text": "Спасибо",
                "row": 0,
                "position": 0,
            }
        ],
    )

    button = (await _buttons(db_session, broadcast.id))[0]
    assert button.kind == "link"
    assert button.url == "https://example.ru/page"
    assert button.payload == ""
    assert button.reply_text == ""


@pytest.mark.asyncio
async def test_a_callback_button_still_gets_a_generated_payload(db_session):
    repo = BroadcastRepository(db_session)
    broadcast = await _broadcast(db_session)

    await repo.set_buttons(broadcast.id, [{"text": "Приду", "row": 0, "position": 0}])

    button = (await _buttons(db_session, broadcast.id))[0]
    assert button.kind == "callback"
    assert button.payload == f"broadcast:{broadcast.id}:button:0"
    assert button.url == ""


@pytest.mark.asyncio
async def test_a_link_button_without_a_url_is_refused(db_session):
    repo = BroadcastRepository(db_session)
    broadcast = await _broadcast(db_session)

    with pytest.raises(ValueError):
        await repo.set_buttons(
            broadcast.id, [{"text": "Подробнее", "kind": "link", "url": ""}]
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", "   ", None])
async def test_a_button_without_a_label_is_refused_and_keeps_the_old_ones(
    db_session, text
):
    """Кнопку без подписи MAX отвергает вместе со всем сообщением.

    Отказ случается до удаления прежних кнопок: неудачная правка не должна
    оставить рассылку без клавиатуры.
    """
    repo = BroadcastRepository(db_session)
    broadcast = await _broadcast(db_session)
    await repo.set_buttons(broadcast.id, [{"text": "Приду", "row": 0, "position": 0}])

    with pytest.raises(ValueError, match="не указан текст"):
        await repo.set_buttons(
            broadcast.id,
            [{"text": "Буду", "row": 0}, {"text": text, "row": 0, "position": 1}],
        )

    assert [b.text for b in await _buttons(db_session, broadcast.id)] == ["Приду"]


def _button(**kwargs) -> BroadcastButton:
    base = {
        "text": "Кнопка",
        "kind": "callback",
        "payload": "broadcast:1:button:0",
        "url": "",
        "row": 0,
        "position": 0,
        "sort_order": 0,
    }
    base.update(kwargs)
    return BroadcastButton(**base)


def test_keyboard_mixes_link_and_callback_in_one_row():
    keyboard = build_keyboard(
        1,
        [
            _button(text="Приду", position=0, sort_order=0),
            _button(
                text="Подробнее",
                kind="link",
                payload="",
                url="https://example.ru",
                position=1,
                sort_order=1,
            ),
        ],
    )

    row = keyboard[0]["payload"]["buttons"][0]
    assert row[0] == {
        "type": "callback",
        "text": "Приду",
        "payload": "broadcast:1:button:0",
        "intent": "default",
    }
    # Ровно эту форму понимает и Telegram-плечо (channels/telegram/keyboard.py), поэтому
    # ничего Telegram-специфичного здесь знать не нужно.
    assert row[1] == {"type": "link", "text": "Подробнее", "url": "https://example.ru"}


def test_a_link_button_without_a_url_is_dropped_from_the_keyboard():
    """Одна битая кнопка не должна стоить рассылке всей клавиатуры: мессенджер отверг бы
    её целиком, а не только испорченный элемент."""
    keyboard = build_keyboard(
        1,
        [
            _button(text="Приду", position=0, sort_order=0),
            _button(
                text="Битая", kind="link", payload="", url="", position=1, sort_order=1
            ),
        ],
    )

    row = keyboard[0]["payload"]["buttons"][0]
    assert [item["text"] for item in row] == ["Приду"]


def test_a_row_of_only_broken_links_disappears_entirely():
    keyboard = build_keyboard(
        1,
        [
            _button(text="Приду", row=0, sort_order=0),
            _button(text="Битая", kind="link", payload="", url="", row=1, sort_order=1),
        ],
    )

    assert len(keyboard[0]["payload"]["buttons"]) == 1


def test_a_keyboard_of_only_broken_links_is_no_keyboard():
    assert (
        build_keyboard(1, [_button(text="Битая", kind="link", payload="", url="")])
        == []
    )


# --- подстановки в кнопках --------------------------------------------------------------


def _render(**values):
    variables = TemplateEngine.variables(**values)
    return lambda value: TemplateEngine.apply(value, variables)


def test_placeholders_are_substituted_in_labels_and_urls():
    keyboard = build_keyboard(
        1,
        [
            _button(
                text="Чат группы {surname}",
                kind="link",
                payload="",
                url="{chat_link}",
            )
        ],
        render=_render(surname="Иванов", chat_link="https://max.ru/join/token"),
    )

    assert keyboard[0]["payload"]["buttons"][0][0] == {
        "type": "link",
        "text": "Чат группы Иванов",
        "url": "https://max.ru/join/token",
    }


def test_an_unresolved_url_placeholder_drops_only_its_own_button():
    """У получателя без группы подставлять нечего — адрес становится пустым.

    Отправить такую кнопку нельзя: мессенджер отверг бы клавиатуру целиком, то есть
    сообщение осталось бы и без остальных кнопок.
    """
    keyboard = build_keyboard(
        1,
        [
            _button(text="Приду", position=0, sort_order=0),
            _button(
                text="Чат группы",
                kind="link",
                payload="",
                url="{chat_link}",
                position=1,
                sort_order=1,
            ),
        ],
        render=_render(full_name="Иванов Иван"),
    )

    row = keyboard[0]["payload"]["buttons"][0]
    assert [item["text"] for item in row] == ["Приду"]


@pytest.mark.parametrize("label", ["{full_name}", " {name} ", ""])
def test_a_button_with_an_empty_label_drops_only_itself(label):
    """В беседе нет личных данных — подпись из одного плейсхолдера там пустеет.

    MAX на такую кнопку отвечает `Field 'text' size (0) must be at least 1` и не
    принимает сообщение целиком, поэтому уходит только она.
    """
    keyboard = build_keyboard(
        1,
        [
            _button(text="Приду", position=0, sort_order=0),
            _button(text=label, position=1, sort_order=1),
        ],
        render=_render(),
    )

    row = keyboard[0]["payload"]["buttons"][0]
    assert [item["text"] for item in row] == ["Приду"]


def test_a_keyboard_of_only_empty_labels_is_no_keyboard():
    assert build_keyboard(1, [_button(text="{full_name}")], render=_render()) == []


def test_callback_payload_is_never_substituted():
    """Payload — технический ключ поиска кнопки: подстановка в нём ломала бы нажатие."""
    keyboard = build_keyboard(
        1,
        [_button(text="Приду", payload="broadcast:1:button:{max_user_id}")],
        render=_render(max_user_id=42),
    )

    assert (
        keyboard[0]["payload"]["buttons"][0][0]["payload"]
        == "broadcast:1:button:{max_user_id}"
    )
