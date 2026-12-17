"""Регистрация в боте: приветствие с кнопками, ввод ФИО, подтверждение профиля.

Приветствие спрашивает не имя, а кто человек: куратор-преподаватель, куратор-студент
и поступивший ищутся в разных наборах профилей и слышат разное обращение. Всё
остальное — поиск по ФИО, выбор из тёзок, подтверждение — общее для обеих веток.
"""

import pytest

from src.services.login_bot_service import (
    RATE_LIMITED_MESSAGE,
    LoginBotService,
    not_found_message,
    parse_login_payload,
    registered_message,
)
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.services.login_state import LoginStateStore
from src.services.users_client import (
    AUDIENCE_STAFF,
    AUDIENCE_STUDENT,
    UsersServiceError,
)


class FakeMaxClient:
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
    def __init__(
        self,
        search_result=None,
        candidate=None,
        bind_status="ok",
        bound_profile=None,
        bind_profile=None,
        survey_state=None,
        invite_result=None,
    ):
        self.invite_result = invite_result
        self.invite_calls = []
        self.search_result = search_result if search_result is not None else []
        self.candidate = candidate
        self.bind_status = bind_status
        self.bound_profile = bound_profile
        self.bind_profile = (
            bind_profile
            if bind_profile is not None
            else {
                "profile_id": 7,
                "full_name": "Иванов Иван Иванович",
                "first_name": "Иван",
                "patronymic": "Иванович",
                "personal_folder_url": "https://cloud.mirea.ru/index.php/s/abc123",
            }
        )
        self.bind_calls = []
        self.searched = []
        self.state = survey_state or {
            "next_question": {
                "id": "q1",
                "order": 1,
                "text": "Ваши интересы и хобби",
                "multiple": True,
                "options": [{"id": "o1", "text": "Спорт"}],
            },
            "answered_count": 0,
            "total": 10,
            "completed": False,
        }

    async def login_search(
        self, full_name, *, channel=CHANNEL_MAX, audience=AUDIENCE_STAFF
    ):
        self.searched.append((full_name, channel, audience))
        return self.search_result

    async def get_profile_by_messenger(self, user_id, *, channel=CHANNEL_MAX):
        return self.bound_profile

    async def login_get_candidate(
        self, profile_id, *, channel=CHANNEL_MAX, audience=AUDIENCE_STAFF
    ):
        return self.candidate

    async def login_bind(
        self, profile_id, user_id, *, channel=CHANNEL_MAX, audience=AUDIENCE_STAFF
    ):
        self.bind_calls.append((profile_id, user_id, channel, audience))
        if self.bind_status != "ok":
            return {"status": self.bind_status}
        return {
            "status": "ok",
            "profile_id": profile_id,
            "profile": self.bind_profile,
        }

    async def login_redeem_invite(self, token, user_id, *, channel=CHANNEL_MAX):
        self.invite_calls.append((token, user_id, channel))
        return self.invite_result or {"status": "not_found"}

    async def survey_state(self, profile_id):
        return self.state

    async def survey_questions(self):
        question = self.state.get("next_question")
        return [question] if question else []

    async def survey_answer(self, profile_id, question_id, **kwargs):
        return {"status": "ok", **self.state}


def _service(
    search_result=None,
    candidate=None,
    bind_status="ok",
    channel=CHANNEL_MAX,
    bound_profile=None,
    bind_profile=None,
    survey_state=None,
    invite_result=None,
):
    max_client = FakeMaxClient()
    users_client = FakeUsersClient(
        search_result,
        candidate,
        bind_status,
        bound_profile,
        bind_profile,
        survey_state,
        invite_result,
    )
    state = LoginStateStore(None)
    service = LoginBotService(max_client, users_client, state, channel=channel)
    return service, max_client, users_client, state


def _candidate(profile_id=7, full_name="Иванов Иван Иванович", groups=None, subs=None):
    return {
        "profile_id": profile_id,
        "full_name": full_name,
        "curated_groups": groups if groups is not None else ["ИП-101"],
        "subdivisions": subs if subs is not None else ["Кафедра ИП"],
    }


