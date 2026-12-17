from base64 import b64decode
from datetime import date
from io import BytesIO

from openpyxl import load_workbook
import pytest

from src.db.models import Event, EventDocument, EventParticipant
from src.services.cloud_folder import folder_for
from src.services.monthly_report import build_monthly
from tests.conftest import DIRECTOR, HEAD, OFFICE
from tests.test_events_api import make_event
from tests.test_reports import seeded_event


def test_sorting_happens_before_pagination(client):
    for title in ('Ярмарка','Беседа','Альфа'):
        assert make_event(client,title=title).status_code==201
    for direction,expected in [('asc',['Альфа','Беседа','Ярмарка']),('desc',['Ярмарка','Беседа','Альфа'])]:
        got=[]
        for offset in range(3):
            response=client.get('/events',params={'sort':'title','sort_dir':direction,'limit':1,'offset':offset},headers=DIRECTOR)
            assert response.status_code==200,response.text
            got.append(response.json()['items'][0]['title'])
        assert got==expected
    assert client.get('/events?sort=unknown',headers=DIRECTOR).status_code==422


def test_all_seven_sort_keys_support_both_directions(client):
    make_event(client,title='А')
    make_event(client,title='Я')
    for key in ('title','subdivision_name','responsible_name','when','status','artifacts','participants'):
        for direction in ('asc','desc'):
            response=client.get('/events',params={'sort':key,'sort_dir':direction},headers=DIRECTOR)
            assert response.status_code==200,response.text
            assert response.json()['total']==2


def test_default_priority_includes_documents_before_earlier_empty_plan(client):
    empty=make_event(client,title='Пустое',planned_from='2026-01-01',planned_to='2026-01-02').json()['id']
    withdoc=make_event(client,title='С документом',planned_from='2027-01-01',planned_to='2027-01-02').json()['id']
    uploaded=client.post(f'/events/{withdoc}/documents',headers=HEAD,data={'kind':'other'},files={'file':('test.txt',b'document','text/plain')})
    assert uploaded.status_code==201,uploaded.text
    got=client.get('/events',headers=DIRECTOR).json()['items']
    assert [e['id'] for e in got]==[withdoc,empty]


def test_document_sort_uses_latest_order_version(client):
    from tests.test_documents import upload, confirm_order
    replaced=make_event(client,title='Повторное распоряжение').json()['id']
    memo=make_event(client,title='Есть записка').json()['id']
    first=upload(client,replaced,'order').json()['document_id']
    assert confirm_order(client,replaced,first).status_code==200
    assert upload(client,replaced,'order').status_code==201
    assert upload(client,memo,'memo').status_code==201
    got=client.get('/events?sort=artifacts&sort_dir=desc',headers=DIRECTOR).json()['items']
    assert [e['id'] for e in got]==[memo,replaced]


@pytest.mark.parametrize('begin,end,prefix',[(date(2026,11,1),None,'2611'),(None,date(2027,2,1),'2702'),(date(2026,11,1),date(2027,3,31),'2703')])
def test_folder_period_and_clean_russian_name(begin,end,prefix):
    event=Event(id=1,title='Экскурсия: «в Эльбрус»; тест?',subdivision_short_name='НЭ',planned_from=begin,planned_to=end)
    assert folder_for(event)==f'НЭ/{prefix} Экскурсия в Эльбрус тест'


def test_monthly_report_keeps_unresolved_people_and_protects_excel_formulas():
    event=Event(id=1,title='Экскурсия',held_on=date(2026,9,30),venue='РТУ МИРЭА',cloud_folder_url='https://cloud.example/s/event',news_url='https://example/news')
    event.participants=[EventParticipant(id=1,row_number=1,full_name='=1+1',study_group_title='РИБО-01-24',match_status='not_found')]
    event.documents=[EventDocument(id=1,kind='order',doc_number='64/1',doc_date=date(2026,9,1),doc_title='Об организации экскурсии')]
    content,count=build_monthly([event]);s=load_workbook(BytesIO(content)).active
    assert count==1
    assert s['D3'].value=='=1+1' and s['D3'].data_type=='s'
    assert s['I3'].value=='Об организации экскурсии'
    assert s['J3'].hyperlink.target==event.cloud_folder_url
    assert s['C3'].value.date()==date(2026,9,30)


def test_monthly_endpoint_only_accepted_in_selected_month(client,users):
    accepted=seeded_event(client,users,title='Принято в сентябре')
    assert client.post(f'/events/{accepted}/review',json={'accepted':True},headers=DIRECTOR).status_code==200
    seeded_event(client,users,title='Не принято')
    result=client.post('/reports/monthly-export?year=2026&month=9',headers=DIRECTOR)
    assert result.status_code==200,result.text
    data=result.json(); assert data['events_count']==1 and data['participant_rows']==2
    assert load_workbook(BytesIO(b64decode(data['content_base64']))).active.max_column==11
    assert client.post('/reports/monthly-export?year=2026&month=13',headers=DIRECTOR).status_code==422
    assert client.post('/reports/monthly-export?year=2026&month=9',headers=HEAD).status_code==403


def test_reloading_event_recomputes_ambiguous_candidates(client,users,monkeypatch):
    from src.config import get_settings
    event_id=make_event(client).json()['id']
    assert client.post(f'/events/{event_id}/participants',headers=HEAD,
        json={'full_name':'Иванов И. И.','group_title':'Ошибка группы'}).status_code==201
    expected={'profile_id':42,'full_name':'Иванов Иван Иванович','study_group_id':1,'study_group_title':'ИКБО-01-24'}
    async def ambiguous(rows):
        return [{'row_number':r['row_number'],'match_status':'ambiguous','candidates':[expected]} for r in rows]
    monkeypatch.setattr(users,'match_participants',ambiguous)
    monkeypatch.setattr(get_settings(),'reconcile_on_read',True)
    for _ in range(2):
        result=client.get(f'/events/{event_id}',headers=DIRECTOR).json()
        assert result['participant_candidates']=={'1':[expected]}
        assert result['participants'][0]['profile_id'] is None
