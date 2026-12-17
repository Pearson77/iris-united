"""Independent, synthetic checks for exact broadcast-only contact proofs."""
import copy
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from src.api.routers.internal import (
    AudienceResolveIn, email_audience, BroadcastEligibilityIn,
    BroadcastEligibilityTarget, broadcast_delivery_eligibility,
)
from src.db.models import Account, BroadcastEmailOwnership, BroadcastEnrollment, CuratorGroup, StudyGroup
from src.services.broadcast_email_policy import email_owner_sets, ownership_fingerprint, verified_email_edges
from src.services.mailing_catalog import current_roster_members, validate_catalog
from src.services.broadcast_policy import CONTROL_EMAIL
from tests.test_email_audience_independent import email_scene  # noqa:F401

ADDRESS = 'student@example.org'

@pytest_asyncio.fixture
async def ownership_scene(email_scene):
    s=email_scene; db=s['db']
    await s['add'](999, student=False, permissions=['broadcasts.create.global'], account_active=True)
    await s['add'](998, student=False, permissions=['broadcasts.create.curated'], account_active=True)
    await s['add'](201, group=s['groups'][1], addresses=[ADDRESS], account_active=True)
    await db.commit(); db.expire_all()
    yield s

async def proof(s, pid=200):
    db=s['db']; p=await s['profiles'].get_by_id(pid)
    owners=await email_owner_sets(db,[ADDRESS])
    edge=BroadcastEmailOwnership(profile_id=pid,email=ADDRESS,
        proof_sha256=ownership_fingerprint(p,owners[ADDRESS]),
        evidence={'review':{'source_sha256':'c'*64,'canonical_inventory_sha256':'a'*64,'status':'REVIEWED_PROPOSAL_NO_WRITES'},
                  'edge':{'profile_id':pid,'email':ADDRESS,
                          'resolution':'allow_broadcast_only_verified_owner_edge',
                          'proof':'authoritative_current_work_email_and_exact_name',
                          'evidence':[{'source_id':'src01','row':12}]}})
    db.add(edge); await db.commit(); db.expire_all()
    return edge

async def gate(s, pid=200, actor=999, **fields):
    result=await broadcast_delivery_eligibility(BroadcastEligibilityIn(actor_id=actor,
        targets=[BroadcastEligibilityTarget(profile_id=pid,email=ADDRESS,student_audience=True,**fields)]),s['db'])
    return result['results'][0]

async def resolved(s,pid):
    result=await email_audience(AudienceResolveIn(actor_id=999,
        items=[{'type':'person','ids':[pid]}]),s['db'])
    return next(r for r in result['recipients'] if r['profile_id']==pid)

@pytest.mark.asyncio
async def test_exact_verified_owner_can_send_but_legacy_owner_never_inherits_proof(ownership_scene):
    s=ownership_scene
    assert ADDRESS in (await resolved(s,200))['ambiguous_emails']
    assert not (await gate(s))['allowed']
    await proof(s)
    assert (await resolved(s,200))['ambiguous_emails']==[]
    assert (await gate(s))['allowed']
    assert ADDRESS in (await resolved(s,201))['ambiguous_emails']
    assert not (await gate(s,pid=201))['allowed']

@pytest.mark.asyncio
async def test_unbound_ambiguous_email_never_picks_arbitrary_owner(ownership_scene):
    s=ownership_scene; await proof(s)
    assert not (await gate(s,pid=None))['allowed']

@pytest.mark.asyncio
async def test_exact_email_exception_does_not_exempt_messenger_identity(ownership_scene):
    s=ownership_scene; await proof(s)
    assert not (await gate(s,max_user_id=123456789))['allowed']