def _payloads(message):
    buttons = message["keyboard"][0]["payload"]["buttons"]
    return [b["payload"] for row in buttons for b in row]


async def _choose(service, state, user_id, role, channel=CHANNEL_MAX):
    """Проходит шаг «нажал кнопку в приветствии»."""
    return await service.handle_callback(user_id, f"login:role:{role}", callback_id="cb")


def test_parse_login_payload():
    assert parse_login_payload("login:confirm:7") == ("confirm", 7)
    assert parse_login_payload("login:pick:12") == ("pick", 12)
    assert parse_login_payload("login:cancel") == ("cancel", None)
    assert parse_login_payload("login:confirm:abc") == ("confirm", None)
    assert parse_login_payload("login:role:student") == ("role", "student")
    assert parse_login_payload("login:role:curator") == ("role", "curator")
    assert parse_login_payload("report:5") is None
    assert parse_login_payload("yes") is None


# --- приветствие -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_greets_with_role_buttons_and_waits_for_the_choice():
    service, client, _users, state = _service()
    result = await service.handle_start(5, {"user_id": 5})
    assert result == {"status": "ok"}
    assert len(client.messages) == 1
    welcome = client.messages[0]
    assert welcome["text"].startswith("Здравствуйте! Бот ИРИС")
    assert "регистрация для кураторов и студентов" in welcome["text"]
    assert _payloads(welcome) == ["login:role:curator", "login:role:student"]
    # ФИО пока не ждём: неизвестно, среди кого искать.
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_curator_button_prompts_for_the_full_name():
    service, client, _users, state = _service()
    result = await _choose(service, state, 5, "curator")
    assert result == {"status": "ok", "role": "curator"}
    assert "Уважаемый куратор" in client.messages[-1]["text"]
    assert "Иванов Иван Иванович" in client.messages[-1]["text"]
    assert await state.is_awaiting(5)
    # Клавиатура приветствия снята: по ней потом возвращаются, уже введя имя.
    assert client.answers[-1]["message"]["attachments"] == []


@pytest.mark.asyncio
async def test_student_button_congratulates_and_prompts():
    service, client, _users, state = _service()
    result = await _choose(service, state, 5, "student")
    assert result == {"status": "ok", "role": "student"}
    assert "поздравляем тебя с поступлением" in client.messages[-1]["text"]
    assert await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_unknown_role_button_changes_nothing():
    service, client, _users, state = _service()
    result = await service.handle_callback(5, "login:role:director", callback_id="cb")
    assert result == {"status": "ignored"}
    assert client.messages == []
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_start_ignored_outside_private_chat():
    service, client, _users, state = _service()
    result = await service.handle_start(5, {"chat_id": "9"})
    assert result == {"status": "ignored"}
    assert client.messages == []
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_start_by_an_already_bound_user_says_so_instead_of_prompting():
    service, client, _users, state = _service(
        bound_profile={"profile_id": 7, "full_name": "Иванов Иван Иванович"}
    )
    result = await service.handle_start(5, {"user_id": 5})
    assert result == {"status": "already_registered", "profile_id": 7}
    assert "уже зарегистрированы" in client.messages[-1]["text"]
    assert "Иванов Иван Иванович" in client.messages[-1]["text"]

    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_start_by_a_student_with_an_unfinished_survey_resumes_it():
    service, client, _users, _state = _service(
        bound_profile={
            "profile_id": 7,
            "full_name": "Петров Пётр Петрович",
            "is_student": True,
        }
    )
    result = await service.handle_start(5, {"user_id": 5})
    assert result["status"] == "survey"
    assert result["question_id"] == "q1"
    assert client.messages[-1]["text"].startswith("Ваши интересы и хобби")


