from datetime import date
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from src.db.models import CHAT_BOT_ACTIVE, Conversation
from src.main import app
from src.services.broadcast_service import BroadcastService
from src.services.callback_handler import CallbackHandler
from src.services.chat_audience_import import (
    import_chat_audience,
    normalize_group_title,
)
from tests.conftest import make_broadcast_service
from tests.test_broadcast_delivery_plan import RecordingClient


def _xlsx(rows: list[list[object]]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def _chat(
    chat_id: int,
    group: str,
    *,
    active: bool = True,
    bot_status: str = CHAT_BOT_ACTIVE,
    max_chat_id: str | None = None,
) -> dict[str, object]:
    return {
        "id": chat_id,
        "name": f"Чат {group}",
        "display_name": f"Чат {group}",
        "study_group_title": group,
        "is_active": active,
        "bot_status": bot_status,
        "max_chat_id": max_chat_id if max_chat_id is not None else str(chat_id * 100),
    }


def test_group_normalization_is_exact_but_ignores_safe_differences():
    assert normalize_group_title(" « ТКБО-01-26\u00a0 » ") == "ткбо-01-26"
    assert normalize_group_title("ЁЖБО-01-26") == normalize_group_title("ЕЖБО-01-26")
    assert normalize_group_title("ТКБО-01") != normalize_group_title("ТКБО-01-26")


def test_import_keeps_repeated_rows_and_all_group_chats():
    content = _xlsx(
        [
            [None, None],
            ["Учебные группы", "Тема"],
            ["ТКБО-01-26", "Первая"],
            ["« ткбо-01-26 »", "Повтор"],
            ["ЭФБО-02-26", "Недоступен"],
            ["АМББО-03-26", "Неоднозначен"],
            ["НЕИЗВ-00-00", "Не найден"],
        ]
    )
    result = import_chat_audience(
        content,
        "audience.xlsm",
        [
            _chat(1, "ТКБО-01-26"),
            _chat(2, "ЭФБО-02-26", active=False, bot_status="removed"),
            _chat(3, "АМББО-03-26"),
            _chat(4, "амббо-03-26"),
        ],
    )

    assert result["group_column"] == "Учебные группы"
    assert result["columns"] == [{"header": "Тема", "key": "тема"}]
    assert [row["status"] for row in result["rows"]] == [
        "matched",
        "matched",
        "unavailable",
        "matched",
        "unmatched",
    ]
    assert result["rows"][0]["values"] == {"тема": "Первая"}
    assert result["summary"] == {
        "matched": 3,
        "unmatched": 1,
        "ambiguous": 0,
        "unavailable": 1,
        "duplicate": 0,
        "total": 5,
        "repeated_rows": 1,
        "deliveries": 4,
        "unavailable_chats": 1,
    }
    assert [chat['id'] for chat in result['rows'][3]['conversations']] == [3, 4]
    assert result['rows'][1]['values'] == {'тема': 'Повтор'}


def test_import_builds_bounded_keys_and_preserves_excel_values():
    workbook = Workbook()
    sheet = workbook.active
    long_header = "Очень длинный заголовок " * 5
    sheet.append(
        ["Группа", "Full Name", "2026 год", "Код!", "Код?", long_header, "Дата"]
    )
    sheet.append(["ТКБО-01-26", "Иванов", 7, 12, 13, "значение", date(2026, 9, 1)])
    sheet["C2"].number_format = "0000"
    output = BytesIO()
    workbook.save(output)
    workbook.close()

    result = import_chat_audience(
        output.getvalue(), "audience.xlsx", [_chat(1, "ТКБО-01-26")]
    )
    keys = [column["key"] for column in result["columns"]]
    assert keys[:4] == ["custom_full_name", "column_2026_год", "код", "код_2"]
    assert all(len(key) <= 64 for key in keys)
    assert result["rows"][0]["values"]["column_2026_год"] == "0007"
    assert result["rows"][0]["values"]["дата"] == "2026-09-01"


def test_import_without_group_header_has_a_clear_error():
    with pytest.raises(ValueError, match="не найден столбец группы"):
        import_chat_audience(_xlsx([["ФИО", "Тема"], ["Иванов", "Тест"]]), "a.xlsx", [])


@pytest.mark.asyncio
async def test_chat_variables_are_saved_planned_rendered_and_duplicated(db_session):
    chats = [
        Conversation(
            name="Чат 1",
            max_chat_id="chat-1",
            bot_status=CHAT_BOT_ACTIVE,
            is_active=True,
            study_group_title="ТКБО-01-26",
        ),
        Conversation(
            name="Чат 2",
            max_chat_id="chat-2",
            bot_status=CHAT_BOT_ACTIVE,
            is_active=True,
            study_group_title="ТКБО-02-26",
        ),
    ]
    db_session.add_all(chats)
    await db_session.flush()
    client = RecordingClient()
    service = make_broadcast_service(db_session, client)

    created = await service.create(
        title="Импорт чатов",
        content="Тема: {тема}",
        scheduled_at=None,
        target_type="conversation",
        target_ids=[],
        targets=[
            {
                "type": "conversation",
                "ids": [chats[0].id],
                "recipient_variables": {"тема": "Первая"},
            },
            {
                "type": "conversation",
                "ids": [chats[1].id],
                "recipient_variables": {"тема": "Вторая"},
            },
        ],
        buttons=[
            {
                "text": "Открыть {тема}",
                "kind": "link",
                "url": "https://example.test/{тема}",
            }
        ],
        created_by="admin",
    )

    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    assert [target.recipient_variables for target in broadcast.targets] == [
        {"тема": "Первая"},
        {"тема": "Вторая"},
    ]
    assert [
        plan.recipient_meta["custom_variables"] for plan in broadcast.delivery_plans
    ] == [
        {"тема": "Первая"},
        {"тема": "Вторая"},
    ]

    await service.send(db_session, created["id"])
    assert {call["text"] for call in client.calls} == {"Тема: Первая", "Тема: Вторая"}
    assert {
        call["keyboard"][0]["payload"]["buttons"][0][0]["text"] for call in client.calls
    } == {
        "Открыть Первая",
        "Открыть Вторая",
    }
    assert {
        call["keyboard"][0]["payload"]["buttons"][0][0]["url"] for call in client.calls
    } == {
        "https://example.test/Первая",
        "https://example.test/Вторая",
    }

    copied = await service.duplicate(created["id"], created_by="admin")
    duplicate = await service.broadcast_repo.get_by_id(copied["id"])
    assert [target.recipient_variables for target in duplicate.targets] == [
        {"тема": "Первая"},
        {"тема": "Вторая"},
    ]

    handler = CallbackHandler(service.broadcast_repo, session=db_session)
    variables = await handler._reply_variables(
        created["id"], 999, "max", {"full_name": "Нажавший"}, "chat-1"
    )
    assert (
        service.template_engine.apply("Ответ: {тема}; {full_name}", variables)
        == "Ответ: Первая; Нажавший"
    )


def test_nested_variables_require_exactly_one_target_and_safe_keys():
    service = object.__new__(BroadcastService)
    with pytest.raises(ValueError, match="ровно одного"):
        service._validate_target_items(
            [
                {
                    "type": "conversation",
                    "ids": [1, 2],
                    "recipient_variables": {"тема": "x"},
                }
            ]
        )
    with pytest.raises(ValueError, match="Системный плейсхолдер"):
        service._validate_target_items(
            [
                {
                    "type": "conversation",
                    "ids": [1],
                    "recipient_variables": {"full_name": "x"},
                }
            ]
        )
    with pytest.raises(ValueError, match="Один чат"):
        service._validate_target_items(
            [
                {"type": "conversation", "ids": [1]},
                {"type": "conversation", "ids": [1]},
            ]
        )


def test_import_endpoint_is_protected_by_broadcast_permissions():
    with TestClient(app) as client:
        response = client.post(
            "/api/sender/broadcasts/import-chat-audience",
            files={"file": ("audience.xlsx", _xlsx([["Группа"], ["ТКБО-01-26"]]))},
        )
    assert response.status_code == 401


def test_import_endpoint_accepts_an_authorized_read_only_request():
    with TestClient(app) as client:
        response = client.post(
            "/api/sender/broadcasts/import-chat-audience",
            headers={"X-User-Permissions": "system.admin"},
            files={
                "file": (
                    "audience.xlsx",
                    _xlsx([["Группы", "Тема"], ["НЕСУЩ-99-99", "Проверка"]]),
                )
            },
        )
    assert response.status_code == 200
    assert response.json()["group_column"] == "Группы"
    assert response.json()["rows"][0]["status"] == "unmatched"
