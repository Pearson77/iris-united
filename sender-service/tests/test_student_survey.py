"""Опрос поступивших: как бот ведёт его в мессенджере.

Вопросы и ответы живут в users-service — здесь проверяется разговор: как рисуется
клавиатура, что накапливают галочки, чем «Готово» отличается от «Пропустить» и как
опрос переживает потерю состояния.
"""

import pytest

from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.services.login_state import LoginStateStore
from src.services.student_survey_service import (
    DONE_LABEL,
    FINISHED_MESSAGE,
    SKIP_LABEL,
    StudentSurveyService,
    parse_survey_payload,
)
from src.services.users_client import UsersServiceError

PROFILE_ID = 7
USER_ID = 5

CHOICE_QUESTION = {
    "id": "q1",
    "order": 1,
    "text": "Ваши интересы и хобби",
    "multiple": True,
    "options": [
        {"id": "o1", "text": "Спорт"},
        {"id": "o2", "text": "Программирование"},
        {"id": "o3", "text": "Киберспорт"},
    ],
}

TEXT_QUESTION = {
    "id": "q2",
    "order": 2,
    "text": "Почему Вы выбрали РТУ МИРЭА?",
    "multiple": False,
    "options": [],
}


class FakeClient:
    def __init__(self):
        self.messages = []
        self.answers = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.messages.append({"target": target, "text": text, "keyboard": keyboard})
        return [{"message": {"body": {"mid": "m1"}}}]

    async def answer_callback(self, callback_id, notification=None, message=None):
        self.answers.append(
            {
                "callback_id": callback_id,
                "notification": notification,
                "message": message,
            }
        )


class FakeUsersClient:
    """Каталог вопросов и место в опросе — как их отдаёт users-service."""

    def __init__(self, questions=None, chat_link=""):
        self.questions = questions if questions is not None else [
            CHOICE_QUESTION,
            TEXT_QUESTION,
        ]
        self.answers = []
        self.chat_link = chat_link

    async def survey_questions(self):
        return self.questions

    async def survey_answer(
        self, profile_id, question_id, *, option_ids=None, text="", skipped=False
    ):
        self.answers.append(
            {
                "profile_id": profile_id,
                "question_id": question_id,
                "option_ids": list(option_ids or []),
                "text": text,
                "skipped": skipped,
            }
        )
        return {"status": "ok", **await self.survey_state(profile_id)}

    async def survey_state(self, profile_id):
        answered = {a["question_id"] for a in self.answers}
        upcoming = next(
            (q for q in self.questions if q["id"] not in answered), None
        )
        return {
            "next_question": upcoming,
            "answered_count": len(answered),
            "total": len(self.questions),
            "completed": upcoming is None,
            "chat_link": self.chat_link,
        }


def _service(channel=CHANNEL_MAX, questions=None, chat_link=""):
    client = FakeClient()
    users = FakeUsersClient(questions, chat_link=chat_link)
    state = LoginStateStore(None)
    service = StudentSurveyService(client, users, state, channel=channel)
    return service, client, users, state


def _buttons(message):
    rows = message["keyboard"][0]["payload"]["buttons"]
    return [(b["text"], b["payload"]) for row in rows for b in row]


def _answer_buttons(answer):
    body = answer["message"]
    keyboard = body.get("attachments") or body.get("keyboard") or []
    if not keyboard:
        return []
    rows = keyboard[0]["payload"]["buttons"]
    return [(b["text"], b["payload"]) for row in rows for b in row]


def test_parse_survey_payload():
    assert parse_survey_payload("sv:t:q1:o2") == ("t", "q1", "o2")
    assert parse_survey_payload("sv:d:q1") == ("d", "q1", "")
    assert parse_survey_payload("sv:s:q1") == ("s", "q1", "")
    assert parse_survey_payload("sv:t:") is None
    assert parse_survey_payload("sv:") is None
    assert parse_survey_payload("login:confirm:7") is None


