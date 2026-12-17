"""Science scope regression tests. No database, network, workers or external APIs."""
import unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock,patch
from fastapi import HTTPException
from starlette.requests import Request
from src.authorization import ScienceContext,PERM_MANAGE_OWN,PERM_MANAGE_UNIT,PERM_MANAGE_GLOBAL,PERM_SYSTEM_ADMIN,PERM_SEARCH_GLOBAL,require_search
from src.services.scope import profiles_in_scope
from src.routers import found,publications,me
from src.dependencies import get_context
from src.db.models import FOUND_PENDING

def ctx(actor=1,roles=(),view=(),confirm=(),perms=(PERM_MANAGE_UNIT,PERM_MANAGE_OWN)):
 return ScienceContext(actor_id=actor,permissions=set(perms),role_codes=set(roles),subdivision_ids=set(view),confirmation_subdivision_ids=set(confirm))
def request(users=None,headers=()):
 app=N(state=N(users_client=users))
 return Request({'type':'http','headers':[(k.encode(),v.encode())for k,v in headers],'app':app})
class Users:
 def __init__(self):self.calls=[]
 async def list_staff(self,subdivision_ids=None,profile_ids=None):
  self.calls.append((subdivision_ids,profile_ids))
  ids=set(profile_ids or [])if profile_ids is not None else {p for d in (subdivision_ids or [10,20])for p in {10:[1,2],20:[3]}.get(d,[])}
  return [{'profile_id':i,'full_name':str(i)}for i in sorted(ids)]
def item(pid=1,id=11,status=FOUND_PENDING,score=.99):
 return N(id=id,profile_id=pid,confidence_score=score,status=status,raw_data={},full_name='Test Author',title='Title',authors='Author',doi='',source='manual',match_method='exact',publication_id=None,created_at=None,decided_at=None)
class Session:
 def __init__(self,items):self.items=items;self.refresh=AsyncMock();self.flush=AsyncMock();self.delete=AsyncMock()
 async def get(self,model,id):return self.items.get(id)
