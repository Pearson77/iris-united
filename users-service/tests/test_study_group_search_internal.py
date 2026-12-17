"""Подбор учебной группы по вводу человека: `/internal/study-groups/search`.

Название группы человек пишет боту как придётся — с дефисами, пробелами или без
разделителей вовсе, — поэтому сравнение идёт по сжатой форме, а не по `ilike`.
"""

from __future__ import annotations

import pytest

from src.api.routers.internal import StudyGroupSearchIn, study_groups_search
from src.db.models import Direction, StudyGroup, Subdivision
from src.repositories.structure_repository import compact_group_title


async def _seed_groups(session, titles: list[str]) -> dict[str, int]:
    subdivision = Subdivision(name="Кафедра ИП", slug="sub", type="department")
    session.add(subdivision)
    await session.flush()
    direction = Direction(
        name="Направление", slug="dir", subdivision_id=subdivision.id
    )
    session.add(direction)
    await session.flush()
    ids: dict[str, int] = {}
    for index, title in enumerate(titles):
        group = StudyGroup(
            title=title, slug=f"grp-{index}", direction_id=direction.id, course=1
        )
        session.add(group)
        await session.flush()
        ids[title] = group.id
    await session.commit()
    return ids


@pytest.mark.parametrize(
    "written",
    ["ИКБО-01-24", "икбо 01 24", "ИКБО01-24", "  икбо—01—24  ", "икбо.01.24"],
)
def test_compact_title_ignores_separators_and_case(written):
    assert compact_group_title(written) == compact_group_title("ИКБО-01-24")


def test_compact_title_keeps_letters_apart():
    assert compact_group_title("ИКБО-01-24м") != compact_group_title("ИКБО-01-24")


@pytest.mark.asyncio
async def test_exact_match_wins_over_a_longer_neighbour(db_session):
    ids = await _seed_groups(db_session, ["ИКБО-01-24", "ИКБО-01-24м"])

    result = await study_groups_search(
        StudyGroupSearchIn(query="икбо 01 24"), session=db_session
    )

    # Точное совпадение отменяет остальные: иначе бот спрашивал бы выбор там, где
    # выбора нет.
    assert [item["id"] for item in result["items"]] == [ids["ИКБО-01-24"]]
    assert result["truncated"] is False


@pytest.mark.asyncio
async def test_prefix_match_offers_every_candidate(db_session):
    await _seed_groups(db_session, ["ИКБО-01-24", "ИКБО-02-24", "ИВБО-01-24"])

    result = await study_groups_search(
        StudyGroupSearchIn(query="ИКБО"), session=db_session
    )

    assert [item["title"] for item in result["items"]] == ["ИКБО-01-24", "ИКБО-02-24"]


@pytest.mark.asyncio
async def test_substring_match_is_the_last_resort(db_session):
    await _seed_groups(db_session, ["ИКБО-01-24"])

    result = await study_groups_search(
        StudyGroupSearchIn(query="01-24"), session=db_session
    )

    assert [item["title"] for item in result["items"]] == ["ИКБО-01-24"]


@pytest.mark.asyncio
async def test_too_many_matches_are_reported_as_truncated(db_session):
    await _seed_groups(db_session, [f"ИКБО-0{n}-24" for n in range(1, 6)])

    result = await study_groups_search(
        StudyGroupSearchIn(query="ИК", limit=2), session=db_session
    )

    assert len(result["items"]) == 2
    assert result["truncated"] is True


@pytest.mark.asyncio
async def test_empty_query_matches_nothing(db_session):
    await _seed_groups(db_session, ["ИКБО-01-24"])

    result = await study_groups_search(
        StudyGroupSearchIn(query="   "), session=db_session
    )

    # Пустой ввод не должен означать «подойдёт любая»: иначе первая же группа
    # справочника стала бы ответом на молчание.
    assert result["items"] == []


@pytest.mark.asyncio
async def test_unknown_title_matches_nothing(db_session):
    await _seed_groups(db_session, ["ИКБО-01-24"])

    result = await study_groups_search(
        StudyGroupSearchIn(query="ЗЗЗ-99-99"), session=db_session
    )

    assert result["items"] == []