# --- как задаётся вопрос ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_introduces_the_survey_and_asks_the_first_question():
    service, client, _users, state = _service()
    result = await service.start(USER_ID, PROFILE_ID)
    assert result == {"status": "asked", "question_id": "q1"}
    assert "Любой вопрос можно пропустить" in client.messages[0]["text"]
    question = client.messages[-1]
    assert question["text"].startswith("Ваши интересы и хобби")
    assert "Можно выбрать несколько" in question["text"]
    assert _buttons(question) == [
        ("Спорт", "sv:t:q1:o1"),
        ("Программирование", "sv:t:q1:o2"),
        ("Киберспорт", "sv:t:q1:o3"),
        (DONE_LABEL, "sv:d:q1"),
        (SKIP_LABEL, "sv:s:q1"),
    ]
    assert await state.get_survey_question(USER_ID) == "q1"


@pytest.mark.asyncio
async def test_a_free_text_question_offers_only_skip():
    service, client, _users, _state = _service(questions=[TEXT_QUESTION])
    await service.start(USER_ID, PROFILE_ID)
    assert _buttons(client.messages[-1]) == [(SKIP_LABEL, "sv:s:q2")]


# --- галочки ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_toggling_marks_options_and_does_not_save_anything_yet():
    service, client, users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o1", callback_id="cb")
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o3", callback_id="cb")

    labels = [text for text, _payload in _answer_buttons(client.answers[-1])]
    assert labels[:3] == ["✓ Спорт", "Программирование", "✓ Киберспорт"]
    assert await state.get_survey_choice(USER_ID, "q1") == ["o1", "o3"]
    # Промежуточная комбинация — ещё не ответ.
    assert users.answers == []


@pytest.mark.asyncio
async def test_toggling_the_same_option_twice_clears_it():
    service, _client, _users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o1", callback_id="cb")
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o1", callback_id="cb")
    assert await state.get_survey_choice(USER_ID, "q1") == []


@pytest.mark.asyncio
async def test_a_single_choice_question_replaces_the_previous_option():
    single = {**CHOICE_QUESTION, "multiple": False}
    service, _client, _users, state = _service(questions=[single, TEXT_QUESTION])
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o1", callback_id="cb")
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o2", callback_id="cb")
    assert await state.get_survey_choice(USER_ID, "q1") == ["o2"]


@pytest.mark.asyncio
async def test_an_unknown_option_is_ignored():
    service, _client, users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    result = await service.handle_callback(
        USER_ID, PROFILE_ID, "sv:t:q1:o99", callback_id="cb"
    )
    assert result == {"status": "ignored"}
    assert await state.get_survey_choice(USER_ID, "q1") == []
    assert users.answers == []


# --- сохранение и переход --------------------------------------------------------------


@pytest.mark.asyncio
async def test_done_saves_the_marks_and_moves_on():
    service, client, users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o2", callback_id="cb")
    result = await service.handle_callback(
        USER_ID, PROFILE_ID, "sv:d:q1", callback_id="cb"
    )

    assert result == {"status": "asked", "question_id": "q2"}
    assert users.answers == [
        {
            "profile_id": PROFILE_ID,
            "question_id": "q1",
            "option_ids": ["o2"],
            "text": "",
            "skipped": False,
        }
    ]
    # Клавиатура снята, а выбранное осталось видно в ленте.
    assert client.answers[-1]["message"]["attachments"] == []
    assert "Программирование" in client.answers[-1]["message"]["text"]
    assert await state.get_survey_choice(USER_ID, "q1") == []
    assert await state.get_survey_question(USER_ID) == "q2"


@pytest.mark.asyncio
async def test_done_without_a_single_mark_counts_as_a_skip():
    service, _client, users, _state = _service()
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:d:q1", callback_id="cb")
    assert users.answers[-1]["skipped"] is True
    assert users.answers[-1]["option_ids"] == []


@pytest.mark.asyncio
async def test_skip_records_the_skip_and_moves_on():
    service, client, users, _state = _service()
    await service.start(USER_ID, PROFILE_ID)
    result = await service.handle_callback(
        USER_ID, PROFILE_ID, "sv:s:q1", callback_id="cb"
    )
    assert result == {"status": "asked", "question_id": "q2"}
    assert users.answers[-1] == {
        "profile_id": PROFILE_ID,
        "question_id": "q1",
        "option_ids": [],
        "text": "",
        "skipped": True,
    }
    assert "пропущен" in client.answers[-1]["message"]["text"].lower()


