"""Independent new-only policy: preserve historical CAT cards and documents."""
from copy import deepcopy
from datetime import date
import pytest
from src.main import app
from src.services.cat_responsibility import apply_cat_responsibility, template_departments
from src.services.users_client import UsersServiceError
from tests.test_cat_policy_independent import event, department, body, configure, HEAD
from tests.conftest import DIRECTOR


@pytest.mark.parametrize('status,held_on', [('closed', date(2026,9,3)), ('held', date(2026,9,3)),
    ('cancelled', None), ('planned', date(2026,9,3))])
def test_historical_policy_never_changes_data_or_requires_directory(status, held_on):
    e = event()
    e.status, e.held_on = status, held_on
    before = deepcopy(e.__dict__)
    assert not apply_cat_responsibility(e, [])
    assert e.__dict__ == before


def test_upcoming_still_uses_curator190_and_keeps_head_for_control():
    e, d = event(), department()
    e.status, e.held_on = 'planned', None
    assert apply_cat_responsibility(e, [d])
    assert e.responsible_profile_id == 190
    assert e.subdivisions[0].education_profile_id == e.subdivisions[0].accompanying_profile_id == 190
    assert d['head']['profile_id'] == d['signatory']['profile_id'] == 271


def test_historical_template_input_is_preserved_and_detached():
    e, d = event(), department(accompanying=dict(HEAD))
    e.status, e.held_on = 'closed', date(2026,9,3)
    source = deepcopy(d)
    result = template_departments(e, [d])
    assert result == [source]
    assert result is not d
    result[0]['accompanying']['full_name'] = 'Independent copy'
    assert d == source


@pytest.mark.parametrize('status', ['closed', 'held'])
def test_historical_api_keeps_original_responsible_without_directory_lookup(client, users, status):
    from src.db.models import Event, EventDocument, EventParticipant
    configure(users)
    created = client.post('/events', json=body(), headers=DIRECTOR)
    assert created.status_code == 201, created.text
    eid = created.json()['id']
    async def historical():
        async with app.state.database.session() as s:
            e = await s.get(Event, eid)
            e.status, e.held_on = status, date(2026,9,3)
            e.responsible_profile_id, e.responsible_name = 271, HEAD['full_name']
            for row in e.subdivisions:
                row.education_profile_id = row.accompanying_profile_id = None
            if status == 'closed':
                e.documents.extend([EventDocument(kind='order', file_id=61, doc_number='64/467-1', doc_date=date(2026,9,1), requisites_confirmed=True),
                    EventDocument(kind='memo', file_id=62)])
                e.participants.append(EventParticipant(full_name='Проверочный студент', profile_id=999, match_status='manual'))
                e.news_url, e.review_status = 'https://example.test/historical-event', 'pending'
    client.portal.call(historical)
    before = client.get('/events/' + str(eid), headers=DIRECTOR).json()
    calls = []
    async def unavailable(units):
        calls.append(units)
        raise UsersServiceError('historical automatic policy must not consult department_people')
    users.department_people = unavailable
    response = client.put('/events/' + str(eid), json={'responsible_name': HEAD['full_name']}, headers=DIRECTOR)
    assert response.status_code == 200, response.text
    assert response.json()['responsible_profile_id'] == before['responsible_profile_id'] == 271
    # GET enriches participant_candidates while PUT returns the base card.
    # Compare the same read representation to prove persisted data unchanged.
    assert client.get('/events/' + str(eid), headers=DIRECTOR).json() == before
    assert calls == []
