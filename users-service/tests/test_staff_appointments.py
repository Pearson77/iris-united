import pytest
from src.db.models import StaffAppointment, DEPARTMENT_HEAD_ROLE, EMPLOYEE_ROLE
from src.api.routers.internal import event_department_people, DepartmentPeopleIn
from src.services.policy import load_context
from src.services.staff_appointments import appointment_refs
from tests.test_directory_access import _seed, _person


@pytest.mark.asyncio
async def test_hr_appointment_does_not_expand_access_or_vr_assignments(db_session):
    left, right = await _seed(db_session)
    head = await _person(db_session, 'Иванов Иван Иванович', DEPARTMENT_HEAD_ROLE, left.id)
    before = await load_context(db_session, head.id)
    db_session.add(StaffAppointment(profile_id=head.id, subdivision_id=right.id,
        position='Доцент', source_sha256='a'*64, source_rows=[10]))
    await db_session.commit()
    after = await load_context(db_session, head.id)
    assert after.permissions == before.permissions and after.subdivision_ids == before.subdivision_ids
    people = await event_department_people(DepartmentPeopleIn(subdivision_ids=[right.id]), db_session)
    assert people['items'][0]['head'] is None
    assert people['items'][0]['education_responsible'] is None
    assert (await appointment_refs(db_session, [head.id]))[head.id][0]['position'] == 'Доцент'


@pytest.mark.asyncio
async def test_department_head_uses_local_hr_position(db_session):
    left, right = await _seed(db_session)
    head = await _person(db_session, 'Иванова Анна Петровна', EMPLOYEE_ROLE, left.id)
    right.head_profile_id = head.id
    db_session.add(StaffAppointment(profile_id=head.id, subdivision_id=right.id,
        position='И. о. заведующего кафедрой', source_sha256='b'*64, source_rows=[]))
    await db_session.commit()
    result = await event_department_people(DepartmentPeopleIn(subdivision_ids=[right.id]), db_session)
    assert result['items'][0]['head']['profile_id'] == head.id
    assert result['items'][0]['signature_role'] == 'и. о. зав. кафедрой'
