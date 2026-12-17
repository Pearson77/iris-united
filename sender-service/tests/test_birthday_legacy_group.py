from copy import deepcopy
import pytest
from sqlalchemy import select
from src.db.models import BirthdayDelivery
from tests.test_birthday_queue import setup, PERSON, DUE


@pytest.mark.asyncio
async def test_legacy_group_without_any_messenger_is_verified_then_greeted(db_session,tmp_path):
    q,_,maximum,chat=await setup(db_session,tmp_path,rows=[{**PERSON,'max_user_id':None,'telegram_user_id':None}])
    chat.chat_type=''
    await db_session.commit()
    checks=[]
    async def verify(chat_id):
        checks.append(chat_id)
        assert maximum.calls==[]
        return {'status':'ok','bot_is_member':True,'chat':{'type':'chat','chat_id':chat_id}}
    maximum.get_chat=verify
    await q.tick(now=DUE)
    assert checks==['-321']
    assert len(maximum.calls)==1 and maximum.calls[0][0]=={'chat_id':'-321'}
    assert 'max://' not in maximum.calls[0][1]


@pytest.mark.parametrize('change',[
    {'status':'not_found'}, {'bot_is_member':False},
    {'chat':{'type':'dialog','chat_id':'-321'}}, {'chat':{'type':'channel','chat_id':'-321'}},
    {'chat':{'type':'chat','chat_id':'-999'}},
])
@pytest.mark.asyncio
async def test_legacy_unconfirmed_target_never_receives_message(db_session,tmp_path,change):
    q,_,maximum,chat=await setup(db_session,tmp_path)
    chat.chat_type='';await db_session.commit()
    async def verify(chat_id):
        return {'status':'ok','bot_is_member':True,'chat':{'type':'chat','chat_id':chat_id},**deepcopy(change)}
    maximum.get_chat=verify
    await q.tick(now=DUE)
    assert maximum.calls==[]
    assert (await db_session.scalar(select(BirthdayDelivery))).status=='skipped'


@pytest.mark.parametrize('failure',['timeout','unknownmember','unknownstatus','unknowntype'])
@pytest.mark.asyncio
async def test_legacy_type_network_failure_retries_only_preparation(db_session,tmp_path,failure):
    q,_,maximum,chat=await setup(db_session,tmp_path)
    chat.chat_type='';await db_session.commit()
    async def unavailable(chat_id):
        if failure=='timeout':raise TimeoutError('No group confirmation')
        response={'status':'ok','bot_is_member':True,'chat':{'type':'chat','chat_id':chat_id}}
        if failure=='unknownmember':response['bot_is_member']=None
        if failure=='unknownstatus':response['status']='unknown'
        if failure=='unknowntype':response['chat']['type']=''
        return response
    maximum.get_chat=unavailable
    await q.tick(now=DUE)
    row=await db_session.scalar(select(BirthdayDelivery))
    assert maximum.calls==[] and row.status=='pending'
    assert row.attempts==0 and row.preparation_attempts==1
