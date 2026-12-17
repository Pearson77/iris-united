import io
import zipfile
from datetime import datetime

import pytest

from src.db.models import CHAT_BOT_ACTIVE, Conversation, Role
from src.repositories.employee_repository import EmployeeRepository
from src.services.admin_maintenance_service import AdminMaintenanceService
from src.services.broadcast_service import BroadcastService
from src.services.callback_handler import CallbackHandler
from src.services.template_engine import TemplateEngine
from tests.conftest import FakeUsersClient, make_broadcast_service


class RecordingClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.edited: list[dict[str, object]] = []
        self.deleted: list[dict[str, object]] = []

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.calls.append(
            {
                "target": target,
                "text": text,
                "attachments": attachments,
                "keyboard": keyboard,
            }
        )
        if target.get("chat_id"):
            return {"body": {"mid": f"chat-{target['chat_id']}"}}
        return {"body": {"mid": f"user-{target['user_id']}"}}

    async def edit_message(
        self, message_id, text, attachments=None, keyboard=None, **kwargs
    ):
        self.edited.append(
            {"message_id": message_id, "text": text, "chat_id": kwargs.get("chat_id")}
        )
        return {"ok": True}

    async def delete_message(self, message_id, **kwargs):
        self.deleted.append(
            {"message_id": message_id, "chat_id": kwargs.get("chat_id")}
        )
        return {"ok": True}


class FakeScheduler:
    def __init__(self) -> None:
        self.enqueued: list[dict[str, object]] = []
        self.revoked: list[str] = []
        self._counter = 0

    @property
    def configured(self) -> bool:
        return True

    @staticmethod
    def owns(task_id: str | None) -> bool:
        return bool(task_id)

    async def enqueue(self, broadcast_id: int, *, eta=None) -> str:
        self._counter += 1
        task_id = f"task-{self._counter}"
        self.enqueued.append(
            {"broadcast_id": broadcast_id, "eta": eta, "task_id": task_id}
        )
        return task_id

    async def revoke(self, task_id: str | None) -> None:
        if task_id:
            self.revoked.append(task_id)


@pytest.mark.asyncio
async def test_role_assignment_persists_and_can_be_cleared(db_session):
    role = Role(name="Operators")
    db_session.add(role)
    await db_session.flush()

    service = AdminMaintenanceService(db_session)
    created = await service.create_employee(
        actor_name="admin",
        full_name="Alice Example",
        max_user_id=501,
        role_ids=[role.id],
    )

    employee_repo = EmployeeRepository(db_session)
    employees_in_role = await employee_repo.list_by_role(role.id)
    assert [employee.id for employee in employees_in_role] == [created["id"]]

    updated = await service.update_employee(
        created["id"], actor_name="admin", role_ids=[]
    )
    assert updated is True
    assert await employee_repo.list_by_role(role.id) == []


@pytest.mark.asyncio
async def test_delivery_plan_for_role_target_expands_to_employees(db_session):
    role = Role(name="Admissions")
    db_session.add(role)
    await db_session.flush()

    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin",
        full_name="Bob Example",
        max_user_id=777,
        role_ids=[role.id],
    )

    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    created = await service.create(
        title="Role broadcast",
        content="Hello {full_name}",
        scheduled_at=None,
        target_type="role",
        target_ids=[role.id],
        buttons=[],
        created_by="admin",
    )

    plan = await service.delivery_plan(created["id"])
    assert plan["summary"]["employee_total"] == 1
    assert plan["summary"]["conversation_total"] == 0
    assert plan["items"][0]["recipient_profile_id"] == employee["id"]
    assert plan["items"][0]["status"] == "planned"


