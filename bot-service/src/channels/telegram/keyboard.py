
from __future__ import annotations

from typing import Any

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup


CALLBACK_DATA_LIMIT = 64
BUTTON_TEXT_LIMIT = 64


def _rows_from_keyboard(keyboard: list[Any] | None) -> list[list[dict[str, Any]]]:
    if not keyboard:
        return []
    first = keyboard[0]
    if isinstance(first, dict) and first.get("type") == "inline_keyboard":
        payload = first.get("payload") or {}
        rows = payload.get("buttons") or []
    else:
        rows = keyboard
    return [row for row in rows if isinstance(row, list)]


def _button(raw: dict[str, Any]) -> InlineKeyboardButton | None:
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    text = text[:BUTTON_TEXT_LIMIT]

    url = raw.get("url")
    if raw.get("type") == "link" and url:
        return InlineKeyboardButton(text=text, url=str(url))
    payload = raw.get("payload")
    if payload is None:
        return None
    return InlineKeyboardButton(
        text=text, callback_data=str(payload)[:CALLBACK_DATA_LIMIT]
    )


def build_markup(keyboard: list[Any] | None) -> InlineKeyboardMarkup | ReplyKeyboardMarkup | None:
    # Explicit marker from sender; broadcast inline keyboards retain their old path.
    if (keyboard and isinstance(keyboard[0], dict)
            and keyboard[0].get("type") == "reply_keyboard"):
        rows = keyboard[0].get("payload", {}).get("buttons", [])
        # This marker is only for the fixed personal menu, not arbitrary broadcast input.
        if rows == [["Статистика", "Инициативность"]]:
            return ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="Статистика"), KeyboardButton(text="Инициативность")]],
                resize_keyboard=True, is_persistent=True, one_time_keyboard=False,
            )
        return None
    rows: list[list[InlineKeyboardButton]] = []
    for raw_row in _rows_from_keyboard(keyboard):
        buttons = [
            b for b in (_button(raw) for raw in raw_row if isinstance(raw, dict)) if b
        ]
        if buttons:
            rows.append(buttons)
    if not rows:
        return None
    return InlineKeyboardMarkup(inline_keyboard=rows)


def should_clear_markup(attachments: list[Any] | None) -> bool:
    return isinstance(attachments, list) and len(attachments) == 0