@pytest.mark.asyncio
async def test_start_by_a_student_who_finished_the_survey_just_reminds():
    service, client, _users, _state = _service(
        bound_profile={
            "profile_id": 7,
            "full_name": "Петров Пётр Петрович",
            "is_student": True,
        },
        survey_state={"next_question": None, "completed": True},
    )
    result = await service.handle_start(5, {"user_id": 5})
    assert result["status"] == "already_registered"
    assert "уже зарегистрированы" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_start_greets_when_the_messenger_lookup_fails():

    class FailingLookup(FakeUsersClient):
        async def get_profile_by_messenger(self, user_id, *, channel=CHANNEL_MAX):
            raise RuntimeError("users-service unreachable")

    state = LoginStateStore(None)
    client = FakeMaxClient()
    service = LoginBotService(client, FailingLookup(), state)
    result = await service.handle_start(5, {"user_id": 5})
    assert result == {"status": "ok"}
    assert _payloads(client.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]


# --- регистрация по одноразовой ссылке -------------------------------------------------
#
# `/start=<токен>` приходит от человека, которому администратор выдал ссылку: профиль
# в токене уже назван, поэтому ни выбора роли, ни ввода ФИО в этой ветке нет.


def _invite_ok(is_student=False):
    return {
        "status": "ok",
        "profile_id": 7,
        "is_student": is_student,
        "profile": {
            "profile_id": 7,
            "full_name": "Иванов Иван Иванович",
            "first_name": "Иван",
            "patronymic": "Иванович",
            "personal_folder_url": "https://cloud.mirea.ru/index.php/s/abc123",
        },
    }


@pytest.mark.asyncio
async def test_a_token_registers_an_employee_without_asking_anything():
    service, client, users, state = _service(invite_result=_invite_ok())

    result = await service.handle_start(5, {"user_id": 5}, payload="TOKEN_abc-123")

    assert result == {"status": "ok", "profile_id": 7}
    assert users.invite_calls == [("TOKEN_abc-123", 5, CHANNEL_MAX)]
    texts = [m["text"] for m in client.messages]
    assert texts == [registered_message(users.bind_profile)]
    # Ни приветствия с кнопками, ни ожидания ФИО: регистрация уже закончилась.
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_a_token_sends_a_registered_student_into_the_survey():
    service, client, users, _state = _service(invite_result=_invite_ok(is_student=True))

    result = await service.handle_start(5, {"user_id": 5}, payload="TOKEN_abc-123")

    assert result == {"status": "ok", "profile_id": 7, "survey": True}
    texts = [m["text"] for m in client.messages]
    # Имя профиля названо: себя из списка человек не выбирал и иначе не заметил бы
    # чужую ссылку.
    assert texts[0] == "✅ Вы зарегистрированы как Иванов Иван Иванович."
    assert not any("личную папку" in text for text in texts)
    assert texts[-1].startswith("Ваши интересы и хобби")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status, expected",
    [
        ("expired", "Срок действия ссылки истёк."),
        ("used", "Ссылка уже использована."),
        ("revoked", "Ссылка отозвана."),
        ("not_found", "Ссылка недействительна."),
    ],
)
async def test_a_dead_token_explains_why_and_falls_back_to_the_welcome(
    status, expected
):
    service, client, _users, state = _service(invite_result={"status": status})

    result = await service.handle_start(5, {"user_id": 5}, payload="TOKEN_abc-123")

    assert result == {"status": "ok"}
    assert client.messages[0]["text"].startswith(expected)
    welcome = client.messages[-1]
    assert _payloads(welcome) == ["login:role:curator", "login:role:student"]
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_an_unreachable_users_service_does_not_strand_the_person():
    class FailingRedeem(FakeUsersClient):
        async def login_redeem_invite(self, token, user_id, *, channel=CHANNEL_MAX):
            raise UsersServiceError("users-service unreachable")

    state = LoginStateStore(None)
    client = FakeMaxClient()
    service = LoginBotService(client, FailingRedeem(), state)

    result = await service.handle_start(5, {"user_id": 5}, payload="TOKEN_abc-123")

    assert result == {"status": "ok"}
    assert client.messages[0]["text"].startswith(
        "Не удалось проверить ссылку из-за временной ошибки сервиса."
    )
    assert _payloads(client.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]