@pytest.mark.asyncio
async def test_delivery_plan_exposes_the_recipient_kind(db_session):
    client = RecordingClient()
    users_client = FakeUsersClient(db_session)
    student = users_client.add_recipient(31, "Студентов Пётр", max_user_id=310)
    student["kind"] = "student"
    staff = users_client.add_recipient(32, "Сотрудников Иван", max_user_id=320)
    staff["kind"] = "staff"
    service = make_broadcast_service(db_session, client, users_client=users_client)
    created = await service.create(
        title="Mixed",
        content="Hello",
        scheduled_at=None,
        target_type="all_students",
        target_ids=[],
        buttons=[],
        created_by="admin",
    )

    plan = await service.delivery_plan(created["id"])
    kinds = {item["recipient_name"]: item["recipient_kind"] for item in plan["items"]}
    assert kinds == {"Студентов Пётр": "student", "Сотрудников Иван": "staff"}

    assert BroadcastService._recipient_kind({"roles": ["Студент"]}) == "student"
    assert (
        BroadcastService._recipient_kind({"roles": ["Студент", "Куратор"]}) == "staff"
    )
    assert BroadcastService._recipient_kind({"roles": []}) == ""


@pytest.mark.asyncio
async def test_imported_recipient_variables_survive_plan_and_render(db_session):
    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin",
        full_name="Иванов Иван",
        max_user_id=778,
        role_ids=[],
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Imported",
        content="Здравствуйте, {full_name}. Договор {номер_договора}",
        scheduled_at=None,
        target_type="import",
        target_ids=[],
        targets=[{"type": "person", "ids": [employee["id"]]}],
        recipient_variables=[
            {
                "profile_id": employee["id"],
                "values": {"номер_договора": "00123"},
            }
        ],
        buttons=[],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    assert broadcast.targets[0].recipient_variables == {"номер_договора": "00123"}
    assert broadcast.delivery_plans[0].recipient_meta["custom_variables"] == {
        "номер_договора": "00123"
    }

    await service.send(db_session, created["id"])
    assert client.calls[0]["text"] == "Здравствуйте, Иванов Иван. Договор 00123"


@pytest.mark.asyncio
async def test_duplicate_excel_rows_off_by_default_collapse_to_one_delivery(
    db_session,
):
    """Без включённого режима повторов — старая логика: один профиль, одна доставка.

    Сам импорт Excel (users-service) сегодня уже не пускает вторую строку того
    же ФИО дальше статуса `duplicate`, так что сюда, в обычном пути, никогда не
    попадёт `ids` с повтором `target_id` без номера строки. Здесь фиксируется
    именно это: план доставки для одного выбранного получателя — одна строка.
    """
    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin", full_name="Кураторов Иван", max_user_id=901, role_ids=[]
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Import",
        content="Группа: {группа}",
        scheduled_at=None,
        target_type="import",
        target_ids=[],
        targets=[{"type": "person", "ids": [employee["id"]]}],
        recipient_variables=[
            {"profile_id": employee["id"], "values": {"группа": "ЭВБО-01-26"}},
        ],
        buttons=[],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    assert len(broadcast.targets) == 1
    assert broadcast.targets[0].source_row_number is None
    assert len(broadcast.delivery_plans) == 1
    assert broadcast.delivery_plans[0].recipient_key == f"profile:{employee['id']}"


@pytest.mark.asyncio
async def test_duplicate_excel_rows_on_creates_one_delivery_per_row(db_session):
    """Режим повторов: тот же профиль, разные строки Excel — разные доставки.

    Две строки с одним `profile_id` и разной `группа` дают два
    `BroadcastTarget` (со своим `source_row_number`) и два независимых плана
    доставки со своими `idempotency_key` (`recipient_key`), и текст каждого
    рендерится из значений его собственной строки.
    """
    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin", full_name="Кураторов Иван", max_user_id=902, role_ids=[]
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Import duplicate rows",
        content="Группа: {группа}",
        scheduled_at=None,
        target_type="import",
        target_ids=[],
        targets=[{"type": "person", "ids": [employee["id"], employee["id"]]}],
        recipient_variables=[
            {
                "profile_id": employee["id"],
                "values": {"группа": "ЭВБО-01-26"},
                "source_row_number": 20,
            },
            {
                "profile_id": employee["id"],
                "values": {"группа": "ЭББО-01-26"},
                "source_row_number": 23,
            },
        ],
        buttons=[],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    assert sorted(t.source_row_number for t in broadcast.targets) == [20, 23]
    assert len(broadcast.delivery_plans) == 2
    keys = sorted(plan.recipient_key for plan in broadcast.delivery_plans)
    assert keys == [
        f"profile:{employee['id']}:row:20",
        f"profile:{employee['id']}:row:23",
    ]

    await service.send(db_session, created["id"])
    texts = sorted(call["text"] for call in client.calls)
    assert texts == ["Группа: ЭББО-01-26", "Группа: ЭВБО-01-26"]

    # Повторный пересчёт плана не плодит новых строк с тем же idempotency_key.
    await service.rebuild_delivery_plan(created["id"])
    rebuilt = await service.broadcast_repo.get_by_id(created["id"])
    assert sorted(plan.recipient_key for plan in rebuilt.delivery_plans) == keys


