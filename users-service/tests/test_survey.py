"""Опрос поступивших: каталог вопросов, запись ответов и вкладка карточки.

Опрос ведёт бот, но вопросы и ответы живут здесь: он отвечает за разговор, а не за
то, о чём спрашивают. Проверяется то, на что бот опирается, — «где человек
остановился», переписывание ответа при возврате к вопросу и отличие пропуска от
«ещё не дошёл».
"""

from __future__ import annotations

import pytest

from src.api.routers.internal import (
    SurveyAnswerIn,
    SurveyStateIn,
    survey_answer,
    survey_questions,
    survey_state,
)
from src.api.routers.profiles import get_profile_survey
from src.db.models import STUDENT_ROLE
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import (
    DirectionRepository,
    StudyGroupRepository,
    SubdivisionRepository,
)
from src.repositories.survey_repository import SurveyRepository
from src.resources import student_survey
from src.services.policy import build_context


async def _make_student(session, full_name: str = "Петров Пётр Петрович") -> int:
    roles = RoleRepository(session)
    await roles.ensure_seed()
    await session.commit()
    student = await roles.get_by_code(STUDENT_ROLE)
    repo = ProfileRepository(session)
    profile = await repo.create(full_name=full_name)
    await repo.set_roles(profile, [student.id])
    profile_id = profile.id
    await session.commit()
    return profile_id


async def _make_group(session, *, max_chat_link: str = ""):
    subs = SubdivisionRepository(session)
    sub = await subs.create(
        name="Кафедра ИКБО",
        type="department",
        slug=await subs.make_slug("Кафедра ИКБО"),
    )
    dirs = DirectionRepository(session)
    direction = await dirs.create(
        name="Программная инженерия",
        code="09.03.04",
        group_prefix="ИКБО",
        slug=await dirs.make_slug("Программная инженерия"),
        subdivision_id=sub.id,
    )
    groups = StudyGroupRepository(session)
    group = await groups.create(
        title="ИКБО-01-26",
        slug=await groups.make_slug("ИКБО-01-26"),
        direction_id=direction.id,
        max_chat_link=max_chat_link,
    )
    await session.commit()
    return group


# --- каталог ---------------------------------------------------------------------------


def test_catalogue_ids_fit_a_telegram_callback_payload():
    """`sv:t:{qid}:{oid}` должен уместиться в 64 байта `callback_data`."""
    for question in student_survey.SURVEY_QUESTIONS:
        for option in question.options:
            payload = f"sv:t:{question.id}:{option.id}"
            assert len(payload.encode()) <= 64


def test_catalogue_ids_are_unique_within_a_question():
    for question in student_survey.SURVEY_QUESTIONS:
        ids = [option.id for option in question.options]
        assert len(ids) == len(set(ids))
    assert len({q.id for q in student_survey.SURVEY_QUESTIONS}) == (
        student_survey.TOTAL_QUESTIONS
    )


def test_choice_questions_carry_options_and_text_questions_do_not():
    for question in student_survey.SURVEY_QUESTIONS:
        assert question.is_choice == bool(question.options)
        assert not question.multiple or question.is_choice


@pytest.mark.asyncio
async def test_questions_endpoint_returns_the_whole_catalogue():
    payload = await survey_questions()
    assert len(payload["items"]) == student_survey.TOTAL_QUESTIONS
    assert payload["items"][0]["id"] == student_survey.SURVEY_QUESTIONS[0].id


# --- прохождение -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_state_starts_at_the_first_question(db_session):
    profile_id = await _make_student(db_session)

    state = await survey_state(SurveyStateIn(profile_id=profile_id), session=db_session)

    assert state["next_question"]["id"] == student_survey.SURVEY_QUESTIONS[0].id
    assert state["answered_count"] == 0
    assert state["completed"] is False


@pytest.mark.asyncio
async def test_state_carries_the_group_chat_link(db_session):
    """Ссылку на чат группы бот отправляет в конце опроса — берёт её отсюда."""
    profile_id = await _make_student(db_session)
    link = "https://max.ru/join/token"
    group = await _make_group(db_session, max_chat_link=link)

    without_group = await survey_state(
        SurveyStateIn(profile_id=profile_id), session=db_session
    )
    assert without_group["chat_link"] == ""

    repo = ProfileRepository(db_session)
    await repo.set_study_group((await repo.get_by_ids([profile_id]))[0], group.id)
    await db_session.commit()

    state = await survey_state(SurveyStateIn(profile_id=profile_id), session=db_session)
    assert state["chat_link"] == link


