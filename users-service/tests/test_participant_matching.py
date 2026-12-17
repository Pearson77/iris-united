"""Матчинг участников мероприятия с профилями студентов.

Проверяется ровно то, ради чего матчинг существует: не приписать участие
однофамильцу и не потерять человека из-за опечатки. Обе ошибки одинаково тихие
— в интерфейсе они выглядят как правдоподобная цифра.
"""

from __future__ import annotations

import pytest
import pytest_asyncio

from src.services.participant_matching import (
    MATCH_AMBIGUOUS,
    MATCH_MATCHED,
    MATCH_NOT_FOUND,
    ParticipantMatcher,
    ParticipantRow,
)


@pytest_asyncio.fixture
async def org(db_session):
    """Две группы: в первой — однофамильцы, во второй — тёзка из первой."""
    from src.db.models import Direction, Profile, StudyGroup, Subdivision

    subdivision = Subdivision(name="Кафедра ЦАТ", slug="cat", short_name="ЦАТ")
    db_session.add(subdivision)
    await db_session.flush()

    direction = Direction(
        name="Информатика", code="09.03.01", slug="informatics",
        subdivision_id=subdivision.id, group_prefix="ИКБО",
    )
    db_session.add(direction)
    await db_session.flush()

    first = StudyGroup(title="ИКБО-01-24", slug="ikbo-01-24", direction_id=direction.id)
    second = StudyGroup(title="ИКБО-04-24", slug="ikbo-04-24", direction_id=direction.id)
    db_session.add_all([first, second])
    await db_session.flush()

    people = [
        Profile(full_name="Иванов Иван Иванович", surname="Иванов",
                first_name="Иван", patronymic="Иванович", study_group_id=first.id),
        Profile(full_name="Иванов Игорь Ильич", surname="Иванов",
                first_name="Игорь", patronymic="Ильич", study_group_id=first.id),
        Profile(full_name="Петрова Анна Сергеевна", surname="Петрова",
                first_name="Анна", patronymic="Сергеевна", study_group_id=first.id),
        # Полный тёзка из другой группы — то, ради чего в списке есть колонка
        # «Группа».
        Profile(full_name="Петрова Анна Сергеевна", surname="Петрова",
                first_name="Анна", patronymic="Сергеевна", study_group_id=second.id),
    ]
    db_session.add_all(people)
    await db_session.commit()
    return {"first": first, "second": second, "people": people}


async def match_one(db_session, full_name: str, group_title: str = ""):
    matcher = ParticipantMatcher(db_session)
    rows = [ParticipantRow(full_name=full_name, group_title=group_title, row_number=1)]
    return (await matcher.match(rows))[0]


@pytest.mark.asyncio
async def test_directory_fallback_uses_a_bounded_number_of_queries(db_session,org):
    from sqlalchemy import event
    engine=db_session.bind.sync_engine
    group=org['first'].title
    db_session.expunge_all()
    queries=[]
    def record(*args):queries.append(args[2])
    event.listen(engine,'before_cursor_execute',record)
    try:
        result=await match_one(db_session,'Неизвестный Тестовый Человек',group)
        assert result.match_status==MATCH_NOT_FOUND
        assert len(queries)<=4
    finally:
        event.remove(engine,'before_cursor_execute',record)


class TestExactNames:
    @pytest.mark.asyncio
    @pytest.mark.parametrize('name',['Иванов И.И.','Иванов И. И.','Иванов И И','Иванов ИИ'])
    async def test_global_initials_are_ambiguous_when_people_share_initials(self,db_session,org,name):
        result=await match_one(db_session,name,org['second'].title)
        assert result.match_status==MATCH_AMBIGUOUS
        assert len(result.candidates)==2

    @pytest.mark.asyncio
    async def test_typo_in_other_group_suggests_candidate_instead_of_guessing(self,db_session,org):
        result=await match_one(db_session,'Иванов Иваан Иванович',org['second'].title)
        assert result.match_status==MATCH_AMBIGUOUS
        assert result.profile_id is None

    @pytest.mark.asyncio
    async def test_exact_unique_name_survives_incorrect_existing_group(self, db_session, org):
        result = await match_one(db_session, 'Иванов Иван Иванович', org['second'].title)
        assert result.match_status == MATCH_MATCHED
        assert result.profile_id == org['people'][0].id
        assert result.study_group_id == org['first'].id

    @pytest.mark.asyncio
    async def test_full_name_and_group_resolve_a_person(self, db_session, org):
        result = await match_one(db_session, "Петрова Анна Сергеевна", "ИКБО-01-24")
        assert result.match_status == MATCH_MATCHED
        assert result.profile_id == org["people"][2].id
        assert result.study_group_id == org["first"].id

    @pytest.mark.asyncio
    async def test_group_written_loosely_still_resolves(self, db_session, org):
        # «икбо 01 24» — то, как группу пишут в списках, набранных руками.
        result = await match_one(db_session, "Петрова Анна Сергеевна", "икбо 01 24")
        assert result.match_status == MATCH_MATCHED
        assert result.study_group_id == org["first"].id

    @pytest.mark.asyncio
    async def test_initials_resolve_inside_a_group(self, db_session, org):
        result = await match_one(db_session, "Петрова А. С.", "ИКБО-01-24")
        assert result.match_status == MATCH_MATCHED
        assert result.profile_id == org["people"][2].id