@pytest.mark.asyncio
async def test_an_already_registered_account_does_not_spend_the_token():
    """Ссылка останется рабочей для того, кому её выдавали."""
    service, client, users, _state = _service(
        bound_profile={"profile_id": 7, "full_name": "Иванов Иван Иванович"},
        invite_result=_invite_ok(),
    )

    result = await service.handle_start(5, {"user_id": 5}, payload="TOKEN_abc-123")

    assert result == {"status": "already_registered", "profile_id": 7}
    assert users.invite_calls == []
    assert "уже зарегистрированы" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_a_plain_start_never_touches_the_invite_api():
    service, _client, users, _state = _service()

    await service.handle_start(5, {"user_id": 5})

    assert users.invite_calls == []


# --- ввод ФИО --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_inbound_name_without_a_chosen_role_returns_to_the_welcome():
    service, client, users, state = _service()
    await state.set_awaiting(5)
    result = await service.handle_inbound_name(5, "Иванов Иван Иванович")
    assert result == {"status": "role_required"}
    assert users.searched == []
    assert _payloads(client.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]


@pytest.mark.asyncio
async def test_curator_searches_among_staff():
    service, _client, users, state = _service(search_result=[_candidate()])
    await _choose(service, state, 5, "curator")
    await service.handle_inbound_name(5, "Иванов Иван Иванович")
    assert users.searched[-1] == ("Иванов Иван Иванович", CHANNEL_MAX, AUDIENCE_STAFF)


@pytest.mark.asyncio
async def test_student_searches_among_students():
    service, _client, users, state = _service(search_result=[_candidate()])
    await _choose(service, state, 5, "student")
    await service.handle_inbound_name(5, "Петров Пётр Петрович")
    assert users.searched[-1] == ("Петров Пётр Петрович", CHANNEL_MAX, AUDIENCE_STUDENT)


@pytest.mark.asyncio
async def test_inbound_no_match_echoes_the_typed_name_and_keeps_awaiting():
    service, client, _users, state = _service(search_result=[])
    await _choose(service, state, 5, "curator")
    result = await service.handle_inbound_name(5, "Иванв Иван")
    assert result == {"status": "not_found"}
    text = client.messages[-1]["text"]
    assert "«Иванв Иван»" in text
    assert "/admin_help" in text
    assert await state.is_awaiting(5)  # can retype


@pytest.mark.asyncio
async def test_not_found_message_shortens_a_very_long_input():
    text = not_found_message("Иван " * 200)
    assert "…" in text
    assert len(text) < 500


@pytest.mark.asyncio
async def test_inbound_single_match_sends_confirmation():
    service, client, _users, state = _service(search_result=[_candidate()])
    await _choose(service, state, 5, "curator")
    result = await service.handle_inbound_name(5, "Иванов Иван Иванович")
    assert result == {"status": "confirm"}
    # Still awaiting: people commonly retype their ФИО instead of pressing the button,

    assert await state.is_awaiting(5)
    assert await state.is_pending(5, 7)
    message = client.messages[-1]
    assert "Иванов Иван Иванович" in message["text"]
    assert "ИП-101" in message["text"]
    assert "Это вы?" in message["text"]
    assert _payloads(message) == ["login:confirm:7", "login:cancel"]


@pytest.mark.asyncio
async def test_a_student_confirmation_omits_the_curated_groups_line():
    service, client, _users, state = _service(
        search_result=[_candidate(full_name="Петров Пётр Петрович", groups=[])]
    )
    await _choose(service, state, 5, "student")
    await service.handle_inbound_name(5, "Петров Пётр Петрович")
    assert "Курируемые группы" not in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_inbound_multiple_matches_sends_pick_list():
    candidates = [_candidate(profile_id=1), _candidate(profile_id=2)]
    service, client, _users, state = _service(search_result=candidates)
    await _choose(service, state, 5, "curator")
    result = await service.handle_inbound_name(5, "Иванов Иван Иванович")
    assert result == {"status": "pick"}
    assert await state.is_awaiting(5)
    assert await state.is_pending(5, 1) and await state.is_pending(5, 2)
    assert _payloads(client.messages[-1]) == ["login:pick:1", "login:pick:2"]


