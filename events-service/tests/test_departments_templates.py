from datetime import date
from io import BytesIO
from types import SimpleNamespace as Obj
from zipfile import ZipFile
import xml.etree.ElementTree as ET
import pytest
from tests.conftest import HEAD, OTHER_HEAD, DIRECTOR
from src.services.event_templates import generate_example, ASSETS, NS, ensure_event_templates


def test_create_compact_event_derives_year_and_both_planned_dates(client, users):
    response = client.post('/events', headers=DIRECTOR, json={
        'title': 'Новый семинар', 'subdivision_ids': [1, 2], 'start_date': '2027-02-08', 'venue': 'Москва'})
    assert response.status_code == 201, response.text
    event = response.json()
    assert event['academic_year'] == '2026/2027'
    assert event['planned_from'] == event['planned_to'] == '2027-02-08'
    assert event['held_on'] is None and event['status'] == 'planned'
    assert event['direction'] == 'educational' and event['level'] == 'university'
    assert {d['id'] for d in event['subdivisions']} == {1, 2}
    assert client.get(f"/events/{event['id']}", headers=OTHER_HEAD).status_code == 200
    assert client.get('/events?subdivision_id=2', headers=DIRECTOR).json()['total'] == 1


def test_cannot_add_foreign_department_with_unit_permissions(client):
    response = client.post('/events', headers=HEAD, json={'title': 'Попытка', 'subdivision_ids': [1,2], 'start_date': '2026-11-01'})
    assert response.status_code == 403
    assert client.get('/events', headers=DIRECTOR).json()['total'] == 0


def test_create_options_default_is_account_department(client):
    assert client.get('/events/create-options', headers=HEAD).json()['default_subdivision_ids'] == [1]


@pytest.mark.parametrize('kind', ['directive', 'memo'])
def test_template_keeps_package_furniture_and_removes_example_people(kind):
    event = Obj(title='Проверка <безопасности> & данных', planned_from=date(2027,3,5), venue='Адрес 1', industrial_partner='Партнёр', subdivision_name='Кафедра')
    data = generate_example(kind, event, [])
    with ZipFile(BytesIO(data)) as result, ZipFile(ASSETS / f'{kind}-example.docx') as original:
        assert set(result.namelist()) == set(original.namelist())
        for name in result.namelist():
            if name != 'word/document.xml':
                assert result.read(name) == original.read(name)
        xml = ET.fromstring(result.read('word/document.xml'))
        text = ''.join(xml.itertext())
        from src.services.russian_text import event_title
        assert event_title(event.title, 'loct') in text and event.venue in text and 'Партнёр' in text
        assert 'Морозова' not in text and '20 октября 2026' not in text
        if kind == 'memo':
            assert '№ __/___' not in text and 'во исполнение Вашего распоряжения' in text
            rows = xml.findall('.//w:tbl', NS)[-1].findall('w:tr', NS)
            assert len(rows) == 17  # header, 15 blank students, accompanying staff


@pytest.mark.asyncio
async def test_retry_preserves_first_uploaded_example():
    event = Obj(id=3,title='Пример',planned_from=date(2026,11,1),venue='Адрес',industrial_partner='',subdivision_name='Кафедра',subdivision_id=1,subdivisions=[],templates_json='{}',cloud_folder_path='events/3',created_by_profile_id=10)
    class Files:
        def __init__(self): self.calls=[];self.fail=True
        async def upload(self, **kwargs):
            self.calls.append(kwargs['filename'])
            if 'записки' in kwargs['filename'] and self.fail: raise RuntimeError('temporary outage')
            return {'id': len(self.calls), 'external_url':'https://cloud.test/example'}
    files=Files()
    with pytest.raises(RuntimeError): await ensure_event_templates(event,files,None)
    files.fail=False
    await ensure_event_templates(event,files,None)
    assert files.calls.count('Проект_распоряжения.docx') == 1
    assert len(files.calls) == 3
