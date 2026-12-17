from __future__ import annotations

import hashlib
import html
import json
import re
from typing import Any


# two in sync.
RESERVED_CALLBACK_PREFIXES: tuple[str, ...] = ("login:", "report:", "ent:", "personal:")


def extract_message_id(payload: Any) -> str | None:
    """Достаёт идентификатор отправленного сообщения из ответа мессенджера.

    Форма ответа у MAX и Telegram разная и меняется от метода к методу, поэтому
    идентификатор ищется по всей структуре, а не по фиксированному пути.
    """
    if isinstance(payload, dict):
        for key in ("mid", "message_id", "messageId", "id"):
            value = payload.get(key)
            if value not in (None, ""):
                return str(value)
        for value in payload.values():
            message_id = extract_message_id(value)
            if message_id:
                return message_id
        return None
    if isinstance(payload, list):
        for value in payload:
            message_id = extract_message_id(value)
            if message_id:
                return message_id
    return None


def is_reserved_callback_payload(payload: Any) -> bool:
    return str(payload or "").lstrip().lower().startswith(RESERVED_CALLBACK_PREFIXES)


# Кнопка-ссылка ведёт получателя куда угодно, а адрес пишет автор рассылки, поэтому
# схема проверяется явным списком: `javascript:` и `data:` в кнопке мессенджера — это
# уже не ссылка, а попытка выполнить что-то на стороне клиента.
_ALLOWED_BUTTON_URL_SCHEMES: tuple[str, ...] = ("http://", "https://")
BUTTON_URL_MAX_LENGTH = 1000

# Плейсхолдер в начале адреса: `{chat_link}`, `{chat_link}?from=bot`. Схемы у такого
# адреса ещё нет — она приедет вместе со значением подстановки.
_LEADING_PLACEHOLDER = re.compile(r"\{[^{}]+\}")


def normalize_button_url(value: Any, *, allow_placeholders: bool = False) -> str:
    """Адрес кнопки-ссылки, приведённый к хранимому виду.

    `allow_placeholders` нужен при сохранении рассылки: адрес вида `{chat_link}`
    станет ссылкой только после подстановки значений получателя, и проверять схему
    до неё не по чему. Сама подстановка (`bot/keyboards.py`) прогоняет результат
    через эту же функцию уже строго — то есть проверку адрес не минует, она просто
    случается позже.

    Raises ValueError -- роутер рассылок отдаёт её как 400, так что автор видит причину,
    а не молча получает рассылку с нерабочей кнопкой.
    """
    url = str(value or "").strip()
    if not url:
        raise ValueError("У кнопки-ссылки не указан адрес")
    if len(url) > BUTTON_URL_MAX_LENGTH:
        raise ValueError(f"Адрес кнопки длиннее {BUTTON_URL_MAX_LENGTH} символов")
    if url.lower().startswith(_ALLOWED_BUTTON_URL_SCHEMES):
        return url
    if allow_placeholders and _LEADING_PLACEHOLDER.match(url):
        return url
    raise ValueError(
        "Адрес кнопки должен начинаться с http://, https:// или с плейсхолдера"
        if allow_placeholders
        else "Адрес кнопки должен начинаться с http:// или https://"
    )


def escape_html(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def strip_html(value: str) -> str:
    return re.sub(r"<[^>]+>", "", value or "").strip()


def safe_json(value: Any) -> str:
    """Безопасно преобразует значение в JSON."""
    try:
        return json.dumps(value, ensure_ascii=False)
    except TypeError:
        return str(value)


def split_text(text: str, limit: int = 3000) -> list[str]:
    """Делит текст на фрагменты допустимого размера."""
    text = text or ""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n\n", 0, limit)
        if cut < 500:
            cut = rest.rfind("\n", 0, limit)
        if cut < 500:
            cut = limit
        chunks.append(rest[:cut])
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks


def sanitize_text_for_log(text: Any) -> str:
    return re.sub(
        r"(\+?\d[\d\s\-\(\)]{8,}\d)",
        lambda m: mask_phone(m.group(1)),
        str(text or ""),
    )


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 7:
        return "[phone_hidden]"
    return f"[phone_{digits[:1]}***{digits[-2:]}]"


def sha256_short(value: Any) -> str:
    """Возвращает сокращённый SHA-256 хеш."""
    return hashlib.sha256(safe_json(value).encode("utf-8")).hexdigest()[:40]
