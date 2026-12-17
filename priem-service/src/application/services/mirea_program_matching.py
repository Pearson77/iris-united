from __future__ import annotations

import re
from typing import Any

from domain.models import DirectionSource


def normalize_text(value: object) -> str:
    text = str(value or "").lower().replace("ё", "е")
    return " ".join(re.findall(r"[0-9a-zа-я]+", text))


def _tokens(value: object) -> set[str]:
    return {token for token in normalize_text(value).split() if len(token) > 1}


def parse_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def competition_ids(competition: dict[str, Any]) -> set[str]:
    """Возвращает идентификаторы конкурсов."""
    raw_ids = competition.get("compIds")
    if not isinstance(raw_ids, list):
        return set()
    return {str(value) for value in raw_ids}


# "ВСЕГО с квотами и целевиками" = сумма заявлений по бюджетным конкурсам:
# общий конкурс (4), квота лиц с особыми правами (2), приём на целевое
# обучение (3), отдельная квота (7). БВИ (1) в сумму не входит, как и
# платные конкурсы (5/6).
BUDGET_COMP_TYPE_IDS = frozenset({2, 3, 4, 7})

# Платные конкурсы: общий платный конкурс (6) и платный БВИ (5). plan у обоих —
# одни и те же платные места программы, поэтому план берём только с типа 6
# (как бюджетный план — только с типа 4), а заявления суммируем по обоим.
PAID_COMP_TYPE_IDS = frozenset({5, 6})


def is_budget_competition(competition: dict[str, Any]) -> bool:
    return str(competition.get("compTypeId")) == "4"


def is_budget_admission_competition(competition: dict[str, Any]) -> bool:
    """Любой бюджетный конкурс (общий + БВИ + квоты + целевое), не платный."""
    return parse_int(competition.get("compTypeId")) in BUDGET_COMP_TYPE_IDS


def is_paid_competition(competition: dict[str, Any]) -> bool:
    return parse_int(competition.get("compTypeId")) == 6


def is_paid_admission_competition(competition: dict[str, Any]) -> bool:
    return parse_int(competition.get("compTypeId")) in PAID_COMP_TYPE_IDS


def is_target_competition(competition: dict[str, Any]) -> bool:
    return (
        str(competition.get("compTypeId")) == "3"
        or "целев" in str(competition.get("compType", "")).lower()
    )


def program_competitions(program: dict[str, Any]) -> list[dict[str, Any]]:
    """Возвращает конкурсы для образовательных программ."""
    competitions = program.get("competitions")
    if not isinstance(competitions, list):
        return []
    return [item for item in competitions if isinstance(item, dict)]


def program_matches_by_competition_id(
    source: DirectionSource, program: dict[str, Any]
) -> bool:
    """Группирует программы по идентификаторам конкурсов."""
    if not source.competition_id:
        return False
    source_competition_id = str(source.competition_id)
    return any(
        source_competition_id in competition_ids(competition)
        for competition in program_competitions(program)
    )


def program_matches_by_name(source: DirectionSource, program: dict[str, Any]) -> bool:
    """Группирует программы по названиям."""
    source_name = normalize_text(source.name)
    if not source_name:
        return False
    title = normalize_text(program.get("title"))
    subject = normalize_text(program.get("programSubjectTitle"))
    if source_name in title or source_name in subject:
        return True

    source_tokens = _tokens(source_name)
    if len(source_tokens) < 2:
        return False
    title_tokens = _tokens(title)
    subject_tokens = _tokens(subject)
    return source_tokens <= title_tokens or source_tokens <= subject_tokens


def program_matches_source(source: DirectionSource, program: dict[str, Any]) -> bool:
    """Проверяет соответствие программы источнику."""
    return program_matches_by_competition_id(
        source, program
    ) or program_matches_by_name(source, program)


