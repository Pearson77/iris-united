from datetime import UTC, datetime, timedelta
import httpx
import pytest
from sqlalchemy import select, func
from src.db.models import Broadcast, BroadcastButton, BroadcastButtonResponse, CallbackReply, Employee
from src.repositories.broadcast_repository import BroadcastRepository
from src.repositories.employee_repository import EmployeeRepository
from src.services.callback_handler import CallbackHandler
from src.services.callback_replies import CallbackReplyService, message_ids, bonus_text
from src.services.channels import ChannelRegistry, max_channel, telegram_channel
from src.services.users_client import UsersClient, UsersServiceError
from src.services.proactive_client import ProactiveClient

class Client:
    def __init__(self):
        self.messages=[];self.deleted=[];self.answers=[];self.fail_delete=False
    async def answer_callback(self, callback_id, notification=None):
        self.answers.append((callback_id, notification))
    async def send_message(self, target, text, keyboard=None):
        self.messages.append((target,text,keyboard))
        return [{"message_id":len(self.messages)}]

    async def delete_message(self, mid, **kwargs):
        if self.fail_delete:raise RuntimeError('403 no permissions')
        self.deleted.append((str(mid),kwargs));return {"success":True}

class Users:
    def __init__(self, profile=None, unavailable=False):
        self.profile=profile;self.unavailable=unavailable;self.lookups=[]
    async def get_profile_by_messenger(self, user_id, *, channel, strict=False):
        self.lookups.append((channel,user_id,strict))
        if self.unavailable:raise UsersServiceError('down')
        return self.profile

class Awards:
    def __init__(self, status='awarded'):
        self.status=status;self.calls=[]
    async def survey_answer_result(self, **kwargs):
        self.calls.append(kwargs);return {"status":self.status,"points":kwargs['points'] if self.status in ('awarded','already_awarded') else 0}

async def setup(session, channel='max', *, registered=True, points=0, users=None, awards=None):
    broadcast=Broadcast(title='Опрос',content='?',status='sent',survey_points=points or None)
    session.add(broadcast);await session.flush()
    button=BroadcastButton(broadcast_id=broadcast.id,text='Да',kind='callback',payload='test:reply',reply_text='Ваш ответ принят',notification='Готово')
    session.add(button);await session.commit()
    client=Client();channels=ChannelRegistry([max_channel(client) if channel=='max' else telegram_channel(client)])
    users=users or Users({'profile_id':51,'full_name':'Иванов Иван Иванович'} if registered else None)
    handler=CallbackHandler(BroadcastRepository(session),EmployeeRepository(session),channels=channels,users_client=users,proactive_client=awards)
    return handler,client,channels,users

@pytest.mark.asyncio
@pytest.mark.parametrize('channel',['max','telegram'])
@pytest.mark.parametrize('chat',[None,'-1234'])
async def test_registered_same_location_name_and_group_cleanup(db_session,channel,chat):
    handler,client,channels,users=await setup(db_session,channel)
    await handler.handle_webhook(42,'test:reply',callback_id='cb',channel=channel,chat_id=chat)
    target={'chat_id':chat} if chat else {'user_id':42}
    assert client.messages[0][:2]==(target,'Иванов Иван Иванович,\nВаш ответ принят')
    assert users.lookups==[(channel,42,True)]
    row=await db_session.scalar(select(CallbackReply))
    assert (row.delete_at is not None)==bool(chat)
    if chat:
        assert (row.delete_at-row.sent_at).total_seconds()==120
        # Simulates a new worker after restart, with no in-memory timers.
        worker=CallbackReplyService(db_session,channels)
        await worker.tick(now=row.sent_at.replace(tzinfo=UTC)+timedelta(seconds=119))
        assert not client.deleted
        await worker.tick(now=row.sent_at.replace(tzinfo=UTC)+timedelta(seconds=121))
        assert client.deleted[0][0]=='1'
    else:
        await CallbackReplyService(db_session,channels).tick(now=datetime.now(UTC)+timedelta(hours=1))
        assert not client.deleted

