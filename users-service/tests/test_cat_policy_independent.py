"""Independent directory policy: real head/VR retained, CAT organizer separate."""
import pytest
from tests.test_staff_selection_independent import person, groups, lookup
from tests.test_directory_access import _seed


@pytest.mark.asyncio
async def test_cat_curator_default_and_head_vr_are_distinct_without_hr_mutation(db_session):
    cat, other = await _seed(db_session)
    cat.short_name = 'ЦАТ'
    head = await person(db_session, 'Крылов Владимир Валерьевич', cat, ['department_head', 'educational_work_responsible'])
    cat.head_profile_id = head.id
    less = await person(db_session, 'Петрова Анна Петровна', cat, ['teacher', 'curator'])
    most = await person(db_session, 'Сидорова Мария Ивановна', cat, ['teacher', 'curator'])
    await groups(db_session, less, cat, 1)
    await groups(db_session, most, cat, 3)
    result = (await lookup(db_session, cat))[0]
    assert result['head']['profile_id'] == result['education_responsible']['profile_id'] == head.id
    assert result['signatory']['profile_id'] == head.id
    assert result['event_responsible']['profile_id'] == result['accompanying']['profile_id'] == most.id
    assert head.id not in {p['profile_id'] for p in result['organizer_candidates']}
    assert cat.head_profile_id == head.id
    assert 'educational_work_responsible' in head.role_codes


@pytest.mark.asyncio
async def test_cat_without_nonhead_curator_never_assigns_random_employee(db_session):
    cat, other = await _seed(db_session)
    cat.short_name = 'ЦАТ'
    head = await person(db_session, 'Иванов Иван Иванович', cat, ['department_head', 'educational_work_responsible'])
    cat.head_profile_id = head.id
    await person(db_session, 'Случайный Пётр Петрович', cat, ['teacher'])
    result = (await lookup(db_session, cat))[0]
    assert result['event_responsible'] is None
    assert result['accompanying'] is None


@pytest.mark.asyncio
async def test_cat_inactive_or_other_department_curator_never_becomes_default(db_session):
    cat, other = await _seed(db_session)
    cat.short_name = 'ЦАТ'
    head = await person(db_session, 'Иванов Иван Иванович', cat, ['department_head', 'educational_work_responsible'])
    cat.head_profile_id = head.id
    inactive = await person(db_session, 'Неактивная Анна Петровна', cat, ['teacher', 'curator'], active=False)
    foreign = await person(db_session, 'Чужой Пётр Иванович', other, ['teacher', 'curator'])
    await groups(db_session, inactive, cat, 4)
    await groups(db_session, foreign, other, 5)
    result = (await lookup(db_session, cat))[0]
    assert result['event_responsible'] is None
    assert result['organizer_candidates'] == []


@pytest.mark.asyncio
async def test_other_department_keeps_existing_contract_without_cat_extra(db_session):
    unit, other = await _seed(db_session)
    head = await person(db_session, 'Иванов Иван Иванович', unit, ['department_head', 'educational_work_responsible'])
    unit.head_profile_id = head.id
    staff = await person(db_session, 'Петров Пётр Петрович', unit, ['teacher'])
    result = (await lookup(db_session, unit))[0]
    assert 'event_responsible' not in result
    assert 'organizer_candidates' not in result
    assert result['education_responsible']['profile_id'] == head.id
    assert result['accompanying']['profile_id'] == staff.id


@pytest.mark.asyncio
async def test_cat_second_nonhead_vr_is_preferred_even_when_head_has_first_vr_role(db_session):
    cat, other = await _seed(db_session)
    cat.short_name = 'ЦАТ'
    head = await person(db_session, 'Иванов Иван Иванович', cat, ['department_head', 'educational_work_responsible'])
    cat.head_profile_id = head.id
    vr = await person(db_session, 'Петрова Анна Петровна', cat, ['teacher', 'educational_work_responsible'])
    curator = await person(db_session, 'Сидорова Мария Ивановна', cat, ['teacher', 'curator'])
    await groups(db_session, curator, cat, 4)
    result = (await lookup(db_session, cat))[0]
    assert result['education_responsible']['profile_id'] == head.id
    assert result['head']['profile_id'] == result['signatory']['profile_id'] == head.id
    assert result['event_responsible']['profile_id'] == vr.id


@pytest.mark.asyncio
async def test_cat_curator_default_counts_only_groups_of_cat_not_foreign_department(db_session):
    cat, other = await _seed(db_session)
    cat.short_name = 'ЦАТ'
    head = await person(db_session, 'Иванов Иван Иванович', cat, ['department_head', 'educational_work_responsible'])
    cat.head_profile_id = head.id
    foreign_groups = await person(db_session, 'Петрова Анна Петровна', cat, ['teacher', 'curator'])
    local_groups = await person(db_session, 'Сидорова Мария Ивановна', cat, ['teacher', 'curator'])
    await groups(db_session, foreign_groups, other, 5)
    await groups(db_session, local_groups, cat, 2)
    result = (await lookup(db_session, cat))[0]
    assert result['event_responsible']['profile_id'] == local_groups.id