def matched_programs_for_source(
    source: DirectionSource, programs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    # double-counts целевые места / целевые заявления.
    """Возвращает программы, сопоставленные источнику."""
    exact = [
        program
        for program in programs
        if program_matches_by_competition_id(source, program)
    ]
    if exact:
        return exact
    return [program for program in programs if program_matches_by_name(source, program)]


def budget_competitions_for_programs(
    programs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Возвращает бюджетные конкурсы для программ."""
    return [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_budget_competition(competition)
    ]


def budget_admission_competitions_for_programs(
    programs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Все бюджетные конкурсы программы: общий (4) + особая квота (2) + целевое (3)
    + отдельная квота (7). В отличие от `budget_competitions_for_programs` (только
    общий конкурс), нужен для подсчёта приоритетов/согласий по ВСЕМ спискам —
    иначе абитуриенты квот не попадают в «1/2 приоритет» и «Согласие и 1/2», а
    «ВСЕГО»/«Бюджетных мест» уже считаются по этому же набору {2,3,4,7}."""
    return [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_budget_admission_competition(competition)
    ]


def paid_competitions_for_programs(
    programs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Общие платные конкурсы (тип 6) — несут план платных мест и список абитуриентов."""
    return [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_paid_competition(competition)
    ]


def target_totals_for_programs(
    programs: list[dict[str, Any]],
) -> tuple[int | None, int | None]:
    """Возвращает целевые показатели для программ."""
    if not programs:
        return None, None
    competitions = [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_target_competition(competition)
    ]
    if not competitions:
        return 0, 0
    target_plan = sum(parse_int(item.get("plan")) or 0 for item in competitions)
    target_applications = sum(
        parse_int(item.get("applicationsCount")) or 0 for item in competitions
    )
    if target_plan <= 0:
        target_applications = 0
    return target_plan, target_applications


def budget_plan_for_competitions(competitions: list[dict[str, Any]]) -> int | None:
    """Возвращает план бюджетного приёма по конкурсам."""
    if not competitions:
        return None
    return sum(parse_int(item.get("plan")) or 0 for item in competitions)


def budget_plan_for_programs(programs: list[dict[str, Any]]) -> int | None:
    """План бюджетных мест = сумма plan по бюджетным конкурсам программы:
    общий конкурс (4) + особая квота (2) + целевое (3) + отдельная квота (7).
    БВИ (1) и платные (5/6) не входят. None — если бюджетных конкурсов нет."""
    competitions = [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_budget_admission_competition(competition)
    ]
    if not competitions:
        return None
    return sum(parse_int(item.get("plan")) or 0 for item in competitions)


def paid_plan_for_competitions(competitions: list[dict[str, Any]]) -> int | None:
    """Возвращает план платного приёма по конкурсам."""
    if not competitions:
        return None
    return sum(parse_int(item.get("plan")) or 0 for item in competitions)


def applications_total_for_programs(programs: list[dict[str, Any]]) -> int | None:
    """Всего заявлений с квотами и целевиками: сумма applicationsCount по всем
    бюджетным конкурсам сматченных программ. Платные конкурсы (compTypeId 5/6)
    не учитываются. None — если бюджетных конкурсов не нашлось (фолбэк вызывающего)."""
    competitions = [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_budget_admission_competition(competition)
    ]
    if not competitions:
        return None
    return sum(parse_int(item.get("applicationsCount")) or 0 for item in competitions)


def paid_applications_total_for_programs(programs: list[dict[str, Any]]) -> int | None:
    """Всего заявлений на платное: сумма applicationsCount по платным конкурсам
    (типы 5/6) сматченных программ. None — если платных конкурсов не нашлось
    (фолбэк вызывающего на число строк платного конкурса)."""
    competitions = [
        competition
        for program in programs
        for competition in program_competitions(program)
        if is_paid_admission_competition(competition)
    ]
    if not competitions:
        return None
    return sum(parse_int(item.get("applicationsCount")) or 0 for item in competitions)
