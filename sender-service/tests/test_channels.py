from types import SimpleNamespace

import pytest

from src.services.channels import (
    CHANNEL_MAX,
    CHANNEL_TELEGRAM,
    ChannelRegistry,
    channel_label,
)


class FakeClient:
    def __init__(self, name):
        self.name = name
        self.sent = []
        self.edited = []
        self.deleted = []

    async def send_with_attachment_retry(
        self, target, text, attachments=None, keyboard=None
    ):
        self.sent.append((target, text, attachments, keyboard))
        return [{"message": {"body": {"mid": f"{self.name}-1"}}}]

    async def edit_message(
        self, message_id, text, attachments=None, keyboard=None, **kwargs
    ):
        self.edited.append((message_id, text, kwargs.get("chat_id")))
        return {"ok": True}

    async def delete_message(self, message_id, **kwargs):
        self.deleted.append((message_id, kwargs.get("chat_id")))
        return {"ok": True}


def _plan(max_id=None, telegram_id=None, chat_id=None):
    return SimpleNamespace(
        recipient_max_user_id=max_id,
        recipient_telegram_user_id=telegram_id,
        recipient_chat_id=chat_id,
        max_message_id=None,
        telegram_message_id=None,
    )


def _registry():
    return ChannelRegistry.build(FakeClient("max"), FakeClient("tg"))


def test_max_only_registry_has_one_channel():
    registry = ChannelRegistry.max_only(FakeClient("max"))
    assert registry.names == [CHANNEL_MAX]
    assert not registry.has(CHANNEL_TELEGRAM)


def test_build_without_telegram_client_stays_max_only():
    registry = ChannelRegistry.build(FakeClient("max"), None)
    assert registry.names == [CHANNEL_MAX]


def test_for_plan_yields_only_bound_channels():
    registry = _registry()
    assert [c.name for c in registry.for_plan(_plan(max_id=1))] == [CHANNEL_MAX]
    assert [c.name for c in registry.for_plan(_plan(telegram_id=2))] == [
        CHANNEL_TELEGRAM
    ]
    assert [c.name for c in registry.for_plan(_plan(max_id=1, telegram_id=2))] == [
        CHANNEL_MAX,
        CHANNEL_TELEGRAM,
    ]
    assert registry.for_plan(_plan()) == []


def test_get_falls_back_to_max_for_legacy_rows():
    registry = _registry()
    assert registry.get(None).name == CHANNEL_MAX
    assert registry.get("").name == CHANNEL_MAX
    assert registry.get("unknown").name == CHANNEL_MAX
    assert registry.get(CHANNEL_TELEGRAM).name == CHANNEL_TELEGRAM


@pytest.mark.asyncio
async def test_send_targets_the_channels_own_id():
    registry = _registry()
    plan = _plan(max_id=11, telegram_id=22)
    for channel in registry.for_plan(plan):
        await channel.send(channel.recipient_id(plan), "hi")
    assert registry.get(CHANNEL_MAX).client.sent[0][0] == {"user_id": 11}
    assert registry.get(CHANNEL_TELEGRAM).client.sent[0][0] == {"user_id": 22}


@pytest.mark.asyncio
async def test_edit_and_delete_pass_chat_id_only_to_telegram():
    registry = _registry()
    await registry.get(CHANNEL_MAX).edit("m1", "text", chat_id=99)
    await registry.get(CHANNEL_TELEGRAM).edit("t1", "text", chat_id=99)
    assert registry.get(CHANNEL_MAX).client.edited == [("m1", "text", None)]
    assert registry.get(CHANNEL_TELEGRAM).client.edited == [("t1", "text", 99)]

    await registry.get(CHANNEL_MAX).delete("m1", chat_id=99)
    await registry.get(CHANNEL_TELEGRAM).delete("t1", chat_id=99)
    assert registry.get(CHANNEL_MAX).client.deleted == [("m1", None)]
    assert registry.get(CHANNEL_TELEGRAM).client.deleted == [("t1", 99)]


def test_channel_labels():
    assert channel_label(CHANNEL_MAX) == "MAX"
    assert channel_label(CHANNEL_TELEGRAM) == "Telegram"
    assert channel_label("whatever") == "whatever"


def test_a_chat_row_is_delivered_only_in_its_own_channel():
    """Беседа принадлежит одному мессенджеру из `recipient_meta`; старые строки без канала — MAX."""
    registry = _registry()
    legacy = _plan(chat_id="7788")

    assert [c.name for c in registry.for_plan(legacy)] == [CHANNEL_MAX]
    assert registry.get(CHANNEL_MAX).target(legacy) == {"chat_id": "7788"}

    telegram_chat = _plan(chat_id="-1001")
    telegram_chat.recipient_meta = {"kind": "chat", "channel": CHANNEL_TELEGRAM}
    assert [c.name for c in registry.for_plan(telegram_chat)] == [CHANNEL_TELEGRAM]
    assert registry.get(CHANNEL_TELEGRAM).target(telegram_chat) == {"chat_id": "-1001"}

    unknown = _plan(chat_id="1")
    unknown.recipient_meta = {"kind": "chat", "channel": "unknown"}
    assert registry.for_plan(unknown) == []


def test_a_person_row_is_addressed_by_user_id():
    registry = _registry()
    plan = _plan(max_id=1, telegram_id=2)

    assert registry.get(CHANNEL_MAX).target(plan) == {"user_id": 1}
    assert registry.get(CHANNEL_TELEGRAM).target(plan) == {"user_id": 2}


def test_a_row_without_any_address_has_no_channel():
    registry = _registry()
    assert registry.for_plan(_plan()) == []


@pytest.mark.asyncio
async def test_send_accepts_a_ready_target_and_a_bare_user_id():
    """Переписка передаёт id человека, рассылка — готовый адрес беседы."""
    client = FakeClient("max")
    channel = ChannelRegistry.max_only(client).get(CHANNEL_MAX)

    await channel.send(42, "личное")
    await channel.send({"chat_id": "7788"}, "в беседу")

    assert [target for target, *_ in client.sent] == [
        {"user_id": 42},
        {"chat_id": "7788"},
    ]
