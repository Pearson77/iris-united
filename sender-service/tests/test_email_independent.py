"""Independent email checks. All users, files and SMTP are local fakes.

These tests intentionally exercise the public outbox/worker operations without
real credentials, networking, SMTP AUTH, or a production database.
"""
from __future__ import annotations

import copy
import asyncio
import smtplib
import ssl
import httpx
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.db.models import Broadcast, BroadcastTarget, BroadcastRecurrence, EmailDelivery, EmailDispatch
from src.email_worker import EmailWorker
from src.services.email_outbox import (
    cancel_pending, capture_dispatch, freeze_attachment, plan_dispatch, rendered_content,
)
from src.services.email_transport import (
    SENDER, SmtpConfig, SmtpResult, build_message, normalize_address, render_body,
    submit_message,
)
from src.services.channels import ChannelRegistry
from src.repositories.broadcast_recurrence_repository import BroadcastRecurrenceRepository
from src.services.recurrence_service import RecurrenceService
from src.services.users_client import UsersClient, UsersServiceError
from tests.conftest import FakeUsersClient, make_broadcast_service


OWNER_ID = 185  # Fixture identity, not a production authorization rule.

@pytest.fixture(autouse=True)
def prohibit_real_smtp(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Real SMTP is forbidden in independent tests")
    monkeypatch.setattr(smtplib, "SMTP", forbidden)
    monkeypatch.setattr(smtplib, "SMTP_SSL", forbidden)


class FakeUsers:
    def __init__(self, recipients):
        self.recipients = copy.deepcopy(recipients)
        self.calls = []
        self.error = None

    async def resolve_mailing_catalog(self, actor_id):
        return {"authorized": True, "aliases": [], "version": None}

    async def resolve_group_email_audience(self, group_ids, actor_id):
        assert actor_id in {OWNER_ID, 999}
        if self.error:
            raise self.error
        known = {r.get("study_group_id") for r in self.recipients}
        return {"authorized": True, "groups": [
            {"group_id": gid, "title": f"Группа {gid}",
             "mailing_email": f"group{gid}-iripnews@mirea.ru", "ambiguous": False}
            for gid in group_ids if gid in known
        ]}

    async def resolve_email_audience(self, items, actor_id):
        self.calls.append((copy.deepcopy(items), actor_id))
        assert actor_id in {OWNER_ID, 999}
        if self.error:
            raise self.error
        selected = set()
        for item in items:
            kind, ids = item["type"], item.get("ids", [])
            for r in self.recipients:
                if (kind in {"all_students", "all_employees"}
                    or kind == "person" and r["profile_id"] in ids
                    or kind == "study_group" and r.get("study_group_id") in ids):
                    selected.add(r["profile_id"])
        return {"authorized": True, "recipients": [
            copy.deepcopy(r) for r in self.recipients if r["profile_id"] in selected
        ]}


def person(pid=42, *, max_id=None, tg_id=None, emails=None, group=7):
    return dict(profile_id=pid, full_name=f"Студент {pid}", first_name="Студент",
                surname=str(pid), patronymic="", max_user_id=max_id,
                telegram_user_id=tg_id, study_group_id=group,
                emails=emails if emails is not None else [f"student{pid}@example.test"])


def target(pid=42, *, kind="person", row=None, values=None, group=None):
    return dict(type=kind, id=pid, row=row, variables=values or {}, group_id=group)


async def make_job(db, *, targets=None, content="<b>{full_name}</b>: {тема}",
                   title="Тема теста", status="ready"):
    broadcast = Broadcast(title=title, content=content, status="sent",
                          created_by_id=OWNER_ID, email_enabled=True,
                          email_actor_id=OWNER_ID, targets=[], buttons=[])
    db.add(broadcast)
    await db.flush()
    job = EmailDispatch(broadcast_id=broadcast.id, actor_id=OWNER_ID,
                        dispatch_key=f"independent:{broadcast.id}", status=status,
                        snapshot=dict(title=title, content=content,
                                      targets=targets or [target()], buttons=[],
                                      file_id=None, file_size=None,
                                      filename=None, content_type=None))
    db.add(job)
    await db.flush()
    return broadcast, job


def worker_for(db, users, submitted, result=None):
    factory = async_sessionmaker(db.bind, expire_on_commit=False)
    storage = SimpleNamespace(database=SimpleNamespace(session=factory))
    def submit(config, message):
        submitted.append(message)
        return result or SmtpResult("smtp_accepted")
    return EmailWorker(storage, users, SmtpConfig(password="fake-only"), submit=submit)


async def deliveries(db, job):
    return list(await db.scalars(select(EmailDelivery).where(
        EmailDelivery.dispatch_id == job.id).order_by(EmailDelivery.id)))


def test_mime_html_plain_links_utf8_attachment_and_single_recipient():
    message = build_message(
        recipient="student@example.test", subject="Проверка форматирования",
        content='<b>Привет</b>\n<a href="https://example.test/a?q=1&amp;x=2">Ссылка</a>',
        message_id="<irip-independent-1@mirea.ru>",
        attachments=[("справка.txt", "text/plain", "Справка".encode())],
    )
    plain = message.get_body(preferencelist=("plain",)).get_content()
    html = message.get_body(preferencelist=("html",)).get_content()
    assert "Привет" in plain and "https://example.test/a?q=1&x=2" in plain
    assert "<b>Привет</b>" in html and "<br>" in html
    assert message["To"] == "student@example.test" and message["From"] == SENDER
    assert not message.get_all("Cc") and not message.get_all("Bcc")
    attachment, = message.iter_attachments()
    assert attachment.get_filename() == "справка.txt"
    assert attachment.get_payload(decode=True) == "Справка".encode()


@pytest.mark.parametrize("attack", [
    '<script>steal()</script><b>Текст</b>',
    '<style>body{display:none}</style><b>Текст</b>',
    '<img src=x onerror="steal()"><b onclick="steal()">Текст</b>',
    '<a href="javascript:steal()">Текст</a>',
    '<a href="data:text/html,attack">Текст</a>',
    '<iframe src="https://evil.test">attack</iframe><b>Текст</b>',
])
def test_html_sanitization_has_no_active_markup(attack):
    plain, html = render_body(attack)
    assert "Текст" in plain
    assert "<script" not in html and "<style" not in html
    assert "<img" not in html and "<iframe" not in html
    assert "onclick=" not in html and "onerror=" not in html
    assert 'href="javascript:' not in html and 'href="data:' not in html


@pytest.mark.parametrize("address", [
    "", "missing-domain", "a@localhost", "a@example.test\r\nBcc: stolen@example.test",
    "a@example.test\x00", "one@example.test,two@example.test",
])
def test_invalid_addresses_and_header_injection_are_rejected(address):
    with pytest.raises(ValueError):
        normalize_address(address)


def test_subject_filename_and_message_id_injection_are_rejected():
    common = dict(recipient="a@example.test", subject="Тест", content="Тест",
                  message_id="<irip-independent-1@mirea.ru>")
    for change in ({"subject": "Тест\r\nBcc: x@example.test"},
                   {"message_id": "<bad@example.test>"},
                   {"attachments": [("bad\nname", "text/plain", b"x")]}):
        with pytest.raises(ValueError):
            build_message(**(common | change))


class FakeSMTP:
    phase_failure = None
    close_failure = False
    instances = []

    def __init__(self, *args, **kwargs):
        self.calls = []
        self.instances.append(self)
        if self.phase_failure == "connect":
            raise TimeoutError("fake timeout")

    def ehlo(self):
        self.calls.append("ehlo")

    def has_extn(self, extension):
        return self.phase_failure != "missing_tls"

    def starttls(self, context):
        self.calls.append("tls")
        assert context.check_hostname
        if self.phase_failure == "tls_handshake":
            raise ssl.SSLError("fake handshake failure")

    def login(self, user, password):
        assert user == SENDER and password == "fake-only"
        self.calls.append("auth")
        if self.phase_failure == "auth":
            raise smtplib.SMTPAuthenticationError(535, b"fake")
        if self.phase_failure == "auth_454":
            raise smtplib.SMTPAuthenticationError(454, b"fake temporary auth")

    def send_message(self, message, from_addr, to_addrs):
        self.calls.append("send")
        assert from_addr == SENDER and to_addrs == ["a@example.test"]
        if self.phase_failure == "submission":
            raise smtplib.SMTPServerDisconnected("fake lost response")
        if self.phase_failure == "transient":
            raise smtplib.SMTPDataError(451, b"fake transient")
        if self.phase_failure == "tls_submission":
            raise ssl.SSLError("fake TLS connection lost during DATA")
        if self.phase_failure in {"recipient_451", "recipient_550"}:
            code = 451 if self.phase_failure == "recipient_451" else 550
            raise smtplib.SMTPRecipientsRefused({"a@example.test": (code, b"fake RCPT rejection")})
        if self.phase_failure == "refused_dict_451":
            return {"a@example.test": (451, b"fake temporary refusal")}
        return {}

    def close(self):
        self.calls.append("close")
        if self.close_failure:
            raise OSError("fake close failure")


@pytest.mark.parametrize("failure,expected,category", [
    (None, "smtp_accepted", ""), ("submission", "unknown", "uncertain"),
    ("connect", "retrying", "connect"), ("auth", "failed", "authentication"),
    ("missing_tls", "failed", "tls"), ("transient", "retrying", "smtp_response"),
    ("recipient_451", "retrying", "recipient"), ("recipient_550", "failed", "recipient"),
    ("refused_dict_451", "retrying", "recipient"),
    ("auth_454", "retrying", "authentication"),
    ("tls_submission", "unknown", "uncertain"), ("tls_handshake", "failed", "tls"),
])
def test_smtp_submission_and_uncertain_state_are_distinct(monkeypatch, failure, expected, category):
    FakeSMTP.phase_failure, FakeSMTP.close_failure = failure, False
    FakeSMTP.instances = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    message = build_message(recipient="a@example.test", subject="Тест", content="Текст",
                            message_id="<irip-independent-1@mirea.ru>")
    result = submit_message(SmtpConfig(password="fake-only"), message)
    assert result.status == expected and result.category == category
    if failure == "missing_tls":
        assert "auth" not in FakeSMTP.instances[0].calls
    if failure is None:
        assert FakeSMTP.instances[0].calls[:5] == ["ehlo", "tls", "ehlo", "auth", "send"]


def test_smtp_acceptance_survives_later_socket_close_failure(monkeypatch):
    FakeSMTP.phase_failure, FakeSMTP.close_failure = None, True
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    message = build_message(recipient="a@example.test", subject="Тест", content="Текст",
                            message_id="<irip-independent-1@mirea.ru>")
    try:
        result = submit_message(SmtpConfig(password="fake-only"), message)
        assert result.status == "smtp_accepted"
    finally:
        FakeSMTP.close_failure = False


@pytest.mark.asyncio
@pytest.mark.parametrize("max_id,tg_id", [(None, None), (501, None), (None, 601), (501, 601)])
async def test_outbox_email_is_independent_of_messenger_binding_matrix(db_session, max_id, tg_id):
    _, job = await make_job(db_session)
    users = FakeUsers([person(max_id=max_id, tg_id=tg_id)])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert len(rows) == 1 and rows[0].address == "student42@example.test"
    assert "Студент 42" in rows[0].content


@pytest.mark.asyncio
async def test_invalid_addresses_do_not_block_valid_address_or_other_people(db_session):
    _, job = await make_job(db_session, targets=[target(kind="all_students", pid=0)])
    users = FakeUsers([person(emails=["bad", "student42@example.test", "student42@EXAMPLE.TEST"]),
                       person(43), person(44, emails=[])])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert {r.address for r in rows if r.address} == {"student42@example.test", "student43@example.test"}
    assert {r.status for r in rows if not r.address} == {"failed", "skipped"}
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.send_one()
    assert await worker.send_one()
    assert not await worker.send_one()
    assert len(submitted) == 2


@pytest.mark.asyncio
async def test_group_max_tg_duplicates_collapse_but_excel_rows_are_preserved(db_session):
    targets = [target(cid, kind="conversation", group=7, row=row, values={"тема": value})
               for row, value in [(2, "Первое"), (5, "Второе")]
               for cid in [101, 102]]
    _, job = await make_job(db_session, targets=targets)
    await plan_dispatch(db_session, FakeUsers([person()]), job)
    rows = await deliveries(db_session, job)
    assert len(rows) == 2
    assert {r.content for r in rows} == {"<b>Группа 7</b>: Первое", "<b>Группа 7</b>: Второе"}
    assert {r.address for r in rows} == {"group7-iripnews@mirea.ru"}
    assert all(r.group_id == 7 and r.profile_id is None for r in rows)
    assert {r.recipient_key.split(":")[3] for r in rows} == {"2", "5"}


@pytest.mark.asyncio
async def test_conflicting_chat_variables_on_same_group_excel_row_are_rejected(db_session):
    _, job = await make_job(db_session, targets=[
        target(101, kind="conversation", group=7, row=2, values={"тема": "Первое"}),
        target(102, kind="conversation", group=7, row=2, values={"тема": "Другое"}),
    ])
    with pytest.raises(ValueError, match="Разные подстановки"):
        await plan_dispatch(db_session, FakeUsers([person()]), job)
    assert await deliveries(db_session, job) == []


@pytest.mark.asyncio
async def test_explicit_person_and_group_alias_have_independent_text_and_destinations(db_session):
    _, job = await make_job(db_session, targets=[
        target(values={"тема": "Лично"}),
        target(101, kind="conversation", group=7, values={"тема": "Всем"}),
    ])
    await plan_dispatch(db_session, FakeUsers([person()]), job)
    rows = await deliveries(db_session, job)
    assert {(r.address, r.content) for r in rows} == {
        ("student42@example.test", "<b>Студент 42</b>: Лично"),
        ("group7-iripnews@mirea.ru", "<b>Группа 7</b>: Всем"),
    }


@pytest.mark.asyncio
async def test_capture_is_idempotent_and_snapshot_survives_source_edit(db_session):
    broadcast = Broadcast(title="Исходная тема", content="Исходный {тема}", status="queued",
                          created_by_id=OWNER_ID, email_enabled=True, email_actor_id=OWNER_ID,
                          targets=[BroadcastTarget(target_type="person", target_id=42,
                                   source_row_number=2, recipient_variables={"тема": "A"})], buttons=[])
    db_session.add(broadcast)
    await db_session.flush()
    service = SimpleNamespace(broadcast_repo=SimpleNamespace(session=db_session))
    job = await capture_dispatch(service, broadcast)
    frozen = copy.deepcopy(job.snapshot)
    broadcast.title, broadcast.content = "Изменённая тема", "Изменённый текст"
    broadcast.targets[0].recipient_variables = {"тема": "B"}
    assert (await capture_dispatch(service, broadcast)).id == job.id
    await db_session.commit()
    await db_session.refresh(job)
    assert job.snapshot == frozen
    await plan_dispatch(db_session, FakeUsers([person()]), job)
    row, = await deliveries(db_session, job)
    assert row.content == "Исходный A"
    await db_session.commit()
    submitted = []
    assert await worker_for(db_session, FakeUsers([person()]), submitted).send_one()
    assert submitted[0]["Subject"] == "Исходная тема"
    assert "Исходный A" in submitted[0].get_body(preferencelist=("plain",)).get_content()


@pytest.mark.asyncio
async def test_cancellation_before_submission_never_calls_smtp(db_session):
    broadcast, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    broadcast.status = "cancelled"
    await db_session.commit()
    submitted = []
    assert await worker_for(db_session, users, submitted).send_one()
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert row.status == "cancelled" and not submitted


@pytest.mark.asyncio
async def test_recovery_never_retries_stale_submitting_but_retries_preparing(db_session):
    _, job = await make_job(db_session)
    users = FakeUsers([person(), person(43)])
    job.snapshot = job.snapshot | {"targets": [target(kind="all_students", pid=0)]}
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    past, now = datetime.now(UTC) - timedelta(minutes=10), datetime.now(UTC)
    rows[0].status, rows[0].lease_until = "submitting", past
    rows[1].status, rows[1].lease_until = "preparing", past
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    await worker.recover(db_session, now)
    await db_session.commit()
    for row in rows:
        await db_session.refresh(row)
    assert rows[0].status == "unknown" and rows[1].status == "retrying"
    assert await worker.send_one()
    assert not await worker.send_one()
    assert len(submitted) == 1 and submitted[0]["To"] == "student43@example.test"


@pytest.mark.asyncio
async def test_unknown_smtp_result_is_durable_and_not_automatically_retried(db_session):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted, SmtpResult("unknown", "fake uncertain", "uncertain"))
    assert await worker.send_one()
    assert not await worker.send_one()
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert row.status == "unknown" and len(submitted) == 1


