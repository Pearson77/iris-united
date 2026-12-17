from sqlalchemy import func,select
from src.main import app
from src.config import get_settings
from src.db.models import Event,EventDocument,EventParticipant,EventIntegrationJob
from tests.conftest import DIRECTOR,HEAD,OFFICE
from tests.test_events_api import make_event

def cancel(client,event_id):
    assert client.post(f'/events/{event_id}/cancel',headers=DIRECTOR,json={'reason':'Тест'}).status_code==200

def test_delete_requires_cancelled_status_and_plan_permission(client,files):
    event_id=make_event(client).json()['id']
    assert client.delete(f'/events/{event_id}',headers=DIRECTOR).status_code==409
    cancel(client,event_id)
    for actor in (HEAD,OFFICE):
        assert client.delete(f'/events/{event_id}',headers=actor).status_code==403
    assert client.post(f'/events/{event_id}/restore',headers=DIRECTOR).status_code==200
    assert client.delete(f'/events/{event_id}',headers=DIRECTOR).status_code==409
    assert not files.deleted_event_assets

def test_delete_cleans_cloud_documents_participants_and_jobs(client,files,monkeypatch):
    monkeypatch.setattr(get_settings(),'cloud_folders_enabled',True)
    event_id=make_event(client,title='Удаляемое событие',planned_from='2026-11-01',planned_to='2026-11-30').json()['id']
    upload=client.post(f'/events/{event_id}/documents',headers=HEAD,data={'kind':'other'},files={'file':('test.txt',b'test','text/plain')})
    assert upload.status_code==201,upload.text
    assert client.post(f'/events/{event_id}/participants',headers=HEAD,json={'full_name':'Участник Тестовый','group_title':'Группа'}).status_code==201
    cancel(client,event_id)
    assert client.delete(f'/events/{event_id}',headers=DIRECTOR).status_code==204
    assert files.deleted_event_assets==[('ЦАТ/2611 Удаляемое событие',[1])]
    assert client.get(f'/events/{event_id}',headers=DIRECTOR).status_code==404
    assert client.get('/events',headers=DIRECTOR).json()['total']==0
    assert not files.files
    async def check():
        async with app.state.database.session(readonly=True) as session:
            for model in (Event,EventDocument,EventParticipant,EventIntegrationJob):
                assert await session.scalar(select(func.count()).select_from(model))==0
    client.portal.call(check)

def test_cloud_failure_keeps_cancelled_event_for_retry(client,files,monkeypatch):
    monkeypatch.setattr(get_settings(),'cloud_folders_enabled',True)
    event_id=make_event(client).json()['id'];cancel(client,event_id)
    files.fail=True
    response=client.delete(f'/events/{event_id}',headers=DIRECTOR)
    assert response.status_code==502 and 'Мероприятие сохранено' in response.json()['detail']
    assert client.get(f'/events/{event_id}',headers=DIRECTOR).json()['status']=='cancelled'
    files.fail=False
    assert client.delete(f'/events/{event_id}',headers=DIRECTOR).status_code==204

def test_shared_directory_is_not_deleted(client,files):
    first=make_event(client).json()['id'];second=make_event(client,title='Другое').json()['id']
    async def share():
        async with app.state.database.session() as session:
            for event_id in (first,second):
                event=await session.get(Event,event_id);event.cloud_folder_path='ЦАТ/2611 Общая'
    client.portal.call(share);cancel(client,first)
    assert client.delete(f'/events/{first}',headers=DIRECTOR).status_code==409
    assert not files.deleted_event_assets
