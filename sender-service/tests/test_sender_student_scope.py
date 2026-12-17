import json
from types import SimpleNamespace as N
from unittest.mock import AsyncMock
import pytest
from starlette.requests import Request
from fastapi import HTTPException
from src.api.authorization import SenderContext
from src.api.dependencies import get_sender_context
from src.api.routers.dialogs import _scope_args,_load_viewable,list_dialogs,download_message_attachment,send_message,open_dialog_by_profile,OpenDialogIn
from src.services.dialog_service import DialogService
from src.repositories.dialog_repository import DialogRepository
from src.db.models import Dialog

def context():return SenderContext(actor_id=100,permissions={'dialogs.view.unit','dialogs.write.unit','broadcasts.create.unit'},subdivision_ids={15,16},curated_group_ids={200},dialog_student_only=True,dialog_subdivision_ids={15})
def student(pid=1,unit=15,uid=101,kind='student'):return {'profile_id':pid,'canonical_profile_id':pid,'is_active':True,'kind':kind,'study_group_id':pid+100,'study_group_subdivision_id':unit,'subdivision_ids':[15,16],'max_user_id':uid,'full_name':'Тестовый собеседник','study_group_title':'ТСТО-01-26'}
def dialog(pid=1,uid=101,kind='student'):return N(id=pid,profile_id=pid,max_user_id=uid,telegram_user_id=None,counterpart_kind=kind,study_group_id=pid+100,subdivision_ids=[15])
def service(d,info):return N(repo=N(get=AsyncMock(return_value=d),get_message=AsyncMock()),users_client=N(get_profiles_scope_info=AsyncMock(return_value={d.profile_id:info})),dialog_channel=DialogService.dialog_channel,dialog_user_id=DialogService.dialog_user_id)
@pytest.mark.parametrize('kind',['employee','unknown','entrant'])
def test_student_only_denies_nonstudents_even_with_group(kind):assert not context().can_view_dialog({'counterpart_kind':kind,'study_group_id':101,'subdivision_ids':[15]})
def test_own_student_reply_and_no_curated_foreign_fallback():
 c=context();assert c.can_write_dialog({'counterpart_kind':'student','study_group_id':101,'subdivision_ids':[15]});assert not c.can_view_dialog({'counterpart_kind':'student','study_group_id':200,'subdivision_ids':[16]});assert _scope_args(c)['study_group_ids']==set()
def test_broadcast_and_profile_link_memberships_preserved():
 c=context();assert c.subdivision_ids=={15,16};assert c.can_link_profile({'study_group_id':200,'subdivision_ids':[16]})
@pytest.mark.asyncio
@pytest.mark.parametrize('flag',[True,None,'yes'])
async def test_authoritative_context_clamps_stale_global_and_uses_dialog_only_units(flag):
 value={'profile_id':100,'found':True,'is_active':True,'permissions':['dialogs.view.unit','dialogs.write.unit'],'subdivision_ids':[15,16],'curated_group_ids':[200],'managed_subdivision_ids':[15],'dialog_student_only':flag,'dialog_subdivision_ids':[15]}
 request=Request({'type':'http','headers':[(b'x-user-id',b'100'),(b'x-user-permissions',b'system.admin')],'app':N(state=N(users_client=N(get_authorization_context=AsyncMock(return_value=value))))})
 c=await get_sender_context(request);assert not c.is_system_admin;assert c.dialog_student_only;assert c.dialog_subdivision_ids=={15};assert c.subdivision_ids=={15,16}
@pytest.mark.asyncio
async def test_sender_first_legacy_payload_fails_closed_to_student_managed_scope():
 value={'profile_id':100,'found':True,'is_active':True,'permissions':['dialogs.view.unit','dialogs.write.unit'],'subdivision_ids':[15,16],'managed_subdivision_ids':[15]}
 request=Request({'type':'http','headers':[(b'x-user-id',b'100')],'app':N(state=N(users_client=N(get_authorization_context=AsyncMock(return_value=value))))})
 c=await get_sender_context(request);assert c.dialog_student_only;assert c.dialog_subdivision_ids=={15}
@pytest.mark.asyncio
async def test_wrong_actor_authorization_payload_cannot_grant_access():
 value={'profile_id':101,'found':True,'is_active':True,'permissions':['system.admin']}
 request=Request({'type':'http','headers':[(b'x-user-id',b'100')],'app':N(state=N(users_client=N(get_authorization_context=AsyncMock(return_value=value))))})
 assert not(await get_sender_context(request)).can_reach_dialogs
