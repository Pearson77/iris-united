"""Заявка на регистрацию: разговор от промаха поиска до отправки администратору.

Ветка появилась потому, что не всех студентов (прежде всего магистров) успевают
завести в users-service: для них промах — не опечатка, и «попробуйте ещё раз»
отправляло человека по кругу. Проверяется весь путь, включая места, где он может
оборваться: истёкший черновик, повторная заявка, молчащий справочник групп.
"""

from __future__ import annotations

import pytest

from src.db.models import (
    REGISTRATION_REQUEST_CANCELLED,
    REGISTRATION_REQUEST_PENDING,
    Dialog,
    RegistrationRequest,
    dialog_key_for_messenger,
    now_utc,
)
from src.services.channels import CHANNEL_MAX, ChannelRegistry
from src.services.login_bot_service import (
    CLAIM_EXPIRED_MESSAGE,
    GROUP_PROMPT,
    ORPHAN_MESSAGE,
    RATE_LIMITED_MESSAGE,
    LoginBotService,
    not_found_message,
    parse_login_payload,
)
from src.services.login_state import STAGE_GROUP, LoginStateStore
from src.services.registration_request_service import (
    RegistrationRequestService,
    split_full_name,
)
from src.services.users_client import AUDIENCE_STAFF

USER_ID = 555
NAME = "Петров Пётр Петрович"


class FakeMaxClient:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.answers: list[dict] = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.messages.append({"target": target, "text": text, "keyboard": keyboard})
        return [{"message": {"body": {"mid": "m1"}}}]

    async def answer_callback(self, callback_id, notification=None, message=None):
        self.answers.append({"notification": notification, "message": message})


class FakeUsersClient:
    """Ищет всегда мимо: ровно та ситуация, ради которой заявки и заведены."""

    def __init__(self, groups=None, truncated=False, admins=None) -> None:
        self.groups = groups if groups is not None else []
        self.truncated = truncated
        self.admins = admins if admins is not None else []
        self.searched_groups: list[str] = []
        self.admin_texts: list[str] = []

    async def login_search(self, full_name, *, channel=CHANNEL_MAX, audience=AUDIENCE_STAFF):
        return []

    async def get_profile_by_messenger(self, user_id, *, channel=CHANNEL_MAX):
        return None

    async def search_study_groups(self, query, *, limit=5):
        self.searched_groups.append(query)
        return {"items": self.groups, "truncated": self.truncated}

    async def get_study_groups(self, group_ids):
        return {
            int(item["id"]): item for item in self.groups if int(item["id"]) in group_ids
        }

    async def resolve_audience(self, items, actor_id=None, *, system_context=False):
        return {"recipients": self.admins}


def _payloads(message) -> list[str]:
    buttons = message["keyboard"][0]["payload"]["buttons"]
    return [b["payload"] for row in buttons for b in row]


def _build(session, *, groups=None, truncated=False, admins=None):
    client = FakeMaxClient()
    users = FakeUsersClient(groups=groups, truncated=truncated, admins=admins)
    channels = ChannelRegistry.max_only(client)
    requests = RegistrationRequestService(session, users, channels)
    state = LoginStateStore(None)
    service = LoginBotService(
        client, users, state, channel=CHANNEL_MAX, registration_requests=requests
    )
    requests.bot_factory = lambda channel: service
    return service, client, users, state, requests


async def _reach_group_step(service, state, *, user_id=USER_ID, name=NAME):
    """Проходит путь до вопроса про учебную группу."""
    await service.handle_callback(user_id, "login:role:student", callback_id="cb")
    await service.handle_inbound_text(user_id, name)
    await service.handle_callback(user_id, "login:req", callback_id="cb")


GROUP = {"id": 12, "title": "ИКБО-01-24", "course": 1, "education_level": "bachelor"}
GROUP_2 = {"id": 13, "title": "ИКБО-02-24", "course": 1, "education_level": "bachelor"}


# --- payload ------------------------------------------------------------------------------


def test_new_actions_join_the_login_payload_grammar():
    assert parse_login_payload("login:req") == ("req", None)
    assert parse_login_payload("login:grp:12") == ("grp", 12)
    assert parse_login_payload("login:grp:abc") == ("grp", None)
    assert parse_login_payload("login:grpraw") == ("grpraw", None)
    assert parse_login_payload("login:grpno") == ("grpno", None)


