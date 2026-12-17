"""Нормализация названий, DOI и полей находок.

Перенос вспомогательных функций портала: `titles.go` (sanitizeTitle),
`sync.go` (cleanDOI, normTitleKey) и `syncinbox.go` (raw*, splitAuthors,
mapPublicationType).
"""

from __future__ import annotations

import html
import re
import unicodedata
from typing import Any

# --- sanitize_title (titles.go) ----------------------------------------------
_KNOWN_TAG = (
    r"(?:b|i|u|s|em|strong|sub|sup|inf|sc|scp|tt|span|small|big|br|hr|"
    r"italic|bold|underline|overline|monospace|roman|sans-serif|small-caps|fixed-case|"
    r"inline-formula|disp-formula|tex-math|chem-struct|chem-struct-wrap|alternatives|"
    r"alt-text|inline-graphic|graphic|strike|emphasis|label|"
    r"mml:[a-z0-9-]+|jats:[a-z0-9-]+|xref|named-content|styled-content|ext-link)"
)
_RE_SUB = re.compile(r"<(?:sub|inf)\b[^>]*>(.*?)</(?:sub|inf)>", re.I | re.S)
_RE_SUP = re.compile(r"<sup\b[^>]*>(.*?)</sup>", re.I | re.S)
_RE_ANY_TAG = re.compile(
    r"</[a-zA-Z][a-zA-Z0-9:._-]*\s*>|</?" + _KNOWN_TAG + r"\b[^>]*>", re.I | re.S
)
_RE_SPACES = re.compile(r"\s+")

_SUB = str.maketrans({
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄", "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
    "+": "₊", "-": "₋", "−": "₋", "=": "₌", "(": "₍", ")": "₎",
    "a": "ₐ", "e": "ₑ", "h": "ₕ", "i": "ᵢ", "j": "ⱼ", "k": "ₖ", "l": "ₗ", "m": "ₘ",
    "n": "ₙ", "o": "ₒ", "p": "ₚ", "r": "ᵣ", "s": "ₛ", "t": "ₜ", "u": "ᵤ", "v": "ᵥ", "x": "ₓ",
})
_SUP = str.maketrans({
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "−": "⁻", "=": "⁼", "(": "⁽", ")": "⁾", "n": "ⁿ", "i": "ⁱ",
})


def sanitize_title(value: str) -> str:
    """Снимает JATS/HTML-разметку формул: «H<sub>2</sub>O» -> «H₂O». Идемпотентна."""
    if not value or ("<" not in value and "&" not in value):
        return (value or "").strip()
    value = html.unescape(value)
    value = _RE_SUB.sub(lambda m: _RE_ANY_TAG.sub("", m.group(1)).translate(_SUB), value)
    value = _RE_SUP.sub(lambda m: _RE_ANY_TAG.sub("", m.group(1)).translate(_SUP), value)
    value = _RE_ANY_TAG.sub("", value)
    value = _RE_SPACES.sub(" ", value)
    return value.strip()


# --- DOI / ключ названия (sync.go) -------------------------------------------
_DOI_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi:",
)
DOI_RE = re.compile(r"^10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+$")
ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$")


def clean_doi(doi: str) -> str:
    doi = (doi or "").strip().lower()
    for prefix in _DOI_PREFIXES:
        if doi.startswith(prefix):
            doi = doi[len(prefix):]
    return doi.strip()


def strip_openalex_prefix(value: str) -> str:
    value = (value or "").strip()
    for prefix in ("https://openalex.org/", "http://openalex.org/"):
        if value.startswith(prefix):
            return value[len(prefix):]
    return value


def norm_title_key(value: str) -> str:
    """Ключ дедупа: без разметки, нижний регистр, ё->е, всё небуквенное -- пробел."""
    value = sanitize_title(value or "").strip().lower()
    if not value:
        return ""
    out: list[str] = []
    space = False
    for ch in value:
        if ch == "ё":
            ch = "е"
        category = unicodedata.category(ch)
        if category.startswith("L") or category.startswith("N"):
            if space and out:
                out.append(" ")
            space = False
            out.append(ch)
        else:
            space = True
    return "".join(out)


# --- raw_data (syncinbox.go) -------------------------------------------------

def raw_string(raw: dict[str, Any] | None, key: str) -> str:
    if not raw:
        return ""
    value = raw.get(key)
    return value.strip() if isinstance(value, str) else ""


def raw_year(raw: dict[str, Any] | None) -> int | None:
    if not raw:
        return None
    for key in ("publication_year", "year"):
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            if value > 0:
                return int(value)
        elif isinstance(value, str):
            match = re.match(r"\s*(\d+)", value)
            if match and int(match.group(1)) > 0:
                return int(match.group(1))
    return None


def raw_int(raw: dict[str, Any] | None, key: str) -> int | None:
    if not raw or key not in raw:
        return None
    value = raw[key]
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        match = re.match(r"\s*(-?\d+)", value)
        if match:
            return int(match.group(1))
    return None


def raw_first_issn(raw: dict[str, Any] | None) -> str:
    if not raw:
        return ""
    value = raw.get("issn")
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
        return ""
    if isinstance(value, str):
        return value.strip()
    return ""


def split_authors(value: str) -> list[str]:
    value = (value or "").strip()
    if not value:
        return []
    sep = ";"
    if ";" not in value and "," in value:
        sep = ","
    return [part.strip() for part in value.split(sep) if part.strip()]


def author_count_of(authors: str) -> int:
    return len(split_authors(authors)) or 1


def truncate(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit]


def map_publication_type(raw_type: str) -> str:
    kind = (raw_type or "").strip().lower()
    if kind in ("article", "journal-article"):
        return "ARTICLE"
    if kind in ("conference-paper", "conf_paper", "proceedings-article", "proceedings"):
        return "CONF_PAPER"
    if kind in ("monograph", "book"):
        return "MONOGRAPH"
    if kind in ("preprint", "posted-content"):
        return "PREPRINT"
    if kind in ("book-chapter", "collection", "edited-book"):
        return "COLLECTION"
    if kind == "abstract":
        return "ABSTRACT"
    return "OTHER"
