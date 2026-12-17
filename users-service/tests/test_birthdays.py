from datetime import date
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from src.api.dependencies import get_db_session
from src.api.routers.internal import birthday_candidates, birthday_candidate, router as internal_router
from src.api.routers.profiles import BirthdayGreetingsUpdate, update_birthday_greetings, get_profile
from src.api.serialization import ProfileMask, serialize_profile
from src.db.models import BroadcastEnrollment, MessengerAccount, ProfileAlias
from src.repositories.profile_repository import ProfileRepository
from src.repositories.role_repository import RoleRepository
from src.repositories.structure_repository import StudyGroupRepository
from src.services.birthdays import birthday_on
from src.services.policy import AuthorizationContext, build_context
from tests.test_email_audience_independent import email_scene


async def prepare(scene, **changes):
    p=scene['recipient'];p.birth_date=date(2006,10,23);p.first_name='Анна';p.surname='Иванова'
    for key,value in changes.items():setattr(p,key,value)
    await scene['db'].commit();scene['db'].expire_all()
    return await ProfileRepository(scene['db']).get_by_id(200)


@pytest.mark.asyncio
async def test_default_true_and_unbound_no_account_student_is_eligible(email_scene):
    p=await prepare(email_scene)
    assert p.birthday_greetings_enabled is True and p.max_user_id is None and p.telegram_user_id is None and p.account is None
    rows=(await birthday_candidates(date(2026,10,23),email_scene['db']))['items']
    assert len(rows)==1 and rows[0]['profile_id']==200
    assert rows[0]['first_name']=='Анна' and rows[0]['last_name']=='Иванова'
    assert rows[0]['max_user_id'] is None and rows[0]['max_first_name']==rows[0]['max_last_name']==''


@pytest.mark.asyncio
@pytest.mark.parametrize('field,value',[('birthday_greetings_enabled',False),('is_active',False),('broadcast_education_allowed',False),('birth_date',date(2006,10,24))])
async def test_explicit_ineligibility_is_rechecked(email_scene,field,value):
    await prepare(email_scene,**{field:value})
    assert (await birthday_candidate(200,date(2026,10,23),email_scene['db']))=={'items':[]}


@pytest.mark.asyncio
async def test_registration_suppression_and_extra_staff_roles_do_not_disqualify(email_scene):
    p=await prepare(email_scene,broadcast_suppressed=True,broadcast_suppression_reason='Нет аккаунта или привязки MAX')
    role=await RoleRepository(email_scene['db']).get_by_code('employee')
    await email_scene['profiles'].set_roles(p,[role.id])
    await email_scene['db'].commit();email_scene['db'].expire_all()
    assert len((await birthday_candidates(date(2026,10,23),email_scene['db']))['items'])==1


@pytest.mark.asyncio
async def test_only_verified_current_groups_and_one_row_per_group(email_scene):
    p=await prepare(email_scene)
    s=email_scene['db'];s.add(BroadcastEnrollment(profile_id=p.id,study_group_id=email_scene['groups'][1],source_sha256='b'*64))
    await s.commit();s.expire_all()
    rows=(await birthday_candidates(date(2026,10,23),s))['items']
    assert {r['study_group_id'] for r in rows}==set(email_scene['groups'])
    g=await StudyGroupRepository(s).get_by_id(email_scene['groups'][0]);g.broadcast_roster_verified=False
    await s.commit();s.expire_all()
    rows=(await birthday_candidates(date(2026,10,23),s))['items']
    assert [r['study_group_id'] for r in rows]==[email_scene['groups'][1]]


@pytest.mark.asyncio
async def test_max_snapshot_exact_current_binding_only(email_scene):
    p=await prepare(email_scene,max_user_id=500)
    s=email_scene['db'];s.add(MessengerAccount(profile_id=p.id,channel='max',user_id=500,
        first_name='  Анн@ ',last_name='ИВАНОВА-Х',display_name='Not the name fields'))
    await s.commit();s.expire_all()
    row=(await birthday_candidate(200,date(2026,10,23),s))['items'][0]
    assert row['max_user_id']=='500' and row['max_first_name']=='  Анн@ ' and row['max_last_name']=='ИВАНОВА-Х'
    p=await ProfileRepository(s).get_by_id(200);p.max_user_id=501;await s.commit();s.expire_all()
    row=(await birthday_candidate(200,date(2026,10,23),s))['items'][0]
    assert row['max_user_id']=='501' and row['max_first_name']==row['max_last_name']==''