@pytest.mark.asyncio
async def test_a_written_answer_is_saved_for_the_pending_question():
    service, _client, users, state = _service(questions=[TEXT_QUESTION])
    await service.start(USER_ID, PROFILE_ID)
    result = await service.handle_text(USER_ID, PROFILE_ID, "  Близко к дому  ")
    assert result == {"status": "completed", "chat_link": ""}
    assert users.answers[-1]["question_id"] == "q2"
    assert users.answers[-1]["text"] == "Близко к дому"
    assert await state.get_survey_question(USER_ID) is None


@pytest.mark.asyncio
async def test_text_outside_a_pending_question_is_left_alone():
    service, _client, users, _state = _service()
    result = await service.handle_text(USER_ID, PROFILE_ID, "просто сообщение")
    assert result == {"status": "ignored"}
    assert users.answers == []


@pytest.mark.asyncio
async def test_the_last_answer_finishes_the_survey():
    service, client, _users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:s:q1", callback_id="cb")
    result = await service.handle_callback(
        USER_ID, PROFILE_ID, "sv:s:q2", callback_id="cb"
    )
    assert result == {"status": "completed", "chat_link": ""}
    assert client.messages[-1]["text"] == FINISHED_MESSAGE
    assert await state.get_survey_question(USER_ID) is None


@pytest.mark.asyncio
async def test_the_group_chat_link_closes_the_survey():
    """Ссылка на чат группы — последним сообщением, уже после «спасибо»."""
    link = "https://max.ru/join/token"
    service, client, _users, _state = _service(questions=[TEXT_QUESTION], chat_link=link)
    await service.start(USER_ID, PROFILE_ID)
    result = await service.handle_callback(
        USER_ID, PROFILE_ID, "sv:s:q2", callback_id="cb"
    )
    assert result == {"status": "completed", "chat_link": link}
    assert client.messages[-2]["text"] == FINISHED_MESSAGE
    assert client.messages[-1]["text"].endswith(link)


@pytest.mark.asyncio
async def test_no_chat_link_no_extra_message():
    """У группы без чата (и у студента без группы) лишнего сообщения нет."""
    service, client, _users, _state = _service(questions=[TEXT_QUESTION])
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:s:q2", callback_id="cb")
    assert client.messages[-1]["text"] == FINISHED_MESSAGE


@pytest.mark.asyncio
async def test_resume_continues_from_the_first_unanswered_question():
    """Состояние разговора истекло, но место в опросе знает users-service."""
    service, client, _users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:s:q1", callback_id="cb")
    await state.clear_survey(USER_ID)

    result = await service.resume(USER_ID, PROFILE_ID)
    assert result == {"status": "asked", "question_id": "q2"}
    assert client.messages[-1]["text"].startswith("Почему Вы выбрали РТУ МИРЭА?")


@pytest.mark.asyncio
async def test_a_failed_save_keeps_the_question_open():
    class FailingSave(FakeUsersClient):
        async def survey_answer(self, *args, **kwargs):
            raise UsersServiceError("users-service unreachable")

    client = FakeClient()
    state = LoginStateStore(None)
    service = StudentSurveyService(client, FailingSave(), state)
    await service.start(USER_ID, PROFILE_ID)
    result = await service.handle_callback(
        USER_ID, PROFILE_ID, "sv:s:q1", callback_id="cb"
    )
    assert result == {"status": "error"}
    assert await state.get_survey_question(USER_ID) == "q1"


@pytest.mark.asyncio
async def test_telegram_redraws_the_keyboard_through_its_own_field():
    """MAX читает клавиатуру из `attachments`, Telegram — из `keyboard`."""
    service, client, _users, _state = _service(channel=CHANNEL_TELEGRAM)
    await service.start(USER_ID, PROFILE_ID)
    await service.handle_callback(USER_ID, PROFILE_ID, "sv:t:q1:o1", callback_id="cb")
    body = client.answers[-1]["message"]
    assert "attachments" not in body
    assert body["keyboard"]


@pytest.mark.asyncio
async def test_survey_state_is_kept_per_channel():
    service, _client, _users, state = _service()
    await service.start(USER_ID, PROFILE_ID)
    assert await state.get_survey_question(USER_ID, CHANNEL_MAX) == "q1"
    assert await state.get_survey_question(USER_ID, CHANNEL_TELEGRAM) is None
