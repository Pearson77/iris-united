from __future__ import annotations

import re
from collections.abc import Awaitable, Callable


_CYRILLIC_MAP = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}


def transliterate(value: str) -> str:
    out: list[str] = []
    for ch in value:
        lower = ch.lower()
        mapped = _CYRILLIC_MAP.get(lower)
        if mapped is None:
            out.append(ch)
        elif ch.isupper():
            out.append(mapped.upper())
        else:
            out.append(mapped)
    return "".join(out)


def slugify(value: str) -> str:
    ascii_value = transliterate(value or "").lower()
    ascii_value = re.sub(r"[^a-z0-9]+", "-", ascii_value)
    return ascii_value.strip("-") or "item"


async def unique_slug(
    base: str,
    exists: Callable[[str], Awaitable[bool]],
    *,
    current: str | None = None,
) -> str:
    candidate = slugify(base)
    if current is not None and candidate == current:
        return candidate
    suffix = 1
    unique = candidate
    while await exists(unique):
        suffix += 1
        unique = f"{candidate}-{suffix}"
    return unique