@pytest.mark.asyncio
@pytest.mark.parametrize('bad',['0','-1','2147483648','x'])
async def test_strict_actor_id(bad):
 request=Request({'type':'http','headers':[(b'x-user-id',bad.encode()),(b'x-user-permissions',b'system.admin')],'app':N(state=N(users_client=None))});assert not(await get_sender_context(request)).can_reach_dialogs
@pytest.mark.asyncio
@pytest.mark.parametrize('unit,kind,uid',[(16,'student',101),(15,'employee',101),(15,'student',999)])
async def test_direct_live_directory_denies_transfer_staff_and_rebound_account(unit,kind,uid):
 s=service(dialog(),student(unit=unit,kind=kind,uid=uid))
 with pytest.raises(HTTPException):await _load_viewable(s,context(),1)
 s.repo.get_message.assert_not_awaited()
@pytest.mark.asyncio
async def test_own_current_student_passes_live_directory():
 s=service(dialog(),student());assert(await _load_viewable(s,context(),1)).profile_id==1
@pytest.mark.asyncio
async def test_attachment_forbidden_before_reading_messages_or_files():
 s=service(dialog(),student(unit=16))
 with pytest.raises(HTTPException):await download_message_attachment(1,99,service=s,context=context())
 s.repo.get_message.assert_not_awaited()
@pytest.mark.asyncio
async def test_reply_forbidden_before_parsing_or_sending():
 s=service(dialog(),student(unit=16));request=N(json=AsyncMock())
 with pytest.raises(HTTPException):await send_message(1,request,service=s,context=context(),actor_id=100,actor_name='Тест')
 request.json.assert_not_awaited()
@pytest.mark.asyncio
async def test_open_profile_denies_extra_affiliation_not_current_student_department():
 s=N(users_client=N(get_profiles_scope_info=AsyncMock(return_value={1:student(unit=16)})),ensure_messenger_dialog=AsyncMock())
 with pytest.raises(HTTPException):await open_dialog_by_profile(OpenDialogIn(profile_id=1),service=s,context=context())
 s.ensure_messenger_dialog.assert_not_awaited()
@pytest.mark.asyncio
async def test_sql_student_filter_list_count_pagination_and_fresh_binding(db_session):
 repo=DialogRepository(db_session)
 for pid,kind in [(1,'student'),(2,'student'),(3,'employee'),(4,'unknown')]:
  d=Dialog(dialog_key=f'max:{100+pid}',max_user_id=100+pid,profile_id=pid,counterpart_kind=kind,study_group_id=100+pid,subdivision_links=[]);db_session.add(d)
 await db_session.flush()
 scope={'student_only':True,'live_max_pairs':[(1,101),(2,102)]}
 assert await repo.count(**scope)==2
 assert len(await repo.list(limit=1,offset=0,**scope))==1
 assert len(await repo.list(limit=1,offset=1,**scope))==1
 assert await repo.count(student_only=True,live_max_pairs=[(1,999)])==0
 assert await repo.count(student_only=True)==0
@pytest.mark.asyncio
async def test_live_list_count_excludes_foreign_transfer_even_generic_affiliation_matches(db_session):
 repo=DialogRepository(db_session)
 for pid in [1,2]:db_session.add(Dialog(dialog_key=f'max:{100+pid}',max_user_id=100+pid,profile_id=pid,counterpart_kind='student',study_group_id=pid+100,subdivision_links=[]))
 await db_session.flush();users=N(get_profiles_scope_info=AsyncMock(return_value={1:student(1,15,101),2:student(2,16,102)}));s=DialogService(repo,users_client=users)
 result=await list_dialogs(limit=1,offset=0,search=None,only_unread=False,only_admin_help=False,channel=None,service=s,context=context())
 assert result['total']==1;assert len(result['items'])==1;assert result['items'][0]['profile_id']==1;assert result['items'][0]['can_write']

