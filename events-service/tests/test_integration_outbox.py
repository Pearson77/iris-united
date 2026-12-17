import json
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import delete, select
from src.config import get_settings
from src.db.models import EventParticipant
from src.main import app
from src.db.models import Event, EventIntegrationJob
from src.services.integration_jobs import IntegrationWorker, queue_integration
from tests.test_events_api import make_event
from tests.conftest import HEAD, DIRECTOR


@pytest.mark.parametrize('last_step',['requisites','memo_participants'])
def test_confirming_last_material_queues_ready_once(client,users,monkeypatch,last_step):
    from tests.test_reports import seeded_event
    from tests.test_documents import upload, confirm_order
    event_id=seeded_event(client,users)
    if last_step=='requisites':
        document_id=upload(client,event_id,'order').json()['document_id']
        action=lambda: confirm_order(client,event_id,document_id)
    else:
        async def clear_participants():
            async with app.state.database.session() as session:
                await session.execute(delete(EventParticipant).where(EventParticipant.event_id==event_id))
        client.portal.call(clear_participants)
        event=client.get(f'/events/{event_id}',headers=DIRECTOR).json()
        document_id=next(d['id'] for d in event['documents'] if d['kind']=='memo')
        action=lambda: client.post(f'/events/{event_id}/documents/{document_id}/participants',headers=HEAD,
            json={'rows':[{'full_name':'Иванов Иван Иванович','group_title':'ИКБО-01-24'}]})
    monkeypatch.setattr(get_settings(),'notify_profile_id',185)
    assert action().status_code==200
    assert action().status_code==200
    async def check():
        async with app.state.database.session(readonly=True) as session:
            jobs=list((await session.scalars(select(EventIntegrationJob).where(EventIntegrationJob.event_id==event_id))).all())
            assert len(jobs)==1
            assert json.loads(jobs[0].payload_json)['kind']=='ready'
    client.portal.call(check)


@pytest.mark.parametrize('failed_channel',['max','telegram'])
def test_bot_retry_persists_delivery_progress_and_never_repeats_successful_channel(client,files,users,monkeypatch,failed_channel):
    event_id=make_event(client).json()['id']
    async def enqueue():
        async with app.state.database.session() as session:
            event=await session.get(Event,event_id)
            event.subdivision_short_name='ЦАТ'
            queue_integration(session,event,kind='order',actor='Образцов А.А.',filename='Распоряжение.pdf')
    client.portal.call(enqueue)
    calls=[]
    def handle(request):
        if request.method=='GET':
            return httpx.Response(200,json={'max_user_id':1,'telegram_user_id':2})
        calls.append(request.url.path)
        if request.url.path.endswith(f'/{failed_channel}/messages') and calls.count(request.url.path)==1:
            return httpx.Response(502)
        return httpx.Response(200,json={'responses':[{'id':'delivered'}]})
    real=httpx.AsyncClient
    monkeypatch.setattr('src.services.integration_jobs.httpx.AsyncClient',lambda **kwargs: real(transport=httpx.MockTransport(handle)))
    settings=SimpleNamespace(cloud_folders_enabled=True,notify_profile_id=185,notify_channels='max,telegram',
        users_service_url='http://users',bot_service_url='http://bot',internal_service_token='test',public_base_url='https://irip24.ru')
    worker=IntegrationWorker(app.state.database,settings,files,users)
    assert client.portal.call(worker.tick)
    async def check_retry():
        async with app.state.database.session() as session:
            job=await session.get(EventIntegrationJob,1)
            assert job.done_at is None and job.attempts==1
            assert json.loads(job.payload_json)['delivered_channels']==['telegram' if failed_channel=='max' else 'max']
            job.next_attempt_at=datetime.now(timezone.utc)-timedelta(seconds=1)
    client.portal.call(check_retry)
    assert client.portal.call(worker.tick)
    async def check_done():
        async with app.state.database.session(readonly=True) as session:
            job=await session.get(EventIntegrationJob,1)
            assert job.done_at is not None
            assert set(json.loads(job.payload_json)['delivered_channels'])=={'max','telegram'}
    client.portal.call(check_done)
    assert calls.count('/internal/max/messages')==(2 if failed_channel=='max' else 1)
    assert calls.count('/internal/telegram/messages')==(2 if failed_channel=='telegram' else 1)


def test_order_submission_notifies_only_max_even_if_cloud_is_temporarily_down(client, files, users, monkeypatch):
    event_id = make_event(client).json()["id"]
    async def enqueue():
        async with app.state.database.session() as session:
            event = await session.get(Event, event_id)
            queue_integration(session, event, kind="order_submission", actor="Ответственный")
    client.portal.call(enqueue)
    calls = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"max_user_id": 1, "telegram_user_id": 2})
        calls.append(request.url.path)
        return httpx.Response(200, json={"responses": [{"id": "sent"}]})
    real = httpx.AsyncClient
    monkeypatch.setattr("src.services.integration_jobs.httpx.AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handle)))
    files.fail = True  # saved submission must not depend on another folder sync
    settings = SimpleNamespace(cloud_folders_enabled=True, notify_profile_id=185, notify_channels="max,telegram",
        users_service_url="http://users", bot_service_url="http://bot", internal_service_token="test", public_base_url="https://irip24.ru")
    worker = IntegrationWorker(app.state.database, settings, files, users)
    assert client.portal.call(worker.tick)
    assert calls == ["/internal/max/messages"]
    assert not client.portal.call(worker.tick)


def test_blocked_memo_does_not_suppress_scan_notification_or_repeat_success(client, files, users, monkeypatch):
    event_id = make_event(client).json()["id"]
    async def enqueue():
        async with app.state.database.session() as session:
            event = await session.get(Event, event_id)
            event.templates_json = json.dumps({"memo": {"version": 2, "file_id": 123}})
            queue_integration(session, event, kind="order", update_memo=True)
    client.portal.call(enqueue)
    calls = []
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"max_user_id": 1, "telegram_user_id": 2})
        calls.append(request.url.path)
        return httpx.Response(200, json={"responses": [{"id": "sent"}]})
    real = httpx.AsyncClient
    monkeypatch.setattr("src.services.integration_jobs.httpx.AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handle)))
    async def blocked(*args):
        raise RuntimeError("Editor locked")
    monkeypatch.setattr("src.services.event_templates.sync_memo_requisites", blocked)
    settings = SimpleNamespace(cloud_folders_enabled=True, notify_profile_id=185, notify_channels="max,telegram",
        users_service_url="http://users", bot_service_url="http://bot", internal_service_token="test", public_base_url="https://irip24.ru")
    worker = IntegrationWorker(app.state.database, settings, files, users)
    assert client.portal.call(worker.tick)
    async def retry():
        async with app.state.database.session() as session:
            job = await session.get(EventIntegrationJob, 1)
            assert job.done_at is None
            assert set(json.loads(job.payload_json)["delivered_channels"]) == {"max", "telegram"}
            job.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    client.portal.call(retry)
    async def available(*args):
        return None
    monkeypatch.setattr("src.services.event_templates.sync_memo_requisites", available)
    assert client.portal.call(worker.tick)
    assert calls.count("/internal/max/messages") == calls.count("/internal/telegram/messages") == 1
