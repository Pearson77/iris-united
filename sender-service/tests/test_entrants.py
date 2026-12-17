"""Абитуриенты: запуск бота по QR-коду стенда, список и рассылка по ним."""

import pytest

from src.api.routers.internal import (
    BotStartedEvent,
    InboundMessageEvent,
    handle_bot_started,
    handle_inbound_message,
)
from src.repositories.entrant_repository import EntrantRepository
from src.services.channels import CHANNEL_MAX, CHANNEL_TELEGRAM
from src.services.career_guidance import CareerAnswers, programs
from src.services.entrant_service import (
    ENTRANT_WELCOME,
    INFRASTRUCTURE_URL,
    INSTITUTE_URL,
    MEGALABS,
    PARTNERS_URL,
    UNAVAILABLE_MESSAGE,
    EntrantBotService,
    EntrantService,
    is_entrant_start,
)
from tests.test_broadcast_multichannel import RecordingClient, _employee, _service
from tests.test_registration_entrypoint import FakeClient, FakeDialogService, _request
from tests.conftest import FakeUsersClient


def test_entrant_token_is_case_and_space_insensitive():
    assert is_entrant_start("entrant")
    assert is_entrant_start(" Entrant ")
    assert not is_entrant_start("")
    assert not is_entrant_start("TOKEN_abc")


@pytest.mark.asyncio
async def test_entrant_start_records_and_greets_without_registration(db_session):
    request, client, state = _request()
    dialogs = FakeDialogService()
    entrants = EntrantService(EntrantRepository(db_session))

    result = await handle_bot_started(
        request,
        BotStartedEvent(
            user={"user_id": 5, "name": "Анна Петрова", "username": "anna"},
            payload="entrant",
        ),
        dialogs=dialogs,
        requests=None,
        entrants=entrants,
    )

    assert result["status"] == "ok"
    assert result["created"] is True
    assert [m["text"] for m in client.messages] == [ENTRANT_WELCOME]
    # Вместо кнопок роли — кнопки абитуриента, по две в ряду.
    rows = client.messages[0]["keyboard"][0]["payload"]["buttons"]
    assert [[b["text"] for b in row] for row in rows] == [
        ["🧭 Профориентация", "🔬 Лаборатории"],
        ["🌐 Страница ИРИП", "🤝 Партнёры"],
    ]
    assert rows[1][1]["url"] == PARTNERS_URL
    assert rows[1][0] == {"type": "link", "text": "🌐 Страница ИРИП", "url": INSTITUTE_URL}
    assert dialogs.replies == [
        {"channel": CHANNEL_MAX, "user_id": 5, "text": ENTRANT_WELCOME}
    ]
    assert not await state.login_state.is_awaiting(5, CHANNEL_MAX)

    stored = await EntrantRepository(db_session).get_by_messenger(CHANNEL_MAX, 5)
    assert stored.messenger_name == "Анна Петрова"
    assert stored.username == "anna"


@pytest.mark.asyncio
async def test_repeated_scan_updates_the_same_entrant(db_session):
    request, client, _state = _request()
    entrants = EntrantService(EntrantRepository(db_session))
    for _ in range(2):
        result = await handle_bot_started(
            request,
            BotStartedEvent(user={"user_id": 5, "name": "Анна"}, payload="entrant"),
            dialogs=FakeDialogService(),
            requests=None,
            entrants=entrants,
        )

    assert result["created"] is False
    assert await entrants.repo.count() == 1
    stored = await entrants.repo.get_by_messenger(CHANNEL_MAX, 5)
    assert stored.start_count == 2
    assert len(client.messages) == 2


