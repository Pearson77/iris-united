import pytest

from src.services.channels import ChannelRegistry
from tests.conftest import FakeUsersClient, make_broadcast_service
from tests.test_chat_excel_rows import ChatClient


class StudentUsersClient(FakeUsersClient):
    async def resolve_audience(self, items, actor_id=None, *, system_context=False):
        result = await super().resolve_audience(items, actor_id, system_context=system_context)
        selected = {pid for item in items if item.get('type') == 'person' for pid in item.get('ids', [])}
        result['recipients'].extend(person for person in self.extra if person['profile_id'] in selected)
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize('bindings', ['both', 'max', 'telegram'])
@pytest.mark.parametrize('same_values', [False, True])
async def test_repeated_student_rows_are_sent_to_every_linked_messenger(db_session, bindings, same_values):
    users = StudentUsersClient(db_session)
    users.add_recipient(42, 'Тестовый Студент',
        max_user_id=420 if bindings in ['both','max'] else None,
        telegram_user_id=421 if bindings in ['both','telegram'] else None)['kind']='student'
    max_client,tg_client=ChatClient(),ChatClient()
    service=make_broadcast_service(db_session,max_client,users_client=users,
        channels=ChannelRegistry.build(max_client,tg_client))
    values=['Первая','Первая' if same_values else 'Вторая']
    variables=[dict(profile_id=42,source_row_number=row,values={'тема':value}) for row,value in zip([2,5],values)]
    created=await service.create(title='ФИО',content='Тема: {тема}',scheduled_at=None,
        target_type='import',target_ids=[],targets=[dict(type='person',ids=[42,42])],
        recipient_variables=variables,buttons=[],created_by='admin')
    await service.update(broadcast_id=created['id'],targets=[dict(type='person',ids=[42,42])],recipient_variables=variables)
    plan=await service.delivery_plan(created['id'])
    assert {row['recipient_key'] for row in plan['items']}=={'profile:42:row:2','profile:42:row:5'}
    copy=await service.duplicate(created['id'],created_by='admin')
    copy_plan=await service.delivery_plan(copy['id'])
    assert sorted(row['source_row_number'] for row in copy_plan['items'])==[2,5]
    await service.send(db_session,created['id'])
    expected=[f'Тема: {value}' for value in values]
    assert max_client.calls==[({'user_id':420},text) for text in expected] if bindings in ['both','max'] else max_client.calls==[]
    assert tg_client.calls==[({'user_id':421},text) for text in expected] if bindings in ['both','telegram'] else tg_client.calls==[]
    assert len(await service.logs(created['id']))==(4 if bindings=='both' else 2)
    await service.send(db_session,created['id'])
    assert len(max_client.calls)==(2 if bindings in ['both','max'] else 0)
    assert len(tg_client.calls)==(2 if bindings in ['both','telegram'] else 0)
