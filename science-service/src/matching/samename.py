"""Тот же ли это человек, что профиль сотрудника (перенос `samename.go`).

Узкая проверка, а не общий сопоставитель: нужна, чтобы не задвоить
сотрудника в строке авторов, когда источник уже его упомянул
(«Муханов С.А.», "S. A. Mukhanov", "Mukhanov, Sergey").
"""

from __future__ import annotations

from dataclasses import dataclass

from src.matching.fuzzy import initial_set
from src.matching.translit import generate_variants, normalize_name, simplify_latin


@dataclass(slots=True)
class _NamePos:
    text: str
    initial: bool


def same_author_as_profile(
    external: str,
    last_name: str,
    previous_last_name: str,
    first_name: str,
    patronymic: str,
) -> bool:
    external = external.strip()
    if not external or not last_name.strip():
        return False

    full_parts = [p.strip() for p in (last_name, first_name, patronymic) if p.strip()]
    if normalize_name(external) == normalize_name(" ".join(full_parts)):
        return True

    tokens = external.replace(",", " ").split()
    sur_idx = -1
    for i, tok in enumerate(tokens):
        if _token_matches_surname(tok, last_name, previous_last_name):
            sur_idx = i
            break
    if sur_idx < 0:
        return False

    positions: list[_NamePos] = []
    for i, tok in enumerate(tokens):
        if i == sur_idx:
            continue
        positions.extend(_split_name_token(tok))
    if not positions:
        return False

    prof_positions = [p.strip() for p in (first_name, patronymic) if p.strip()]
    if len(positions) > len(prof_positions):
        return False
    for i, pos in enumerate(positions):
        if pos.initial:
            if not _initials_overlap(pos.text, prof_positions[i]):
                return False
            continue
        if not _word_matches_name(pos.text, prof_positions[i]):
            return False
    return True


def _token_matches_surname(token: str, last_name: str, previous_last_name: str) -> bool:
    token = token.strip().strip(".")
    if not token:
        return False
    low = token.lower()
    sim = simplify_latin(token).lower()
    for sur in (last_name, previous_last_name):
        sur = sur.strip()
        if not sur:
            continue
        for variant in generate_variants(sur):
            if low == variant.lower():
                return True
            if sim and sim == simplify_latin(variant).lower():
                return True
    return False


def _split_name_token(tok: str) -> list[_NamePos]:
    trimmed = tok.strip().strip(".")
    if not trimmed:
        return []
    if "." in trimmed:
        return [_NamePos(p.strip(), True) for p in trimmed.split(".") if p.strip()]
    is_initial = "." in tok or len(trimmed) == 1 or (len(trimmed) == 2 and trimmed[1].isupper())
    return [_NamePos(trimmed, is_initial)]


def _word_matches_name(word: str, prof_name: str) -> bool:
    prof_name = prof_name.strip()
    if not prof_name:
        return False
    low = word.lower()
    sim = simplify_latin(word).lower()
    for variant in generate_variants(prof_name):
        if low == variant.lower():
            return True
        if sim and sim == simplify_latin(variant).lower():
            return True
    return False


def _initials_overlap(external_token: str, profile_name: str) -> bool:
    prof = initial_set(profile_name)
    return any(ini in prof for ini in initial_set(external_token))
