"""Hybrid aliases/direct mail through the real planner, durable worker and quota."""
from datetime import UTC, datetime, timedelta
import copy
import pytest
from sqlalchemy import select
from src.db.models import EmailQuotaRecipient
from src.services.email_outbox import plan_dispatch
from src.services.mail_alias_routing import CONTROL_ADDRESS
from tests.test_email_independent import FakeUsers, deliveries, make_job, person, target, worker_for
from tests.test_email_daily_quota import fill_quota, freeze_clock


ALIAS = "all-iripnews@mirea.ru"


class RoutedUsers(FakeUsers):
    def __init__(self, recipients, covered):
        super().__init__(recipients)
        self.aliases = [{"address": ALIAS, "canonical_recipients": sorted(set(covered) | {CONTROL_ADDRESS}),
            "verified": True, "account": "iripnews@mirea.ru", "expected_physical_sha256": "a" * 64,
            "observed_physical_sha256": "a" * 64, "fingerprint": "b" * 64, "leaf_group_ids": [7]}]

    async def resolve_mailing_catalog(self, actor_id):
        if self.error:
            raise self.error
        return {"authorized": True, "aliases": copy.deepcopy(self.aliases), "version": "test-version"}


async def routed_job(db, *, targets=None, content="Same message"):
    broadcast, job = await make_job(db, targets=targets or [target(7, kind="study_group")], content=content)
    job.snapshot = job.snapshot | {"routing_version": 2}
    return broadcast, job


@pytest.mark.asyncio
async def test_physical_alias_plus_four_canonical_direct_leftovers(db_session):
    _, job = await routed_job(db_session)
    people = [person(i, emails=[f"student{i}@example.test"]) for i in range(1, 8)]
    users = RoutedUsers(people, [r["emails"][0] for r in people[:3]])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert {r.address for r in rows} == {ALIAS, *(r["emails"][0] for r in people[3:])}
    assert job.snapshot["routing_summary"]["smtp_recipient_count"] == 5
    assert job.snapshot["routing_summary"]["proven_minimum"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("personalized", [False, True])
async def test_distinct_excel_rows_collapse_only_identical_final_payload(db_session, personalized):
    _, job = await routed_job(db_session, targets=[target(42, row=2), target(43, row=3)],
        content="Hello {full_name}" if personalized else "Hello everyone")
    users = RoutedUsers([person(42), person(43)], ["student42@example.test", "student43@example.test"])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert {r.address for r in rows} == ({"student42@example.test", "student43@example.test"} if personalized else {ALIAS})
    if personalized:
        assert {r.content for r in rows} == {"Hello Студент 42", "Hello Студент 43"}


@pytest.mark.asyncio
async def test_intentional_repeated_excel_address_preserves_second_message(db_session):
    _, job = await routed_job(db_session, targets=[target(42, row=2), target(43, row=3), target(42, row=4)])
    users = RoutedUsers([person(42), person(43)], ["student42@example.test", "student43@example.test"])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert sorted(r.address for r in rows) == [ALIAS, "student42@example.test"]


@pytest.mark.asyncio
@pytest.mark.parametrize("different_context", [False, True])
async def test_parallel_enrollment_chat_context_uses_all_current_groups(db_session, different_context):
    _, job = await routed_job(db_session, targets=[
        target(100, kind="conversation", group=8, values={"тема": "Первое"}),
        target(101, kind="conversation", group=9, values={"тема": "Второе" if different_context else "Первое"})],
        content="{full_name}: {тема}")
    recipient = person(42, group=7) | {"study_group_ids": [7, 8, 9]}
    users = RoutedUsers([recipient], [])
    users.aliases = []
    async def resolved(items, actor_id):
        return {"authorized": True, "recipients": [recipient]}
    users.resolve_email_audience = resolved
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    expected = {"Студент 42: Первое", "Студент 42: Второе"} if different_context else {"Студент 42: Первое"}
    assert {row.content for row in rows} == expected
    assert len(rows) == len(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("personalized", [False, True])
async def test_reviewed_shared_contact_deduplicates_only_identical_payloads(db_session, personalized):
    _, job = await routed_job(db_session, targets=[target(42), target(43)],
        content="Hello {full_name}" if personalized else "Shared message")
    users = RoutedUsers([person(42, emails=["shared@example.test"]), person(43, emails=["shared@example.test"])], [])
    users.aliases = []
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert len(rows) == (2 if personalized else 1)
    if not personalized:
        assert rows[0].covered_recipients[0]["profile_ids"] == [42, 43]
        await db_session.commit()
        users.recipients = [person(43, emails=["shared@example.test"])]
        sent = []
        assert await worker_for(db_session, users, sent).send_one()
        assert len(sent) == 1 and str(sent[0]["To"]) == "shared@example.test"


@pytest.mark.asyncio
async def test_stale_alias_is_replaced_atomically_by_still_permitted_direct_recipients(db_session):
    _, job = await routed_job(db_session)
    users = RoutedUsers([person(42), person(43)], ["student42@example.test", "student43@example.test"])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    users.aliases = []
    users.recipients = [person(42)]
    sent = []
    worker = worker_for(db_session, users, sent)
    assert await worker.send_one() and sent == []
    db_session.expire_all()
    await db_session.refresh(job)
    rows = await deliveries(db_session, job)
    assert {(r.address, r.status) for r in rows} == {(ALIAS, "skipped"), ("student42@example.test", "pending")}
    assert await worker_for(db_session, users, sent).send_one()
    assert [str(m["To"]) for m in sent] == ["student42@example.test"]
    assert not await worker_for(db_session, users, sent).send_one()


@pytest.mark.asyncio
async def test_hybrid_quota_restart_next_day_retains_exact_attachment_and_never_resends_accepted_alias(db_session, monkeypatch):
    now = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=2)
    freeze_clock(monkeypatch, now)
    _, job = await routed_job(db_session)
    job.attachment = b"\x00\xff frozen attachment"
    job.snapshot = job.snapshot | {"filename": "данные.bin", "content_type": "application/octet-stream"}
    users = RoutedUsers([person(42), person(43), person(44)], ["student42@example.test", "student43@example.test"])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    await fill_quota(db_session, 99, now=now)
    sent = []
    assert await worker_for(db_session, users, sent).send_one()
    assert [str(m["To"]) for m in sent] == [ALIAS]
    assert await worker_for(db_session, users, sent).send_one()
    assert len(sent) == 1
    db_session.expire_all()
    await db_session.refresh(job)
    rows = await deliveries(db_session, job)
    delayed = next(r for r in rows if r.address != ALIAS)
    assert delayed.status == "retrying" and delayed.attempts == 0
    # Simulate restart and the exact Moscow quota reset without modifying the job.
    reset = delayed.available_at.replace(tzinfo=UTC) + timedelta(seconds=1)
    freeze_clock(monkeypatch, reset)
    assert await worker_for(db_session, users, sent).send_one()
    assert [str(m["To"]) for m in sent] == [ALIAS, "student44@example.test"]
    for message in sent:
        attachment, = message.iter_attachments()
        assert attachment.get_filename() == "данные.bin"
        assert attachment.get_content_type() == "application/octet-stream"
        assert attachment.get_payload(decode=True) == b"\x00\xff frozen attachment"
    assert not await worker_for(db_session, users, sent).send_one()