def test_full_name_is_split_once_at_submission():
    assert split_full_name(" Петров  Пётр Петрович ") == ("Петров", "Пётр", "Петрович")
    assert split_full_name("Петров Пётр") == ("Петров", "Пётр", "")
    assert split_full_name("Петров") == ("Петров", "", "")
    # Лишние слова остаются в отчестве: терять их хуже, чем показать длинное поле.
    assert split_full_name("Ким Ли Хан Су")[2] == "Хан Су"


# --- промах поиска ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_student_miss_offers_a_request_instead_of_a_dead_end(db_session):
    service, client, _users, _state, _requests = _build(db_session)

    await service.handle_callback(USER_ID, "login:role:student", callback_id="cb")
    result = await service.handle_inbound_text(USER_ID, NAME)

    assert result == {"status": "request_offer"}
    offer = client.messages[-1]
    assert NAME in offer["text"]
    assert "это вы?" in offer["text"]
    assert _payloads(offer) == ["login:req", "login:cancel"]


@pytest.mark.asyncio
async def test_curator_miss_keeps_the_old_message(db_session):
    service, client, _users, _state, _requests = _build(db_session)

    await service.handle_callback(USER_ID, "login:role:curator", callback_id="cb")
    result = await service.handle_inbound_text(USER_ID, "Иванов Иван Иванович")

    # Сотрудники в базе есть все, и промах у них почти всегда опечатка.
    assert result == {"status": "not_found"}
    assert client.messages[-1]["text"] == not_found_message("Иванов Иван Иванович")


@pytest.mark.asyncio
async def test_editing_the_name_forgets_the_draft(db_session):
    service, _client, _users, state, _requests = _build(db_session)
    await service.handle_callback(USER_ID, "login:role:student", callback_id="cb")
    await service.handle_inbound_text(USER_ID, NAME)

    await service.handle_callback(USER_ID, "login:cancel", callback_id="cb")

    assert await state.get_claim(USER_ID, CHANNEL_MAX) == ""
    # Роль человек уже назвал -- её «Исправить» не отменяет.
    assert await state.get_role(USER_ID, CHANNEL_MAX) == "student"


# --- учебная группа -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_confirming_the_name_asks_for_the_study_group(db_session):
    service, client, _users, state, _requests = _build(db_session)
    await service.handle_callback(USER_ID, "login:role:student", callback_id="cb")
    await service.handle_inbound_text(USER_ID, NAME)

    result = await service.handle_callback(USER_ID, "login:req", callback_id="cb")

    assert result == {"status": "group"}
    assert client.messages[-1]["text"] == GROUP_PROMPT
    assert await state.get_stage(USER_ID, CHANNEL_MAX) == STAGE_GROUP
    assert await state.get_claim(USER_ID, CHANNEL_MAX) == NAME


@pytest.mark.asyncio
async def test_group_input_is_not_mistaken_for_a_name(db_session):
    service, _client, users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)

    await service.handle_inbound_text(USER_ID, "икбо 01 24")

    # Разводит шаги стадия: флаг ожидания один на весь разговор.
    assert users.searched_groups == ["икбо 01 24"]


@pytest.mark.asyncio
async def test_single_match_is_offered_for_confirmation(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)

    result = await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    assert result == {"status": "group_confirm"}
    assert "ИКБО-01-24" in client.messages[-1]["text"]
    assert _payloads(client.messages[-1]) == ["login:grp:12", "login:grpno"]


@pytest.mark.asyncio
async def test_several_matches_are_offered_as_buttons(db_session):
    service, client, _users, state, _requests = _build(
        db_session, groups=[GROUP, GROUP_2]
    )
    await _reach_group_step(service, state)

    result = await service.handle_inbound_text(USER_ID, "ИКБО")

    assert result == {"status": "group_pick"}
    assert _payloads(client.messages[-1]) == [
        "login:grp:12",
        "login:grp:13",
        "login:grpno",
    ]


@pytest.mark.asyncio
async def test_too_many_matches_ask_to_narrow_the_query(db_session):
    service, client, _users, state, _requests = _build(
        db_session, groups=[GROUP], truncated=True
    )
    await _reach_group_step(service, state)

    result = await service.handle_inbound_text(USER_ID, "ИК")

    assert result == {"status": "group_many"}
    assert "слишком много" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_unknown_group_can_be_kept_as_typed(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[])
    await _reach_group_step(service, state)

    result = await service.handle_inbound_text(USER_ID, "МАГ-01")

    assert result == {"status": "group_unknown"}
    assert _payloads(client.messages[-1]) == ["login:grpraw", "login:grpno"]