@pytest.mark.asyncio
@pytest.mark.parametrize('channel',['max','telegram'])
@pytest.mark.parametrize('chat',[None,'-1234'])
async def test_unknown_name_link_not_counted_or_awarded(db_session,channel,chat):
    awards=Awards()
    handler,client,channels,_=await setup(db_session,channel,registered=False,points=5,awards=awards)
    result=await handler.handle_webhook(42,'test:reply',callback_id='cb',channel=channel,chat_id=chat,actor_name='<Александр>')
    assert result['status']=='registration_required'
    target,text,keyboard=client.messages[0]
    assert target==({'chat_id':chat} if chat else {'user_id':42})
    assert text.startswith('&lt;Александр&gt;, ')
    assert 'Ваш голос не учтён' in text and 'нажмите кнопку ещё раз' in text
    assert 'Ваш ответ принят' not in text
    assert ('t.me/' if channel=='telegram' else 'max.ru/') in keyboard[0][0]['url']
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse))==0
    assert awards.calls==[]
    if chat:
        row=await db_session.scalar(select(CallbackReply))
        await CallbackReplyService(db_session,channels).tick(now=row.delete_at.replace(tzinfo=UTC)+timedelta(seconds=1))
        assert client.deleted

@pytest.mark.asyncio
async def test_users_failure_is_not_registration_failure(db_session):
    handler,client,_,_=await setup(db_session,users=Users(unavailable=True))
    await handler.handle_webhook(42,'test:reply',callback_id='cb',chat_id='chat')
    _,text,keyboard=client.messages[0]
    assert 'не удалось проверить' in text and 'не привязан' not in text
    assert keyboard is None
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse))==0

@pytest.mark.asyncio
async def test_legacy_employee_does_not_grant_access(db_session):
    db_session.add(Employee(max_user_id=42,full_name='Legacy'))
    handler,client,_,_=await setup(db_session,registered=False)
    result=await handler.handle_webhook(42,'test:reply',callback_id='cb')
    assert result['status']=='registration_required'
    assert 'Legacy' not in client.messages[0][1]

@pytest.mark.asyncio
@pytest.mark.parametrize('status',['awarded','already_awarded','unavailable','no_semester','not_student'])
async def test_only_confirmed_awards_are_announced(db_session,status):
    awards=Awards(status)
    handler,client,_,_=await setup(db_session,points=5,awards=awards)
    await handler.handle_webhook(42,'test:reply',callback_id='cb')
    text=client.messages[0][1]
    assert ('Вам начислено 5 бонусов за инициативность' in text)==(status=='awarded')
    assert ('уже начислены ранее' in text)==(status=='already_awarded')
    row=await db_session.scalar(select(CallbackReply))
    assert row.award_pending==(status=='unavailable')

@pytest.mark.asyncio
async def test_awards_retry_after_cleanup_does_not_send_new_group_message(db_session):
    awards=Awards('unavailable')
    handler,client,channels,_=await setup(db_session,points=5,awards=awards)
    await handler.handle_webhook(42,'test:reply',callback_id='cb',chat_id='chat')
    row=await db_session.scalar(select(CallbackReply))
    awards.status='awarded'
    await CallbackReplyService(db_session,channels,awards).tick(now=row.delete_at.replace(tzinfo=UTC)+timedelta(seconds=1))
    assert len(client.messages)==1 and client.deleted
    assert row.award_result['status']=='awarded' and not row.award_pending

@pytest.mark.asyncio
async def test_duplicate_event_is_counted_and_sent_once(db_session):
    handler,client,_,_=await setup(db_session)
    await handler.handle_webhook(42,'test:reply',callback_id='cb')
    result=await handler.handle_webhook(42,'test:reply',callback_id='cb')
    assert result['duplicate'] and len(client.messages)==1
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse))==1

@pytest.mark.asyncio
async def test_rapid_clicks_are_debounced_but_new_registration_can_vote(db_session):
    users=Users()
    handler,client,_,_=await setup(db_session,users=users)
    await handler.handle_webhook(42,'test:reply',callback_id='cb')
    users.profile={'profile_id':51,'full_name':'Registered'}
    await handler.handle_webhook(42,'test:reply',callback_id='cb2')
    result=await handler.handle_webhook(42,'test:reply',callback_id='cb3')
    assert result['throttled'] and len(client.messages)==2
    assert await db_session.scalar(select(func.count()).select_from(BroadcastButtonResponse))==1

