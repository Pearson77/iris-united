"""Independent broadcast-only suppression contract, synthetic isolated ORM.

No real identities, network, production database or credentials are used.
The base fixture is reused, but this module owns its new verified roster setup.
"""
import pytest
import pytest_asyncio
from sqlalchemy import delete,select
from src.api.routers.internal import (
    BroadcastEligibilityIn,BroadcastEligibilityTarget,broadcast_delivery_eligibility,
    GroupEmailResolveIn,group_email_audience,
)
from src.db.models import Account,BroadcastEnrollment,Profile,Role,StudyGroup
from src.services.audience_service import AudienceService,ActorScope,encode_course
from src.services.broadcast_policy import profile_reason,membership_fingerprint
from tests.test_email_audience_independent import email_scene  # noqa:F401


@pytest_asyncio.fixture
async def suppression_scene(email_scene):
    s=email_scene;db=s['db']
    for index,gid in enumerate(s['groups']):
        g=await db.get(StudyGroup,gid)
        g.title=('ЭНБО-01-26','РВБО-01-26')[index]
        g.broadcast_roster_verified=True
        g.broadcast_suppressed=False
        g.mailing_email=('enbo0126','rvbo0126')[index]+'-iripnews@mirea.ru'
    actor=await s['add'](999,student=False,permissions=['broadcasts.create.global'],account_active=True)
    student=await s['profiles'].get_by_id(200)
    student.broadcast_education_allowed=True
    student.broadcast_suppressed=False
    student.max_user_id=100200;student.telegram_user_id=200200
    link=await db.get(BroadcastEnrollment,(200,s['groups'][0]))
    if link is None:db.add(BroadcastEnrollment(profile_id=200,study_group_id=s['groups'][0],source_sha256='a'*64))
    await db.commit();db.expire_all()
    yield s


async def gate(s,**target):
    result=await broadcast_delivery_eligibility(BroadcastEligibilityIn(actor_id=999,
        targets=[BroadcastEligibilityTarget(**target)]),s['db'])
    assert result['authorized'] is True and len(result['results'])==1
    return result['results'][0]


async def target_items(s,kind):
    g=await s['db'].get(StudyGroup,s['groups'][0])
    return [{
        'all_students':{'type':'all_students'},
        'group':{'type':'study_group','ids':[g.id]},
        'direction':{'type':'direction','ids':[g.direction_id]},
        'department':{'type':'department','ids':[g.direction.subdivision_id]},
        'course':{'type':'course','ids':[encode_course(g.course,g.education_level)]},
        'role':{'type':'role','codes':['student']},
        'person':{'type':'person','ids':[200]},
    }[kind]]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['all_students','group','direction','department','course','role','person'])
async def test_suppression_removes_student_from_every_resolved_audience(suppression_scene,kind):
    s=suppression_scene;db=s['db'];items=await target_items(s,kind);scope=ActorScope(institute_wide=True)
    assert 200 in {r['profile_id'] for r in (await AudienceService(db).resolve(items,scope))['recipients']}
    p=await s['profiles'].get_by_id(200);p.broadcast_suppressed=True
    await db.commit();db.expire_all()
    assert 200 not in {r['profile_id'] for r in (await AudienceService(db).resolve(items,scope))['recipients']}


@pytest.mark.asyncio
@pytest.mark.parametrize('channel',['email','max','telegram'])
@pytest.mark.parametrize('revoked',['profile_suppressed','education_false','education_unknown','group_unverified','group_excluded','group_postgraduate','enrollment_removed','no_roles','inactive'])
async def test_live_raw_identity_blocks_suppression_and_unknown_enrollment(suppression_scene,channel,revoked):
    s=suppression_scene;db=s['db']
    identity={'email':'student@example.org'} if channel=='email' else {channel+'_user_id':100200 if channel=='max' else 200200}
    assert (await gate(s,**identity))['allowed']
    p=await s['profiles'].get_by_id(200);g=await db.get(StudyGroup,s['groups'][0])
    if revoked=='profile_suppressed':p.broadcast_suppressed=True
    elif revoked=='education_false':p.broadcast_education_allowed=False
    elif revoked=='education_unknown':p.broadcast_education_allowed=None
    elif revoked=='group_unverified':g.broadcast_roster_verified=False
    elif revoked=='group_excluded':g.title='ЭПБО-01-26'
    elif revoked=='group_postgraduate':g.education_level='postgraduate'
    elif revoked=='enrollment_removed':await db.execute(delete(BroadcastEnrollment).where(BroadcastEnrollment.profile_id==200))
    elif revoked=='no_roles':await s['profiles'].set_roles(p,[])
    elif revoked=='inactive':p.is_active=False
    await db.commit();db.expire_all()
    result=await gate(s,**identity)
    assert result['allowed'] is False and result['reason']


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['profile','group'])
async def test_saved_explicit_target_is_checked_again_after_revocation(suppression_scene,kind):
    s=suppression_scene;db=s['db']
    target={'profile_id':200,'max_user_id':100200} if kind=='profile' else {'kind':'conversation','group_id':s['groups'][0]}
    assert (await gate(s,**target))['allowed']
    obj=await s['profiles'].get_by_id(200) if kind=='profile' else await db.get(StudyGroup,s['groups'][0])
    obj.broadcast_suppressed=True
    await db.commit();db.expire_all()
    assert not (await gate(s,**target))['allowed']


