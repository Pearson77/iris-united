import asyncio,unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from fastapi import HTTPException
from starlette.requests import Request
from src.authorization import ProactiveContext,require_reports
from src.services.report_access import visible_profiles,require_visible_profile
from src.services.users_client import UsersServiceError
from src.dependencies import get_context
from src.routers import reports
from src.services.ledger import Standing
from decimal import Decimal

class Tests(unittest.IsolatedAsyncioTestCase):
 def unit(self):return ProactiveContext(actor_id=184,permissions={'proactive.reports.view.unit'},subdivision_ids={15})
 async def test_unit_grant_reaches_report_only(self):
  c=self.unit();require_reports(c);self.assertFalse(c.can_view_reports_global);self.assertFalse(c.can_review_global);self.assertFalse(c.can_manage)
 async def test_global_unchanged_without_directory(self):
  c=ProactiveContext(permissions={'proactive.reports.view.global'});self.assertEqual(await visible_profiles(c,[1,2],None),{1,2})
 async def test_exact_department(self):
  u=N(scope_info=AsyncMock(return_value={1:{'kind':'student','study_group_subdivision_id':15},2:{'kind':'student','study_group_subdivision_id':17},3:{'kind':'employee','study_group_subdivision_id':15}}))
  self.assertEqual(await visible_profiles(self.unit(),[1,2,3],u),{1})
 async def test_no_units_no_disclosure(self):
  c=self.unit();c.subdivision_ids=set();self.assertEqual(await visible_profiles(c,[1],None),set())
 async def test_missing_service_fail_closed(self):
  with self.assertRaises(HTTPException)as e:await visible_profiles(self.unit(),[1],None)
  self.assertEqual(e.exception.status_code,503)
 async def test_service_error_fail_closed(self):
  u=N(scope_info=AsyncMock(side_effect=UsersServiceError('offline')))
  with self.assertRaises(HTTPException):await visible_profiles(self.unit(),[1],u)
 async def test_direct_foreign_id_notfound(self):
  with self.assertRaises(HTTPException)as e:await require_visible_profile(self.unit(),2,N(scope_info=AsyncMock(return_value={2:{'kind':'student','study_group_subdivision_id':17}})))
  self.assertEqual(e.exception.status_code,404)
 async def test_stale_global_header_downgraded(self):
  payload={'profile_id':184,'found':True,'is_active':True,'permissions':['proactive.reports.view.unit'],'subdivision_ids':[15,17],'proactive_view_subdivision_ids':[15],'role_codes':['education_responsible']}
  req=Request({'type':'http','headers':[(b'x-user-id',b'184'),(b'x-user-permissions',b'proactive.reports.view.global')],'app':N(state=N(users_client=N(get_authorization_context=AsyncMock(return_value=payload))))})
  c=await get_context(req);self.assertFalse(c.can_view_reports_global);self.assertEqual(c.subdivision_ids,{15})
 async def test_inactive_header_denied(self):
  req=Request({'type':'http','headers':[(b'x-user-id',b'184'),(b'x-user-permissions',b'system.admin')],'app':N(state=N(users_client=N(get_authorization_context=AsyncMock(return_value={'found':True,'is_active':False,'permissions':['system.admin']}))))})
  c=await get_context(req);self.assertFalse(c.can_view_reports)
 async def test_report_group_options_rank_and_export_source_scoped(self):
  rows=[Standing(1,'Own',10,'OwnGroup',Decimal(3),place=99),Standing(2,'Foreign',20,'ForeignGroup',Decimal(9),place=1)]
  u=N(scope_info=AsyncMock(return_value={1:{'kind':'student','study_group_subdivision_id':15},2:{'kind':'student','study_group_subdivision_id':17}}))
  with patch.object(reports,'resolve_semester',AsyncMock(return_value=N())),patch.object(reports,'standings',AsyncMock(return_value=rows)):
   _,items,groups=await reports._rows(None,None,None,'',self.unit(),u)
  self.assertEqual([r.profile_id for r in items],[1]);self.assertEqual(groups,[(10,'OwnGroup')]);self.assertEqual(items[0].place,1)
 async def test_missing_actor_cannot_use_header(self):
  req=Request({'type':'http','headers':[(b'x-user-permissions',b'system.admin')],'app':N(state=N())})
  c=await get_context(req);self.assertFalse(c.can_view_reports)
 async def test_wrong_principal_snapshot_denied(self):
  req=Request({'type':'http','headers':[(b'x-user-id',b'184'),(b'x-user-permissions',b'system.admin')],'app':N(state=N(users_client=N(get_authorization_context=AsyncMock(return_value={'profile_id':185,'found':True,'is_active':True,'permissions':['system.admin']}))))})
  c=await get_context(req);self.assertFalse(c.can_view_reports)
 async def test_empty_batch_no_calls(self):
  u=N(scope_info=AsyncMock());self.assertEqual(await visible_profiles(self.unit(),[],u),set());u.scope_info.assert_not_called()

if __name__=='__main__':unittest.main()