class ScopeTests(unittest.IsolatedAsyncioTestCase):
 async def test_stale_curator_unit_permission_is_only_own(self):
  c=ctx(roles=['curator']);self.assertEqual(c.view_scope,'own');self.assertEqual(c.manage_scope,'own');self.assertEqual(c.confirmation_scope,'');self.assertFalse(c.can_run_search)
 async def test_ordinary_can_not_confirm_own_found(self):
  s=Session({11:item()})
  with self.assertRaises(HTTPException)as e:await found._decidable(s,request(),ctx(roles=['teacher']),11,action='confirm')
  self.assertEqual(e.exception.status_code,403)
  self.assertEqual((await found._decidable(s,request(),ctx(roles=['teacher']),11)).id,11)
 async def test_ovr_sees_unit_but_edits_only_own(self):
  c=ctx(roles=['educational_work_responsible'],view=[10]);r=request(Users())
  self.assertEqual(c.view_scope,'unit');self.assertEqual(c.manage_scope,'own');self.assertEqual(c.confirmation_scope,'')
  self.assertEqual(await found._scopes(r,c),({1,2},{1}))
  with self.assertRaises(HTTPException)as e:await found._decidable(Session({12:item(2,12)}),r,c,12)
  self.assertEqual(e.exception.status_code,403)
 async def test_head_a_ovr_b_can_not_confirm_b(self):
  c=ctx(roles=['department_head','educational_work_responsible'],view=[10,20],confirm=[10]);r=request(Users())
  self.assertEqual(await found._scopes(r,c),({1,2,3},{1,2}));self.assertEqual(await found._confirmation_ids(r,c),{1,2})
  self.assertEqual((await found._decidable(Session({12:item(2,12)}),r,c,12,action='confirm')).id,12)
  with self.assertRaises(HTTPException)as e:await found._decidable(Session({13:item(3,13)}),r,c,13,action='confirm')
  self.assertEqual(e.exception.status_code,403)
 async def test_foreign_found_direct_id_hidden(self):
  with self.assertRaises(HTTPException)as e:await found._decidable(Session({12:item(3,12)}),request(Users()),ctx(view=[10],confirm=[10]),12,action='confirm')
  self.assertEqual(e.exception.status_code,404)
 async def test_bulk_ordinary_confirm_never_calls_materialize(self):
  f=AsyncMock()
  with patch.object(found,'confirm_item',f):
   result=await found.bulk(found.BulkDecision(ids=[11,11,12,999],action='confirm'),request(Users()),ctx(),Session({11:item(),12:item(3,12)}))
  self.assertEqual(result,{'done':[],'skipped':[11,12,999]});f.assert_not_awaited()
 async def test_head_bulk_only_own_head_scope(self):
  f=AsyncMock(return_value=N(id=1))
  with patch.object(found,'confirm_item',f),patch.object(found,'_audit'):
   result=await found.bulk(found.BulkDecision(ids=[11,12,13],action='confirm'),request(Users()),ctx(view=[10,20],confirm=[10]),Session({11:item(),12:item(2,12),13:item(3,13)}))
  self.assertEqual(result,{'done':[11,12],'skipped':[13]});self.assertEqual(f.await_count,2)
 async def test_found_flags_ordinary_own_reject_edit_no_confirm(self):
  with patch.object(found,'list_found',AsyncMock(return_value=([item()],1))):
   result=await found.found_list(request(),status_filter=FOUND_PENDING,search='',confidence='',mine=False,page=1,page_size=20,context=ctx(),session=Session({}))
  r=result['items'][0];self.assertFalse(r['can_confirm']);self.assertTrue(r['can_reject']);self.assertTrue(r['can_edit'])
 async def test_found_list_applies_same_scope_as_actions(self):
  l=AsyncMock(return_value=([],0))
  with patch.object(found,'list_found',l):
   await found.found_list(request(Users()),status_filter='ALL',search='',confidence='',mine=False,page=1,page_size=20,context=ctx(view=[10]),session=Session({}))
  self.assertEqual(l.call_args.kwargs['profile_ids'],{1,2})
 async def test_low_confidence_even_own_not_actionable(self):
  with self.assertRaises(HTTPException)as e:await found._decidable(Session({11:item(score=0)}),request(),ctx(),11)
  self.assertEqual(e.exception.status_code,404)
 async def test_search_only_director_admin_not_old_global_academic_office(self):
  for c in [ctx(roles=['teacher']),ctx(roles=['department_head'],view=[10],confirm=[10]),ctx(roles=['academic_office'],perms=[PERM_MANAGE_GLOBAL])]:
   with self.assertRaises(HTTPException):require_search(c)
   self.assertFalse(c.can_run_search)
  for c in [ctx(roles=['director'],perms=[PERM_MANAGE_GLOBAL,PERM_SEARCH_GLOBAL]),ctx(roles=['deputy_director'],perms=[PERM_MANAGE_GLOBAL,PERM_SEARCH_GLOBAL]),ctx(perms=[PERM_SYSTEM_ADMIN])]:
   require_search(c);self.assertEqual(c.confirmation_scope,'global')
 async def test_foreign_publication_direct_get_hidden(self):
  pub=N(id=31,authors_links=[N(profile_id=3)])
  with self.assertRaises(HTTPException)as e:await publications.get_publication(31,request(Users()),ctx(view=[10]),Session({31:pub}))
  self.assertEqual(e.exception.status_code,404)
 async def test_own_coauthor_publication_remains_visible(self):
  pub=N(id=31,authors_links=[N(profile_id=1),N(profile_id=3)])
  with patch.object(publications,'publication_dict',side_effect=lambda pub,**kw:kw):
   r=await publications.get_publication(31,request(Users()),ctx(),Session({31:pub}))
  self.assertTrue(r['can_delete'])
 async def test_head_cannot_delete_shared_foreign_authorship(self):
  pub=N(id=31,title='Title',authors_links=[N(profile_id=2),N(profile_id=3)])
  with self.assertRaises(HTTPException)as e:await publications.delete_publication(31,request(Users()),ctx(view=[10,20],confirm=[10]),Session({31:pub}))
  self.assertEqual(e.exception.status_code,403)
 async def test_all_publications_query_keeps_scope_with_foreign_filter(self):
  page=AsyncMock(return_value=([],0))
  with patch.object(publications,'_page',page):
   await publications.all_publications(request(Users()),search='',year_from=None,year_to=None,publication_type='',database='',author_profile_id=3,page=1,page_size=20,context=ctx(view=[10]),session=Session({}))
  sql=str(page.call_args.args[1].compile(compile_kwargs={'literal_binds':True}));self.assertIn('profile_id = 3',sql);self.assertIn('profile_id IN (1, 2)',sql)
 async def test_empty_scoped_ids_never_list_all_staff(self):
  u=Users();c=ctx(roles=['department_head']);self.assertEqual(await profiles_in_scope(c,'unit',u),{1});self.assertEqual(u.calls,[])
 async def test_authors_scope_uses_profile_filter_not_empty_department_filter(self):
  u=Users();r=await publications.authors_in_scope(request(u),ctx(view=[10]));self.assertEqual({i['profile_id']for i in r['items']},{1,2});self.assertEqual(u.calls[-1],(None,[1,2]))
 async def test_meta_exposes_confirmation_separately(self):
  r=await me.meta(ctx(view=[10]));self.assertTrue(r['can_view_all']);self.assertFalse(r['can_confirm_found']);self.assertFalse(r['can_run_search'])
 async def test_trusted_payload_clamps_memberships_and_claims(self):
  payload={'profile_id':1,'found':True,'is_active':True,'permissions':[PERM_MANAGE_OWN],'role_codes':['teacher'],'subdivision_ids':[10,20],'science_view_subdivision_ids':[],'science_confirm_subdivision_ids':[]}
  u=N(get_authorization_context=AsyncMock(return_value=payload));r=request(u,[('x-user-id','1'),('x-user-permissions',PERM_MANAGE_GLOBAL+','+PERM_MANAGE_OWN),('x-user-roles','director')]);c=await get_context(r)
  self.assertEqual(c.role_codes,{'teacher'});self.assertEqual(c.permissions,{PERM_MANAGE_OWN});self.assertEqual(c.subdivision_ids,set());self.assertFalse(c.can_run_search)
 async def test_missing_identity_or_directory_clears_privileged_headers(self):
  for r in [request(None,[('x-user-permissions',PERM_SYSTEM_ADMIN)]),request(None,[('x-user-id','1'),('x-user-permissions',PERM_SYSTEM_ADMIN)])]:
   c=await get_context(r);self.assertFalse(c.can_reach_section);self.assertFalse(c.can_run_search)
 async def test_inactive_or_wrong_profile_fails_closed(self):
  for payload in [{'profile_id':1,'found':True,'is_active':False},{'profile_id':2,'found':True,'is_active':True},{'found':False}]:
   c=await get_context(request(N(get_authorization_context=AsyncMock(return_value=payload)),[('x-user-id','1'),('x-user-permissions',PERM_SYSTEM_ADMIN)]));self.assertFalse(c.can_reach_section)
 async def test_ordinary_identifier_edit_does_not_trigger_search(self):
  en=AsyncMock();row=N(orcid='',**{k:''for k in me.IDENTIFIER_FIELDS if k!='orcid'})
  with patch.object(me.job_queue,'enqueue',en),patch.object(me,'get_app_logger',return_value=N(action=lambda **kw:None)):
   r=await me.save_my_identifiers(me.IdentifiersIn(orcid='0000-0001-2345-6789'),ctx(),Session({1:row}))
  self.assertFalse(r['search_started']);en.assert_not_awaited()
if __name__=='__main__':unittest.main(verbosity=2)