@pytest.mark.asyncio
async def test_duplicate_excel_rows_identical_values_still_produce_two_deliveries(
    db_session,
):
    """«Каждая строка Excel — своё сообщение» — буквально, даже если строки одинаковы."""
    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin", full_name="Кураторов Иван", max_user_id=903, role_ids=[]
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Import identical rows",
        content="Здравствуйте",
        scheduled_at=None,
        target_type="import",
        target_ids=[],
        targets=[{"type": "person", "ids": [employee["id"], employee["id"]]}],
        recipient_variables=[
            {
                "profile_id": employee["id"],
                "values": {"группа": "ЭВБО-01-26"},
                "source_row_number": 5,
            },
            {
                "profile_id": employee["id"],
                "values": {"группа": "ЭВБО-01-26"},
                "source_row_number": 6,
            },
        ],
        buttons=[],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    assert len(broadcast.targets) == 2
    assert len(broadcast.delivery_plans) == 2

    await service.send(db_session, created["id"])
    assert len(client.calls) == 2


@pytest.mark.asyncio
async def test_recipient_variables_for_an_unselected_profile_are_rejected(db_session):
    """Значения импорта относятся к невыбранному получателю — не проходят вовсе."""
    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin", full_name="Кураторов Иван", max_user_id=904, role_ids=[]
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    with pytest.raises(ValueError, match="невыбранному получателю"):
        await service.create(
            title="Import",
            content="Здравствуйте",
            scheduled_at=None,
            target_type="import",
            target_ids=[],
            targets=[{"type": "person", "ids": [employee["id"]]}],
            recipient_variables=[
                {"profile_id": employee["id"] + 999, "values": {}, "source_row_number": 1},
            ],
            buttons=[],
            created_by="admin",
        )
    assert client.calls == []


@pytest.mark.asyncio
async def test_group_chat_link_is_planned_and_rendered(db_session):
    """`{chat_link}` — ссылка на чат учебной группы получателя из users-service."""
    link = "https://max.ru/join/token"
    users_client = FakeUsersClient(db_session)
    users_client.add_recipient(
        1,
        "Студентов Пётр",
        max_user_id=101,
        study_group_id=10,
        study_group_chat_link=link,
    )
    users_client.add_recipient(2, "Сотрудников Иван", max_user_id=102)

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Чат группы: {chat_link}",
        scheduled_at=None,
        target_type="all_students",
        target_ids=[],
        targets=[{"type": "all_students"}],
        buttons=[],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    links = {
        plan.recipient_name: plan.recipient_meta.get("chat_link")
        for plan in broadcast.delivery_plans
    }
    assert links == {"Студентов Пётр": link, "Сотрудников Иван": ""}

    await service.send(db_session, created["id"])
    texts = {call["target"]["user_id"]: call["text"] for call in client.calls}
    assert texts[101] == f"Чат группы: {link}"
    # Получателю без группы подставлять нечего — на месте плейсхолдера пусто.
    assert texts[102] == "Чат группы: "


