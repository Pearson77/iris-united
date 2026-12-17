"""Independent CAT business invariants, including legacy API and upstream gaps."""
from copy import deepcopy
from datetime import date
from io import BytesIO
from types import SimpleNamespace as Obj
from zipfile import ZipFile
import xml.etree.ElementTree as ET
import pytest

from src.main import app
from src.services.cat_responsibility import apply_cat_responsibility, template_departments, CatDirectoryUnavailable
from src.services.users_client import UsersServiceError
from tests.conftest import DIRECTOR


HEAD = {'profile_id': 271, 'full_name': 'Крылов Владимир Валерьевич', 'position': 'Заведующий кафедрой'}
BEST = {'profile_id': 190, 'full_name': 'Беликова Мариана Станиславовна', 'position': 'Старший преподаватель'}
PREVIOUS = {'profile_id': 234, 'full_name': 'Орлова Анастасия Владимировна', 'position': 'Старший преподаватель'}


def department(**values):
    return {'subdivision_id': 1, 'name': 'Кафедра цифровых и аддитивных технологий', 'short_name': 'ЦАТ',
        'head': dict(HEAD), 'education_responsible': dict(HEAD), 'accompanying': dict(BEST),
        'signatory': dict(HEAD), 'event_responsible': dict(BEST),
        'organizer_candidates': [dict(BEST), dict(PREVIOUS)], **values}


def event(responsible=HEAD, education=271, accompanying=271, primary=1):
    return Obj(responsible_profile_id=responsible['profile_id'] if responsible else None,
        responsible_name=responsible['full_name'] if responsible else '', subdivision_id=primary,
        subdivision_name='Кафедра цифровых и аддитивных технологий', subdivision_short_name='ЦАТ',
        subdivisions=[Obj(subdivision_id=1, education_profile_id=education, accompanying_profile_id=accompanying,
            name='Кафедра цифровых и аддитивных технологий', short_name='ЦАТ')])


def test_head_replaced_for_organizing_and_accompanying_but_stays_head_signatory():
    e, d = event(), department()
    before = deepcopy(d)
    assert apply_cat_responsibility(e, [d])
    assert e.responsible_profile_id == 190
    assert (e.subdivisions[0].education_profile_id, e.subdivisions[0].accompanying_profile_id) == (190, 190)
    assert d == before
    generated = template_departments(e, [d])[0]
    assert generated['accompanying']['profile_id'] == 190
    assert generated['head']['profile_id'] == generated['signatory']['profile_id'] == 271


@pytest.mark.parametrize('origin', ['responsible', 'row_accompanying', 'row_education'])
def test_previous_nonhead_for_same_event_has_priority(origin):
    e = event(PREVIOUS if origin == 'responsible' else HEAD,
        234 if origin == 'row_education' else 271,
        234 if origin == 'row_accompanying' else 271)
    apply_cat_responsibility(e, [department()])
    assert e.responsible_profile_id == 234
    assert template_departments(e, [department()])[0]['accompanying']['profile_id'] == 234


def test_inactive_or_outsider_previous_not_eligible_for_generated_template():
    e = event({'profile_id': 999, 'full_name': 'Чужой Иван Иванович'})
    assert template_departments(e, [department()])[0]['accompanying']['profile_id'] == 190


def test_no_nonhead_eligible_fails_instead_of_assigning_head():
    d = department(organizer_candidates=[dict(HEAD)], event_responsible=dict(HEAD), accompanying=dict(HEAD))
    with pytest.raises(ValueError):
        apply_cat_responsibility(event(), [d])


def test_noncat_preserves_all_values():
    e = event()
    d = department(name='Кафедра наноэлектроники', short_name='НЭ')
    e.subdivision_name = e.subdivisions[0].name = d['name']
    e.subdivision_short_name = e.subdivisions[0].short_name = 'НЭ'
    before = deepcopy(e.__dict__)
    assert not apply_cat_responsibility(e, [d])
    assert e.__dict__ == before
    assert template_departments(e, [d]) == [d]


def test_multidepartment_does_not_reassign_other_primary_to_cat_fallback():
    other = {'profile_id': 999, 'full_name': 'Петров Иван Иванович'}
    e = event(other, primary=2)
    e.subdivision_name, e.subdivision_short_name = 'Кафедра информационных систем', 'ИС'
    apply_cat_responsibility(e, [department()])
    assert e.responsible_profile_id == 999
    assert e.subdivisions[0].accompanying_profile_id == 190


def test_cat_real_word_organization_and_control_are_different_people():
    from src.services.event_templates import generate_example, NS, text
    e = event()
    e.title = 'Экскурсия в НИИСИ РАН'
    e.planned_from = date(2026, 10, 26)
    e.venue, e.industrial_partner = 'НИИСИ РАН', ''
    e.latest_documents = {}
    departments = template_departments(e, [department()])
    outputs = {}
    for kind in ['directive', 'memo']:
        with ZipFile(BytesIO(generate_example(kind, e, departments))) as package:
            root = ET.fromstring(package.read('word/document.xml'))
            outputs[kind] = [text(p) for p in root.findall('.//w:p', NS)]
    p2 = next(p for p in outputs['directive'] if p.startswith('2.'))
    p3 = next(p for p in outputs['directive'] if p.startswith('3.'))
    assert 'Беликову Мариану Станиславовну' in p2
    assert 'Зуев' not in p2
    assert 'заведующего кафедрой цифровых и аддитивных технологий Зуева Владимира Валерьевича' in p3
    assert 'Беликов' not in p3
    assert 'Зуев В. В.' in outputs['memo']
    assert 'зав. кафедрой ЦАТ' in outputs['memo']
    assert 'Беликова Мариана Станиславовна' in outputs['memo']
    assert any('сопровождающая' in p for p in outputs['memo'])