@pytest.mark.asyncio
async def test_two_verified_max_accounts_keep_both_threads_and_current_group_scope(db_session):
 repo=DialogRepository(db_session)
 for uid in [101,201]:db_session.add(Dialog(dialog_key=f'max:{uid}',max_user_id=uid,profile_id=1,counterpart_kind='student',study_group_id=101,subdivision_links=[]))
 await db_session.flush();info=student();info['max_user_ids']=[101,201];s=DialogService(repo,users_client=N(get_profiles_scope_info=AsyncMock(return_value={1:info})))
 result=await list_dialogs(limit=50,offset=0,search=None,only_unread=False,only_admin_help=False,channel=None,service=s,context=context())
 assert result['total']==2;assert len(result['items'])==2
 for item in result['items']:assert(await _load_viewable(s,context(),item['id'])).profile_id==1
 info['study_group_subdivision_id']=16
 with pytest.raises(HTTPException):await _load_viewable(s,context(),result['items'][0]['id'])

@pytest.mark.asyncio
async def test_refresh_scope_accepts_verified_secondary_array_without_detach(db_session):
 repo=DialogRepository(db_session);d=Dialog(dialog_key='max:201',max_user_id=201,profile_id=1,counterpart_kind='student',study_group_id=101,subdivision_links=[]);db_session.add(d);await db_session.flush()
 info=student();info['max_user_ids']=[101,201];s=DialogService(repo,users_client=N(get_profiles_scope_info=AsyncMock(return_value={1:info})))
 assert await s.refresh_scope([d])==1;assert d.profile_id==1;assert d.study_group_id==101
@pytest.mark.asyncio
async def test_refresh_scope_old_primary_mismatch_defers_without_detaching(db_session):
 repo=DialogRepository(db_session);d=Dialog(dialog_key='max:201',max_user_id=201,profile_id=1,counterpart_kind='student',study_group_id=101,subdivision_links=[]);db_session.add(d);await db_session.flush()
 s=DialogService(repo,users_client=N(get_profiles_scope_info=AsyncMock(return_value={1:student()})))
 assert await s.refresh_scope([d])==0;assert d.profile_id==1;assert d.scope_synced_at is None

@pytest.mark.asyncio
async def test_alias_uses_canonical_current_department_not_old_physical_group(db_session):
 from src.api.routers.dialogs import _fresh_student_info
 physical=student(10,15,201);physical['canonical_profile_id']=1;physical['is_active']=False
 canonical=student(1,16,101);canonical['max_user_ids']=[101,201]
 users=N(get_profiles_scope_info=AsyncMock(side_effect=lambda ids:{pid:{10:physical,1:canonical}[pid]for pid in ids}))
 service=N(users_client=users)
 assert await _fresh_student_info(service,context(),[10])=={}
 other=context();other.dialog_subdivision_ids={16}
 result=await _fresh_student_info(service,other,[10]);assert result[10]['profile_id']==10;assert result[10]['study_group_subdivision_id']==16;assert 201 in result[10]['max_user_ids']
 from src.services.dialog_service import DialogSendError
 users.get_profile_by_messenger=AsyncMock(return_value={'profile_id':1})
 d=dialog(10,201);sender=DialogService(N(session=None),users_client=users);sender.channels=N(has=lambda channel:True)
 with pytest.raises(DialogSendError):await sender.prepare_send_targets(d,['max'],can_write=context().can_write_dialog,student_only=True)
 targets=await sender.prepare_send_targets(d,['max'],can_write=other.can_write_dialog,student_only=True)
 assert targets==[d]
 repo=DialogRepository(db_session);db_session.add(Dialog(dialog_key='max:201',max_user_id=201,profile_id=10,counterpart_kind='unknown',study_group_id=None,subdivision_links=[]));await db_session.flush()
 actual=DialogService(repo,users_client=users)
 result=await list_dialogs(limit=50,offset=0,search=None,only_unread=False,only_admin_help=False,channel=None,service=actual,context=other)
 assert result['total']==1;assert result['items'][0]['counterpart']['kind']=='student'
 forbidden=await list_dialogs(limit=50,offset=0,search=None,only_unread=False,only_admin_help=False,channel=None,service=actual,context=context())
 assert forbidden['total']==0
@pytest.mark.asyncio
async def test_alias_invalid_target_chain_or_inactive_never_falls_back_to_old_department():
 from src.api.routers.dialogs import _fresh_student_info
 for target in [None,{'profile_id':1,'kind':'student','study_group_id':101,'study_group_subdivision_id':15,'canonical_profile_id':2},dict(student(),is_active=False)]:
  physical=student(10,15,201);physical['canonical_profile_id']=1
  users=N(get_profiles_scope_info=AsyncMock(side_effect=lambda ids:{10:physical}if ids==[10]else({1:target}if target else{})))
  assert await _fresh_student_info(N(users_client=users),context(),[10])=={}
