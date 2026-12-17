"""Генерирует логины и пароли для массовой выдачи доступа.

Поштучное заведение учётной записи логин и пароль получает с формы — их
придумывает администратор. При выгрузке сотрудников с паролями формы нет, и
придумать их должен сервер: этим и занимается модуль.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Awaitable, Callable

from src.core.slugify import transliterate

# Алфавит без 0/O/o, 1/l/I и прочих пар, которые невозможно различить в
# распечатанной таблице. Пароль из этой выгрузки читают глазами и вводят руками,
# поэтому «сильный, но нечитаемый» здесь хуже, чем «на два бита слабее».
_LOWER = "abcdefghijkmnpqrstuvwxyz"
_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_DIGITS = "23456789"
PASSWORD_ALPHABET = _LOWER + _UPPER + _DIGITS

# Минимум учётной записи — 8 символов (`ProfileAccountCreate`), берём с запасом.
PASSWORD_LENGTH = 12

# `Account.username` — VARCHAR(255); суффикс уникальности должен в него влезать.
USERNAME_MAX_LENGTH = 255
_USERNAME_SUFFIX_ROOM = 8

# Сколько раз пробуем разойтись с занятым логином. Упереться в потолок можно
# только на сотнях полных однофамильцев подряд — тогда честнее ошибка, чем
# бесконечный цикл.
MAX_USERNAME_ATTEMPTS = 50


def generate_password() -> str:
    """Возвращает пароль, в котором заведомо есть строчная, прописная и цифра.

    Без этой гарантии случайная строка изредка выходит односоставной, и её
    отвергает проверка сложности на стороне, куда пароль потом вводят.
    """
    required = [
        secrets.choice(_LOWER),
        secrets.choice(_UPPER),
        secrets.choice(_DIGITS),
    ]
    rest = [
        secrets.choice(PASSWORD_ALPHABET)
        for _ in range(PASSWORD_LENGTH - len(required))
    ]
    chars = required + rest
    # Перемешиваем, иначе первые три символа всегда шли бы в одном порядке.
    for index in range(len(chars) - 1, 0, -1):
        swap = secrets.randbelow(index + 1)
        chars[index], chars[swap] = chars[swap], chars[index]
    return "".join(chars)


def username_base(surname: str, full_name: str, profile_id: int) -> str:
    """Собирает основу логина из фамилии: «Иванов» -> «ivanov».

    Формат выбран под то, что уже лежит в базе: логины заводили именно по
    фамилии. Пустая фамилия — не редкость (профиль-заготовка), поэтому по
    очереди пробуем `surname`, первое слово `full_name` и, если и его нет,
    возвращаем `user{id}`: логин обязан быть у каждой учётной записи.
    """
    source = (surname or "").strip()
    if not source:
        source = (full_name or "").strip().split(" ")[0]
    candidate = re.sub(r"[^a-z0-9]", "", transliterate(source).lower())
    if not candidate:
        return f"user{profile_id}"
    return candidate[: USERNAME_MAX_LENGTH - _USERNAME_SUFFIX_ROOM]


async def unique_username(
    base: str, taken: Callable[[str], Awaitable[bool]]
) -> str:
    """Разводит однофамильцев числовым суффиксом: ivanov, ivanov2, ivanov3.

    С логином «только фамилия» коллизия — штатный случай, а не авария, поэтому
    суффикс начинается сразу с 2 и растёт, пока логин занят.
    """
    if not await taken(base):
        return base
    for suffix in range(2, MAX_USERNAME_ATTEMPTS + 2):
        candidate = f"{base}{suffix}"
        if not await taken(candidate):
            return candidate
    raise ValueError(f"не удалось подобрать свободный логин для «{base}»")