@pytest.mark.asyncio
async def test_no_cross_channel_lookup_and_telegram_topic_preserved(db_session):
    handler,client,_,users=await setup(db_session,'telegram',registered=False)
    await handler.handle_webhook(42,'test:reply',callback_id='cb',channel='telegram',chat_id='-1',thread_id=7)
    assert users.lookups==[('telegram',42,True)]
    assert client.messages[0][0]=={'chat_id':'-1','message_thread_id':7}

@pytest.mark.asyncio
async def test_delete_error_is_persisted_then_retried(db_session):
    handler,client,channels,_=await setup(db_session,'telegram')
    await handler.handle_webhook(42,'test:reply',callback_id='cb',channel='telegram',chat_id='-1')
    row=await db_session.scalar(select(CallbackReply));due=row.delete_at.replace(tzinfo=UTC)+timedelta(seconds=1)
    client.fail_delete=True
    await CallbackReplyService(db_session,channels).tick(now=due)
    assert row.status=='sent' and row.last_error and row.message_ids==['1']
    client.fail_delete=False
    await CallbackReplyService(db_session,channels).tick(now=due+timedelta(minutes=6))
    assert row.status=='done' and client.deleted

@pytest.mark.asyncio
async def test_multiple_message_ids_are_all_deleted(db_session):
    handler,client,channels,_=await setup(db_session,'telegram')
    async def many(*args,**kwargs):return [{'message_id':11},{'message_id':12}]
    client.send_message=many
    await handler.handle_webhook(42,'test:reply',callback_id='cb',channel='telegram',chat_id='-1')
    row=await db_session.scalar(select(CallbackReply))
    await CallbackReplyService(db_session,channels).tick(now=row.delete_at.replace(tzinfo=UTC)+timedelta(seconds=1))
    assert [v[0] for v in client.deleted]==['11','12']

@pytest.mark.asyncio
async def test_unconfirmed_send_is_not_blindly_repeated(db_session):
    handler,client,channels,_=await setup(db_session)
    async def timeout(*args,**kwargs):raise httpx.ReadTimeout('ack lost')
    client.send_message=timeout
    await handler.handle_webhook(42,'test:reply',callback_id='cb')
    row=await db_session.scalar(select(CallbackReply))
    assert row.status=='send_unknown'
    await CallbackReplyService(db_session,channels).tick(now=datetime.now(UTC)+timedelta(hours=1))
    assert row.attempts==1

@pytest.mark.asyncio
async def test_strict_lookup_distinguishes_absence_from_http_failure():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(503))) as http:
        client=UsersClient('http://users','secret',client=http)
        with pytest.raises(UsersServiceError):await client.get_profile_by_messenger(1,strict=True)
        assert await client.get_profile_by_messenger(1) is None
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={'profile':None}))) as http:
        assert await UsersClient('http://users','secret',client=http).get_profile_by_messenger(1,strict=True) is None

def test_ids_never_include_user_or_chat_identifiers():
    assert message_ids({'message':{'sender':{'id':99},'recipient':{'chat_id':123},'body':{'mid':'mid'}}})==['mid']
    assert message_ids({'id':99,'chat_id':123})==[]

@pytest.mark.asyncio
async def test_proactive_result_preserves_semantic_status():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,json={'status':'not_student','points':0}))) as http:
        result=await ProactiveClient('http://points','secret',client=http).survey_answer_result(broadcast_id=1,profile_id=2,points=5,title='x')
        assert result=={'status':'not_student','points':0}


@pytest.mark.asyncio
async def test_max_own_reply_cleanup_does_not_require_admin_membership(db_session):
    handler,client,channels,_=await setup(db_session)
    client.is_admin=False
    await handler.handle_webhook(42,'test:reply',callback_id='cb',chat_id='chat')
    assert client.messages[0][0]=={'chat_id':'chat'}
    row=await db_session.scalar(select(CallbackReply))
    assert row.status=='sent' and row.delete_at is not None
    await CallbackReplyService(db_session,channels).tick(now=row.delete_at.replace(tzinfo=UTC)+timedelta(seconds=1))
    assert client.deleted and row.status=='done'
