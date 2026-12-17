import pytest
from src.api.routers.internal import profiles_scope_info,ScopeInfoIn
from src.db.models import Profile,ProfileAlias,ApprovedSecondaryMessengerBinding
from src.services.messenger_identity import binding_fingerprint

@pytest.mark.asyncio
@pytest.mark.parametrize('case',['valid','disabled','owner_changed','target_changed','alias_missing','alias_wrong','target_inactive','target_alias'])
async def test_scope_channel_arrays_only_approved_current_bindings(db_session,case):
 target=Profile(full_name='Канонический',max_user_id=1001,telegram_user_id=2001,is_active=case!='target_inactive')
 owner=Profile(full_name='Второй аккаунт',max_user_id=1002,telegram_user_id=2002,is_active=False)
 other=Profile(full_name='Другой',max_user_id=1003)
 db_session.add_all([target,owner,other]);await db_session.flush()
 if case!='alias_missing':db_session.add(ProfileAlias(profile_id=owner.id,canonical_profile_id=other.id if case=='alias_wrong'else target.id))
 if case=='target_alias':db_session.add(ProfileAlias(profile_id=target.id,canonical_profile_id=other.id))
 db_session.add(ApprovedSecondaryMessengerBinding(owner_profile_id=owner.id,canonical_profile_id=target.id,channel='max',enabled=case!='disabled',owner_fingerprint=binding_fingerprint('max',999 if case=='owner_changed'else 1002),canonical_fingerprint=binding_fingerprint('max',999 if case=='target_changed'else 1001),approval_reference='explicit-existing-approved-registry'))
 await db_session.flush()
 result=await profiles_scope_info(ScopeInfoIn(profile_ids=[target.id,owner.id]),session=db_session)
 rows={r['profile_id']:r for r in result['items']}
 assert rows[target.id]['is_active']is (case!='target_inactive')
 assert rows[owner.id]['is_active']is False
 assert rows[target.id]['max_user_id']==1001
 assert rows[target.id]['max_user_ids']==([1001,1002]if case=='valid'else[1001])
 assert rows[target.id]['telegram_user_ids']==[2001]
 assert rows[owner.id]['max_user_ids']==[1002]
 if case not in {'alias_missing','alias_wrong'}:assert rows[owner.id]['canonical_profile_id']==target.id
 assert rows[owner.id]['profile_id']==owner.id