@pytest.mark.asyncio
@pytest.mark.parametrize('identity',[{'profile_id':200,'email':'old-unlinked@example.test'},
                                    {'profile_id':200,'max_user_id':900200},
                                    {'profile_id':200,'telegram_user_id':900201}])
async def test_saved_contact_must_still_belong_to_primary_profile(suppression_scene,identity):
    result=await gate(suppression_scene,**identity)
    assert not result['allowed'] and result['reason']


@pytest.mark.asyncio
async def test_suppression_keeps_profile_account_and_service_identity_intact(suppression_scene):
    s=suppression_scene;db=s['db'];p=await s['profiles'].get_by_id(999)
    p.broadcast_suppressed=True
    await db.commit();db.expire_all()
    assert not (await gate(s,profile_id=999))['allowed']
    p=await s['profiles'].get_by_id(999)
    account=await db.scalar(select(Account).where(Account.profile_id==999))
    assert p.is_active and account.is_active and p.role_codes
    assert await db.get(Profile,999) is not None


@pytest.mark.asyncio
async def test_old_database_department_cannot_expand_scope_after_verified_transfer(suppression_scene):
    s=suppression_scene;db=s['db'];old=await db.get(StudyGroup,s['groups'][0]);new=await db.get(StudyGroup,s['groups'][1])
    old_unit=old.direction.subdivision_id;new_id=new.id
    await db.execute(delete(BroadcastEnrollment).where(BroadcastEnrollment.profile_id==200))
    db.add(BroadcastEnrollment(profile_id=200,study_group_id=new_id,source_sha256='b'*64))
    await db.commit();db.expire_all()
    p=await s['profiles'].get_by_id(200)
    assert p.study_group_id==s['groups'][0], 'Fixture deliberately preserves stale ordinary profile field'
    result=await AudienceService(db).resolve([{'type':'person','ids':[200]}],ActorScope(subdivision_ids={old_unit}))
    assert result['recipients']==[]
    result=await AudienceService(db).resolve([{'type':'study_group','ids':[new_id]}],ActorScope(institute_wide=True))
    assert [r['profile_id'] for r in result['recipients']]==[200]
    assert result['recipients'][0]['study_group_id']==new_id


@pytest.mark.asyncio
async def test_employee_role_does_not_restore_excluded_student_role_audience(suppression_scene):
    s=suppression_scene;db=s['db'];p=await s['profiles'].get_by_id(200)
    role=await db.scalar(select(Role).where(Role.code=='employee'))
    await s['profiles'].set_roles(p,[r.id for r in p.roles]+[role.id])
    p.broadcast_education_allowed=False
    await db.commit();db.expire_all();p=await s['profiles'].get_by_id(200)
    assert not profile_reason(p), 'Staff communication remains available'
    assert profile_reason(p,student_audience=True)
    result=await AudienceService(db).resolve([{'type':'role','codes':['student']}],ActorScope(institute_wide=True))
    assert 200 not in {r['profile_id'] for r in result['recipients']}


@pytest.mark.asyncio
async def test_alias_fingerprint_invalidates_after_recipient_or_contact_change(suppression_scene):
    s=suppression_scene;db=s['db'];g=await db.get(StudyGroup,s['groups'][0])
    g.mailing_verified_fingerprint=membership_fingerprint(g,await s['profiles'].list())
    await db.commit();db.expire_all()
    result=await group_email_audience(GroupEmailResolveIn(actor_id=999,group_ids=s['groups'][:1]),db)
    assert result['groups'][0]['mailing_email']=='enbo0126-iripnews@mirea.ru'
    p=await s['profiles'].get_by_id(200)
    await s['profiles'].set_contacts(p,[('email','student@example.org'),('email','additional@example.test')])
    await db.commit();db.expire_all()
    result=await group_email_audience(GroupEmailResolveIn(actor_id=999,group_ids=s['groups'][:1]),db)
    assert result['groups'][0]['mailing_email']==''
    assert result['groups'][0]['suppression_reason']