@pytest.mark.asyncio
async def test_address_revoked_after_plan_is_not_sent(db_session):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    users.recipients[0]["emails"] = ["replacement@example.test"]
    submitted = []
    assert await worker_for(db_session, users, submitted).send_one()
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert row.status == "skipped" and not submitted


@pytest.mark.asyncio
async def test_worker_failure_after_committed_submission_becomes_unknown(db_session):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    def fail_after_submission(*args):
        raise OSError("fake local submission failure")
    worker = worker_for(db_session, users, [])
    worker.submit = fail_after_submission
    assert await worker.send_one()
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert row.status == "unknown" and not await worker.send_one()


@pytest.mark.asyncio
async def test_frozen_attachment_bytes_are_not_redownloaded(db_session):
    _, job = await make_job(db_session)
    job.snapshot = job.snapshot | {"file_id": 17, "file_size": 3}
    class Response:
        closed = False
        async def aiter_bytes(self):
            yield b"old"
        async def aclose(self):
            self.closed = True
    class Files:
        calls = []
        async def open_content(self, file_id):
            self.calls.append(file_id)
            return response
    response, files = Response(), Files()
    await freeze_attachment(files, job)
    await freeze_attachment(files, job)
    assert job.attachment == b"old" and files.calls == [17] and response.closed


