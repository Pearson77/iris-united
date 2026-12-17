"""Транслитерация русских имён для сопоставления авторов.

Дословный перенос `internal/matching/translit.go` портала отчётности: внешние
источники (OpenAlex, ORCID, CrossRef) пишут авторов латиницей, и одна фамилия
встречается в нескольких системах транслитерации сразу.
"""

from __future__ import annotations

import unicodedata

# GOST 7.79-2000 System B.
GOST_MAP: dict[str, str] = {
    "А": "A", "а": "a", "Б": "B", "б": "b", "В": "V", "в": "v",
    "Г": "G", "г": "g", "Д": "D", "д": "d", "Е": "E", "е": "e",
    "Ё": "Yo", "ё": "yo", "Ж": "Zh", "ж": "zh", "З": "Z", "з": "z",
    "И": "I", "и": "i", "Й": "J", "й": "j", "К": "K", "к": "k",
    "Л": "L", "л": "l", "М": "M", "м": "m", "Н": "N", "н": "n",
    "О": "O", "о": "o", "П": "P", "п": "p", "Р": "R", "р": "r",
    "С": "S", "с": "s", "Т": "T", "т": "t", "У": "U", "у": "u",
    "Ф": "F", "ф": "f", "Х": "X", "х": "x", "Ц": "Cz", "ц": "cz",
    "Ч": "Ch", "ч": "ch", "Ш": "Sh", "ш": "sh", "Щ": "Shh", "щ": "shh",
    "Ъ": "``", "ъ": "``", "Ы": "Y'", "ы": "y'", "Ь": "`", "ь": "`",
    "Э": "E'", "э": "e'", "Ю": "Yu", "ю": "yu", "Я": "Ya", "я": "ya",
}

# Транслитерация МВД/ФМС (загранпаспорт).
PASSPORT_MVD_MAP: dict[str, str] = {
    "А": "A", "а": "a", "Б": "B", "б": "b", "В": "V", "в": "v",
    "Г": "G", "г": "g", "Д": "D", "д": "d", "Е": "E", "е": "e",
    "Ё": "E", "ё": "e", "Ж": "ZH", "ж": "zh", "З": "Z", "з": "z",
    "И": "I", "и": "i", "Й": "I", "й": "i", "К": "K", "к": "k",
    "Л": "L", "л": "l", "М": "M", "м": "m", "Н": "N", "н": "n",
    "О": "O", "о": "o", "П": "P", "п": "p", "Р": "R", "р": "r",
    "С": "S", "с": "s", "Т": "T", "т": "t", "У": "U", "у": "u",
    "Ф": "F", "ф": "f", "Х": "KH", "х": "kh", "Ц": "TS", "ц": "ts",
    "Ч": "CH", "ч": "ch", "Ш": "SH", "ш": "sh", "Щ": "SHCH", "щ": "shch",
    "Ъ": "", "ъ": "", "Ы": "Y", "ы": "y", "Ь": "", "ь": "",
    "Э": "E", "э": "e", "Ю": "IU", "ю": "iu", "Я": "IA", "я": "ia",
}

# ISO 9:1995 (ГОСТ 7.79 System A).
ISO_R9_MAP: dict[str, str] = {
    "А": "A", "а": "a", "Б": "B", "б": "b", "В": "V", "в": "v",
    "Г": "G", "г": "g", "Д": "D", "д": "d", "Е": "E", "е": "e",
    "Ё": "Ë", "ё": "ë", "Ж": "Ž", "ж": "ž", "З": "Z", "з": "z",
    "И": "I", "и": "i", "Й": "J", "й": "j", "К": "K", "к": "k",
    "Л": "L", "л": "l", "М": "M", "м": "m", "Н": "N", "н": "n",
    "О": "O", "о": "o", "П": "P", "п": "p", "Р": "R", "р": "r",
    "С": "S", "с": "s", "Т": "T", "т": "t", "У": "U", "у": "u",
    "Ф": "F", "ф": "f", "Х": "H", "х": "h", "Ц": "C", "ц": "c",
    "Ч": "Č", "ч": "č", "Ш": "Š", "ш": "š", "Щ": "Ŝ", "щ": "ŝ",
    "Ъ": "ʺ", "ъ": "ʺ", "Ы": "Y", "ы": "y", "Ь": "ʹ", "ь": "ʹ",
    "Э": "È", "э": "è", "Ю": "Û", "ю": "û", "Я": "Â", "я": "â",
}


def _transliterate(value: str, char_map: dict[str, str]) -> str:
    return "".join(char_map.get(ch, ch) for ch in value)


def translit_gost(value: str) -> str:
    return _transliterate(value, GOST_MAP)


def translit_passport(value: str) -> str:
    return _transliterate(value, PASSPORT_MVD_MAP)


def translit_iso(value: str) -> str:
    return _transliterate(value, ISO_R9_MAP)


def is_cyrillic(value: str) -> bool:
    return any("CYRILLIC" in unicodedata.name(ch, "") for ch in value)


def simplify_latin(value: str) -> str:
    """Оставляет только базовую латиницу, цифры, пробел и дефис."""
    return "".join(
        ch
        for ch in value
        if ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch in " -"
    )


def _append_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def generate_variants(name: str) -> list[str]:
    """Все варианты транслитерации кириллического имени; латиница -- как есть."""
    if not is_cyrillic(name):
        return [name]
    variants = [name]
    _append_unique(variants, translit_gost(name))
    passport = translit_passport(name)
    _append_unique(variants, passport)
    _append_unique(variants, translit_iso(name))
    _append_unique(variants, simplify_latin(passport))
    return variants


def normalize_name(name: str) -> str:
    """trim + lower + схлопнутые пробелы."""
    return " ".join(name.strip().lower().split())