@pytest.mark.asyncio
async def test_a_group_that_was_never_offered_is_refused(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    result = await service.handle_callback(USER_ID, "login:grp:999", callback_id="cb")

    # Иначе кнопкой можно было бы назвать любой идентификатор чужого справочника.
    assert result == {"status": "group"}
    assert await db_session.get(RegistrationRequest, 1) is None
    assert client.answers[-1]["message"]["text"] == GROUP_PROMPT


@pytest.mark.asyncio
async def test_retry_returns_to_the_group_prompt(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    result = await service.handle_callback(USER_ID, "login:grpno", callback_id="cb")

    assert result == {"status": "group"}
    assert await state.get_stage(USER_ID, CHANNEL_MAX) == STAGE_GROUP
    assert client.answers[-1]["message"]["text"] == GROUP_PROMPT


# --- создание заявки ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_choosing_a_group_creates_the_request(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "икбо 01 24")

    result = await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    assert result["status"] == "request_created"
    request = await db_session.get(RegistrationRequest, result["request_id"])
    assert request.status == REGISTRATION_REQUEST_PENDING
    assert request.claimed_full_name == NAME
    assert (request.surname, request.first_name, request.patronymic) == (
        "Петров",
        "Пётр",
        "Петрович",
    )
    assert request.study_group_id == 12
    assert request.study_group_title == "ИКБО-01-24"
    # Сырой ввод сохраняется всегда: по нему видно, что человек имел в виду.
    assert request.group_query == "икбо 01 24"
    assert "Заявка отправлена" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_keeping_the_typed_group_creates_a_request_without_a_group(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "МАГ-01")

    result = await service.handle_callback(USER_ID, "login:grpraw", callback_id="cb")

    request = await db_session.get(RegistrationRequest, result["request_id"])
    assert request.study_group_id is None
    assert request.group_query == "МАГ-01"
    assert "МАГ-01" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_the_request_carries_the_messenger_display_name(db_session):
    db_session.add(
        Dialog(
            dialog_key=dialog_key_for_messenger(CHANNEL_MAX, USER_ID),
            counterpart_name="Петя П.",
            max_user_id=USER_ID,
        )
    )
    await db_session.commit()
    service, _client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    result = await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    request = await db_session.get(RegistrationRequest, result["request_id"])
    # Подпись в мессенджере -- не ФИО: по ней администратор отличает однофамильцев.
    assert request.messenger_name == "Петя П."


@pytest.mark.asyncio
async def test_administrators_are_notified_about_a_new_request(db_session):
    admin_client = FakeMaxClient()
    service, client, users, state, requests = _build(
        db_session, groups=[GROUP], admins=[{"profile_id": 1, "max_user_id": 900}]
    )
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    notification = client.messages[-1]
    assert notification["target"] == {"user_id": 900}
    assert "Заявка на регистрацию студента" in notification["text"]
    assert "ИКБО-01-24" in notification["text"]
    assert "/management/access/registration-requests" in notification["text"]
    assert admin_client.messages == []


@pytest.mark.asyncio
async def test_the_draft_is_cleared_after_the_request_is_filed(db_session):
    service, _client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    assert await state.get_claim(USER_ID, CHANNEL_MAX) == ""
    assert not await state.is_awaiting(USER_ID, CHANNEL_MAX)


# --- повторные обращения ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_answers_that_the_request_is_already_filed(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")
    await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    result = await service.handle_start(USER_ID, {"user_id": USER_ID})

    assert result["status"] == "request_pending"
    assert "уже отправлена администратору" in client.messages[-1]["text"]
    assert "ИКБО-01-24" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_a_second_request_is_not_created(db_session):
    service, _client, _users, state, requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")
    first = await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    await _reach_group_step(service, state)
    second = await requests.create(
        channel=CHANNEL_MAX,
        user_id=USER_ID,
        full_name=NAME,
        group_query="ИКБО-01-24",
        study_group_id=12,
        study_group_title="ИКБО-01-24",
    )

    assert second.id == first["request_id"]
    assert await requests.repo.count() == 1


@pytest.mark.asyncio
async def test_confirming_the_name_again_reports_the_pending_request(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")
    await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    await service.handle_callback(USER_ID, "login:role:student", callback_id="cb")
    await service.handle_inbound_text(USER_ID, NAME)
    result = await service.handle_callback(USER_ID, "login:req", callback_id="cb")

    assert result["status"] == "request_pending"


@pytest.mark.asyncio
async def test_registering_the_usual_way_cancels_the_pending_request(db_session):
    service, _client, users, state, requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")
    result = await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")
    users.bound_profile = {"profile_id": 7, "full_name": NAME, "is_student": False}

    async def bound(user_id, *, channel=CHANNEL_MAX):
        return users.bound_profile

    users.get_profile_by_messenger = bound

    await service.handle_start(USER_ID, {"user_id": USER_ID})

    request = await db_session.get(RegistrationRequest, result["request_id"])
    # Иначе администратор разбирал бы уже решённое.
    assert request.status == REGISTRATION_REQUEST_CANCELLED


# --- обрывы -------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_expired_draft_returns_the_person_to_the_start(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await state.clear_claim(USER_ID, CHANNEL_MAX)
    # Стадию восстанавливаем: истёк именно черновик, а не ожидание сообщения.
    await state.set_stage(USER_ID, STAGE_GROUP, CHANNEL_MAX)

    result = await service.handle_inbound_text(USER_ID, "ИКБО-01-24")

    assert result == {"status": "expired"}
    assert client.messages[-2]["text"] == CLAIM_EXPIRED_MESSAGE
    assert _payloads(client.messages[-1]) == [
        "login:role:curator",
        "login:role:student",
    ]


@pytest.mark.asyncio
async def test_a_forgotten_conversation_gets_an_answer(db_session):
    service, client, _users, _state, _requests = _build(db_session)

    result = await service.handle_orphan_text(USER_ID)

    assert result == {"status": "orphan"}
    assert client.messages[-1]["text"] == ORPHAN_MESSAGE


@pytest.mark.asyncio
async def test_a_person_waiting_for_an_administrator_is_not_auto_answered(db_session):
    from src.repositories.dialog_repository import DialogRepository
    from src.services.dialog_service import DialogService

    db_session.add(
        Dialog(
            dialog_key=dialog_key_for_messenger(CHANNEL_MAX, USER_ID),
            counterpart_name="Петя П.",
            max_user_id=USER_ID,
            admin_help_requested_at=now_utc(),
        )
    )
    await db_session.commit()
    service, client, users, _state, _requests = _build(db_session)
    service.dialog_service = DialogService(
        DialogRepository(db_session), users_client=users
    )

    result = await service.handle_orphan_text(USER_ID)

    # Он рассказывает администратору, что у него не вышло; отвечать «не понял
    # сообщение» на каждую реплику -- худшее, что можно сделать.
    assert result == {"status": "ignored"}
    assert client.messages == []


@pytest.mark.asyncio
async def test_a_forgotten_conversation_with_a_request_repeats_its_status(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[GROUP])
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")
    await service.handle_callback(USER_ID, "login:grp:12", callback_id="cb")

    result = await service.handle_orphan_text(USER_ID)

    assert result["status"] == "request_pending"
    assert "уже отправлена администратору" in client.messages[-1]["text"]


@pytest.mark.asyncio
async def test_group_attempts_are_limited_like_the_name_ones(db_session):
    service, client, _users, state, _requests = _build(db_session, groups=[])
    await _reach_group_step(service, state)

    result = {}
    for _ in range(state.attempt_limit + 1):
        result = await service.handle_inbound_text(USER_ID, "МАГ-01")
        if result.get("status") == "rate_limited":
            break

    # Счётчик общий на разговор: оба шага -- это ввод текста в одну и ту же переписку.
    assert result == {"status": "rate_limited"}
    assert client.messages[-1]["text"] == RATE_LIMITED_MESSAGE
    # Заявки ещё нет, поэтому терять нечего, кроме черновика.
    assert await state.get_claim(USER_ID, CHANNEL_MAX) == ""


@pytest.mark.asyncio
async def test_a_silent_group_lookup_still_lets_the_request_through(db_session):
    service, client, users, state, _requests = _build(db_session)

    async def failing(query, *, limit=5):
        # Ровно то, что делает клиент при недоступном users-service.
        return {"items": [], "truncated": False}

    users.search_study_groups = failing
    await _reach_group_step(service, state)
    await service.handle_inbound_text(USER_ID, "ИКБО-01-24")
    result = await service.handle_callback(USER_ID, "login:grpraw", callback_id="cb")

    assert result["status"] == "request_created"
    request = await db_session.get(RegistrationRequest, result["request_id"])
    assert request.group_query == "ИКБО-01-24"