def test_custom_html_is_escaped_and_all_messenger_buttons_are_omitted():
    snapshot = dict(content="<b>{full_name}</b>: {тема}", buttons=[
        dict(text="Ответить", kind="callback", url=None),
        dict(text="Ссылка", kind="link", url="javascript:alert(1)"),
    ])
    content = rendered_content(snapshot, person(), {"тема": '<img src=x onerror="attack()">'})
    plain, html = render_body(content)
    assert "Ответить" not in plain and "Ссылка" not in plain
    assert "действие доступно в MAX/Telegram" not in plain
    assert "<img" not in html and 'href="javascript:' not in html


@pytest.mark.asyncio
async def test_planning_dependency_failure_is_atomic_and_can_retry(db_session):
    _, job = await make_job(db_session, status="pending")
    await db_session.commit()
    users = FakeUsers([person()])
    users.error = RuntimeError("fake users dependency outage")
    worker = worker_for(db_session, users, [])
    assert await worker.plan_one()
    await db_session.refresh(job)
    assert job.status == "retrying" and await deliveries(db_session, job) == []
    users.error = None
    job.available_at = datetime.now(UTC) - timedelta(seconds=1)
    await db_session.commit()
    assert await worker.plan_one()
    await db_session.refresh(job)
    assert job.status == "ready" and len(await deliveries(db_session, job)) == 1
    assert not await worker.plan_one()