@pytest.mark.asyncio
async def test_search_failure_reports_the_same_miss_message():
    class FailingSearch(FakeUsersClient):
        async def login_search(self, full_name, *, channel=CHANNEL_MAX, audience=None):
            raise UsersServiceError("users-service unreachable")

    state = LoginStateStore(None)
    client = FakeMaxClient()
    service = LoginBotService(client, FailingSearch(), state)
    await service.handle_callback(5, "login:role:curator", callback_id="cb")
    result = await service.handle_inbound_name(5, "Иванов Иван Иванович")
    assert result == {"status": "error"}
    assert "«Иванов Иван Иванович»" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_attempts_beyond_the_limit_stop_the_registration():
    service, client, _users, state = _service(search_result=[])
    await _choose(service, state, 5, "curator")
    for _ in range(state.attempt_limit):
        await service.handle_inbound_name(5, "Опечатка")
    result = await service.handle_inbound_name(5, "Опечатка")
    assert result == {"status": "rate_limited"}
    assert client.messages[-1]["text"] == RATE_LIMITED_MESSAGE


# --- подтверждение ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirm_binds_and_reports_success():
    service, client, users, state = _service(bind_status="ok")
    await _choose(service, state, 5, "curator")
    await state.set_pending(5, [7])
    result = await service.handle_callback(5, "login:confirm:7", callback_id="cb")
    assert result == {"status": "ok", "profile_id": 7}
    assert users.bind_calls == [(7, 5, CHANNEL_MAX, AUDIENCE_STAFF)]
    answer_message = client.answers[-1]["message"]
    assert "MAX" in answer_message["text"]
    assert "привязан" in answer_message["text"]

    assert answer_message["attachments"] == []
    assert not await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_confirm_welcomes_by_name_with_the_personal_folder_link():
    service, client, _users, state = _service(bind_status="ok")
    await _choose(service, state, 5, "curator")
    await state.set_pending(5, [7])
    await service.handle_callback(5, "login:confirm:7", callback_id="cb")
    welcome = client.messages[-1]
    assert welcome["target"] == {"user_id": 5}
    assert welcome["text"] == (
        "Добро пожаловать, Иван Иванович! 👋\n"
        "Вы успешно зарегистрированы. В конце августа вам будет выдан доступ "
        "к сайту платформы.\n"
        "\n"
        "Ссылка на вашу личную папку:\n"
        "https://cloud.mirea.ru/index.php/s/abc123"
    )


@pytest.mark.asyncio
async def test_a_confirmed_student_goes_straight_into_the_survey():
    service, client, users, state = _service(bind_status="ok")
    await _choose(service, state, 5, "student")
    await state.set_pending(5, [7])
    result = await service.handle_callback(5, "login:confirm:7", callback_id="cb")
    assert result == {"status": "ok", "profile_id": 7, "survey": True}
    assert users.bind_calls == [(7, 5, CHANNEL_MAX, AUDIENCE_STUDENT)]
    texts = [m["text"] for m in client.messages]
    # Ни личной папки, ни обещания доступа к сайту -- у студента их пока нет.
    assert not any("личную папку" in text for text in texts)
    assert texts[-1].startswith("Ваши интересы и хобби")