def body(**overrides):
    return {'title': 'Экскурсия в НИИСИ РАН', 'subdivision_id': 1,
        'subdivision_name': 'Кафедра цифровых и аддитивных технологий',
        'responsible_profile_id': 271, 'responsible_name': HEAD['full_name'], **overrides}


def configure(users, payload=None, error=False):
    async def lookup(units):
        if error:
            raise UsersServiceError('isolated upstream outage')
        return payload if payload is not None else {'items': [department()]}
    users.department_people = lookup


@pytest.mark.parametrize('overrides', [{}, {'subdivision_name': ''}, {'subdivision_name': '', 'subdivision_ids': [1]},
    {'start_date': '2026-10-26', 'responsible_name': ''}])
def test_all_creation_shapes_reject_head_and_choose_confirmed_curator(client, users, overrides):
    configure(users)
    response = client.post('/events', json=body(**overrides), headers=DIRECTOR)
    assert response.status_code == 201, response.text
    assert response.json()['responsible_profile_id'] == 190


@pytest.mark.parametrize('payload', [{'items': []}, {'items': [{'subdivision_id': 2, 'name': 'Другая кафедра', 'short_name': 'ИС'}]}])
def test_missing_cat_in_upstream_data_cannot_persist_known_head(client, users, payload):
    configure(users, payload)
    response = client.post('/events', json=body(), headers=DIRECTOR)
    assert response.status_code == 503, response.text
    assert client.get('/events', headers=DIRECTOR).json()['total'] == 0


def test_cat_check_upstream_outage_is_503_and_rolls_back(client, users):
    configure(users, error=True)
    response = client.post('/events', json=body(), headers=DIRECTOR)
    assert response.status_code == 503, response.text
    assert client.get('/events', headers=DIRECTOR).json()['total'] == 0


def test_explicit_previous_nonhead_name_is_resolved_before_choosing_default(client, users):
    configure(users)
    users.add_employee(234, PREVIOUS['full_name'])
    response = client.post('/events', json=body(responsible_profile_id=None,
        responsible_name=PREVIOUS['full_name']), headers=DIRECTOR)
    assert response.status_code == 201, response.text
    assert response.json()['responsible_profile_id'] == 234
    assert response.json()['responsible_name'] == PREVIOUS['full_name']


def test_explicit_nonhead_id_without_name_is_preserved_and_named(client, users):
    configure(users)
    response = client.post('/events', json=body(responsible_profile_id=234,
        responsible_name='', start_date='2026-10-26'), headers=DIRECTOR)
    assert response.status_code == 201, response.text
    assert response.json()['responsible_profile_id'] == 234
    assert response.json()['responsible_name'] == PREVIOUS['full_name']


@pytest.mark.parametrize('pid', [999, 500])
def test_primary_cat_ineligible_id_is_rejected_without_persisting(client, users, pid):
    configure(users)
    response = client.post('/events', json=body(responsible_profile_id=pid,
        responsible_name='Неподтверждённый Иван Иванович'), headers=DIRECTOR)
    assert response.status_code == 422, response.text
    assert client.get('/events', headers=DIRECTOR).json()['total'] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize('departments', [[], [department(subdivision_id=2)]])
async def test_template_generation_missing_exact_cat_data_never_uploads_or_changes_metadata(departments):
    from src.services.event_templates import ensure_event_templates
    e = event()
    e.templates_json, e.latest_documents = '{}', {}
    class Users:
        async def department_people(self, units):
            return {'items': departments}
    class Files:
        calls = []
        async def upload(self, **kwargs):
            self.calls.append(kwargs)
            return {'id': 77}
    files = Files()
    with pytest.raises(CatDirectoryUnavailable):
        await ensure_event_templates(e, files, Users())
    assert files.calls == []
    assert e.templates_json == '{}'


def test_no_template_can_silently_fall_back_to_head_or_blank_accompanying():
    d = department(event_responsible=None, accompanying=None, organizer_candidates=[])
    with pytest.raises(ValueError):
        template_departments(event(), [d])


def test_prepare_without_nonhead_organizer_returns_actionable_422_without_word_upload(client, users, files, monkeypatch):
    from src.config import get_settings
    configure(users)
    created = client.post('/events', json=body(), headers=DIRECTOR)
    assert created.status_code == 201, created.text
    configure(users, {'items': [department(event_responsible=None, accompanying=None, organizer_candidates=[])]})
    monkeypatch.setattr(get_settings(), 'cloud_folders_enabled', True)
    response = client.post('/events/' + str(created.json()['id']) + '/templates/prepare', headers=DIRECTOR)
    assert response.status_code == 422, response.text
    assert 'ответственный' in response.json()['detail']
    assert files.files == {}
    persisted = client.get('/events/' + str(created.json()['id']), headers=DIRECTOR).json()
    assert persisted['templates'] == {}


def test_update_department_id_alone_cannot_bypass_cat_check(client, users):
    configure(users)
    created = client.post('/events', json=body(subdivision_id=2, subdivision_name='Кафедра информационных систем'), headers=DIRECTOR)
    assert created.status_code == 201, created.text
    changed = client.put('/events/' + str(created.json()['id']), json={'subdivision_id': 1}, headers=DIRECTOR)
    assert changed.status_code == 200, changed.text
    assert changed.json()['responsible_profile_id'] == 190


def test_absent_users_client_cannot_persist_head_when_cat_known(client, users):
    app.state.users_client = None
    try:
        response = client.post('/events', json=body(), headers=DIRECTOR)
    finally:
        app.state.users_client = users
    # Без users-service прав нет: запрос закрыт ещё до проверки руководителя.
    assert response.status_code == 403, response.text