@pytest.mark.asyncio
async def test_worker_marks_conflicting_plan_permanent_without_partial_deliveries(db_session):
    _, job = await make_job(db_session, status="pending", targets=[
        target(101, kind="conversation", group=7, row=2, values={"тема": "A"}),
        target(102, kind="conversation", group=7, row=2, values={"тема": "B"}),
    ])
    await db_session.commit()
    worker = worker_for(db_session, FakeUsers([person()]), [])
    assert await worker.plan_one()
    await db_session.refresh(job)
    assert job.status == "failed" and await deliveries(db_session, job) == []
    assert not await worker.plan_one()


@pytest.mark.asyncio
async def test_recovery_preserves_live_leases_and_replans_expired_planning(db_session):
    _, job = await make_job(db_session, status="planning")
    now = datetime.now(UTC)
    job.lease_until = now + timedelta(minutes=5)
    await db_session.commit()
    worker = worker_for(db_session, FakeUsers([person()]), [])
    assert not await worker.plan_one()
    await db_session.refresh(job)
    assert job.status == "planning"
    job.lease_until = now - timedelta(minutes=5)
    await db_session.commit()
    assert await worker.plan_one()
    await db_session.refresh(job)
    assert job.status == "ready" and len(await deliveries(db_session, job)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("result_status", ["failed", "retrying"])
async def test_authentication_failure_pauses_remaining_audience(db_session, result_status):
    _, job = await make_job(db_session, targets=[target(kind="all_students", pid=0)])
    users = FakeUsers([person(), person(43)])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted, SmtpResult(result_status, "fake auth", "authentication"))
    assert await worker.send_one()
    assert not await worker.send_one()
    assert len(submitted) == 1 and worker.auth_pause_until > datetime.now(UTC)