class TestAmbiguity:
    @pytest.mark.asyncio
    async def test_namesakes_in_one_group_are_not_guessed(self, db_session, org):
        # «Иванов И. И.» подходит и Ивану Ивановичу, и Игорю Ильичу. Выбрать за
        # человека здесь нельзя: ошибка тихая и портит «уникальных студентов».
        result = await match_one(db_session, "Иванов И. И.", "ИКБО-01-24")
        assert result.match_status == MATCH_AMBIGUOUS
        assert len(result.candidates) == 2

    @pytest.mark.asyncio
    async def test_same_name_in_two_groups_is_split_by_the_group_column(
        self, db_session, org
    ):
        first = await match_one(db_session, "Петрова Анна Сергеевна", "ИКБО-01-24")
        second = await match_one(db_session, "Петрова Анна Сергеевна", "ИКБО-04-24")
        assert first.match_status == MATCH_MATCHED
        assert second.match_status == MATCH_MATCHED
        assert first.profile_id != second.profile_id

    @pytest.mark.asyncio
    async def test_without_a_group_a_full_namesake_stays_ambiguous(self, db_session, org):
        # Группы нет — различить двух Петровых нечем, и выдумывать нельзя.
        result = await match_one(db_session, "Петрова Анна Сергеевна", "")
        assert result.match_status == MATCH_AMBIGUOUS


class TestTypos:
    @pytest.mark.asyncio
    async def test_a_typo_inside_a_known_group_is_forgiven(self, db_session, org):
        # Круг кандидатов — одна группа, поэтому поправка на опечатку безопасна.
        result = await match_one(db_session, "Петрова Анна Сергевна", "ИКБО-01-24")
        assert result.match_status == MATCH_MATCHED
        assert result.profile_id == org["people"][2].id

    @pytest.mark.asyncio
    async def test_a_typo_without_a_group_is_not_forgiven(self, db_session, org):
        # По всему институту поправка на опечатку слишком легко попадает не в
        # того человека, поэтому вне группы её нет вовсе.
        result = await match_one(db_session, "Петрова Анна Сергевна", "")
        assert result.match_status == MATCH_AMBIGUOUS
        assert result.profile_id is None
        assert len(result.candidates) == 2


class TestMissing:
    @pytest.mark.asyncio
    async def test_unknown_person_is_reported_not_invented(self, db_session, org):
        result = await match_one(db_session, "Сидоров Сидор Сидорович", "ИКБО-01-24")
        assert result.match_status == MATCH_NOT_FOUND
        assert result.profile_id is None
        # Название группы возвращается всё равно: снимок строкой должен
        # сохраниться даже у нераспознанного участника.
        assert result.study_group_title == "ИКБО-01-24"

    @pytest.mark.asyncio
    async def test_unknown_group_falls_back_to_the_whole_institute(self, db_session, org):
        result = await match_one(db_session, "Иванов Иван Иванович", "ИКБО-99-99")
        assert result.match_status == MATCH_MATCHED
        assert result.profile_id == org["people"][0].id

    @pytest.mark.asyncio
    async def test_empty_name_is_not_matched_to_anyone(self, db_session, org):
        result = await match_one(db_session, "   ", "ИКБО-01-24")
        assert result.match_status == MATCH_NOT_FOUND


@pytest.mark.asyncio
async def test_batch_keeps_row_order_and_numbers(db_session, org):
    matcher = ParticipantMatcher(db_session)
    rows = [
        ParticipantRow(full_name="Петрова Анна Сергеевна", group_title="ИКБО-01-24", row_number=1),
        ParticipantRow(full_name="Сидоров Сидор", group_title="ИКБО-01-24", row_number=2),
        ParticipantRow(full_name="Иванов Иван Иванович", group_title="ИКБО-01-24", row_number=3),
    ]
    results = await matcher.match(rows)
    assert [r.row.row_number for r in results] == [1, 2, 3]
    assert [r.match_status for r in results] == [
        MATCH_MATCHED,
        MATCH_NOT_FOUND,
        MATCH_MATCHED,
    ]