@pytest.mark.asyncio
async def test_same_person_in_both_messengers_is_two_entrants(db_session):
    telegram = FakeClient("telegram")
    request, max_client, _state = _request(telegram_client=telegram)
    entrants = EntrantService(EntrantRepository(db_session))
    for channel in (CHANNEL_MAX, CHANNEL_TELEGRAM):
        await handle_bot_started(
            request,
            BotStartedEvent(user={"user_id": 5}, channel=channel, payload="entrant"),
            dialogs=FakeDialogService(),
            requests=None,
            entrants=entrants,
        )

    assert await entrants.repo.count_by_channel() == {
        CHANNEL_MAX: 1,
        CHANNEL_TELEGRAM: 1,
    }
    assert len(max_client.messages) == 1
    assert len(telegram.messages) == 1


@pytest.mark.asyncio
async def test_start_without_token_still_opens_registration(db_session):
    request, client, _state = _request()
    entrants = EntrantService(EntrantRepository(db_session))

    await handle_bot_started(
        request,
        BotStartedEvent(user={"user_id": 5}),
        dialogs=FakeDialogService(),
        requests=None,
        entrants=entrants,
    )

    assert client.messages[0]["text"].startswith("Здравствуйте! Бот ИРИС")
    assert await entrants.repo.count() == 0


@pytest.mark.asyncio
async def test_entrant_free_text_gets_no_registration_reminder(db_session):
    request, client, _state = _request()
    entrants = EntrantService(EntrantRepository(db_session))
    await entrants.repo.register_start(CHANNEL_MAX, 5, {"name": "Анна"})

    result = await handle_inbound_message(
        request,
        InboundMessageEvent(target={"user_id": 5}, text="Какие проходные баллы?"),
        dialogs=FakeDialogService(),
        requests=None,
        entrants=entrants,
    )

    assert result == {"status": "ok"}
    assert client.messages == []


@pytest.mark.asyncio
async def test_broadcast_to_entrants_reaches_each_messenger_account(db_session):
    repo = EntrantRepository(db_session)
    await repo.register_start(CHANNEL_MAX, 701, {"name": "Абитуриент MAX"})
    await repo.register_start(CHANNEL_TELEGRAM, 801, {"name": "Абитуриент TG"})
    await _employee(db_session, "Сотрудник", 501)
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session,
        FakeUsersClient(db_session),
        max_client=max_client,
        telegram_client=telegram_client,
    )

    preview = await service.preview_audience("all_entrants", [])
    assert preview["summary"]["total"] == 2
    assert preview["summary"]["entrants"] == 2

    created = await service.create(
        title="День открытых дверей",
        content="Ждём вас, {first_name}!",
        scheduled_at=None,
        target_type="all_entrants",
        target_ids=[],
        buttons=[],
        created_by="admin",
    )
    result = await service.send(db_session, created["id"])

    assert result == {"sent": 2, "failed": 0, "total": 2}
    # Сотрудник в аудиторию «Все абитуриенты» не входит.
    assert [c["target"] for c in max_client.sent] == [{"user_id": 701}]
    assert [c["target"] for c in telegram_client.sent] == [{"user_id": 801}]
    plan = await service.delivery_plan(created["id"])
    assert {item["recipient_kind"] for item in plan["items"]} == {"entrant"}


@pytest.mark.asyncio
async def test_entrant_who_is_also_a_recipient_gets_one_message(db_session):
    repo = EntrantRepository(db_session)
    await repo.register_start(CHANNEL_MAX, 501, {"name": "Студент со стенда"})
    await _employee(db_session, "Студент", 501)
    max_client, telegram_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(
        db_session,
        FakeUsersClient(db_session),
        max_client=max_client,
        telegram_client=telegram_client,
    )

    created = await service.create(
        title="Всем",
        content="Привет",
        scheduled_at=None,
        target_type="",
        target_ids=[],
        targets=[{"type": "all_employees"}, {"type": "all_entrants"}],
        buttons=[],
        created_by="admin",
    )
    result = await service.send(db_session, created["id"])

    assert result == {"sent": 1, "failed": 0, "total": 1}
    assert [c["target"] for c in max_client.sent] == [{"user_id": 501}]