class RecordingMessenger:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    async def send_message(self, target, text, attachments=None, keyboard=None):
        self.calls.append((target, text))
        if self.fail:
            raise RuntimeError("fake messenger outage")
        return {"body": {"mid": "fake-messenger-id"}}


class CombinedUsers(FakeUsersClient):
    async def resolve_email_audience(self, items, actor_id):
        return await FakeUsers(self.extra).resolve_email_audience(items, actor_id)

    async def resolve_selected_group_email_audience(self, items, actor_id):
        # This fixture models personal email fallback without registered lists.
        assert actor_id in {OWNER_ID, 999}
        return {"authorized": True, "groups": []}


@pytest.mark.asyncio
@pytest.mark.parametrize("max_id,tg_id,max_fail,tg_fail", [
    (None, None, False, False), (501, None, False, False),
    (None, 601, False, False), (501, 601, False, False),
    (501, 601, True, False), (501, 601, False, True), (501, 601, True, True),
])
async def test_full_dispatch_fanout_preserves_every_messenger_and_independent_email(
        db_session, max_id, tg_id, max_fail, tg_fail):
    users = CombinedUsers(db_session)
    recipient = users.add_recipient(42, "Студент 42", max_user_id=max_id, telegram_user_id=tg_id)
    recipient["emails"] = ["student42@example.test"]
    maximum, telegram = RecordingMessenger(max_fail), RecordingMessenger(tg_fail)
    service = make_broadcast_service(db_session, maximum, users_client=users,
                                    channels=ChannelRegistry.build(maximum, telegram))
    created = await service.create(title="Тест", content="Привет {full_name}",
        scheduled_at=None, target_type="all_students", target_ids=[], buttons=[],
        created_by="independent", created_by_id=OWNER_ID, email_enabled=True)
    await service.send(db_session, created["id"])
    assert len(maximum.calls) == int(max_id is not None)
    assert len(telegram.calls) == int(tg_id is not None)
    job = await db_session.scalar(select(EmailDispatch).where(EmailDispatch.broadcast_id == created["id"]))
    assert job is not None
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.plan_one()
    assert await worker.send_one()
    assert len(submitted) == 1 and submitted[0]["To"] == "student42@example.test"
    assert not await worker.send_one()


