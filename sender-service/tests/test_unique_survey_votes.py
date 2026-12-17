from datetime import UTC, datetime, timedelta
import pytest
from sqlalchemy import func, select
from src.db.models import BroadcastButton, BroadcastButtonResponse, CallbackReply
from src.services.channels import ChannelRegistry, max_channel, telegram_channel
from tests.test_callback_replies import setup, Client


@pytest.mark.asyncio
async def test_one_profile_votes_once_across_channels_buttons_and_locations(db_session):
    handler, max_client, _, _ = await setup(db_session)
    telegram_client = Client()
    handler.channels = ChannelRegistry([max_channel(max_client), telegram_channel(telegram_client)])
    original = await db_session.scalar(select(BroadcastButton))
    other = BroadcastButton(broadcast_id=original.broadcast_id, text='Нет', kind='callback', payload='other:reply', reply_text='Другой ответ')
    db_session.add(other)
    await db_session.commit()
    await handler.handle_webhook(42, 'test:reply', callback_id='first', chat_id='group')
    await handler.handle_webhook(99, 'other:reply', callback_id='second', channel='telegram')
    response = await db_session.scalar(select(BroadcastButtonResponse))
    assert response.button_id == original.id
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse)) == 1
    assert 'уже учтён ранее' in telegram_client.messages[0][1]
    # A later click cannot bypass the five-second flood throttle to add a vote.
    rows = (await db_session.scalars(select(CallbackReply))).all()
    for row in rows:
        row.created_at = datetime.now(UTC) - timedelta(minutes=2)
    await db_session.commit()
    await handler.handle_webhook(42, 'other:reply', callback_id='third', chat_id='group')
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse)) == 1
    assert 'уже учтён ранее' in max_client.messages[-1][1]


@pytest.mark.asyncio
async def test_legacy_entry_point_does_not_crash_on_repeat(db_session):
    handler, _, _, _ = await setup(db_session)
    button = await db_session.scalar(select(BroadcastButton))
    for _ in range(2):
        await handler.process(None, button.broadcast_id, button.id, button.payload, recipient_profile_id=51)
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse)) == 1