class CallbackClient(FakeClient):
    def __init__(self):
        super().__init__("max")
        self.answers = []

    async def answer_callback(self, callback_id, notification=None, message=None):
        self.answers.append({"notification": notification, "message": message})


def _buttons(message):
    keyboard = message.get("attachments") or message.get("keyboard")
    return [b for row in keyboard[0]["payload"]["buttons"] for b in row]


@pytest.mark.asyncio
async def test_labs_button_lists_the_megalaboratories():
    client = CallbackClient()
    bot = EntrantBotService(client, channel=CHANNEL_MAX)

    result = await bot.handle_callback(5, "ent:labs", callback_id="cb")

    assert result == {"status": "labs"}
    text = client.messages[-1]["text"]
    assert text.count("<b>") == len(MEGALABS) + 1
    assert len(MEGALABS) == 4
    assert "Мегалаборатория лазерных технологий" in text
    assert "КосМоЦентр" not in text
    assert _buttons(client.messages[-1])[0]["url"] == INFRASTRUCTURE_URL


@pytest.mark.asyncio
async def test_social_button_from_old_messages_is_still_answered():
    client = CallbackClient()
    bot = EntrantBotService(client, channel=CHANNEL_MAX)
    result = await bot.handle_callback(5, "ent:social", callback_id="cb")
    assert result == {"status": "unavailable"}
    assert client.messages[-1]["text"] == UNAVAILABLE_MESSAGE


@pytest.mark.asyncio
async def test_career_test_walks_through_the_stand_steps():
    client = CallbackClient()
    bot = EntrantBotService(client, channel=CHANNEL_MAX)

    await bot.handle_callback(5, "ent:test", callback_id="cb")
    step1 = _buttons(client.messages[-1])
    assert [b["payload"] for b in step1] == ["ent:lv:b", "ent:lv:m"]

    await bot.handle_callback(5, "ent:lv:b", callback_id="cb")
    step2 = _buttons(client.answers[-1]["message"])
    assert step2[0]["payload"] == "ent:dir:b:1"  # IT-направление
    await bot.handle_callback(5, step2[0]["payload"], callback_id="cb")
    step2 = _buttons(client.answers[-1]["message"])
    assert step2[0]["text"].startswith("✓ ")
    assert step2[-1]["payload"] == "ent:ex:1:0"

    await bot.handle_callback(5, "ent:ex:1:0", callback_id="cb")
    step3 = _buttons(client.answers[-1]["message"])
    exams = CareerAnswers("b", 1).exam_options()
    assert [b["text"] for b in step3[: len(exams)]] == exams

    result = await bot.handle_callback(5, "ent:res:b:1:0", callback_id="cb")
    expected = CareerAnswers("b", 1).results()
    assert result == {"status": "result", "programs": len(expected)}
    assert expected and all("IT-направление" in p["directions"] for p in expected)
    assert expected[0]["name"] in client.messages[-1]["text"]
    assert client.answers[-1]["message"]["attachments"] == []


def test_career_filters_match_the_stand():
    master = CareerAnswers("m").results()
    assert master and {p["type"] for p in master} == {"Магистратура"}
    everything = CareerAnswers("b").results()
    assert {p["type"] for p in everything} <= {"Бакалавриат", "Специалитет"}
    assert len(everything) + len(master) == len(programs())
    # Выбран экзамен — остаются программы, где он есть хотя бы в одной группе.
    exams = CareerAnswers("b").exam_options()
    chemistry = 1 << exams.index("Химия")
    chosen = CareerAnswers("b", 0, chemistry).results()
    assert chosen and all(any("Химия" in g for g in p["exams"]) for p in chosen)


@pytest.mark.asyncio
async def test_malformed_entrant_callback_is_ignored():
    client = CallbackClient()
    bot = EntrantBotService(client, channel=CHANNEL_MAX)
    assert (await bot.handle_callback(5, "ent:dir:x:abc")) == {"status": "ignored"}
