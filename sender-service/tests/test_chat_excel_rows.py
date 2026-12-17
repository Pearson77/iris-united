from io import BytesIO

import pytest
from openpyxl import Workbook

from src.api.routers.broadcasts import TargetItem
from src.db.models import CHAT_BOT_ACTIVE, Conversation
from src.services.broadcast_service import BroadcastService
from src.services.channels import ChannelRegistry
from src.services.chat_audience_import import import_chat_audience
from tests.conftest import make_broadcast_service


class ChatClient:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def send_message(self, target, text, attachments=None, keyboard=None):
        if self.fail:
            raise RuntimeError('test channel unavailable')
        self.calls.append((target, text))
        return {'body': {'mid': f'message-{len(self.calls)}'}}


def workbook_bytes(rows):
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    result = BytesIO()
    wb.save(result)
    wb.close()
    return result.getvalue()


def targets_from_import(result):
    return [TargetItem(
        type='conversation', ids=[chat['id']],
        source_row_number=row['row_number'], recipient_variables=row['values'],
    ).model_dump() for row in result['rows'] if row['status'] == 'matched'
        for chat in row['conversations']]


def test_partial_availability_does_not_block_other_chats_and_never_truncates():
    chats = [dict(id=i, name=str(i), study_group_title='ГР-01', channel='telegram' if i % 2 else 'max',
                  is_active=True, bot_status='active', max_chat_id=str(i)) for i in range(1, 13)]
    chats.append(dict(id=13, study_group_title='ГР-01', is_active=False, bot_status='removed'))
    result = import_chat_audience(workbook_bytes([
        ['Группа', 'Тема'], ['ГР-01', 'A'], ['ГР-01', 'B'], ['Неизвестная', 'C'],
    ]), 'rows.xlsx', chats + [chats[0]])
    assert [row['status'] for row in result['rows']] == ['matched', 'matched', 'unmatched']
    assert result['summary']['deliveries'] == 24
    assert result['summary']['unavailable_chats'] == 2
    assert len(result['rows'][0]['conversations']) == 12
    assert result['rows'][0]['conversations'][0]['channel'] == 'telegram'


@pytest.mark.parametrize('row', [0, -1, True, '2'])
def test_source_row_requires_a_positive_integer(row):
    with pytest.raises(ValueError, match='Номер строки Excel'):
        object.__new__(BroadcastService)._validate_target_items([
            dict(type='conversation', ids=[1], source_row_number=row),
        ])


def test_same_chat_and_source_row_cannot_be_duplicated():
    service = object.__new__(BroadcastService)
    items = [dict(type='conversation', ids=[1], source_row_number=2)] * 2
    with pytest.raises(ValueError, match='Один чат'):
        service._validate_target_items(items)
    service._validate_target_items([
        dict(type='conversation', ids=[1], source_row_number=2),
        dict(type='conversation', ids=[1], source_row_number=3),
    ])


def test_chat_fanout_limits_source_rows_instead_of_delivery_count():
    service = object.__new__(BroadcastService)
    items = [dict(type='conversation', ids=[chat], source_row_number=row)
             for row in range(1, 1001) for chat in [1, 2]]
    assert len(service._normalize_target_items('conversation', [], items)) == 2000
    items.append(dict(type='conversation', ids=[1], source_row_number=1001))
    with pytest.raises(ValueError, match='1000'):
        service._normalize_target_items('conversation', [], items)


@pytest.mark.asyncio
@pytest.mark.parametrize('values', [['Первая', 'Вторая'], ['Одинаковая', 'Одинаковая'], [None, None]])
async def test_excel_rows_reach_both_channels_survive_edits_copy_and_worker_retry(db_session, values):
    chats = [Conversation(name=f'Группа {channel}', channel=channel, max_chat_id=f'{channel}-chat',
                          bot_status=CHAT_BOT_ACTIVE, is_active=True, study_group_title='ЭНБО-01-26')
             for channel in ['max', 'telegram']]
    db_session.add_all(chats)
    await db_session.flush()
    rows = [['Группа', 'Тема']] + [['ЭНБО-01-26', value] for value in values]
    imported = import_chat_audience(workbook_bytes(rows), 'rows.xlsx', [
        dict(id=c.id, name=c.name, channel=c.channel, max_chat_id=c.max_chat_id,
             bot_status=c.bot_status, is_active=c.is_active, study_group_title=c.study_group_title)
        for c in chats
    ])
    max_client, tg_client = ChatClient(), ChatClient()
    service = make_broadcast_service(db_session, max_client,
        channels=ChannelRegistry.build(max_client, tg_client))
    targets = targets_from_import(imported)
    created = await service.create(title='Повторы', content='Тема: {тема}', scheduled_at=None,
        target_type='conversation', target_ids=[], targets=targets, buttons=[], created_by='admin')
    await service.update(broadcast_id=created['id'], content='Тема: {тема}', targets=targets)
    broadcast = await service.broadcast_repo.get_by_id(created['id'])
    assert len(broadcast.targets) == len(broadcast.delivery_plans) == 4
    assert {plan.recipient_key for plan in broadcast.delivery_plans} == {
        f'chat:{chat.id}:row:{row}' for chat in chats for row in [2, 3]}
    assert sorted(plan.source_row_number for plan in broadcast.delivery_plans) == [2, 2, 3, 3]
    copied = await service.duplicate(created['id'], created_by='admin')
    copy = await service.broadcast_repo.get_by_id(copied['id'])
    assert len(copy.delivery_plans) == 4
    assert sorted(t.source_row_number for t in copy.targets) == [2, 2, 3, 3]
    await service.send(db_session, created['id'])
    expected = [f'Тема: {v or ""}' for v in values]
    for client, channel in [(max_client, 'max'), (tg_client, 'telegram')]:
        assert client.calls == [({'chat_id': f'{channel}-chat'}, text) for text in expected]
    logs = await service.logs(created['id'])
    assert sorted((log['channel'], log['source_row_number']) for log in logs) == [
        ('max', 2), ('max', 3), ('telegram', 2), ('telegram', 3)]
    await service.send(db_session, created['id'])
    assert len(max_client.calls) == len(tg_client.calls) == 2


@pytest.mark.asyncio
async def test_failing_messenger_does_not_block_other_group_chats(db_session):
    chats = [Conversation(name=channel, channel=channel, max_chat_id=channel,
                          bot_status=CHAT_BOT_ACTIVE, is_active=True) for channel in ['max', 'telegram']]
    db_session.add_all(chats)
    await db_session.flush()
    max_client, tg_client = ChatClient(fail=True), ChatClient()
    service = make_broadcast_service(db_session, max_client,
        channels=ChannelRegistry.build(max_client, tg_client))
    created = await service.create(title='Чаты', content='Тема', scheduled_at=None,
        target_type='conversation', target_ids=[], targets=[dict(type='conversation', ids=[c.id],
        source_row_number=2, recipient_variables={}) for c in chats], buttons=[], created_by='admin')
    await service.send(db_session, created['id'])
    assert tg_client.calls == [({'chat_id': 'telegram'}, 'Тема')]
    assert {(log['channel'], log['status']) for log in await service.logs(created['id'])} == {
        ('max', 'failed'), ('telegram', 'sent')}
