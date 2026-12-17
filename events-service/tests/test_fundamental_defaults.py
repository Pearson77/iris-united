import pytest
from tests.conftest import DIRECTOR
from src.services.event_defaults import fundamental_department


@pytest.mark.parametrize('name', ['Кафедра физики и технической механики', 'Кафедра высшей математики–3',
    'Кафедра инженерной графики', 'Кафедра электротехнических систем'])
def test_legacy_create_applies_fundamental_default(client, name):
    response = client.post('/events', headers=DIRECTOR, json={'title': 'Проверка', 'subdivision_name': name})
    assert response.status_code == 201, response.text
    assert response.json()['is_fundamental'] is True


@pytest.mark.parametrize('code', ['ФТМ', 'ВМ-3', 'ВМ–3', 'ИГ', 'ЭС'])
def test_catalog_codes(code):
    assert fundamental_department('', code)
    assert not fundamental_department('Кафедра наноэлектроники', 'НЭ')
