"""Shared sender lifecycle, with SQLite and fake transports only."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from src.api.authorization import SenderContext
from src.api.routers import broadcasts as routes
from src.db.models import Broadcast, EmailDispatch
from src.repositories.broadcast_recurrence_repository import BroadcastRecurrenceRepository
from src.services.recurrence_service import RecurrenceService
from tests.conftest import make_broadcast_service
from tests.test_email_independent import CombinedUsers, RecordingMessenger, worker_for


class Scheduler:
    configured = True

    async def enqueue(self, broadcast_id, eta=None):
        return f"fake-{broadcast_id}"

    async def revoke(self, task_id):
        pass


def service_for(db):
    users = CombinedUsers(db)
    for pid in (42, 999):
        recipient = users.add_recipient(pid, f"Person {pid}")
        recipient["emails"] = [f"person{pid}@example.test"]
    service = make_broadcast_service(db, RecordingMessenger(), users_client=users, scheduler=Scheduler())
    return service, users


async def create(service, *, actor=999, scheduled=None):
    return await service.create(title="Shared email", content="Hello", scheduled_at=scheduled,
        target_type="person", target_ids=[42], buttons=[], created_by="staff",
        created_by_id=actor, email_enabled=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("permissions,actor,available", [
    ({"broadcasts.create.curated"}, 999, True),
    ({"broadcasts.create.unit"}, 999, True),
    ({"broadcasts.create.global"}, 999, True),
    ({"system.admin"}, 999, True),
    ({"broadcasts.view.global"}, 999, False),
    (set(), 999, False),
    ({"system.admin"}, None, False),
])
async def test_checkbox_capability_follows_broadcast_create_permissions(monkeypatch, permissions, actor, available):
    monkeypatch.setattr(routes, 'get_settings', lambda: SimpleNamespace(email_enabled=True))
    result = await routes.email_capability(SenderContext(actor_id=actor, permissions=permissions))
    assert result['available'] is available
    assert result['sender'] == ('iripnews@mirea.ru' if available else None)


@pytest.mark.asyncio
async def test_other_staff_create_edit_duplicate_schedule_preserve_real_actor(db_session):
    service, users = service_for(db_session)
    item = await create(service, scheduled=datetime.now(UTC) + timedelta(days=1))
    row = await service.broadcast_repo.get_by_id(item['id'])
    assert row.email_enabled and row.email_actor_id == 999
    assert row.status == 'scheduled'
    await service.update(broadcast_id=row.id, actor_id=999, content='Changed')
    duplicate = await service.duplicate(row.id, created_by='staff', created_by_id=999)
    copy = await service.broadcast_repo.get_by_id(duplicate['id'])
    assert copy.email_enabled and copy.email_actor_id == 999
    await service.queue_send(copy.id, actor_id=999)
    await service.send(db_session, copy.id)
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.plan_one()
    assert await worker.send_one()
    assert submitted[0]['From'] == 'iripnews@mirea.ru'
    assert submitted[0]['To'] == 'person42@example.test'


@pytest.mark.asyncio
async def test_other_manager_self_test_has_only_current_actor_recipient(db_session):
    service, users = service_for(db_session)
    item = await create(service, actor=185)
    await service.test_send(item['id'], profile_id=999)
    row = await service.broadcast_repo.get_by_id(item['id'])
    assert row.status == 'draft' and row.email_actor_id == 185
    job = await db_session.scalar(select(EmailDispatch).where(EmailDispatch.broadcast_id == row.id))
    assert job.actor_id == 999 and job.snapshot['test_profile_id'] == 999
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.plan_one()
    assert await worker.send_one()
    assert len(submitted) == 1 and submitted[0]['To'] == 'person999@example.test'
    assert not await worker.send_one()


@pytest.mark.asyncio
async def test_recurrence_preserves_other_staff_actor_through_scheduler(db_session):
    service, users = service_for(db_session)
    item = await create(service)
    recurrence_service = RecurrenceService(BroadcastRecurrenceRepository(db_session), broadcast_service=service)
    result = await recurrence_service.create(broadcast_id=item['id'], frequency='daily', run_time='12:00',
                                             created_by='staff', created_by_id=999)
    recurrence = await recurrence_service.recurrence_repo.get_by_id(result['id'])
    now = datetime.now(UTC)
    recurrence.next_run_at = now - timedelta(minutes=1)
    await db_session.commit()
    result = await recurrence_service.process_due(now)
    assert result['dispatched'] == 1
    row = await db_session.scalar(select(Broadcast).where(Broadcast.recurrence_id == recurrence.id))
    assert row.email_enabled and row.email_actor_id == 999
    await service.send(db_session, row.id)
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.plan_one()
    assert await worker.send_one()
    assert submitted[0]['From'] == 'iripnews@mirea.ru'


@pytest.mark.asyncio
async def test_permission_revoked_before_delivery_blocks_smtp_for_other_staff(db_session):
    service, users = service_for(db_session)
    item = await create(service)
    await service.send(db_session, item['id'])
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.plan_one()
    async def revoked(*args, **kwargs):
        raise PermissionError('Account or audience permission revoked')
    users.resolve_email_audience = revoked
    assert await worker.send_one()
    assert submitted == []
