import unittest,json
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
import httpx
from starlette.requests import Request
from fastapi import HTTPException
from src.dependencies import get_context
from src.authorization import require_review,require_plan_manage
from src.services.users_client import UsersClient
from src.routers.student_selection import catalog
class ScopeTests(unittest.IsolatedAsyncioTestCase):
 async def context(self,payload,header='events.manage.global,events.review.global,events.plan.manage.global'):
  users=N(get_authorization_context=AsyncMock(return_value=payload))
  request=Request({'type':'http','headers':[(b'x-user-id',b'123'),(b'x-user-permissions',header.encode())],'app':N(state=N(users_client=users))})
  return await get_context(request)
 def payload(self,**extra):return {'profile_id':123,'found':True,'is_active':True,'permissions':['events.manage.unit','events.view.unit'],'subdivision_ids':[10,20],'managed_subdivision_ids':[10],'full_name':'Тестовый сотрудник',**extra}
 async def test_stale_global_header_is_replaced_by_current_unit_rights(self):
  c=await self.context(self.payload());self.assertEqual(c.view_scope,'unit');self.assertEqual(c.manage_scope,'unit');self.assertEqual(c.subdivision_ids,{10});self.assertFalse(c.can_review);self.assertFalse(c.can_manage_plan)
 async def test_manager_can_create_and_manage_own_department_only(self):
  c=await self.context(self.payload());self.assertTrue(c.can_manage_event(10));self.assertFalse(c.can_manage_event(20));self.assertTrue(c.can_view_event(10));self.assertFalse(c.can_view_event(20))
 async def test_director_flags_cannot_be_borrowed_from_stale_header(self):
  c=await self.context(self.payload())
  with self.assertRaises(HTTPException):require_review(c)
  with self.assertRaises(HTTPException):require_plan_manage(c)
 async def test_actual_director_preserves_global_scope_and_review(self):
  c=await self.context(self.payload(permissions=['events.manage.global','events.review.global','events.plan.manage.global']));self.assertEqual(c.manage_scope,'global');self.assertTrue(c.can_review);require_review(c);require_plan_manage(c)
 async def test_disabled_account_is_fail_closed(self):
  c=await self.context(self.payload(is_active=False));self.assertFalse(c.can_reach_section);self.assertEqual(c.subdivision_ids,set())
 async def test_missing_actor_clears_privileged_header(self):
  r=Request({'type':'http','headers':[(b'x-user-permissions',b'system.admin')],'app':N(state=N(users_client=None))})
  c=await get_context(r);self.assertFalse(c.can_reach_section)
 async def test_wrong_profile_context_is_fail_closed(self):
  c=await self.context(self.payload(profile_id=999));self.assertFalse(c.can_reach_section)
 async def test_missing_authorization_is_fail_closed(self):
  c=await self.context({'found':False});self.assertFalse(c.can_reach_section)
 async def test_missing_managed_units_never_borrows_teaching_units(self):
  c=await self.context(self.payload(managed_subdivision_ids=[]));self.assertFalse(c.can_manage_event(20));self.assertFalse(c.can_manage_event(10))
 async def test_ordinary_view_unit_memberships_preserved(self):
  c=await self.context(self.payload(permissions=['events.view.unit']));self.assertEqual(c.subdivision_ids,{10,20});self.assertEqual(c.manage_scope,'')
 async def test_no_authorization_cache_reuses_revoked_permission(self):
  c=await self.context(self.payload());self.assertTrue(c.can_manage_event(10))
  revoked=await self.context(self.payload(permissions=['events.view.own']));self.assertFalse(revoked.can_manage_event(10))
 async def test_auth_http_timeout_is_bounded_and_fail_closed(self):
  calls=[]
  def handler(request):
   calls.append(request.extensions['timeout']);raise httpx.ReadTimeout('offline',request=request)
  async with httpx.AsyncClient(transport=httpx.MockTransport(handler),timeout=30)as client:
   result=await UsersClient('https://fixture.invalid','fixture',client=client).get_authorization_context(123)
  self.assertFalse(result['found']);self.assertEqual(calls[0]['read'],3.0)
 async def test_picker_keeps_institute_names_groups_catalog_under_event_gate(self):
  c=await self.context(self.payload());users=N(event_student_directory=AsyncMock(return_value={'departments':[{'id':10},{'id':20}]}))
  with patch('src.routers.student_selection._load',new=AsyncMock())as load:
   result=await catalog(999,session=N(),users_client=users,context=c)
  load.assert_awaited_once();self.assertTrue(load.call_args.kwargs['manage']);self.assertEqual(len(result['departments']),2)
 async def test_list_response_exposes_only_scoped_filter_ids_and_create_flag(self):
  from src.routers.events import list_events
  c=await self.context(self.payload());repo=N(page=AsyncMock(return_value=([],0)));session=N(flush=AsyncMock())
  with patch('src.routers.events.EventRepository',return_value=repo):
   result=await list_events(filters=N(query=lambda *args,**kwargs:N()),limit=25,offset=0,session=session,users_client=None,context=c)
  self.assertEqual(result['allowed_subdivision_ids'],[10]);self.assertTrue(result['can_manage']);self.assertFalse(result['can_review'])
 async def test_director_list_filters_are_unrestricted(self):
  from src.routers.events import list_events
  c=await self.context(self.payload(permissions=['events.manage.global','events.review.global']));repo=N(page=AsyncMock(return_value=([],0)))
  with patch('src.routers.events.EventRepository',return_value=repo):
   result=await list_events(filters=N(query=lambda *args,**kwargs:N()),limit=25,offset=0,session=N(flush=AsyncMock()),users_client=None,context=c)
  self.assertIsNone(result['allowed_subdivision_ids']);self.assertTrue(result['can_review'])
if __name__=='__main__':unittest.main()
