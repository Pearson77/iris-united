"""Independent shared-mailbox authorization contract, only isolated SQLite.

No real networking, credentials, recipients, application accounts or production DB.
The existing in-memory fixture is reused; actor 999 is never the old owner.
"""
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from src.api.routers.internal import (
    AudienceResolveIn, GroupEmailResolveIn, email_audience,
    group_email_audience, selected_group_email_audience,
)
from src.db.models import Account, CuratorGroup
from tests.test_email_audience_independent import email_scene  # noqa: F401


async def resolve(scene, endpoint, *, actor=999, foreign=False, system=False):
    gid = scene['groups'][1 if foreign else 0]
    if endpoint == 'groups':
        return await group_email_audience(GroupEmailResolveIn(group_ids=[gid], actor_id=actor), scene['db'])
    items = [{'type':'study_group','ids':[gid]}]
    body = AudienceResolveIn(items=items, actor_id=actor, system_context=system)
    route = email_audience if endpoint == 'personal' else selected_group_email_audience
    return await route(body, scene['db'])


async def staff(scene, *, permissions=('broadcasts.create.global',), active=True, account_active=True):
    return await scene['add'](999, student=False, permissions=permissions,
        addresses=['ordinary.employee@example.test'], active=active, account_active=account_active)


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','groups','selected'])
@pytest.mark.parametrize('permissions',[['broadcasts.create.global'],['system.admin']])
async def test_other_staff_with_broadcast_access_can_use_shared_mailbox(email_scene,endpoint,permissions):
    await staff(email_scene,permissions=permissions)
    result=await resolve(email_scene,endpoint)
    assert result['authorized'] is True
    if endpoint=='personal':
        assert [row['profile_id'] for row in result['recipients']]==[200]
    else:
        assert [row['group_id'] for row in result['groups']]==email_scene['groups'][:1]


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','groups','selected'])
@pytest.mark.parametrize('state',['view_only','no_right','inactive_profile','inactive_account','no_account','unknown'])
async def test_inactive_or_unauthorized_staff_is_denied_on_every_resolver(email_scene,endpoint,state):
    if state!='unknown':
        await staff(email_scene,
            permissions=['broadcasts.view.global'] if state=='view_only' else [] if state=='no_right' else ['broadcasts.create.global'],
            active=state!='inactive_profile',
            account_active=None if state=='no_account' else state!='inactive_account')
    with pytest.raises(HTTPException) as caught:
        await resolve(email_scene,endpoint)
    assert caught.value.status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','groups','selected'])
async def test_shared_mailbox_keeps_curated_scope_and_rejects_foreign_group(email_scene,endpoint):
    await staff(email_scene,permissions=['broadcasts.create.curated'])
    email_scene['db'].add(CuratorGroup(profile_id=999,study_group_id=email_scene['groups'][0]))
    await email_scene['db'].commit()
    email_scene['db'].expire_all()
    assert (await resolve(email_scene,endpoint))['authorized'] is True
    with pytest.raises(HTTPException) as caught:
        await resolve(email_scene,endpoint,foreign=True)
    assert caught.value.status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','groups','selected'])
async def test_permission_revocation_is_rechecked_for_new_staff(email_scene,endpoint):
    actor=await staff(email_scene)
    assert (await resolve(email_scene,endpoint))['authorized'] is True
    actor.direct_permissions=[]
    await email_scene['db'].commit()
    email_scene['db'].expire_all()
    with pytest.raises(HTTPException) as caught:
        await resolve(email_scene,endpoint)
    assert caught.value.status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','groups','selected'])
async def test_account_revocation_is_rechecked_for_new_staff(email_scene,endpoint):
    await staff(email_scene)
    assert (await resolve(email_scene,endpoint))['authorized'] is True
    account=await email_scene['db'].scalar(select(Account).where(Account.profile_id==999))
    account.is_active=False
    await email_scene['db'].commit()
    email_scene['db'].expire_all()
    with pytest.raises(HTTPException) as caught:
        await resolve(email_scene,endpoint)
    assert caught.value.status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','selected'])
async def test_system_context_cannot_bypass_shared_mailbox_identity(email_scene,endpoint):
    await staff(email_scene)
    with pytest.raises(HTTPException) as caught:
        await resolve(email_scene,endpoint,system=True)
    assert caught.value.status_code==403


@pytest.mark.asyncio
@pytest.mark.parametrize('endpoint',['personal','groups','selected'])
async def test_staff_does_not_need_owner_or_news_mailbox_contact(email_scene,endpoint):
    actor=await staff(email_scene)
    await email_scene['profiles'].set_contacts(actor,[])
    await email_scene['profiles'].set_contacts(email_scene['owner'],[])
    await email_scene['db'].commit()
    email_scene['db'].expire_all()
    assert (await resolve(email_scene,endpoint))['authorized'] is True

@pytest.mark.asyncio
async def test_curated_staff_can_receive_own_test_without_expanding_scope(email_scene):
    await staff(email_scene,permissions=['broadcasts.create.curated'])
    email_scene['db'].add(CuratorGroup(profile_id=999,study_group_id=email_scene['groups'][0]))
    outsider=await email_scene['add'](998,student=False,addresses=['outsider@example.test'])
    await email_scene['db'].commit()
    email_scene['db'].expire_all()
    own=await email_audience(AudienceResolveIn(items=[{'type':'person','ids':[999]}],actor_id=999),email_scene['db'])
    assert own['authorized'] is True
    assert [row['profile_id'] for row in own['recipients']]==[999]
    with pytest.raises(HTTPException) as caught:
        await email_audience(AudienceResolveIn(items=[{'type':'person','ids':[998]}],actor_id=999),email_scene['db'])
    assert caught.value.status_code==403
