"""Global recipient quota. All SMTP/users are fakes; no real mail is sent."""
from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.database import make_engine
from src.db.models import Base, EmailDelivery, EmailQuotaRecipient
from src.services import email_quota, email_transport
from src.services.email_outbox import plan_dispatch
from src.services.email_quota import DAILY_RECIPIENT_LIMIT, quota_summary, quota_window, reserve_recipient
from src.services.email_transport import SmtpConfig, SmtpResult, build_message, submit_message
from tests.test_email_independent import FakeSMTP, FakeUsers, make_job, person, worker_for


NOW = datetime(2026, 10, 20, 12, tzinfo=UTC)


@pytest.fixture(autouse=True)
def prohibit_real_smtp(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("No real SMTP in quota tests")
    monkeypatch.setattr(email_transport.smtplib, "SMTP", forbidden)
    monkeypatch.setattr(email_transport.smtplib, "SMTP_SSL", forbidden)


async def fill_quota(db, count=100, *, now=NOW):
    day, _ = quota_window(now)
    db.add_all([EmailQuotaRecipient(quota_date=day, address=f"taken{i}@example.test", reserved_at=now)
                for i in range(count)])
    await db.commit()


def freeze_clock(monkeypatch, now):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    monkeypatch.setattr(email_quota, "datetime", Clock)
    monkeypatch.setattr(email_transport, "datetime", Clock)
    monkeypatch.setattr("src.email_worker.datetime", Clock)


@pytest.mark.parametrize("instant,expected_day,reset", [
    ("2026-10-20T20:59:59+00:00", date(2026, 10, 20), "2026-10-20T21:00:00+00:00"),
    ("2026-10-20T21:00:00+00:00", date(2026, 10, 21), "2026-10-21T21:00:00+00:00"),
    ("2026-12-31T21:00:00+00:00", date(2027, 1, 1), "2027-01-01T21:00:00+00:00"),
])
def test_moscow_window_uses_local_midnight(instant, expected_day, reset):
    day, resets_at = quota_window(datetime.fromisoformat(instant))
    assert day == expected_day
    assert resets_at.isoformat() == reset


def test_naive_clock_rejected():
    with pytest.raises(ValueError, match="timezone"):
        quota_window(datetime(2026, 10, 20))


@pytest.mark.asyncio
async def test_100th_address_allowed_101st_deferred_and_existing_reuses_slot(db_session, monkeypatch):
    monkeypatch.setenv("EMAIL_DAILY_LIMIT", "100000")
    await fill_quota(db_session, 99)
    result = await reserve_recipient(db_session, " All-IRIPNEWS@MIREA.RU ", now=NOW)
    await db_session.commit()
    assert result.allowed and result.used == DAILY_RECIPIENT_LIMIT == 100
    denied = await reserve_recipient(db_session, "new@example.test", now=NOW)
    await db_session.commit()
    assert not denied.allowed and denied.used == 100
    assert denied.resets_at == datetime(2026, 10, 20, 21, tzinfo=UTC)
    for address in ("all-iripnews@mirea.ru", "ALL-iripnews@mirea.ru", "taken0@EXAMPLE.test"):
        repeated = await reserve_recipient(db_session, address, now=NOW)
        await db_session.commit()
        assert repeated.allowed and repeated.used == 100
    assert await db_session.scalar(select(func.count()).select_from(EmailQuotaRecipient)) == 100


@pytest.mark.asyncio
async def test_idna_and_case_normalization_share_one_slot(db_session):
    first = await reserve_recipient(db_session, "Student@пример.рф", now=NOW)
    await db_session.commit()
    second = await reserve_recipient(db_session, "student@xn--e1afmkfd.xn--p1ai", now=NOW)
    await db_session.commit()
    assert first.allowed and second.allowed and second.used == 1


@pytest.mark.asyncio
async def test_new_moscow_day_has_new_budget_even_before_utc_midnight(db_session):
    await fill_quota(db_session)
    result = await reserve_recipient(db_session, "new@example.test", now=NOW.replace(hour=21))
    await db_session.commit()
    assert result.allowed and result.used == 1 and result.quota_date == date(2026, 10, 21)
    summary = await quota_summary(db_session, now=NOW.replace(hour=21))
    assert summary == {"limit": 100, "used": 1, "remaining": 99, "timezone": "Europe/Moscow",
                       "resets_at": "2026-10-21T21:00:00+00:00"}


@pytest.mark.asyncio
async def test_reservation_is_rolled_back_with_submission_transaction(db_session):
    result = await reserve_recipient(db_session, "student@example.test", now=NOW)
    assert result.allowed
    await db_session.rollback()
    assert await db_session.scalar(select(func.count()).select_from(EmailQuotaRecipient)) == 0


@pytest.mark.asyncio
async def test_concurrent_connections_never_exceed_limit_and_restart_keeps_it(tmp_path):
    # Separate connections to a file DB are essential: in-memory SQLite's one
    # shared connection cannot test database-wide locking and commit visibility.
    engine = make_engine(f"sqlite+aiosqlite:///{(tmp_path / 'quota.sqlite').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        await fill_quota(db, 95)
    async def competing(index):
        async with sessions() as db:
            result = await reserve_recipient(db, f"new{index}@example.test", now=NOW)
            await asyncio.sleep(0.003)
            await db.commit()
            return result.allowed
    try:
        accepted = await asyncio.gather(*(competing(i) for i in range(20)))
        assert sum(accepted) == 5
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(EmailQuotaRecipient)) == 100
        await engine.dispose()
        async with sessions() as db:
            result = await reserve_recipient(db, "restart@example.test", now=NOW)
            await db.commit()
            assert not result.allowed
            result = await reserve_recipient(db, "taken0@example.test", now=NOW)
            await db.commit()
            assert result.allowed
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_first_reservations_of_same_email_use_single_slot(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{(tmp_path / 'same.sqlite').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async def competing():
        async with sessions() as db:
            result = await reserve_recipient(db, "same@example.test", now=NOW)
            await db.commit()
            return result
    try:
        results = await asyncio.gather(*(competing() for _ in range(10)))
        assert all(r.allowed and r.used == 1 for r in results)
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(EmailQuotaRecipient)) == 1
    finally:
        await engine.dispose()


async def ready_delivery(db, *, address="new@example.test", actor=185, content="Hello"):
    user = person(emails=[address])
    users = FakeUsers([user])
    broadcast, job = await make_job(db, content=content)
    broadcast.email_actor_id = actor
    job.actor_id = actor
    job.snapshot = dict(job.snapshot, created_at=NOW.isoformat())
    await plan_dispatch(db, users, job)
    await db.commit()
    delivery = await db.scalar(select(EmailDelivery).where(EmailDelivery.dispatch_id == job.id))
    delivery.available_at = NOW - timedelta(seconds=1)
    await db.commit()
    return job, delivery, users


@pytest.mark.asyncio
async def test_deferral_no_smtp_no_attempts_no_busy_retry_immutable_content_and_next_day(db_session, monkeypatch):
    freeze_clock(monkeypatch, NOW)
    await fill_quota(db_session)
    job, delivery, users = await ready_delivery(db_session, content="<b>Student-specific 123</b>")
    job.attachment = b"immutable attachment"
    job.snapshot = dict(job.snapshot, filename="proof.txt", content_type="text/plain")
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.send_one()
    await db_session.refresh(delivery)
    assert delivery.status == "retrying" and delivery.attempts == 0
    assert delivery.available_at.replace(tzinfo=UTC) == NOW.replace(hour=21)
    assert delivery.lease_until is None and delivery.smtp_message is None
    assert "100" in delivery.error and "Москва" in delivery.error
    assert submitted == []
    assert not await worker.send_one()
    # New worker/process, same durable job, with a new date. No resampling of
    # content or attachment: the eventual message uses the frozen snapshot.
    freeze_clock(monkeypatch, NOW.replace(hour=21))
    restarted = worker_for(db_session, users, submitted)
    assert await restarted.send_one()
    assert len(submitted) == 1
    assert "Student-specific 123" in submitted[0].get_body(preferencelist=("plain",)).get_content()
    attachment, = submitted[0].iter_attachments()
    assert attachment.get_payload(decode=True) == b"immutable attachment"
    await db_session.refresh(delivery)
    assert delivery.status == "smtp_accepted" and delivery.attempts == 1


@pytest.mark.asyncio
async def test_budget_is_shared_across_authors_and_alias_is_one_recipient(db_session, monkeypatch):
    freeze_clock(monkeypatch, NOW)
    await fill_quota(db_session, 99)
    submitted = []
    job1, delivery1, users1 = await ready_delivery(db_session, address="all-iripnews@mirea.ru", actor=185)
    job2, delivery2, users2 = await ready_delivery(db_session, address="second@example.test", actor=999)
    assert await worker_for(db_session, users1, submitted).send_one()
    assert await worker_for(db_session, users2, submitted).send_one()
    assert len(submitted) == 1 and submitted[0]["To"] == "all-iripnews@mirea.ru"
    await db_session.refresh(delivery2)
    assert delivery2.status == "retrying" and delivery2.attempts == 0


@pytest.mark.asyncio
async def test_same_recipient_can_receive_other_staff_message_at_full_quota(db_session, monkeypatch):
    freeze_clock(monkeypatch, NOW)
    await fill_quota(db_session)
    submitted = []
    for actor in (185, 999):
        _, delivery, users = await ready_delivery(db_session, address="taken0@example.test", actor=actor)
        assert await worker_for(db_session, users, submitted).send_one()
        await db_session.refresh(delivery)
        assert delivery.status == "smtp_accepted"
    assert len(submitted) == 2
    assert (await quota_summary(db_session, now=NOW))["used"] == 100


@pytest.mark.asyncio
@pytest.mark.parametrize("result", [SmtpResult("unknown", "uncertain"), SmtpResult("failed", "rejected")])
async def test_unknown_and_failed_submission_keep_conservative_reservation(db_session, monkeypatch, result):
    freeze_clock(monkeypatch, NOW)
    _, delivery, users = await ready_delivery(db_session)
    submitted = []
    worker = worker_for(db_session, users, submitted, result=result)
    assert await worker.send_one()
    await db_session.refresh(delivery)
    assert delivery.status == result.status
    assert not await worker_for(db_session, users, submitted, result=result).send_one()
    assert len(submitted) == 1
    assert (await quota_summary(db_session, now=NOW))["used"] == 1


@pytest.mark.asyncio
async def test_crash_after_submitting_commit_recovery_keeps_quota_and_never_resends(db_session, monkeypatch):
    freeze_clock(monkeypatch, NOW)
    _, delivery, users = await ready_delivery(db_session)
    reservation = await reserve_recipient(db_session, delivery.address, now=NOW)
    assert reservation.allowed
    delivery.status = "submitting"
    delivery.lease_until = NOW - timedelta(seconds=1)
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    await worker.recover(db_session, NOW)
    await db_session.commit()
    await db_session.refresh(delivery)
    assert delivery.status == "unknown"
    assert not await worker.send_one()
    assert submitted == []
    assert (await quota_summary(db_session, now=NOW))["used"] == 1


@pytest.mark.asyncio
async def test_lost_delivery_lease_rolls_back_new_quota_reservation(db_session, monkeypatch):
    freeze_clock(monkeypatch, NOW)
    _, delivery, users = await ready_delivery(db_session)
    from sqlalchemy import update
    original_reserve = reserve_recipient
    async def lose_lease(db, address):
        result = await original_reserve(db, address, now=NOW)
        await db.execute(update(EmailDelivery).where(EmailDelivery.id == delivery.id).values(lease_until=NOW))
        return result
    monkeypatch.setattr("src.email_worker.reserve_recipient", lose_lease)
    submitted = []
    assert await worker_for(db_session, users, submitted).send_one()
    assert submitted == []
    assert (await quota_summary(db_session, now=NOW))["used"] == 0


@pytest.mark.asyncio
async def test_midnight_transport_deferral_is_immediate_and_does_not_consume_attempt(db_session, monkeypatch):
    freeze_clock(monkeypatch, NOW)
    _, delivery, users = await ready_delivery(db_session)
    submitted = []
    worker = worker_for(db_session, users, submitted, result=SmtpResult("quota_deferred", "new day", "quota_day_changed"))
    assert await worker.send_one()
    await db_session.refresh(delivery)
    assert delivery.status == "retrying" and delivery.attempts == 0
    assert delivery.available_at.replace(tzinfo=UTC) == NOW
    assert delivery.smtp_message is None and delivery.lease_until is None


def test_transport_checks_day_after_auth_and_before_smtp_submission(monkeypatch):
    freeze_clock(monkeypatch, NOW.replace(hour=21))
    FakeSMTP.instances = []
    FakeSMTP.phase_failure = None
    FakeSMTP.close_failure = False
    monkeypatch.setattr(email_transport.smtplib, "SMTP", FakeSMTP)
    message = build_message(recipient="a@example.test", subject="Quota", content="Hello",
                            message_id="<test-quota@mirea.ru>")
    result = submit_message(SmtpConfig(password="fake-only", quota_date=date(2026, 10, 20)), message)
    assert result.status == "quota_deferred" and result.category == "quota_day_changed"
    assert "auth" in FakeSMTP.instances[-1].calls
    assert "send" not in FakeSMTP.instances[-1].calls


def test_same_day_transport_uses_committed_quota(monkeypatch):
    freeze_clock(monkeypatch, NOW)
    FakeSMTP.instances = []
    FakeSMTP.phase_failure = None
    FakeSMTP.close_failure = False
    monkeypatch.setattr(email_transport.smtplib, "SMTP", FakeSMTP)
    message = build_message(recipient="a@example.test", subject="Quota", content="Hello",
                            message_id="<test-quota@mirea.ru>")
    result = submit_message(SmtpConfig(password="fake-only", quota_date=date(2026, 10, 20)), message)
    assert result.status == "smtp_accepted"