@pytest.mark.asyncio
async def test_other_authorized_actor_send_keeps_max_tg_and_shared_email(db_session):
    users = CombinedUsers(db_session)
    recipient = users.add_recipient(42, "Студент 42", max_user_id=501, telegram_user_id=601)
    recipient["emails"] = ["student42@example.test"]
    maximum, telegram = RecordingMessenger(), RecordingMessenger()
    class Scheduler:
        configured = True
        async def enqueue(self, broadcast_id, eta=None):
            return "fake-task"
        async def revoke(self, task_id):
            pass
    service = make_broadcast_service(db_session, maximum, users_client=users,
        channels=ChannelRegistry.build(maximum, telegram), scheduler=Scheduler())
    created = await service.create(title="Тест", content="Привет", scheduled_at=None,
        target_type="all_students", target_ids=[], buttons=[], created_by="owner",
        created_by_id=OWNER_ID, email_enabled=True)
    await service.queue_send(created["id"], actor_id=999)
    await service.send(db_session, created["id"])
    broadcast = await service.broadcast_repo.get_by_id(created["id"])
    assert broadcast.email_enabled and broadcast.email_actor_id == 999
    assert len(maximum.calls) == len(telegram.calls) == 1
    job = await db_session.scalar(select(EmailDispatch).where(EmailDispatch.broadcast_id == broadcast.id))
    assert job.actor_id == 999
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.plan_one()
    assert await worker.send_one()
    assert len(submitted) == 1 and submitted[0]["From"] == "iripnews@mirea.ru"


@pytest.mark.asyncio
async def test_shared_address_is_quarantined_while_each_private_address_still_sends(db_session):
    _, job = await make_job(db_session, targets=[target(kind="all_students", pid=0)])
    people = [person(pid, emails=["shared@example.test", f"private{pid}@example.test"])
              for pid in [42, 43]]
    for recipient in people:
        recipient["ambiguous_emails"] = ["SHARED@EXAMPLE.TEST"]
    users = FakeUsers(people)
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert {r.address for r in rows if r.address} == {"private42@example.test", "private43@example.test"}
    failures = [r for r in rows if r.status == "failed"]
    assert len(failures) == 2
    assert all("несколькими активными карточками" in r.error for r in failures)
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.send_one() and await worker.send_one()
    assert not await worker.send_one()
    assert {str(m["To"]) for m in submitted} == {"private42@example.test", "private43@example.test"}


@pytest.mark.asyncio
async def test_shared_address_detected_after_planning_is_not_sent(db_session):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    users.recipients[0]["ambiguous_emails"] = ["student42@example.test"]
    submitted = []
    assert await worker_for(db_session, users, submitted).send_one()
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert row.status == "skipped" and not submitted


@pytest.mark.asyncio
async def test_duplicate_contacts_within_same_card_are_not_quarantined(db_session):
    _, job = await make_job(db_session)
    users = FakeUsers([person(emails=["student42@example.test", "student42@EXAMPLE.TEST",
                                      " student42@example.test "])])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    assert len(rows) == 1 and rows[0].address == "student42@example.test" and rows[0].status == "pending"


@pytest.mark.asyncio
@pytest.mark.parametrize("same_text", [False, True])
async def test_personal_excel_rows_are_separate_even_when_the_text_is_identical(db_session, same_text):
    _, job = await make_job(db_session, targets=[target(row=2, values={"тема": "A"}),
        target(row=5, values={"тема": "A" if same_text else "B"})])
    await plan_dispatch(db_session, FakeUsers([person()]), job)
    rows = await deliveries(db_session, job)
    assert len(rows) == 2 and rows[0].message_id != rows[1].message_id
    assert {r.recipient_key.split(":")[3] for r in rows} == {"2", "5"}


@pytest.mark.asyncio
@pytest.mark.parametrize("dependency_raises", [False, True])
async def test_reclaimed_preparing_worker_neither_sends_nor_overwrites_new_lease(db_session, dependency_raises):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    row, = await deliveries(db_session, job)
    row_id = row.id
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    newer_lease = datetime.now(UTC) + timedelta(minutes=20)
    resolve = users.resolve_email_audience
    async def reclaim_during_dependency(items, actor_id):
        async with worker.storage.database.session() as other:
            await other.execute(update(EmailDelivery).where(EmailDelivery.id == row_id)
                .values(status="preparing", lease_until=newer_lease, attempts=2))
            await other.commit()
        if dependency_raises:
            raise RuntimeError("fake stale worker dependency failure")
        return await resolve(items, actor_id)
    users.resolve_email_audience = reclaim_during_dependency
    assert await worker.send_one()
    await db_session.refresh(row)
    assert not submitted
    assert row.status == "preparing" and row.attempts == 2
    assert row.lease_until.replace(tzinfo=UTC) == newer_lease