@pytest.mark.asyncio
async def test_alias_canonical_before_preference_auth_and_candidate_lookup(email_scene):
    await prepare(email_scene);s=email_scene['db']
    old=await email_scene['profiles'].create(id=300,full_name='Historical alias')
    s.add(ProfileAlias(profile_id=old.id,canonical_profile_id=200));await s.commit()
    self_context=AuthorizationContext(profile_id=200)
    payload=await update_birthday_greetings(300,BirthdayGreetingsUpdate(enabled=False),s,self_context)
    assert payload=={'profile_id':200,'birthday_greetings_enabled':False}
    assert (await ProfileRepository(s).get_by_id(300)).birthday_greetings_enabled is True
    card=await get_profile(300,s,self_context)
    assert card['id']==200 and card['can_edit_birthday_greetings'] is True
    assert (await birthday_candidate(300,date(2026,10,23),s))=={'items':[]}


@pytest.mark.asyncio
@pytest.mark.parametrize('context',[AuthorizationContext(profile_id=999),AuthorizationContext(profile_id=200,is_active=False)])
async def test_preference_denies_foreign_and_inactive_actor(email_scene,context):
    await prepare(email_scene)
    with pytest.raises(HTTPException) as exc:
        await update_birthday_greetings(200,BirthdayGreetingsUpdate(enabled=False),email_scene['db'],context)
    assert exc.value.status_code==403


@pytest.mark.asyncio
async def test_existing_object_edit_scope_and_rank_are_respected(email_scene):
    p=await prepare(email_scene)
    unit_context=build_context(['profiles.update.unit'],None,profile_id=999)
    unit_context.subdivision_ids=frozenset([99999])
    with pytest.raises(HTTPException):
        await update_birthday_greetings(200,BirthdayGreetingsUpdate(enabled=False),email_scene['db'],unit_context)
    admin=build_context(['system.admin'],None,profile_id=185)
    assert (await update_birthday_greetings(200,BirthdayGreetingsUpdate(enabled=False),email_scene['db'],admin))['birthday_greetings_enabled'] is False


@pytest.mark.asyncio
async def test_dob_exception_does_not_open_contacts_or_hidden_mask(email_scene):
    p=await prepare(email_scene,personal_number='SECRET-NUMBER')
    card=serialize_profile(p,ProfileMask.full(),AuthorizationContext(profile_id=200))
    assert card['birth_date']=='2006-10-23' and card['birthday_greetings_enabled'] is True
    assert card['contacts']==[] and card['personal_number']==''
    hidden=serialize_profile(p,ProfileMask.base(),AuthorizationContext(profile_id=999))
    assert hidden['birth_date'] is None and hidden['birthday_greetings_enabled'] is None
    assert hidden['can_edit_birthday_greetings'] is False


@pytest.mark.parametrize('body',[{'enabled':False,'birth_date':'2000-01-01'},{'enabled':'false'},{'enabled':1},{'enabled':None}])
def test_preference_body_cannot_write_dob_or_coerce_invalid_bool(body):
    with pytest.raises(ValidationError):BirthdayGreetingsUpdate(**body)


@pytest.mark.parametrize('on,expected',[(date(2027,2,28),True),(date(2028,2,28),False),(date(2028,2,29),True),(date(2027,3,1),False)])
def test_leap_day_rule(on,expected):
    assert birthday_on(date(2004,2,29),on) is expected


@pytest.mark.asyncio
async def test_internal_endpoint_requires_service_token(email_scene,monkeypatch):
    monkeypatch.setenv('INTERNAL_SERVICE_TOKEN','birthday-test-only-token')
    app=FastAPI();app.include_router(internal_router)
    async def session():yield email_scene['db']
    app.dependency_overrides[get_db_session]=session
    from httpx import AsyncClient,ASGITransport
    async with AsyncClient(transport=ASGITransport(app=app),base_url='http://test') as client:
        assert (await client.get('/internal/birthdays/candidates?on=2026-10-23')).status_code==403
        assert (await client.get('/internal/birthdays/candidates?on=invalid',headers={'X-Internal-Token':'birthday-test-only-token'})).status_code==422