@pytest.mark.asyncio
async def test_student_registration_runs_from_start_to_the_first_survey_question():
    candidate = _candidate(groups=[], subs=[])
    service, client, users, _state = _service(search_result=[candidate])

    started = await service.handle_start(5, {"user_id": 5})
    role_chosen = await service.handle_callback(
        5, "login:role:student", callback_id="role"
    )
    name_entered = await service.handle_inbound_name(5, candidate["full_name"])
    confirmed = await service.handle_callback(
        5, "login:confirm:7", callback_id="confirm"
    )

    assert started == {"status": "ok"}
    assert role_chosen == {"status": "ok", "role": "student"}
    assert name_entered == {"status": "confirm"}
    assert confirmed == {"status": "ok", "profile_id": 7, "survey": True}
    assert users.searched == [
        (candidate["full_name"], CHANNEL_MAX, AUDIENCE_STUDENT)
    ]
    assert users.bind_calls == [(7, 5, CHANNEL_MAX, AUDIENCE_STUDENT)]
    assert _payloads(client.messages[0]) == [
        "login:role:curator",
        "login:role:student",
    ]
    assert _payloads(client.messages[-1]) == ["sv:t:q1:o1", "sv:d:q1", "sv:s:q1"]


@pytest.mark.asyncio
async def test_a_refused_bind_does_not_welcome_anyone():
    service, client, _users, state = _service(bind_status="conflict")
    await state.set_pending(5, [7])
    await service.handle_callback(5, "login:confirm:7", callback_id="cb")
    assert client.messages == []


def test_registered_message_falls_back_to_the_full_name():
    text = registered_message({"full_name": "Иванов Иван Иванович"})
    assert text.startswith("Добро пожаловать, Иван Иванович! 👋")


def test_registered_message_without_a_folder_omits_the_link_block():
    text = registered_message({"first_name": "Иван", "patronymic": "Иванович"})
    assert "Ссылка" not in text
    assert text.endswith("доступ к сайту платформы.")


def test_registered_message_without_a_name_still_welcomes():
    assert registered_message({}).startswith("Добро пожаловать! 👋")


@pytest.mark.asyncio
async def test_confirm_conflict_shows_error():
    service, client, users, state = _service(bind_status="conflict")
    await state.set_pending(5, [7])
    result = await service.handle_callback(5, "login:confirm:7", callback_id="cb")
    assert result["status"] == "conflict"
    assert client.answers[-1]["message"]["text"] == not_found_message()


@pytest.mark.asyncio
async def test_cancel_asks_for_the_name_again_and_rearms_awaiting():
    service, client, _users, state = _service()
    await _choose(service, state, 5, "student")
    result = await service.handle_callback(5, "login:cancel", callback_id="cb")
    assert result == {"status": "cancelled"}
    # После отмены человек вводит имя заново -- значит и текст тот же, что при выборе.
    assert "поздравляем тебя с поступлением" in client.answers[-1]["message"]["text"]
    assert client.answers[-1]["message"]["attachments"] == []
    assert await state.is_awaiting(5)


@pytest.mark.asyncio
async def test_pick_refetches_and_sends_confirmation():
    service, client, _users, state = _service(candidate=_candidate(profile_id=3))
    await state.set_pending(5, [3, 4])
    result = await service.handle_callback(5, "login:pick:3", callback_id="cb")
    assert result == {"status": "confirm"}

    assert len(client.answers) == 1
    assert _payloads(client.messages[-1]) == ["login:confirm:3", "login:cancel"]


@pytest.mark.asyncio
async def test_pick_missing_candidate_shows_error():
    service, client, _users, state = _service(candidate=None)
    await state.set_pending(5, [3])
    result = await service.handle_callback(5, "login:pick:3", callback_id="cb")
    assert result["status"] == "not_found"
    assert client.answers[-1]["message"]["text"] == not_found_message()


#


@pytest.mark.asyncio
async def test_telegram_registration_lives_in_its_own_namespace():
    service, client, _users, state = _service(channel=CHANNEL_TELEGRAM)
    await service.handle_start(5, {"user_id": 5})
    await service.handle_callback(5, "login:role:curator", callback_id="cb")
    assert await state.is_awaiting(5, CHANNEL_TELEGRAM)
    assert not await state.is_awaiting(5, CHANNEL_MAX)
    assert await state.get_role(5, CHANNEL_TELEGRAM) == "curator"
    assert await state.get_role(5, CHANNEL_MAX) is None
