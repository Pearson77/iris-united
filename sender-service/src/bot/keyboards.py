from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from src.core.utils import normalize_button_url
from src.db.models import BroadcastButton

logger = logging.getLogger(__name__)

# Подстановка значений получателя в подпись и адрес кнопки. `None` — «подставлять
# нечего», кнопка берётся как есть.
Renderer = Callable[[str], str] | None


def callback_button(text: str, payload: str) -> dict[str, Any]:
    """Формирует кнопку с callback-данными."""
    return {
        "type": "callback",
        "text": str(text),
        "payload": str(payload),
        "intent": "default",
    }


def link_button(text: str, url: str) -> dict[str, Any]:
    """Кнопка-ссылка в MAX-форме.

    Ту же форму понимает и Telegram-плечо: `bot-service/src/channels/telegram/keyboard.py`
    переводит `{"type": "link", "url": …}` в url-кнопку aiogram. Поэтому здесь, как и с
    callback-кнопками, ничего Telegram-специфичного знать не нужно.
    """
    return {"type": "link", "text": str(text), "url": str(url)}


def inline_keyboard(rows: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Формирует встроенную клавиатуру."""
    return [{"type": "inline_keyboard", "payload": {"buttons": rows}}]


def _button_payload(
    broadcast_id: int, btn: BroadcastButton, render: Renderer = None
) -> dict[str, Any] | None:
    apply = render or (lambda value: value)
    text = apply(btn.text)
    if not (text or "").strip():
        # Подпись проверяется, как и адрес ссылки, **после** подстановки: в беседе
        # нет личных данных, и подпись из одного плейсхолдера там пустеет. Кнопку
        # без подписи MAX не принимает (`Field 'text' size (0) must be at least 1`)
        # и отвергает вместе с ней всё сообщение — поэтому уходит только она.
        logger.warning(
            "broadcast %s: button %r dropped for this recipient: empty label",
            broadcast_id,
            btn.text,
        )
        return None
    if getattr(btn, "kind", "callback") == "link":
        url = apply(getattr(btn, "url", "") or "")
        try:
            # Адрес проверяется уже **после** подстановки: до неё в нём стоял
            # плейсхолдер, а мессенджеру уходит результат. Негодный адрес — не
            # кнопка: битая ссылка стоила бы рассылке всей клавиатуры целиком,
            # то есть и остальных кнопок сообщения.
            url = normalize_button_url(url)
        except ValueError as exc:
            logger.warning(
                "broadcast %s: link button %r dropped for this recipient: %s",
                broadcast_id,
                btn.text,
                exc,
            )
            return None
        return link_button(text, url)
    # Payload callback-кнопки не подставляется намеренно: это технический ключ, по
    # которому нажатие ищет свою кнопку в базе. Подставь в него значение получателя —
    # и клик перестанет находиться.
    return callback_button(text, btn.payload)


def build_keyboard(
    broadcast_id: int, buttons: list[BroadcastButton], render: Renderer = None
) -> list[dict[str, Any]]:
    """Сборка inline-клавиатуры из списка кнопок.

    `render` подставляет значения получателя в подписи и адреса: клавиатура у
    каждого своя, поэтому собирается на каждого адресата отдельно.
    """
    if not buttons:
        return []

    # Группируем по рядам
    rows: dict[int, list[BroadcastButton]] = {}
    for btn in buttons:
        rows.setdefault(btn.row, []).append(btn)

    keyboard_rows: list[list[dict[str, Any]]] = []
    for row_idx in sorted(rows):
        row_buttons = sorted(rows[row_idx], key=lambda b: (b.position, b.sort_order))
        payloads = [
            payload
            for payload in (
                _button_payload(broadcast_id, btn, render) for btn in row_buttons
            )
            if payload
        ]
        # Пустой ряд мессенджер тоже не примет — он появляется, только если весь ряд
        # состоял из кнопок без подписи или ссылок без годного адреса.
        if payloads:
            keyboard_rows.append(payloads)
    if not keyboard_rows:
        return []
    return inline_keyboard(keyboard_rows)
