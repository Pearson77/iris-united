from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from src.api.authorization import SenderContext
from src.api.dependencies import get_dialog_service, get_sender_context, require_dialogs_access
from src.api.routers.dialogs import router
from src.db.models import DIALOG_DIRECTION_IN, DIALOG_DIRECTION_OUT, DIALOG_MESSAGE_BROADCAST, DIALOG_MESSAGE_PERSONAL
from tests.test_dialogs import StubUsersClient, make_service


def app_for(service, context=None):
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_dialog_service] = lambda: service
    app.dependency_overrides[get_sender_context] = lambda: context or SenderContext(actor_id=1, permissions={'system.admin'})
    app.dependency_overrides[require_dialogs_access] = lambda: None
    return app


@pytest.mark.asyncio
@pytest.mark.parametrize('channel', ['max', 'telegram'])
async def test_unread_api_uses_user_text_and_time_after_later_broadcasts(db_session, channel):
    service = make_service(db_session, StubUsersClient())
    now = datetime.now(UTC)
    older = await service.resolve_by_messenger(channel, 10)
    newer = await service.resolve_by_messenger(channel, 11)
    first = await service.record_message(older, direction=DIALOG_DIRECTION_IN, text='Как получить справку?', created_at=now-timedelta(days=3))
    second = await service.record_message(newer, direction=DIALOG_DIRECTION_IN, text='Когда занятие?', created_at=now-timedelta(days=2))
    await service.record_message(newer, direction=DIALOG_DIRECTION_OUT, kind=DIALOG_MESSAGE_BROADCAST, text='Рассылка бота', created_at=now-timedelta(days=1))
    await service.record_message(older, direction=DIALOG_DIRECTION_OUT, kind=DIALOG_MESSAGE_BROADCAST, text='Самая новая рассылка', created_at=now)
    await service.record_event(channel=channel, user_id=12, text='Нажата кнопка')
    bot_only = await service.resolve_by_messenger(channel, 13)
    await service.record_bot_reply(channel=channel, user_id=13, text='Автоответ')
    bot_only.unread_count = 50  # A stale cache must never put a bot-only dialog in unread.
    await db_session.commit()

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app_for(service)), base_url='http://test') as client:
        response = await client.get('/dialogs', params={'only_unread': 'true', 'channel': channel})
        assert response.status_code == 200
        data = response.json()
        assert data['total'] == 2
        assert [item['id'] for item in data['items']] == [newer.id, older.id]
        for item, message in zip(data['items'], [second, first]):
            assert item['unread_count'] == 1
            assert item['unread_message']['id'] == message.id
            assert item['unread_message']['direction'] == 'in'
            assert item['unread_message']['preview'] == message.text_body
            assert item['last_message']['direction'] == 'out'  # Full history retains the broadcast.
        assert (await client.get('/dialogs', params={'only_unread': 'true', 'search': 'справку'})).json()['total'] == 1
        assert (await client.get('/dialogs', params={'only_unread': 'true', 'search': 'рассылка'})).json()['total'] == 0
        page = (await client.get('/dialogs', params={'only_unread': 'true', 'limit': 1, 'offset': 1})).json()
        assert page['total'] == 2 and page['items'][0]['id'] == older.id
        detail = (await client.get(f'/dialogs/{older.id}')).json()
        assert detail['unread_message']['id'] == first.id
        await service.mark_read(older, actor_id=1)
        assert (await client.get('/dialogs', params={'only_unread': 'true'})).json()['total'] == 1


@pytest.mark.asyncio
async def test_summary_excludes_read_messages_buttons_and_outgoing_files(db_session):
    service = make_service(db_session, StubUsersClient())
    dialog = await service.resolve_by_messenger('max', 14)
    read_at = datetime.now(UTC)-timedelta(hours=1)
    await service.record_message(dialog, direction=DIALOG_DIRECTION_IN, text='Уже прочитано', created_at=read_at)
    dialog.last_read_at = read_at
    file = await service.record_message(dialog, direction=DIALOG_DIRECTION_IN, text='', attachments=[{'type': 'file', 'filename': 'question.pdf'}], created_at=read_at+timedelta(seconds=1))
    await service.record_event(channel='max', user_id=14, text='Нажата кнопка')
    await service.record_message(dialog, direction=DIALOG_DIRECTION_OUT, text='', attachments=[{'filename': 'bot.pdf'}])
    assert await service.repo.unread_summaries([]) == {}
    result = (await service.repo.unread_summaries([dialog.id]))[dialog.id]
    assert result['count'] == 1
    assert result['message']['id'] == file.id
    assert result['message']['preview'] == 'question.pdf'


@pytest.mark.asyncio
async def test_unread_filter_applies_access_scope_before_count_and_pagination(db_session):
    service = make_service(db_session, StubUsersClient())
    allowed = await service.resolve_by_messenger('max', 15)
    forbidden = await service.resolve_by_messenger('max', 16)
    allowed.study_group_id = 5
    forbidden.study_group_id = 6
    await service.record_message(allowed, direction=DIALOG_DIRECTION_IN, text='Мой вопрос')
    await service.record_message(forbidden, direction=DIALOG_DIRECTION_IN, text='Чужой вопрос')
    scope = {'study_group_ids': {5}, 'everything': False}
    result = await service.repo.list(only_unread=True, limit=1, **scope)
    assert [d.id for d in result] == [allowed.id]
    assert await service.repo.count(only_unread=True, **scope) == 1
