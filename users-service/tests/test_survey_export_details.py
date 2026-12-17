import pytest
from src.api.routers.internal import profile_export_details, ProfileExportDetailsIn, event_department_people, DepartmentPeopleIn
from src.api.serialization import serialize_profile
from src.db.models import DEPARTMENT_HEAD_ROLE, EMPLOYEE_ROLE
from src.repositories.profile_repository import ProfileRepository
from tests.test_directory_access import _seed, _person


@pytest.mark.asyncio
async def test_export_includes_authorized_contacts_and_filters_other_department(db_session):
    left,right=await _seed(db_session)
    head=await _person(db_session,'Заведующий Первый',DEPARTMENT_HEAD_ROLE,left.id)
    own=await _person(db_session,'Сотрудник Первый',EMPLOYEE_ROLE,left.id)
    other=await _person(db_session,'Сотрудник Второй',EMPLOYEE_ROLE,right.id)
    repo=ProfileRepository(db_session)
    await repo.set_contacts(own,[('phone','+79990001122'),('email','own@mirea.ru'),('email','own@example.test')])
    await db_session.commit()
    # Card presentation remains hidden, while explicit permission-checked export works.
    own = await repo.get_by_id(own.id)
    assert serialize_profile(own)['contacts'] == []
    result=await profile_export_details(ProfileExportDetailsIn(actor_id=head.id,profile_ids=[own.id,other.id]),db_session)
    assert [p['id'] for p in result['items']] == [own.id]
    assert {c['value'] for c in result['items'][0]['contacts']} == {'+79990001122','own@mirea.ru','own@example.test'}


@pytest.mark.asyncio
async def test_people_lookup_does_not_invent_missing_responsibles(db_session):
    left,_=await _seed(db_session)
    head=await _person(db_session,'Заведующий Первый',DEPARTMENT_HEAD_ROLE,left.id)
    result=await event_department_people(DepartmentPeopleIn(subdivision_ids=[left.id]),db_session)
    assert result['items'][0]['head']['profile_id'] == head.id
    assert result['items'][0]['education_responsible'] is None
    assert result['items'][0]['accompanying'] is None


@pytest.mark.asyncio
async def test_ne_document_signatory_does_not_change_actual_department_head(db_session):
    left, right = await _seed(db_session)
    left.name = "Кафедра наноэлектроники"
    left.short_name = "НЭ"
    head = await _person(db_session, "Сигов Александр Сергеевич", DEPARTMENT_HEAD_ROLE, left.id)
    deputy = await _person(db_session, "Миронов Алексей Николаевич", "deputy_department_head", left.id)
    ordinary_head = await _person(db_session, "Иванов Иван Иванович", DEPARTMENT_HEAD_ROLE, right.id)
    result = await event_department_people(DepartmentPeopleIn(subdivision_ids=[left.id, right.id]), db_session)
    ne, ordinary = result["items"]
    assert ne["head"]["profile_id"] == head.id
    assert ne["signatory"]["profile_id"] == deputy.id
    assert ne["signature_role"] == "зам. зав. кафедрой" and ne["control_exception"]
    assert ordinary["signatory"]["profile_id"] == ordinary_head.id
    assert ordinary["signature_role"] == "зав. кафедрой" and not ordinary["control_exception"]
    deputy.is_active = False
    await db_session.commit()
    result = await event_department_people(DepartmentPeopleIn(subdivision_ids=[left.id]), db_session)
    assert result["items"][0]["signatory"] is None  # never silently substitute a different deputy