@pytest.mark.asyncio
async def test_answer_advances_to_the_next_question(db_session):
    profile_id = await _make_student(db_session)
    first, second = student_survey.SURVEY_QUESTIONS[:2]

    result = await survey_answer(
        SurveyAnswerIn(
            profile_id=profile_id,
            question_id=first.id,
            option_ids=[first.options[0].id],
        ),
        session=db_session,
    )

    assert result["status"] == "ok"
    assert result["next_question"]["id"] == second.id
    assert result["answered_count"] == 1


@pytest.mark.asyncio
async def test_skipped_question_is_not_asked_again(db_session):
    profile_id = await _make_student(db_session)
    first = student_survey.SURVEY_QUESTIONS[0]

    await survey_answer(
        SurveyAnswerIn(profile_id=profile_id, question_id=first.id, skipped=True),
        session=db_session,
    )
    state = await survey_state(SurveyStateIn(profile_id=profile_id), session=db_session)

    assert state["next_question"]["id"] != first.id
    saved = await SurveyRepository(db_session).get(profile_id, first.id)
    assert saved.skipped is True
    assert saved.option_ids == []


@pytest.mark.asyncio
async def test_returning_to_a_question_rewrites_the_answer(db_session):
    profile_id = await _make_student(db_session)
    first = student_survey.SURVEY_QUESTIONS[0]

    await survey_answer(
        SurveyAnswerIn(
            profile_id=profile_id,
            question_id=first.id,
            option_ids=[first.options[0].id],
        ),
        session=db_session,
    )
    await survey_answer(
        SurveyAnswerIn(
            profile_id=profile_id,
            question_id=first.id,
            option_ids=[first.options[1].id, first.options[2].id],
        ),
        session=db_session,
    )

    saved = await SurveyRepository(db_session).list_for_profile(profile_id)
    assert len(saved) == 1
    assert saved[0].option_ids == [first.options[1].id, first.options[2].id]


@pytest.mark.asyncio
async def test_unknown_option_codes_are_dropped(db_session):
    profile_id = await _make_student(db_session)
    first = student_survey.SURVEY_QUESTIONS[0]

    await survey_answer(
        SurveyAnswerIn(
            profile_id=profile_id,
            question_id=first.id,
            option_ids=[first.options[0].id, "o999"],
        ),
        session=db_session,
    )

    saved = await SurveyRepository(db_session).get(profile_id, first.id)
    assert saved.option_ids == [first.options[0].id]


@pytest.mark.asyncio
async def test_unknown_question_is_refused_without_writing(db_session):
    profile_id = await _make_student(db_session)

    result = await survey_answer(
        SurveyAnswerIn(profile_id=profile_id, question_id="q999", text="привет"),
        session=db_session,
    )

    assert result["status"] == "unknown_question"
    assert await SurveyRepository(db_session).list_for_profile(profile_id) == []


@pytest.mark.asyncio
async def test_completed_survey_has_no_next_question(db_session):
    profile_id = await _make_student(db_session)
    for question in student_survey.SURVEY_QUESTIONS:
        await survey_answer(
            SurveyAnswerIn(
                profile_id=profile_id, question_id=question.id, skipped=True
            ),
            session=db_session,
        )

    state = await survey_state(SurveyStateIn(profile_id=profile_id), session=db_session)

    assert state["completed"] is True
    assert state["next_question"] is None
    assert state["answered_count"] == student_survey.TOTAL_QUESTIONS


# --- вкладка карточки ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_profile_tab_shows_answers_with_question_text(db_session):
    profile_id = await _make_student(db_session)
    choice = student_survey.SURVEY_QUESTIONS[0]
    free_text = next(q for q in student_survey.SURVEY_QUESTIONS if not q.is_choice)
    await survey_answer(
        SurveyAnswerIn(
            profile_id=profile_id,
            question_id=choice.id,
            option_ids=[choice.options[1].id, choice.options[0].id],
        ),
        session=db_session,
    )
    await survey_answer(
        SurveyAnswerIn(
            profile_id=profile_id, question_id=free_text.id, text="  потому что  "
        ),
        session=db_session,
    )

    profile = await ProfileRepository(db_session).get_by_id(profile_id)
    context = build_context({"structure.profiles.view.global"}, profile)
    payload = await get_profile_survey(
        profile_id, session=db_session, context=context
    )

    by_id = {item["question_id"]: item for item in payload["items"]}
    assert payload["total"] == student_survey.TOTAL_QUESTIONS
    assert payload["answered_count"] == 2
    assert by_id[choice.id]["question"] == choice.text
    # Порядок вариантов — каталожный, а не тот, в котором их нажимали.
    assert by_id[choice.id]["options"] == [
        choice.options[0].text,
        choice.options[1].text,
    ]
    assert by_id[free_text.id]["text"] == "потому что"
    untouched = next(
        item for item in payload["items"] if not item["answered"]
    )
    assert untouched["skipped"] is False
