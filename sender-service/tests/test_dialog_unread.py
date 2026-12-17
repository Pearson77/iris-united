"""Unread dialogs contain messages written by a person, excluding button events."""

from datetime import UTC, datetime, timedelta

import pytest

from src.db.models import (
    DIALOG_DIRECTION_IN,
    DIALOG_MESSAGE_EVENT,
    DIALOG_MESSAGE_PERSONAL,
    dialog_key_for_messenger,
)
from src.services.dialog_service import DialogService
from tests.test_dialogs import StubUsersClient, make_service


class RecordingEvents:
    def __init__(self):
        self.items = []

    async def publish(self, event):
        self.items.append(event)


@pytest.mark.asyncio
@pytest.mark.parametrize('channel', ['max', 'telegram'])
async def test_buttons_and_bot_replies_stay_in_history_without_unread(db_session, channel):
    service = make_service(db_session, StubUsersClient())
    service.events = RecordingEvents()
    await service.record_event(channel=channel, user_id=88, text='Нажата кнопка «Пойду»', external_key='cb:1')
    await service.record_bot_reply(channel=channel, user_id=88, text='Информация принята')
    await service.record_broadcast_delivery(channel=channel, profile_id=None, user_id=88,
                                            text='Объявление', broadcast_id=5, plan_id=9)

    dialog = await service.repo.get_by_key(dialog_key_for_messenger(channel, 88))
    assert len(await service.repo.messages(dialog.id)) == 3
    assert dialog.last_channel == channel
    assert dialog.unread_count == 0
    assert await service.repo.recount_unread(dialog.id) == 0
    assert await service.repo.list(everything=True, only_unread=True) == []
    assert await service.repo.count(everything=True, only_unread=True) == 0
    assert [item['unread_count'] for item in service.events.items] == [0, 0, 0]


@pytest.mark.asyncio
@pytest.mark.parametrize('channel', ['max', 'telegram'])
async def test_user_text_and_file_remain_unread_after_button_and_auto_reply(db_session, channel):
    service = make_service(db_session, StubUsersClient())
    service.events = RecordingEvents()
    await service.record_inbound(channel=channel, user_id=91, text='Когда начинается занятие?', external_message_id='m1')
    await service.record_inbound(channel=channel, user_id=91, text='', external_message_id='m2',
                                 attachments=[{'type': 'file', 'filename': 'question.pdf'}])
    await service.record_event(channel=channel, user_id=91, text='Нажата кнопка «Пойду»')
    await service.record_bot_reply(channel=channel, user_id=91, text='Информация принята')
    # A repeated webhook must not add a second unread message.
    await service.record_inbound(channel=channel, user_id=91, text='Когда начинается занятие?', external_message_id='m1')

    dialog = await service.repo.get_by_key(dialog_key_for_messenger(channel, 91))
    assert dialog.unread_count == 2
    assert await service.repo.recount_unread(dialog.id) == 2
    assert [d.id for d in await service.repo.list(everything=True, only_unread=True)] == [dialog.id]
    assert await service.repo.count(everything=True, only_unread=True) == 1
    assert [item['unread_count'] for item in service.events.items] == [1, 2, 2, 2]

    await service.mark_read(dialog, actor_id=15)
    assert await service.repo.recount_unread(dialog.id) == 0
    await service.record_event(channel=channel, user_id=91, text='Нажата другая кнопка')
    await service.record_bot_reply(channel=channel, user_id=91, text='Информация принята')
    assert dialog.unread_count == 0
    assert await service.repo.list(everything=True, only_unread=True) == []
    await service.record_inbound(channel=channel, user_id=91, text='А в какой аудитории?', external_message_id='m3')
    assert dialog.unread_count == 1
    assert await service.repo.recount_unread(dialog.id) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('channel', ['max', 'telegram'])
async def test_admin_call_keeps_its_separate_filter(db_session, channel):
    service = make_service(db_session, StubUsersClient())
    dialog = await service.request_admin_help(channel=channel, user_id=92, text='Вызван администратор')
    assert DialogService.serialize_dialog(dialog)['admin_help'] is True
    assert dialog.unread_count == 0
    assert await service.repo.count(everything=True, only_unread=True) == 0
    assert [d.id for d in await service.repo.list(everything=True, only_admin_help=True)] == [dialog.id]
    await service.mark_read(dialog, actor_id=15)
    assert await service.repo.count(everything=True, only_admin_help=True) == 0


@pytest.mark.asyncio
async def test_recount_respects_read_time_and_preserves_unread_user_messages(db_session):
    service = make_service(db_session, StubUsersClient())
    dialog = await service.resolve_by_messenger('max', 93)
    read_at = datetime.now(UTC) - timedelta(minutes=1)
    dialog.last_read_at = read_at
    await db_session.commit()
    for kind, offset in [(DIALOG_MESSAGE_PERSONAL, -1), (DIALOG_MESSAGE_PERSONAL, 0),
                         (DIALOG_MESSAGE_PERSONAL, 1), (DIALOG_MESSAGE_EVENT, 2)]:
        await service.record_message(dialog, direction=DIALOG_DIRECTION_IN, kind=kind,
                                     text='История', created_at=read_at + timedelta(seconds=offset))
    assert dialog.unread_count == 1
    assert await service.repo.recount_unread(dialog.id) == 1
    assert await service.repo.recount_unread(999999) == 0
