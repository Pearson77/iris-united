"""Synthetic persisted-job delivery tests; no external clients or SMTP."""
import pytest
from sqlalchemy import func, select
from src.db.models import EmailQuotaRecipient
from tests.conftest import FakeUsersClient
from tests.test_broadcast_multichannel import _employee, _service, RecordingClient
from tests.test_email_independent import FakeUsers, person, target, make_job, worker_for, deliveries
from src.services.email_outbox import plan_dispatch


async def prepared(db):
    employee = await _employee(db, "Test Recipient", 501)
    users = FakeUsersClient(db)
    users.telegram_ids[employee["id"]] = 901
    max_client, tg_client = RecordingClient("max"), RecordingClient("tg")
    service = _service(db, users, max_client=max_client, telegram_client=tg_client)
    created = await service.create(title="Stored job", content="Test", scheduled_at=None,
        target_type="all_employees", target_ids=[], buttons=[], created_by="test")
    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    plans = await service.broadcast_repo.list_delivery_plans(created["id"])
    assert len(plans) == 1
    return service, users, broadcast, plans[0], max_client, tg_client


@pytest.mark.asyncio
async def test_saved_plan_denied_before_any_external_channel(db_session):
    service, users, broadcast, plan, max_client, tg_client = await prepared(db_session)
    async def denied(*args, **kwargs):
        return [{"allowed": False, "reason": "Excluded enrollment"}]
    users.broadcast_delivery_eligibility = denied
    assert not await service._send_delivery_plan(broadcast=broadcast, plan=plan, attachment_cache={})
    assert plan.status == "skipped" and "Excluded enrollment" in plan.error
    assert max_client.sent == tg_client.sent == []


@pytest.mark.asyncio
async def test_permission_is_rechecked_between_max_and_telegram(db_session):
    service, users, broadcast, plan, max_client, tg_client = await prepared(db_session)
    calls = []
    async def revoke_between_channels(targets, *args, **kwargs):
        calls.append(targets)
        return [{"allowed": len(calls) == 1, "reason": "" if len(calls) == 1 else "Excluded enrollment"}]
    users.broadcast_delivery_eligibility = revoke_between_channels
    assert await service._send_delivery_plan(broadcast=broadcast, plan=plan, attachment_cache={})
    assert len(calls) == 2 and len(max_client.sent) == 1 and tg_client.sent == []
    assert "Excluded enrollment" in plan.error


@pytest.mark.asyncio
async def test_unavailable_live_policy_never_falls_back_to_sending(db_session):
    service, users, broadcast, plan, max_client, tg_client = await prepared(db_session)
    async def unavailable(*args, **kwargs):
        raise RuntimeError("Policy unavailable")
    users.broadcast_delivery_eligibility = unavailable
    assert not await service._send_delivery_plan(broadcast=broadcast, plan=plan, attachment_cache={})
    assert plan.status == "failed"
    assert max_client.sent == tg_client.sent == []


@pytest.mark.asyncio
async def test_email_saved_student_audience_rechecked_before_quota(db_session):
    users, sent = FakeUsers([person(group=7)]), []
    _, job = await make_job(db_session, targets=[target(7, kind="study_group")])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    # A generic person lookup would still allow this identity. The stored
    # group audience must now exclude it, before consuming a quota slot.
    users.recipients[0]["study_group_id"] = 8
    assert await worker_for(db_session, users, sent).send_one()
    db_session.expire_all()
    await db_session.refresh(job)
    rows = await deliveries(db_session, job)
    assert rows[0].status == "skipped" and sent == []
    assert await db_session.scalar(select(func.count()).select_from(EmailQuotaRecipient)) == 0
    assert users.calls[-1][0] == [{"type": "study_group", "ids": [7]}]


@pytest.mark.asyncio
async def test_test_send_also_checks_broadcast_suppression(db_session):
    service, users, broadcast, plan, max_client, tg_client = await prepared(db_session)
    async def denied(*args, **kwargs):
        return [{"allowed": False, "reason": "Excluded enrollment"}]
    users.broadcast_delivery_eligibility = denied
    with pytest.raises(ValueError, match="Excluded enrollment"):
        await service.test_send(broadcast.id, max_user_id=501)
    assert max_client.sent == tg_client.sent == []