@pytest.mark.asyncio
@pytest.mark.parametrize("dependency_raises", [False, True])
async def test_reclaimed_planner_never_commits_rows_or_overwrites_new_lease(db_session, dependency_raises):
    _, job = await make_job(db_session, status="pending")
    job_id = job.id
    await db_session.commit()
    users = FakeUsers([person()])
    worker = worker_for(db_session, users, [])
    newer_lease = datetime.now(UTC) + timedelta(minutes=20)
    resolve = users.resolve_email_audience
    async def reclaim_during_dependency(items, actor_id):
        async with worker.storage.database.session() as other:
            await other.execute(update(EmailDispatch).where(EmailDispatch.id == job_id)
                .values(status="planning", lease_until=newer_lease, attempts=2))
            await other.commit()
        if dependency_raises:
            raise RuntimeError("fake stale planner dependency failure")
        return await resolve(items, actor_id)
    users.resolve_email_audience = reclaim_during_dependency
    assert await worker.plan_one()
    await db_session.refresh(job)
    assert job.status == "planning" and job.attempts == 2
    assert job.lease_until.replace(tzinfo=UTC) == newer_lease
    assert await deliveries(db_session, job) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["create_other", "update_other", "toggle_other", "update_owner", "toggle_owner"])
async def test_recurrence_records_current_authorized_actor_for_shared_email(db_session, action):
    source, _ = await make_job(db_session)
    await db_session.commit()
    service = RecurrenceService(BroadcastRecurrenceRepository(db_session))
    result = await service.create(broadcast_id=source.id, frequency="daily", run_time="12:30",
        created_by="independent", created_by_id=999 if action == "create_other" else OWNER_ID)
    if action.startswith("update"):
        await service.update(result["id"], frequency="daily", run_time="13:00",
                             actor_id=OWNER_ID if action.endswith("owner") else 999)
    if action.startswith("toggle"):
        await service.set_active(result["id"], False,
                                 actor_id=OWNER_ID if action.endswith("owner") else 999)
    row = await db_session.get(BroadcastRecurrence, result["id"])
    assert row.email_enabled
    assert row.email_actor_id == (OWNER_ID if action.endswith("owner") else 999)


@pytest.mark.asyncio
@pytest.mark.parametrize("late_result", ["retrying", "failed", "smtp_accepted"])
async def test_late_smtp_executor_cannot_overwrite_recovered_unknown(db_session, late_result):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    row, = await deliveries(db_session, job)
    row_id = row.id
    await db_session.commit()
    worker = worker_for(db_session, users, [])
    loop = asyncio.get_running_loop()
    async def recover_during_submission():
        async with worker.storage.database.session() as other:
            await other.execute(update(EmailDelivery).where(EmailDelivery.id == row_id)
                .values(status="unknown", error="fake recovered unknown", lease_until=None))
            await other.commit()
    def late_smtp_result(*args):
        asyncio.run_coroutine_threadsafe(recover_during_submission(), loop).result(timeout=10)
        return SmtpResult(late_result, "fake late result", "smtp_response" if late_result == "retrying" else "")
    worker.submit = late_smtp_result
    assert await worker.send_one()
    await db_session.refresh(row)
    assert row.status == "unknown" and row.error == "fake recovered unknown"
    assert row.lease_until is None and row.accepted_at is None
    assert not await worker.send_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("body", [b"<html>temporary proxy error</html>", b"[]",
                                  b'{"authorized":true,"recipients":null}'])
async def test_email_users_malformed_success_is_a_dependency_error(body):
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=body))
    async with httpx.AsyncClient(transport=transport) as http:
        users = UsersClient("https://fake-users.invalid", "fake-token", client=http)
        with pytest.raises(UsersServiceError):
            await users.resolve_email_audience([{"type": "person", "ids": [42]}], OWNER_ID)


@pytest.mark.asyncio
async def test_edit_normal_pending_run_cancels_it_and_owner_cannot_revive_same_broadcast(db_session):
    broadcast, job = await make_job(db_session)
    broadcast.status = "failed"
    job.dispatch_key = f"broadcast:{broadcast.id}"
    users = CombinedUsers(db_session)
    users.extra = [person()]
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    service = make_broadcast_service(db_session, RecordingMessenger(), users_client=users)
    await service.update(broadcast_id=broadcast.id, actor_id=OWNER_ID,
                         email_enabled=True, content="Новая версия")
    await db_session.refresh(broadcast)
    await db_session.refresh(job)
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert job.status == row.status == "cancelled"
    assert not broadcast.email_enabled and broadcast.email_actor_id is None
    await service.update(broadcast_id=broadcast.id, actor_id=OWNER_ID, email_enabled=True)
    await db_session.refresh(broadcast)
    assert not broadcast.email_enabled
    assert await capture_dispatch(service, broadcast) is None