@pytest.mark.asyncio
async def test_curator_chat_links_and_cloud_folder_are_planned_and_rendered(db_session):
    """`{curator_chat_links}` и `{cloud_folder}` — данные куратора из users-service."""
    users_client = FakeUsersClient(db_session)
    users_client.add_recipient(
        1,
        "Кураторов Пётр",
        max_user_id=101,
        curator_chat_links=[
            {"title": "ИКБО-01-22", "link": "https://max.ru/join/one"},
            {"title": "ИКБО-02-22", "link": "https://max.ru/join/two"},
        ],
        personal_folder_url="https://cloud.mirea.ru/s/abc",
    )
    users_client.add_recipient(2, "Сотрудников Иван", max_user_id=102)

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Чаты:\n{curator_chat_links}\nПапка: {cloud_folder}",
        scheduled_at=None,
        target_type="all_employees",
        target_ids=[],
        targets=[{"type": "all_employees"}],
        buttons=[],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    planned = {
        plan.recipient_name: plan.recipient_meta.get("cloud_folder")
        for plan in broadcast.delivery_plans
    }
    assert planned == {
        "Кураторов Пётр": "https://cloud.mirea.ru/s/abc",
        "Сотрудников Иван": "",
    }

    await service.send(db_session, created["id"])
    texts = {call["target"]["user_id"]: call["text"] for call in client.calls}
    assert texts[101] == (
        "Чаты:\n"
        "ИКБО-01-22 — https://max.ru/join/one\n"
        "ИКБО-02-22 — https://max.ru/join/two\n"
        "Папка: https://cloud.mirea.ru/s/abc"
    )
    # Некуратор без папки: на месте плейсхолдеров остаются пустые строки.
    assert texts[102] == "Чаты:\n\nПапка: "


@pytest.mark.asyncio
async def test_link_buttons_carry_each_recipients_own_chat(db_session):
    """Кнопка-ссылка собирается на каждого адресата: у неё свой адрес и своя подпись."""
    link = "https://max.ru/join/token"
    users_client = FakeUsersClient(db_session)
    users_client.add_recipient(
        1,
        "Студентов Пётр",
        max_user_id=101,
        study_group_id=10,
        study_group_chat_link=link,
    )
    users_client.add_recipient(2, "Сотрудников Иван", max_user_id=102)

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Здравствуйте!",
        scheduled_at=None,
        target_type="all_students",
        target_ids=[],
        targets=[{"type": "all_students"}],
        buttons=[
            {"text": "Приду", "row": 0, "position": 0},
            {
                "text": "Чат группы",
                "kind": "link",
                "url": "{chat_link}",
                "row": 0,
                "position": 1,
            },
        ],
        created_by="admin",
    )

    await service.send(db_session, created["id"])
    keyboards = {
        call["target"]["user_id"]: call["keyboard"][0]["payload"]["buttons"][0]
        for call in client.calls
    }
    assert keyboards[101][1] == {
        "type": "link",
        "text": "Чат группы",
        "url": link,
    }
    # У сотрудника группы нет: подставить нечего, и ссылка не уезжает вовсе —
    # зато callback-кнопка рядом с ней доходит.
    assert [item["text"] for item in keyboards[102]] == ["Приду"]


async def _active_chat(db_session, *, name="ИКБО-01-24", chat_id="7788", group_id=None):
    chat = Conversation(
        name=name,
        max_chat_id=chat_id,
        title=name,
        bot_status=CHAT_BOT_ACTIVE,
        is_active=True,
        study_group_id=group_id,
        study_group_title=name if group_id else "",
    )
    db_session.add(chat)
    await db_session.flush()
    return chat


@pytest.mark.asyncio
async def test_chat_target_becomes_a_delivery_plan_row(db_session):
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Chat broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[],
        created_by="admin",
    )

    plan = await service.delivery_plan(created["id"])
    assert [item["recipient_type"] for item in plan["items"]] == ["conversation"]
    row = plan["items"][0]
    assert row["conversation_id"] == chat.id
    assert row["recipient_chat_id"] == "7788"
    assert row["recipient_name"] == "ИКБО-01-24"


@pytest.mark.asyncio
async def test_chat_broadcast_is_sent_to_the_chat_address(db_session):
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Chat broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[],
        created_by="admin",
    )
    await service.send(db_session, created["id"])

    assert [call["target"] for call in client.calls] == [{"chat_id": "7788"}]


