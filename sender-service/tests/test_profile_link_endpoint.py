from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from src.api.authorization import (
    PERM_BROADCASTS_CREATE_CURATED,
    PERM_BROADCASTS_CREATE_UNIT,
    PERM_DIALOGS_WRITE_UNIT,
    SCOPE_CURATED,
    SCOPE_NONE,
    SCOPE_UNIT,
    SenderContext,
)
from src.api.routers.dialogs import SendProfileLinkIn, send_max_profile_link


class FakeUsersClient:
    def __init__(self, items):
        self.items = items

    async def get_profiles_scope_info(self, _profile_ids):
        return self.items


class FakeMaxChannel:
    def __init__(self):
        self.sent = []

    async def send(self, recipient, text):
        self.sent.append((recipient, text))


class FakeChannels:
    def __init__(self, channel):
        self.channel = channel

    def has(self, name):
        return name == "max"

    def get(self, _name):
        return self.channel


class FakeContext:
    dialog_view_scope = SCOPE_CURATED

    def __init__(self, allowed=True):
        self.allowed = allowed
        self.subdivision_ids = set()
        self.curated_group_ids = {5}

    def can_link_profile(self, _profile):
        return self.allowed


def _service(items):
    channel = FakeMaxChannel()
    service = SimpleNamespace(
        users_client=FakeUsersClient(items), channels=FakeChannels(channel)
    )
    return service, channel


@pytest.mark.asyncio
async def test_profile_link_is_sent_to_actor_and_escapes_max_name():
    service, channel = _service(
        {
            10: {"max_user_id": 700},
            20: {
                "max_user_id": 95852682,
                "max_display_name": 'Ангелина <Admin>',
                "study_group_id": 5,
                "subdivision_ids": [2],
            },
        }
    )

    result = await send_max_profile_link(
        SendProfileLinkIn(profile_id=20),
        service=service,
        context=FakeContext(),
        actor_id=10,
    )

    assert result == {"status": "sent"}
    assert channel.sent == [
        (700, '<a href="max://user/95852682">Ангелина &lt;Admin&gt;</a>')
    ]


@pytest.mark.asyncio
async def test_profile_link_rechecks_scope_before_sending():
    service, channel = _service(
        {
            10: {"max_user_id": 700},
            20: {"max_user_id": 95852682, "max_display_name": "Ангелина"},
        }
    )

    with pytest.raises(HTTPException) as exc:
        await send_max_profile_link(
            SendProfileLinkIn(profile_id=20),
            service=service,
            context=FakeContext(allowed=False),
            actor_id=10,
        )
    assert exc.value.status_code == 403
    assert channel.sent == []


@pytest.mark.asyncio
async def test_profile_link_requires_target_and_actor_max_bindings():
    for items, expected_status in (
        (
            {
                10: {"max_user_id": 700},
                20: {"max_user_id": None, "max_display_name": "Ангелина"},
            },
            409,
        ),
        (
            {
                10: {"max_user_id": None},
                20: {"max_user_id": 95852682, "max_display_name": "Ангелина"},
            },
            400,
        ),
    ):
        service, channel = _service(items)
        with pytest.raises(HTTPException) as exc:
            await send_max_profile_link(
                SendProfileLinkIn(profile_id=20),
                service=service,
                context=FakeContext(),
                actor_id=10,
            )
        assert exc.value.status_code == expected_status
        assert channel.sent == []


def _curator_context() -> SenderContext:
    """Куратор-преподаватель: рассылки по своим группам и никаких `dialogs.*`."""
    return SenderContext(
        actor_id=10,
        permissions={PERM_BROADCASTS_CREATE_CURATED},
        curated_group_ids={5},
    )


@pytest.mark.asyncio
async def test_curator_gets_link_for_own_student_but_not_for_others():
    context = _curator_context()
    # Раздела «Диалоги» у куратора нет, а ссылка на профиль ему доступна.
    assert context.dialog_write_scope == SCOPE_NONE
    assert context.profile_link_scope == SCOPE_CURATED

    service, channel = _service(
        {
            10: {"max_user_id": 700},
            20: {
                "max_user_id": 95852682,
                "max_display_name": "Ангелина",
                "study_group_id": 5,
                "subdivision_ids": [2],
            },
        }
    )
    result = await send_max_profile_link(
        SendProfileLinkIn(profile_id=20), service=service, context=context, actor_id=10
    )
    assert result == {"status": "sent"}
    assert channel.sent == [(700, '<a href="max://user/95852682">Ангелина</a>')]

    # Студент своей кафедры, но чужой группы -- куратору недоступен.
    service, channel = _service(
        {
            10: {"max_user_id": 700},
            20: {
                "max_user_id": 95852682,
                "max_display_name": "Ангелина",
                "study_group_id": 9,
                "subdivision_ids": [2],
            },
        }
    )
    with pytest.raises(HTTPException) as exc:
        await send_max_profile_link(
            SendProfileLinkIn(profile_id=20),
            service=service,
            context=_curator_context(),
            actor_id=10,
        )
    assert exc.value.status_code == 403
    assert channel.sent == []


def test_profile_link_scope_follows_broadcast_and_dialog_rights():
    def scope(*codes: str) -> str:
        return SenderContext(actor_id=1, permissions=set(codes)).profile_link_scope

    assert scope(PERM_BROADCASTS_CREATE_UNIT) == SCOPE_UNIT
    assert scope(PERM_DIALOGS_WRITE_UNIT) == SCOPE_UNIT
    # Сотруднику без права обращаться к людям ссылка не положена.
    assert scope() == SCOPE_NONE