@pytest.mark.asyncio
async def test_other_actor_queue_then_owner_enable_cannot_revive_cancelled_old_run(db_session):
    broadcast, job = await make_job(db_session)
    broadcast.status = "failed"
    job.dispatch_key = f"broadcast:{broadcast.id}"
    users = CombinedUsers(db_session)
    users.extra = [person()]
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    class Scheduler:
        configured = True
        async def enqueue(self, broadcast_id, eta=None):
            return "fake-task"
        async def revoke(self, task_id):
            pass
    service = make_broadcast_service(db_session, RecordingMessenger(), users_client=users, scheduler=Scheduler())
    await service.queue_send(broadcast.id, actor_id=999)
    await service.update(broadcast_id=broadcast.id, actor_id=OWNER_ID, email_enabled=True)
    await db_session.refresh(broadcast)
    await db_session.refresh(job)
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert not broadcast.email_enabled and job.status == row.status == "cancelled"
    submitted = []
    assert not await worker_for(db_session, users, submitted).send_one()
    assert not submitted


@pytest.mark.asyncio
async def test_test_job_then_owner_edit_allows_one_fresh_normal_email_run(db_session):
    broadcast, disposable = await make_job(db_session)
    await db_session.delete(disposable)
    broadcast.status = "draft"
    await db_session.commit()
    users = CombinedUsers(db_session)
    service = make_broadcast_service(db_session, RecordingMessenger(), users_client=users)
    test_job = await capture_dispatch(service, broadcast, test_profile_id=OWNER_ID)
    await db_session.commit()
    assert test_job.dispatch_key.startswith("test:")
    await service.update(broadcast_id=broadcast.id, actor_id=OWNER_ID,
                         email_enabled=True, content="Проверенная новая версия")
    await db_session.refresh(broadcast)
    await db_session.refresh(test_job)
    assert test_job.status == "cancelled" and broadcast.email_enabled
    # Production dispatch obtains eagerly loaded targets/buttons through the
    # repository; a bare ORM refresh deliberately expires those relationships.
    broadcast = await service.broadcast_repo.get_by_id(broadcast.id)
    production = await capture_dispatch(service, broadcast)
    assert production.dispatch_key == f"broadcast:{broadcast.id}"
    assert production.id != test_job.id and production.snapshot["content"] == "Проверенная новая версия"
    assert (await capture_dispatch(service, broadcast)).id == production.id


@pytest.mark.asyncio
async def test_cancel_pending_during_smtp_preserves_in_progress_and_previous_acceptance(db_session):
    broadcast, job = await make_job(db_session, targets=[target(kind="all_students", pid=0)])
    users = FakeUsers([person(), person(43), person(44)])
    await plan_dispatch(db_session, users, job)
    rows = await deliveries(db_session, job)
    rows[1].status, rows[1].lease_until = "preparing", datetime.now(UTC) + timedelta(minutes=5)
    rows[2].status, rows[2].accepted_at = "smtp_accepted", datetime.now(UTC)
    await db_session.commit()
    worker = worker_for(db_session, users, [])
    loop = asyncio.get_running_loop()
    async def cancel_during_submission():
        async with worker.storage.database.session() as other:
            await cancel_pending(other, broadcast.id, "fake edit cancellation")
            await other.commit()
    def accept_after_cancel(*args):
        asyncio.run_coroutine_threadsafe(cancel_during_submission(), loop).result(timeout=10)
        return SmtpResult("smtp_accepted")
    worker.submit = accept_after_cancel
    assert await worker.send_one()
    for row in rows:
        await db_session.refresh(row)
    assert [r.status for r in rows] == ["smtp_accepted", "cancelled", "smtp_accepted"]
    assert rows[0].accepted_at is not None and rows[2].accepted_at is not None
    assert not await worker.send_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["planning", "sending"])
async def test_attempt_budget_is_enforced_before_new_dependency_or_smtp_work(db_session, phase):
    _, job = await make_job(db_session, status="pending" if phase == "planning" else "ready")
    users = FakeUsers([person()])
    if phase == "planning":
        job.attempts = 5
    else:
        await plan_dispatch(db_session, users, job)
        row, = await deliveries(db_session, job)
        row.attempts = 5
    users.calls.clear()
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await (worker.plan_one() if phase == "planning" else worker.send_one())
    observed = job if phase == "planning" else row
    await db_session.refresh(observed)
    assert observed.status == "failed" and observed.attempts == 5
    assert not users.calls and not submitted