@pytest.mark.asyncio
async def test_chat_link_uses_linked_groups_invitation_in_text_and_button(db_session):
    chats = [await _active_chat(db_session, chat_id=str(7788 + n), group_id=10 + n) for n in range(2)]
    users_client = FakeUsersClient(db_session)
    links = ["https://max.ru/join/first-group", "https://max.ru/join/second-group"]
    for n, link in enumerate(links):
        users_client.add_study_group(10 + n, f"ИКБО-0{n + 1}-24")
        users_client.study_group_details[10 + n] = {"max_chat_link": link}
    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)
    created = await service.create(
        title="Group invitations", content="Чат группы: {chat_link}",
        scheduled_at=None, target_type="conversation", target_ids=[c.id for c in chats],
        buttons=[{"text": "Войти в чат", "kind": "link", "url": "{chat_link}", "row": 0, "position": 0}],
        created_by="admin",
    )
    await service.send(db_session, created["id"])
    calls = {call["target"]["chat_id"]: call for call in client.calls}
    for n, link in enumerate(links):
        call = calls[str(7788 + n)]
        assert call["text"] == f"Чат группы: {link}"
        assert call["keyboard"][0]["payload"]["buttons"][0][0]["url"] == link
        variables = await CallbackHandler(service.broadcast_repo)._reply_variables(
            created["id"], 12345, "max", {}, chat_id=str(7788 + n)
        )
        assert TemplateEngine.apply("Ваш чат: {chat_link}", variables) == f"Ваш чат: {link}"


@pytest.mark.asyncio
async def test_group_chat_renders_group_students_from_linked_group(db_session):
    chat = await _active_chat(db_session, group_id=10)
    users_client = FakeUsersClient(db_session)
    users_client.add_study_group(10, "ИКБО-01-24")
    users_client.study_group_details[10] = {
        "curator_context": {
            "group_id": 10,
            "group_title": "ИКБО-01-24",
            "students": [
                {
                    "profile_id": 1,
                    "full_name": "Яковлев Ян Янович",
                    "surname": "Яковлев",
                    "first_name": "Ян",
                    "patronymic": "Янович",
                    "max_user_id": 303,
                    "max_display_name": "Ян Яковлев",
                }
            ],
        }
    }
    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)
    created = await service.create(
        title="Chat broadcast",
        content="{group_students}",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[],
        created_by="admin",
    )

    await service.send(db_session, created["id"])

    assert client.calls[0]["text"] == (
        "Группа ИКБО-01-24:\n"
        '1. Яковлев Ян Янович — <a href="max://user/303">Ян Яковлев</a>'
    )


@pytest.mark.asyncio
async def test_chat_without_a_linked_group_fails_instead_of_sending_nothing(db_session):
    """Пустой `{group_students}` — не повод отдавать мессенджеру пустой текст.

    Беседа без привязки к учебной группе не даёт составу откуда взяться, и текст
    из одного плейсхолдера после подстановки пуст. MAX отвечает на такое кодом
    протокола (`errors.send-message.empty`), по которому не понять ни адресата,
    ни причину, — поэтому останавливаемся раньше и называем плейсхолдер.
    """
    chat = await _active_chat(db_session, name="ЭНБО-01-26", group_id=None)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Chat broadcast",
        content="{group_students}",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[],
        created_by="admin",
    )

    await service.send(db_session, created["id"])

    assert client.calls == []
    plans = await service.broadcast_repo.list_delivery_plans(created["id"])
    assert [plan.status for plan in plans] == ["failed"]
    assert "{group_students}" in plans[0].error
    assert "привязана к учебной группе" in plans[0].error


