
from __future__ import annotations

import pytest
from sqlalchemy import select

from src.core.utils import RESERVED_CALLBACK_PREFIXES, is_reserved_callback_payload
from src.db.models import Broadcast, BroadcastButton
from src.repositories.broadcast_repository import BroadcastRepository
from src.services.login_bot_service import LOGIN_CALLBACK_PREFIX
from src.services.entrant_service import ENTRANT_CALLBACK_PREFIX
from src.services.report_bot_service import REPORT_CALLBACK_PREFIX


def test_the_guard_covers_every_prefix_the_router_intercepts():
    assert set(RESERVED_CALLBACK_PREFIXES) == {
        LOGIN_CALLBACK_PREFIX,
        REPORT_CALLBACK_PREFIX,
        ENTRANT_CALLBACK_PREFIX,
    }


@pytest.mark.parametrize(
    "payload",
    [
        "login:confirm:7",
        "login:pick:7",
        "login:cancel",
        "report:5",
        "ent:test",
        "  login:confirm:7",
        "LOGIN:confirm:7",  # case
    ],
)
def test_reserved_payloads_are_recognized(payload):
    assert is_reserved_callback_payload(payload)


@pytest.mark.parametrize(
    "payload",
    ["yes", "broadcast:1:button:0", "loginish", "my-login:1", "", None],
)
def test_ordinary_payloads_are_left_alone(payload):
    assert not is_reserved_callback_payload(payload)


@pytest.mark.asyncio
async def test_set_buttons_replaces_a_reserved_payload(db_session):
    repo = BroadcastRepository(db_session)
    broadcast = Broadcast(title="Опрос", content="текст")
    db_session.add(broadcast)
    await db_session.flush()

    await repo.set_buttons(
        broadcast.id,
        [
            {"text": "Подтвердить участие", "payload": "login:confirm:42"},
            {"text": "Отчёт", "payload": "report:1"},
            {"text": "Да", "payload": "yes"},
            {"text": "Без payload"},
        ],
    )
    await db_session.commit()

    stored = await db_session.scalars(
        select(BroadcastButton)
        .where(BroadcastButton.broadcast_id == broadcast.id)
        .order_by(BroadcastButton.sort_order)
    )
    payloads = [button.payload for button in stored]

    assert payloads == [
        f"broadcast:{broadcast.id}:button:0",
        f"broadcast:{broadcast.id}:button:1",
        "yes",
        f"broadcast:{broadcast.id}:button:3",
    ]
    assert not any(is_reserved_callback_payload(p) for p in payloads)
