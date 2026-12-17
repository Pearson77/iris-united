"""Область видимости чатов и их выгрузка.

До ввода портала в эксплуатацию список бесед был один на всех: любой, у кого есть
`chats.view.*`, видел чаты всего института. Теперь беседа принадлежит кафедре
через свою учебную группу, а куратору — через кураторство.
"""

import base64
import io
import zipfile

import pytest

from src.api.authorization import (
    PERM_CHATS_VIEW_CURATED,
    PERM_CHATS_VIEW_GLOBAL,
    PERM_CHATS_VIEW_UNIT,
    SenderContext,
)
from src.services.chat_service import ChatService
from tests.conftest import FakeUsersClient


async def _seed(db_session):
    """Три беседы: две у разных кафедр и одна без группы."""
    users = FakeUsersClient(db_session)
    users.add_study_group(
        10, "ИКБО-01-24", subdivision_id=1, direction_name="Информатика",
        subdivision_name="Кафедра А",
    )
    users.add_study_group(
        20, "ЭФБО-02-24", subdivision_id=2, direction_name="Экономика",
        subdivision_name="Кафедра Б",
    )
    service = ChatService(db_session, users_client=users)
    await service.create_chat("Чат А", "chat_a", study_group_id=10)
    await service.create_chat("Чат Б", "chat_b", study_group_id=20)
    await service.create_chat("Без группы", "chat_free")
    return service


def _context(*codes: str, subdivisions=(), curated=()) -> SenderContext:
    return SenderContext(
        actor_id=1,
        permissions=set(codes),
        subdivision_ids=set(subdivisions),
        curated_group_ids=set(curated),
    )


@pytest.mark.asyncio
async def test_global_reader_sees_every_chat(db_session):
    service = await _seed(db_session)
    payload = await service.list_chats(_context(PERM_CHATS_VIEW_GLOBAL))
    assert {item["name"] for item in payload["items"]} == {
        "Чат А",
        "Чат Б",
        "Без группы",
    }


@pytest.mark.asyncio
async def test_unit_reader_sees_only_his_department(db_session):
    service = await _seed(db_session)
    payload = await service.list_chats(
        _context(PERM_CHATS_VIEW_UNIT, subdivisions=[1])
    )
    assert [item["name"] for item in payload["items"]] == ["Чат А"]


@pytest.mark.asyncio
async def test_curator_sees_only_chats_of_his_groups(db_session):
    service = await _seed(db_session)
    payload = await service.list_chats(
        _context(PERM_CHATS_VIEW_CURATED, curated=[20])
    )
    assert [item["name"] for item in payload["items"]] == ["Чат Б"]


@pytest.mark.asyncio
async def test_chat_without_a_group_stays_global_only(db_session):
    """Беседа без группы не принадлежит ни кафедре, ни куратору."""
    service = await _seed(db_session)
    for context in (
        _context(PERM_CHATS_VIEW_UNIT, subdivisions=[1, 2]),
        _context(PERM_CHATS_VIEW_CURATED, curated=[10, 20]),
    ):
        payload = await service.list_chats(context)
        assert "Без группы" not in {item["name"] for item in payload["items"]}


@pytest.mark.asyncio
async def test_no_context_keeps_the_old_full_list(db_session):
    """Внутренние вызовы область не считают и получают всё, как раньше."""
    service = await _seed(db_session)
    payload = await service.list_chats()
    assert len(payload["items"]) == 3


@pytest.mark.asyncio
async def test_export_carries_group_direction_and_department(db_session):
    service = await _seed(db_session)
    payload = await service.export_chats(
        _context(PERM_CHATS_VIEW_UNIT, subdivisions=[1])
    )

    assert payload["format"] == "xlsx"
    assert payload["file_name"].startswith("chats_")
    sheet = _first_sheet(base64.b64decode(payload["content_base64"]))
    assert "Чат А" in sheet
    assert "ИКБО-01-24" in sheet
    assert "Информатика" in sheet
    assert "Кафедра А" in sheet
    # Соседняя кафедра в файл не попала — выгружается ровно видимое.
    assert "Чат Б" not in sheet


def _first_sheet(content: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return archive.read("xl/worksheets/sheet1.xml").decode("utf-8")


# --- беседы как аудитория рассылки ---------------------------------------------


def test_curator_reaches_the_chat_of_his_group():
    """Куратор рассылает по чату своей курируемой группы — новое разрешение."""
    context = _context(PERM_CHATS_VIEW_CURATED, curated=[20])
    assert context.can_view_chat({"study_group_id": 20}, 2)
    assert not context.can_view_chat({"study_group_id": 10}, 1)


def test_academic_office_has_no_chat_scope_at_all():
    """Сотрудник УО рассылает по беседам, не имея ни одного права chats.*.

    Его область — `broadcasts.create.global`, и проверка чатов не должна отнимать
    у него то, что работало до появления курируемых бесед.
    """
    from src.api.authorization import SCOPE_GLOBAL, SCOPE_NONE

    context = SenderContext(
        actor_id=1,
        permissions={"broadcasts.create.global", "broadcasts.view.global"},
    )
    assert context.chat_view_scope == SCOPE_NONE
    assert context.create_scope == SCOPE_GLOBAL


def test_department_head_reaches_the_chat_of_a_group_he_curates_elsewhere():
    """Кураторство не поглощается кафедрой — как и у учебных групп в users-service."""
    context = _context(
        PERM_CHATS_VIEW_UNIT,
        PERM_CHATS_VIEW_CURATED,
        subdivisions=[1],
        curated=[20],
    )
    assert context.can_view_chat({"study_group_id": 10}, 1)   # своя кафедра
    assert context.can_view_chat({"study_group_id": 20}, 2)   # курируемая чужая
    assert not context.can_view_chat({"study_group_id": 30}, 3)


def test_unit_reader_without_curated_grant_stops_at_his_department():
    context = _context(PERM_CHATS_VIEW_UNIT, subdivisions=[1], curated=[20])
    assert context.can_view_chat({"study_group_id": 10}, 1)
    assert not context.can_view_chat({"study_group_id": 20}, 2)