@pytest.mark.asyncio
async def test_chat_gets_the_message_without_a_button_whose_label_went_empty(
    db_session,
):
    """Подпись кнопки из личного плейсхолдера в беседе пустеет.

    MAX на кнопку без подписи отвечает `Field 'text' size (0) must be at least 1`
    и не принимает сообщение целиком — в чат не уходило ничего. Теперь уходит
    сообщение с остальными кнопками.
    """
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Chat broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[
            {"text": "Приду", "row": 0, "position": 0},
            {"text": "{full_name}", "row": 0, "position": 1},
        ],
        created_by="admin",
    )

    await service.send(db_session, created["id"])

    plans = await service.broadcast_repo.list_delivery_plans(created["id"])
    assert [plan.status for plan in plans] == ["sent"]
    rows = client.calls[0]["keyboard"][0]["payload"]["buttons"]
    assert [[button["text"] for button in row] for row in rows] == [["Приду"]]


@pytest.mark.asyncio
async def test_duplicate_excel_rows_are_distinguishable_in_the_send_log(db_session):
    """Журнал отправки различает доставки одному человеку номером строки Excel."""
    admin_service = AdminMaintenanceService(db_session)
    employee = await admin_service.create_employee(
        actor_name="admin", full_name="Кураторов Иван", max_user_id=905, role_ids=[]
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Import duplicate rows",
        content="Группа: {группа}",
        scheduled_at=None,
        target_type="import",
        target_ids=[],
        targets=[{"type": "person", "ids": [employee["id"], employee["id"]]}],
        recipient_variables=[
            {
                "profile_id": employee["id"],
                "values": {"группа": "ЭВБО-01-26"},
                "source_row_number": 12,
            },
            {
                "profile_id": employee["id"],
                "values": {"группа": "ЭББО-01-26"},
                "source_row_number": 15,
            },
        ],
        buttons=[],
        created_by="admin",
    )

    await service.send(db_session, created["id"])

    logs = await service.logs(created["id"])
    assert sorted(log["source_row_number"] for log in logs) == [12, 15]


@pytest.mark.asyncio
async def test_a_chat_without_the_bot_fails_with_a_readable_reason(db_session):
    """Код ошибки MAX не подсказал бы, что чинить: бота надо вернуть в беседу."""
    chat = await _active_chat(db_session)
    chat.bot_status = "removed"
    chat.is_active = False
    await db_session.flush()

    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    created = await service.create(
        title="Chat broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[],
        created_by="admin",
    )
    await service.send(db_session, created["id"])

    plan = await service.delivery_plan(created["id"])
    assert plan["items"][0]["status"] == "failed"
    assert plan["items"][0]["error"] == "Бот не состоит в чате"
    assert client.calls == []


async def _chat_broadcast(service, chat, *, content="Объявление"):
    created = await service.create(
        title="Chat broadcast",
        content=content,
        scheduled_at=None,
        target_type="conversation",
        target_ids=[chat.id],
        buttons=[],
        created_by="admin",
    )
    await service.send(service.broadcast_repo.session, created["id"])
    return created["id"]


@pytest.mark.asyncio
async def test_sent_chat_message_is_edited_in_the_chat(db_session):
    """Адрес чатового сообщения -- chat_id: поля получателя у беседы нет вовсе."""
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    broadcast_id = await _chat_broadcast(service, chat, content="Первая версия")

    result = await service.edit_sent_message(
        broadcast_id=broadcast_id, content="Вторая версия"
    )

    assert result == {"updated": 1, "failed": 0}
    assert [edit["message_id"] for edit in client.edited] == ["chat-7788"]
    assert client.edited[0]["text"] == "Вторая версия"


@pytest.mark.asyncio
async def test_sent_chat_message_is_revoked_from_the_chat(db_session):
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    broadcast_id = await _chat_broadcast(service, chat)

    result = await service.revoke_sent_messages(broadcast_id=broadcast_id)

    assert result == {"revoked": 1, "failed": 0}
    # MAX удаляет по одному `message_id` и адрес беседы не использует -- сам
    # адрес проверяется там, где он уходит в клиент (Telegram), и в правке.
    assert [delete["message_id"] for delete in client.deleted] == ["chat-7788"]
    refreshed = await service.get(broadcast_id)
    assert refreshed is not None
    assert refreshed["status"] == "revoked"