@pytest.mark.asyncio
@pytest.mark.parametrize('change',[
    'name','personal_number','contact_set','enrollment_hash','enrollment_removed',
    'owner_added','owner_removed','profile_suppressed','profile_inactive',
    'education_revoked','group_suppressed','group_unverified','evidence_source_changed',
])
async def test_every_proof_or_live_eligibility_change_fails_closed(ownership_scene,change):
    s=ownership_scene; db=s['db']; await proof(s)
    assert (await gate(s))['allowed']
    p=await s['profiles'].get_by_id(200)
    group=await db.get(StudyGroup,s['groups'][0])
    if change=='name':p.full_name='Changed identity'
    elif change=='personal_number':p.personal_number='changed-student-number'
    elif change=='contact_set':await s['profiles'].set_contacts(p,[('email',ADDRESS),('email','added@example.test')])
    elif change=='enrollment_hash':
        link=await db.get(BroadcastEnrollment,(200,group.id));link.source_sha256='b'*64
    elif change=='enrollment_removed':await db.execute(delete(BroadcastEnrollment).where(BroadcastEnrollment.profile_id==200))
    elif change=='owner_added':await s['add'](202,group=s['groups'][1],addresses=[ADDRESS])
    elif change=='owner_removed':
        other=await s['profiles'].get_by_id(201);await s['profiles'].set_contacts(other,[])
    elif change=='profile_suppressed':p.broadcast_suppressed=True
    elif change=='profile_inactive':p.is_active=False
    elif change=='education_revoked':p.broadcast_education_allowed=False
    elif change=='group_suppressed':group.broadcast_suppressed=True
    elif change=='group_unverified':group.broadcast_roster_verified=False
    elif change=='evidence_source_changed':
        saved=await db.get(BroadcastEmailOwnership,(200,ADDRESS));e=copy.deepcopy(saved.evidence)
        e['review']['canonical_inventory_sha256']='b'*64;saved.evidence=e
    await db.commit(); db.expire_all()
    # Removing the second owner makes the ordinary single-owner route valid,
    # but must still invalidate the now-stale exception itself.
    profiles=await s['profiles'].get_by_ids([200])
    assert (200,ADDRESS) not in await verified_email_edges(db,profiles)
    if change!='owner_removed':assert not (await gate(s))['allowed']

@pytest.mark.asyncio
async def test_proof_cannot_expand_curated_scope_via_legacy_owner(ownership_scene):
    s=ownership_scene;db=s['db'];await proof(s)
    db.add(CuratorGroup(profile_id=998,study_group_id=s['groups'][1]))
    await db.commit();db.expire_all()
    assert not (await gate(s,actor=998))['allowed']
    assert not (await gate(s,pid=201,actor=998))['allowed']

@pytest.mark.asyncio
async def test_two_approved_enrollments_keep_contacts_accounts_and_roles_intact(ownership_scene):
    s=ownership_scene;db=s['db']
    before={pid:((await s['profiles'].get_by_id(pid)).role_codes,
                 sorted(c.value for c in (await s['profiles'].get_by_id(pid)).contacts)) for pid in (200,201)}
    account=await db.scalar(select(Account).where(Account.profile_id==201));account_id=account.id
    await proof(s,200);await proof(s,201)
    assert (await gate(s,pid=200))['allowed'] and (await gate(s,pid=201))['allowed']
    for pid in (200,201):
        p=await s['profiles'].get_by_id(pid)
        assert (p.role_codes,sorted(c.value for c in p.contacts))==before[pid]
    account=await db.get(Account,account_id)
    assert account.is_active and account.profile_id==201

@pytest.mark.asyncio
async def test_source_revision_invalidates_both_email_audience_and_alias_catalog(ownership_scene):
    s=ownership_scene;db=s['db'];await proof(s)
    group=await db.get(StudyGroup,s['groups'][0]);alias='audit-iripnews@mirea.ru'
    definition={'owner':'iripnews@mirea.ru','lists':[{
        'address':alias,'kind':'group','group':group.title,
        'canonical_members':[ADDRESS,CONTROL_EMAIL],'members':[ADDRESS,CONTROL_EMAIL]}]}
    observed={'account':'iripnews@mirea.ru','source':'independent_browser_ui_readback','lists':[{
        'account':'iripnews@mirea.ru','source':'independent_browser_ui_readback',
        'address':alias,'members':[ADDRESS,CONTROL_EMAIL],'observed_at':'2026-10-20T01:00:00Z'}]}
    titles,members=await current_roster_members(db)
    valid,errors=validate_catalog(definition,observed,titles,members)
    assert len(valid)==1 and not errors
    link=await db.get(BroadcastEnrollment,(200,group.id));link.source_sha256='b'*64
    await db.commit();db.expire_all()
    assert ADDRESS in (await resolved(s,200))['ambiguous_emails']
    titles,members=await current_roster_members(db)
    valid,errors=validate_catalog(definition,observed,titles,members)
    assert valid==[] and alias in errors
