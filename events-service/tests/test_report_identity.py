"""Reports use directory identity, retaining unsolved memo rows verbatim."""
from base64 import b64decode
from io import BytesIO

from openpyxl import load_workbook
import pytest

from src.config import get_settings
from tests.conftest import DIRECTOR,HEAD
from tests.test_reports import seeded_event

RAW_GUEST=('Гость Гостевой Гостевич','ГРУППА-ИЗ-ЗАПИСКИ')
CANONICAL=[('Иванов Иван Алексеевич','РИБО-04-24'),('Петрова Анна Александровна','РИБО-02-25')]


def identity_fixture(client,users,monkeypatch):
    # Report correctness must not depend on the optional card-refresh flag.
    monkeypatch.setattr(get_settings(),'reconcile_on_read',False)
    event_id=seeded_event(client,users,rows=[
        [1,'Иванов Иван Иванович','ИКБО-01-24'],
        [2,'Петрова Анна Сергеевна','ИКБО-04-24'],
        [3,*RAW_GUEST],
    ])
    participants=client.get(f'/events/{event_id}/participants',headers=HEAD).json()['items']
    manual=next(p for p in participants if p['profile_id']==1002)
    response=client.put(f"/events/{event_id}/participants/{manual['id']}",headers=HEAD,
        json={'profile_id':1002,'full_name':'Петрова А. С. (ошибка в записке)','study_group_title':'НЕВЕРНАЯ-ГРУППА'})
    assert response.status_code==200,response.text
    assert client.post(f'/events/{event_id}/review',json={'accepted':True},headers=DIRECTOR).status_code==200
    # Simulate subsequent corrections in the single authoritative directory.
    users.add_student(1001,*CANONICAL[0],group_id=201)
    users.add_student(1002,*CANONICAL[1],group_id=202)
    return event_id


def sheet(response):
    assert response.status_code==200,response.text
    return load_workbook(BytesIO(b64decode(response.json()['content_base64']))).active


def test_monthly_uses_directory_for_auto_and_manual_and_keeps_unknown(client,users,monkeypatch):
    event_id=identity_fixture(client,users,monkeypatch)
    result=client.post('/reports/monthly-export?year=2026&month=9',headers=DIRECTOR)
    exported=sheet(result)
    assert result.json()['participant_rows']==3
    assert [(exported.cell(r,4).value,exported.cell(r,5).value) for r in range(3,6)]==[*CANONICAL,RAW_GUEST]
    # Generating a report must not replace the stored source snapshot.
    stored=client.get(f'/events/{event_id}/participants',headers=HEAD).json()['items']
    assert next(p for p in stored if p['profile_id']==1002)['full_name']=='Петрова А. С. (ошибка в записке)'


@pytest.mark.parametrize('report',['participation','students','participants'])
def test_other_student_exports_use_the_same_directory_identity(client,users,monkeypatch,report):
    event_id=identity_fixture(client,users,monkeypatch)
    url=f'/events/{event_id}/participants/export' if report=='participants' else f'/exports/{report}?academic_year=2026/2027'
    exported=sheet(client.post(url,headers=DIRECTOR))
    start=2 if report=='participants' else 1
    actual={(exported.cell(r,start).value,exported.cell(r,start+1).value) for r in range(2,exported.max_row+1)}
    assert actual==set(CANONICAL if report=='students' else [*CANONICAL,RAW_GUEST])


@pytest.mark.parametrize('report',['participation','students'])
def test_visible_reports_agree_with_excel(client,users,monkeypatch,report):
    identity_fixture(client,users,monkeypatch)
    response=client.get(f'/reports/{report}?academic_year=2026/2027',headers=DIRECTOR)
    assert response.status_code==200,response.text
    actual={(p['full_name'],p['study_group_title']) for p in response.json()['items']}
    assert actual==set(CANONICAL if report=='students' else [*CANONICAL,RAW_GUEST])


@pytest.mark.parametrize('report',['monthly','participation','participants'])
def test_unavailable_directory_does_not_silently_export_wrong_groups(client,users,monkeypatch,report):
    event_id=identity_fixture(client,users,monkeypatch)
    users.fail=True
    url={'monthly':'/reports/monthly-export?year=2026&month=9','participation':'/exports/participation',
         'participants':f'/events/{event_id}/participants/export'}[report]
    response=client.post(url,headers=DIRECTOR)
    assert response.status_code==503,response.text


def test_empty_directory_group_is_not_replaced_with_wrong_memo_group(client,users,monkeypatch):
    identity_fixture(client,users,monkeypatch)
    users.add_student(1002,CANONICAL[1][0],'',group_id=None)
    exported=sheet(client.post('/reports/monthly-export?year=2026&month=9',headers=DIRECTOR))
    assert exported['D4'].value==CANONICAL[1][0]
    assert exported['E4'].value is None


def test_ambiguous_candidate_does_not_replace_memo_text(client,users,monkeypatch):
    identity_fixture(client,users,monkeypatch)
    async def ambiguous(rows):
        return [{'row_number':r['row_number'],'match_status':'ambiguous','full_name':'Чужое ФИО',
                 'study_group_title':'ЧУЖАЯ-ГРУППА','candidates':[{'profile_id':999}]} for r in rows]
    monkeypatch.setattr(users,'match_participants',ambiguous)
    exported=sheet(client.post('/reports/monthly-export?year=2026&month=9',headers=DIRECTOR))
    assert (exported['D5'].value,exported['E5'].value)==RAW_GUEST


def test_deleted_manual_profile_keeps_source_text_and_is_not_a_unique_student(client,users,monkeypatch):
    identity_fixture(client,users,monkeypatch)
    users.profiles={key:p for key,p in users.profiles.items() if p['profile_id']!=1002}
    exported=sheet(client.post('/reports/monthly-export?year=2026&month=9',headers=DIRECTOR))
    assert (exported['D4'].value,exported['E4'].value)==('Петрова А. С. (ошибка в записке)','НЕВЕРНАЯ-ГРУППА')
    students=client.get('/reports/students?academic_year=2026/2027',headers=DIRECTOR)
    assert students.status_code==200,students.text
    assert students.json()['total']==1
    assert students.json()['unresolved_rows']==2