@pytest.mark.asyncio
async def test_chat_edit_renders_the_same_variables_as_the_send(db_session):
    """В беседе нет личного ФИО: правка обязана рендериться как отправка."""
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    content = "Здравствуйте, {full_name}! Явка обязательна."
    broadcast_id = await _chat_broadcast(service, chat, content=content)

    await service.edit_sent_message(broadcast_id=broadcast_id, content=content)

    assert client.edited[0]["text"] == client.calls[0]["text"]


@pytest.mark.asyncio
async def test_mixed_broadcast_edits_the_chat_and_the_person_by_own_address(db_session):
    """Одна рассылка, два вида адресов -- перепутать их нельзя."""
    chat = await _active_chat(db_session)
    await AdminMaintenanceService(db_session).create_employee(
        actor_name="admin", full_name="Пётр Сотрудник", max_user_id=601, role_ids=[]
    )
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Смешанная",
        content="Объявление",
        scheduled_at=None,
        target_type=None,
        target_ids=None,
        targets=[
            {"type": "conversation", "ids": [chat.id]},
            {"type": "all_employees"},
        ],
        buttons=[],
        created_by="admin",
    )
    await service.send(db_session, created["id"])

    result = await service.edit_sent_message(
        broadcast_id=created["id"], content="Уточнение"
    )

    assert result == {"updated": 2, "failed": 0}
    assert {edit["message_id"] for edit in client.edited} == {"chat-7788", "user-601"}


@pytest.mark.asyncio
async def test_chat_export_drops_the_personal_columns(db_session):
    """У беседы нет ни MAX ID, ни Telegram ID: столбцы были бы прочерками."""
    chat = await _active_chat(db_session)
    service = make_broadcast_service(db_session, RecordingClient())
    broadcast_id = await _chat_broadcast(service, chat)

    _, content = await service.build_export(broadcast_id)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        workbook = archive.read("xl/workbook.xml").decode("utf-8")
        recipients_sheet = archive.read("xl/worksheets/sheet2.xml").decode("utf-8")

    assert 'name="Чаты"' in workbook
    assert "MAX ID" not in recipients_sheet
    assert "Telegram ID" not in recipients_sheet
    assert "ИКБО-01-24" in recipients_sheet


@pytest.mark.asyncio
async def test_chat_log_carries_the_chat_address(db_session):
    """Без `recipient_chat_id` строку журнала беседы нечем подписать в интерфейсе."""
    chat = await _active_chat(db_session)
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    broadcast_id = await _chat_broadcast(service, chat)

    logs = await service.logs(broadcast_id)

    assert [log["recipient_chat_id"] for log in logs] == ["7788"]
    assert logs[0]["recipient_max_user_id"] is None

@pytest.mark.asyncio
async def test_group_chat_option_replaces_personal_messages(db_session):
    """Одно сообщение в беседу вместо N личных — и только для групп с чатом."""
    await _active_chat(db_session, name="ИКБО-01-24", chat_id="7788", group_id=10)

    users_client = FakeUsersClient(db_session)
    users_client.add_study_group(10, "ИКБО-01-24")
    users_client.add_recipient(1, "Студент С Чатом", max_user_id=101, study_group_id=10)
    users_client.add_recipient(2, "Студент Без Чата", max_user_id=102, study_group_id=20)
    users_client.add_recipient(3, "Сотрудник", max_user_id=103)

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="all_students",
        target_ids=[],
        buttons=[],
        created_by="admin",
        send_to_group_chats=True,
    )

    plan = await service.delivery_plan(created["id"])
    names = sorted(item["recipient_name"] for item in plan["items"])
    assert names == ["ИКБО-01-24", "Сотрудник", "Студент Без Чата"]


@pytest.mark.asyncio
async def test_without_the_option_group_chats_are_not_used(db_session):
    await _active_chat(db_session, name="ИКБО-01-24", chat_id="7788", group_id=10)

    users_client = FakeUsersClient(db_session)
    users_client.add_recipient(1, "Студент С Чатом", max_user_id=101, study_group_id=10)

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="all_students",
        target_ids=[],
        buttons=[],
        created_by="admin",
    )

    plan = await service.delivery_plan(created["id"])
    assert [item["recipient_name"] for item in plan["items"]] == ["Студент С Чатом"]


@pytest.mark.asyncio
async def test_an_inactive_group_chat_leaves_personal_delivery_alone(db_session):
    """Иначе аудитория потерялась бы молча: в беседу писать нельзя, а людей убрали."""
    chat = await _active_chat(db_session, chat_id="7788", group_id=10)
    chat.bot_status = "left"
    chat.is_active = False
    await db_session.flush()

    users_client = FakeUsersClient(db_session)
    users_client.add_recipient(1, "Студент", max_user_id=101, study_group_id=10)

    client = RecordingClient()
    service = make_broadcast_service(db_session, client, users_client=users_client)

    created = await service.create(
        title="Broadcast",
        content="Объявление",
        scheduled_at=None,
        target_type="all_students",
        target_ids=[],
        buttons=[],
        created_by="admin",
        send_to_group_chats=True,
    )

    plan = await service.delivery_plan(created["id"])
    assert [item["recipient_name"] for item in plan["items"]] == ["Студент"]


@pytest.mark.asyncio
async def test_an_unknown_target_type_is_still_rejected(db_session):
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)
    with pytest.raises(ValueError, match="Недопустимый тип аудитории"):
        await service.create(
            title="Broadcast",
            content="Hello",
            scheduled_at=None,
            target_type="telepathy",
            target_ids=[1],
            buttons=[],
            created_by="admin",
        )
    assert client.calls == []


@pytest.mark.asyncio
async def test_scheduled_broadcast_create_update_queue_cancel_and_reconcile(db_session):
    employee_service = AdminMaintenanceService(db_session)
    await employee_service.create_employee(
        actor_name="admin",
        full_name="Queue User",
        max_user_id=900,
        role_ids=[],
    )

    scheduler = FakeScheduler()
    client = RecordingClient()
    service = make_broadcast_service(db_session, client, scheduler=scheduler)

    scheduled_at = "2035-01-01T10:00:00+00:00"
    created = await service.create(
        title="Scheduled",
        content="Hello",
        scheduled_at=datetime.fromisoformat(scheduled_at),
        target_type="all_employees",
        target_ids=[],
        buttons=[],
        created_by="admin",
    )
    detail = await service.get(created["id"])
    assert detail is not None
    assert detail["status"] == "scheduled"
    assert detail["dispatch_task_id"] == "task-1"
    assert scheduler.enqueued[0]["eta"] is not None

    updated = await service.update(
        broadcast_id=created["id"],
        scheduled_at=datetime.fromisoformat("2035-01-02T10:00:00+00:00"),
    )
    assert updated["status"] == "scheduled"
    refreshed = await service.get(created["id"])
    assert refreshed is not None
    assert refreshed["dispatch_task_id"] == "task-2"
    assert scheduler.revoked == ["task-1"]

    queued = await service.queue_send(created["id"])
    assert queued["status"] == "queued"
    refreshed = await service.get(created["id"])
    assert refreshed is not None
    assert refreshed["status"] == "queued"
    assert refreshed["dispatch_task_id"] == "task-3"
    plan = await service.delivery_plan(created["id"])
    assert plan["summary"]["status_counts"]["queued"] == plan["summary"]["total"]

    cancelled = await service.cancel_scheduled_send(created["id"])
    assert cancelled["status"] == "cancelled"
    refreshed = await service.get(created["id"])
    assert refreshed is not None
    assert refreshed["status"] == "cancelled"

    await service.update(
        broadcast_id=created["id"],
        scheduled_at=datetime.fromisoformat("2035-01-03T10:00:00+00:00"),
    )
    broadcast_model = await service.broadcast_repo.get_by_id(created["id"])
    assert broadcast_model is not None
    await service.broadcast_repo.update(broadcast_model, dispatch_task_id=None)
    await service.broadcast_repo.session.commit()

    reconcile = await service.reconcile_dispatch_jobs()
    assert reconcile == {"requeued": 1}
    refreshed = await service.get(created["id"])
    assert refreshed is not None
    assert refreshed["dispatch_task_id"] == "task-5"
