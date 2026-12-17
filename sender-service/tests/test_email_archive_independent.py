"""Third reviewer checks for SMTP/Sent and chat alias behavior.

All transports are in-memory fakes. Real network connections are prohibited.
The canonical-MIME test deliberately uses stdlib SMTP.send_message rather than
copying the application's serialization logic.
"""
from __future__ import annotations

import copy
import asyncio
import imaplib
import smtplib
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from types import SimpleNamespace

import pytest

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.services.email_transport import SENDER, SmtpConfig, build_message, submit_message
from src.db.models import EmailDelivery
from src.services.email_outbox import plan_dispatch
from src.services.email_archive import ArchiveResult, archive_message
from src.email_worker import EmailWorker
from src.api.authorization import SenderContext
from src.api.routers import broadcasts as broadcast_routes
from starlette.requests import Request
from tests.test_email_independent import FakeUsers, deliveries, make_job, person, target, worker_for

_OriginalIMAP = imaplib.IMAP4


OWNER_ID = 185  # Fixture identity, not a production authorization rule.

@pytest.fixture(autouse=True)
def forbid_real_mail_network(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Independent test must not open real mail connections")
    monkeypatch.setattr(smtplib, "SMTP", forbidden)
    monkeypatch.setattr(smtplib, "SMTP_SSL", forbidden)
    class ForbiddenPlainIMAP(_OriginalIMAP):
        def __init__(self, *args, **kwargs):
            forbidden()
    monkeypatch.setattr(imaplib, "IMAP4", ForbiddenPlainIMAP)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", forbidden)


class CapturingStdlibSMTP(smtplib.SMTP):
    """Keep real send_message's BytesGenerator; intercept its final sendmail."""
    captured = []

    def __init__(self, *args, **kwargs):
        self.esmtp_features = {}
        self.does_esmtp = True
        self.helo_resp = self.ehlo_resp = b"fake"

    def ehlo(self):
        return 250, b"fake"

    def ehlo_or_helo_if_needed(self):
        return None

    def has_extn(self, name):
        return name.lower() == "starttls"

    def starttls(self, *, context):
        assert context.check_hostname and context.verify_mode
        return 220, b"fake TLS"

    def login(self, user, password):
        assert user == SENDER and password == "fake-independent"
        return 235, b"fake AUTH"

    def sendmail(self, from_addr, to_addrs, msg, mail_options=(), rcpt_options=()):
        self.captured.append((from_addr, to_addrs, msg))
        return {}

    def close(self):
        return None


@pytest.mark.parametrize("with_attachment", [False, True])
def test_exact_persisted_smtp_mime_equals_actual_stdlib_wire(monkeypatch, with_attachment):
    CapturingStdlibSMTP.captured = []
    monkeypatch.setattr(smtplib, "SMTP", CapturingStdlibSMTP)
    message = build_message(
        recipient="enbo0126-iripnews@mirea.ru",
        subject="Собрание с куратором — " + "важная тема " * 20,
        content="<b>Обязательная явка</b>\n<i>В-213, 15:55</i>\n" + "Текущая ситуация по БРС. " * 50,
        message_id="<irip-independent-exact-mime@mirea.ru>",
        attachments=[("Справка с длинным именем " * 6 + ".txt", "text/plain", "Проверка".encode())]
        if with_attachment else [],
    )
    persisted = message.as_bytes(policy=policy.SMTP)
    assert b"\r\n" in persisted and b"\n" not in persisted.replace(b"\r\n", b"")
    result = submit_message(SmtpConfig(password="fake-independent"), message)
    assert result.status == "smtp_accepted"
    (sender, recipients, actual_wire), = CapturingStdlibSMTP.captured
    assert sender == SENDER and recipients == ["enbo0126-iripnews@mirea.ru"]
    assert actual_wire == persisted
    assert message.as_bytes(policy=policy.SMTP) == persisted


class AliasUsers(FakeUsers):
    def __init__(self, recipients=None, groups=None):
        super().__init__(recipients or [person()])
        self.groups = copy.deepcopy(groups if groups is not None else [
            {"group_id": 7, "title": "ЭНБО-01-26", "mailing_email": "enbo0126-iripnews@mirea.ru",
             "ambiguous": False},
        ])
        self.group_calls = []

    async def resolve_group_email_audience(self, group_ids, actor_id):
        assert actor_id == OWNER_ID
        self.group_calls.append((list(group_ids), actor_id))
        return {"authorized": True, "groups": [copy.deepcopy(g) for g in self.groups
                                                if g["group_id"] in group_ids]}


@pytest.mark.asyncio
async def test_two_group_chats_produce_one_list_email_and_no_student_email_fanout(db_session):
    _, job = await make_job(db_session, targets=[
        target(101, kind="conversation", group=7), target(102, kind="conversation", group=7),
    ], content="<b>{full_name}</b> — собрание")
    users = AliasUsers(recipients=[person(42), person(43), person(44)])
    await plan_dispatch(db_session, users, job)
    row, = await deliveries(db_session, job)
    assert row.group_id == 7 and row.profile_id is None
    assert row.address == "enbo0126-iripnews@mirea.ru" and row.status == "pending"
    assert row.content == "<b>ЭНБО-01-26</b> — собрание"
    assert users.group_calls == [([7], OWNER_ID)]
    assert all(not items for items, _ in users.calls), "Chat alias plan must not request group members' email"


@pytest.mark.asyncio
async def test_multiple_selected_groups_are_kept_distinct_without_cross_group_context(db_session):
    _, job = await make_job(db_session, targets=[target(101, kind="conversation", group=7),
                                               target(103, kind="conversation", group=8)],
                            content="Группа {full_name}; {group_students}")
    groups = [
        {"group_id": gid, "title": title, "mailing_email": alias, "ambiguous": False,
         "group_curator_context": [{"group_id": gid, "group_title": title,
                                    "students": [{"profile_id": gid * 10, "full_name": student}]}]}
        for gid, title, alias, student in [
            (7, "ЭНБО-01-26", "enbo0126-iripnews@mirea.ru", "Студент первой группы"),
            (8, "ЭЭБО-01-26", "eebo0126-iripnews@mirea.ru", "Студент второй группы"),
        ]
    ]
    await plan_dispatch(db_session, AliasUsers(groups=groups), job)
    rows = {row.group_id: row for row in await deliveries(db_session, job)}
    assert set(rows) == {7, 8}
    assert "первой группы" in rows[7].content and "второй группы" not in rows[7].content
    assert "второй группы" in rows[8].content and "первой группы" not in rows[8].content
    assert rows[7].address != rows[8].address


@pytest.mark.asyncio
@pytest.mark.parametrize("alias,ambiguous,expected", [
    ("", False, "skipped"), ("   ", False, "skipped"),
    ("wrong@example.org", False, "failed"), ("other-owner@mirea.ru", False, "failed"),
    ("enbo0126-iripnews@mirea.ru\r\nBcc: thief@example.org", False, "failed"),
    ("enbo0126-iripnews@mirea.ru", True, "failed"),
])
async def test_unusable_saved_alias_is_visible_and_never_falls_back_to_students(db_session, alias, ambiguous, expected):
    _, job = await make_job(db_session, targets=[target(101, kind="conversation", group=7)])
    users = AliasUsers(groups=[{"group_id": 7, "title": "ЭНБО-01-26", "mailing_email": alias,
                               "ambiguous": ambiguous}])
    await plan_dispatch(db_session, users, job)
    row, = await deliveries(db_session, job)
    assert row.status == expected and row.error
    assert not row.address and row.group_id == 7 and row.profile_id is None
    assert all(not items for items, _ in users.calls)


@pytest.mark.asyncio
async def test_omitted_group_from_users_response_fails_atomically_without_partial_personal_mail(db_session):
    _, job = await make_job(db_session, targets=[target(42), target(101, kind="conversation", group=7)])
    with pytest.raises(ValueError, match="все учебные группы"):
        await plan_dispatch(db_session, AliasUsers(groups=[]), job)
    assert await deliveries(db_session, job) == []


@pytest.mark.asyncio
async def test_unlinked_chat_is_explicitly_skipped_without_guessing_group_or_members(db_session):
    _, job = await make_job(db_session, targets=[target(101, kind="conversation")])
    users = AliasUsers()
    await plan_dispatch(db_session, users, job)
    row, = await deliveries(db_session, job)
    assert row.status == "skipped" and "не привязан" in row.error
    assert not users.group_calls and all(not items for items, _ in users.calls)


ARCHIVE_ID = "<irip-independent-archive@mirea.ru>"


def archive_mime(message_id=ARCHIVE_ID, recipient="enbo0126-iripnews@mirea.ru"):
    return build_message(recipient=recipient, subject="Проверка копии", content="<b>В-213 в 15:55</b>",
                         message_id=message_id).as_bytes(policy=policy.SMTP)


class FakeIMAP:
    """IMAP server state survives reconnects to simulate lost APPEND response."""
    folders = [b'(\\HasNoChildren \\Sent) "/" "Sent Folder"']
    list_status = select_status = search_status = append_status = "OK"
    search_payload = None
    saved_ids = set()
    calls = []
    loss_once = False
    logout_failure = False
    login_failure = False

    def __init__(self, host, port, *, ssl_context, timeout):
        assert host == "imap.mirea.ru" and port == 993
        assert ssl_context.check_hostname and ssl_context.verify_mode
        assert timeout > 0
        self.calls.append("connect")

    def login(self, name, secret):
        assert name == SENDER and secret == "fake-independent"
        self.calls.append("login")
        if self.login_failure:
            raise imaplib.IMAP4.error("fake-secret-sensitive-diagnostic")
        return "OK", []

    def list(self):
        self.calls.append("list")
        return self.list_status, self.folders

    def select(self, folder, readonly=False):
        assert folder == '"Sent Folder"' and readonly is True
        self.calls.append("select_readonly")
        return self.select_status, [b"0"]

    def uid(self, operation, charset, criterion, header, quoted_id):
        assert (operation, charset, criterion, header) == ("SEARCH", None, "HEADER", "Message-ID")
        self.calls.append("search")
        if self.search_payload is not None:
            return self.search_status, self.search_payload
        return self.search_status, [b"71" if quoted_id.strip('"') in self.saved_ids else b""]

    def append(self, folder, flags, internal_date, mime):
        assert folder == '"Sent Folder"' and flags == r"\Seen"
        assert isinstance(internal_date, str) and mime == archive_mime_saved
        self.calls.append("append")
        if self.append_status == "OK":
            self.saved_ids.add(str(BytesParser(policy=policy.default).parsebytes(mime)["Message-ID"]))
        if type(self).loss_once:
            type(self).loss_once = False
            raise imaplib.IMAP4.abort("fake APPEND response lost after server saved bytes")
        return self.append_status, []

    def logout(self):
        self.calls.append("logout")
        if self.logout_failure:
            raise OSError("fake logout failed")
        return "BYE", []


@pytest.fixture
def imap(monkeypatch):
    FakeIMAP.folders = [b'(\\HasNoChildren \\Sent) "/" "Sent Folder"']
    FakeIMAP.list_status = FakeIMAP.select_status = FakeIMAP.search_status = FakeIMAP.append_status = "OK"
    FakeIMAP.saved_ids, FakeIMAP.calls = set(), []
    FakeIMAP.search_payload = None
    FakeIMAP.loss_once = FakeIMAP.logout_failure = FakeIMAP.login_failure = False
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    global archive_mime_saved
    archive_mime_saved = archive_mime()
    return FakeIMAP


def archive_now(mime=None, message_id=ARCHIVE_ID):
    return archive_message(SmtpConfig(password="fake-independent"), message_id,
                           archive_mime_saved if mime is None else mime, datetime.now(UTC))


def test_imap_appends_exact_bytes_only_to_special_use_sent_readonly_search(imap):
    result = archive_now()
    assert result.status == "saved" and result.folder == '"Sent Folder"'
    assert imap.calls == ["connect", "login", "list", "select_readonly", "search", "append", "logout"]


def test_existing_message_id_skips_append_on_reconnect(imap):
    imap.saved_ids.add(ARCHIVE_ID)
    assert archive_now().status == "saved"
    assert "search" in imap.calls and "append" not in imap.calls


def test_lost_append_reply_retries_by_search_without_duplicate_or_smtp(imap):
    imap.loss_once = True
    assert archive_now().status == "retrying"
    assert imap.saved_ids == {ARCHIVE_ID}
    assert archive_now().status == "saved"
    assert imap.calls.count("append") == 1 and imap.calls.count("search") == 2


@pytest.mark.parametrize("phase", ["list", "select", "search", "append"])
def test_imap_non_ok_responses_retry_without_blind_append(imap, phase):
    setattr(imap, phase + "_status", "NO")
    assert archive_now().status == "retrying"
    if phase != "append":
        assert "append" not in imap.calls


@pytest.mark.parametrize("payload", [[], [None], ["not-bytes"]])
def test_malformed_search_reply_never_means_message_absent(imap, payload):
    imap.search_payload = payload
    assert archive_now().status == "retrying"
    assert "append" not in imap.calls


@pytest.mark.parametrize("folders", [
    [b'(\\HasNoChildren) "/" Sent'],
    [b'(\\Sent) "/" Sent', b'(\\Sent) "/" Sent2'],
    [b'not an IMAP LIST response'], [],
])
def test_missing_or_ambiguous_special_use_sent_fails_without_creating_folder(imap, folders):
    imap.folders = folders
    assert archive_now().status == "failed"
    assert "select_readonly" not in imap.calls and "append" not in imap.calls


def test_successful_append_survives_logout_socket_failure(imap):
    imap.logout_failure = True
    assert archive_now().status == "saved"
    assert imap.calls.count("append") == 1


def test_auth_error_does_not_leak_secret_or_server_diagnostic(imap):
    imap.login_failure = True
    result = archive_now()
    assert result.status == "retrying"
    assert "fake-secret" not in result.error and "append" not in imap.calls


@pytest.mark.parametrize("change", ["message_id", "sender", "empty", "oversize"])
def test_invalid_archive_identity_or_bytes_never_opens_imap(imap, change):
    mime, message_id = archive_mime_saved, ARCHIVE_ID
    if change == "message_id":
        message_id = "<irip-different@mirea.ru>"
    elif change == "sender":
        mime = mime.replace(b"From: iripnews@mirea.ru", b"From: someoneelse@mirea.ru")
    elif change == "empty":
        mime = b""
    else:
        mime = b"x" * (15 * 1024 * 1024 + 1)
    assert archive_now(mime, message_id).status == "failed"
    assert not imap.calls


async def accepted_row(db):
    broadcast, job = await make_job(db)
    users = FakeUsers([person()])
    await plan_dispatch(db, users, job)
    await db.commit()
    submitted = []
    worker = worker_for(db, users, submitted)
    assert await worker.send_one()
    row, = await deliveries(db, job)
    await db.refresh(row)
    assert row.status == "smtp_accepted" and row.attempts == 1 and row.smtp_message
    assert row.smtp_message == submitted[0].as_bytes(policy=policy.SMTP)
    return broadcast, job, row, worker, submitted


@pytest.mark.asyncio
async def test_archive_success_clears_mime_retains_smtp_acceptance_and_never_sends_again(db_session):
    _, _, row, worker, submitted = await accepted_row(db_session)
    expected = row.smtp_message
    copied = []
    def archive(config, message_id, mime, accepted_at):
        copied.append((message_id, mime, accepted_at))
        return ArchiveResult("saved", folder="Sent")
    worker.archive = archive
    assert await worker.archive_one()
    await db_session.refresh(row)
    assert row.status == "smtp_accepted" and row.attempts == 1
    assert row.sent_copy_status == "saved" and row.sent_copy_attempts == 1
    assert row.sent_copy_folder == "Sent" and row.sent_copied_at is not None
    assert row.smtp_message is None and copied[0][:2] == (row.message_id, expected)
    assert not await worker.archive_one() and not await worker.send_one()
    assert len(submitted) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("result_status", ["retrying", "failed"])
async def test_imap_failure_cannot_downgrade_accepted_or_repeat_smtp(db_session, result_status):
    _, _, row, worker, submitted = await accepted_row(db_session)
    worker.archive = lambda *args: ArchiveResult(result_status, "fake IMAP error")
    assert await worker.archive_one()
    await db_session.refresh(row)
    assert row.status == "smtp_accepted" and row.sent_copy_status == result_status
    assert row.sent_copy_error == "fake IMAP error" and row.attempts == 1
    assert not await worker.send_one() and len(submitted) == 1
    if result_status == "retrying":
        assert row.smtp_message is not None
        row.sent_copy_available_at = datetime.now(UTC) - timedelta(seconds=1)
        await db_session.commit()
        worker.archive = lambda *args: ArchiveResult("saved", folder="Sent")
        assert await worker.archive_one()
        await db_session.refresh(row)
        assert row.sent_copy_status == "saved" and row.smtp_message is None
    else:
        assert row.smtp_message is None and not await worker.archive_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("smtp_status", ["pending", "failed", "unknown", "cancelled"])
async def test_only_confirmed_smtp_acceptance_can_be_archived(db_session, smtp_status):
    _, _, row, worker, _ = await accepted_row(db_session)
    row.status = smtp_status
    await db_session.commit()
    worker.archive = lambda *args: pytest.fail("Nonaccepted message must not be copied")
    assert not await worker.archive_one()


@pytest.mark.asyncio
async def test_later_revoke_and_email_disable_do_not_hide_already_sent_history(db_session):
    broadcast, job, row, worker, submitted = await accepted_row(db_session)
    broadcast.status, broadcast.email_enabled, broadcast.email_actor_id = "revoked", False, None
    job.status = "cancelled"
    await db_session.commit()
    worker.archive = lambda *args: ArchiveResult("saved", folder="Sent")
    assert await worker.archive_one()
    await db_session.refresh(row)
    assert row.sent_copy_status == "saved" and row.status == "smtp_accepted"
    assert not await worker.send_one() and len(submitted) == 1


@pytest.mark.asyncio
async def test_archive_job_for_other_authorized_actor_uses_shared_mailbox(db_session):
    _, job, row, worker, _ = await accepted_row(db_session)
    job.actor_id = 999
    await db_session.commit()
    copied = []
    def archive(*args):
        copied.append(args)
        return ArchiveResult("saved", folder='"Sent"')
    worker.archive = archive
    assert await worker.archive_one()
    assert len(copied) == 1 and b"iripnews@mirea.ru" in copied[0][2]
    await db_session.refresh(row)
    assert row.sent_copy_status == "saved"


@pytest.mark.asyncio
async def test_archive_attempt_budget_stops_network_and_releases_mime_storage(db_session):
    _, _, row, worker, submitted = await accepted_row(db_session)
    row.sent_copy_attempts = 5
    await db_session.commit()
    worker.archive = lambda *args: pytest.fail("Exhausted copy must not call IMAP")
    assert await worker.archive_one()
    await db_session.refresh(row)
    assert row.sent_copy_status == "failed" and row.sent_copy_error
    assert row.smtp_message is None and row.status == "smtp_accepted"
    assert not await worker.send_one() and len(submitted) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("expired", [False, True])
async def test_archive_live_lease_is_respected_and_expired_lease_can_recover(db_session, expired):
    _, _, row, worker, _ = await accepted_row(db_session)
    row.sent_copy_status = "archiving"
    row.sent_copy_lease_until = datetime.now(UTC) + timedelta(minutes=-10 if expired else 10)
    await db_session.commit()
    called = []
    worker.archive = lambda *args: (called.append(args) or ArchiveResult("saved", folder="Sent"))
    assert await worker.archive_one() is expired
    await db_session.refresh(row)
    assert row.sent_copy_status == ("saved" if expired else "archiving")
    assert len(called) == int(expired)


@pytest.mark.asyncio
@pytest.mark.parametrize("late_exception", [False, True])
async def test_late_archive_executor_cannot_overwrite_newer_lease(db_session, late_exception):
    _, _, row, worker, submitted = await accepted_row(db_session)
    did = row.id
    newer_lease = datetime.now(UTC) + timedelta(minutes=20)
    loop = asyncio.get_running_loop()
    async def reclaim():
        async with worker.storage.database.session() as other:
            await other.execute(update(EmailDelivery).where(EmailDelivery.id == did).values(
                sent_copy_status="archiving", sent_copy_lease_until=newer_lease,
                sent_copy_attempts=2, sent_copy_error="fake newer lease"))
            await other.commit()
    def archive(*args):
        asyncio.run_coroutine_threadsafe(reclaim(), loop).result(timeout=10)
        if late_exception:
            raise OSError("fake stale worker error")
        return ArchiveResult("saved", folder="Sent")
    worker.archive = archive
    assert await worker.archive_one()
    await db_session.refresh(row)
    assert row.sent_copy_status == "archiving" and row.sent_copy_attempts == 2
    assert row.sent_copy_lease_until.replace(tzinfo=UTC) == newer_lease
    assert row.sent_copy_error == "fake newer lease" and row.smtp_message is not None
    assert row.sent_copied_at is None and len(submitted) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("changed", ["alias", "ambiguous", "permission"])
async def test_group_alias_rechecked_at_smtp_boundary_after_plan(db_session, changed):
    _, job = await make_job(db_session, targets=[target(101, kind="conversation", group=7)])
    users = AliasUsers()
    await plan_dispatch(db_session, users, job)
    await db_session.commit()
    if changed == "alias":
        users.groups[0]["mailing_email"] = "replacement-iripnews@mirea.ru"
    elif changed == "ambiguous":
        users.groups[0]["ambiguous"] = True
    else:
        async def denied(*args):
            raise PermissionError("fake owner or group scope revoked")
        users.resolve_group_email_audience = denied
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert await worker.send_one()
    row, = await deliveries(db_session, job)
    await db_session.refresh(row)
    assert row.status == ("failed" if changed == "permission" else "skipped") and row.error and not submitted


@pytest.mark.asyncio
@pytest.mark.parametrize("backlog_status", ["smtp_accepted", "unknown", "submitting"])
async def test_retained_mime_backlog_bounds_both_unarchived_and_uncertain_copies(db_session, backlog_status):
    _, job = await make_job(db_session)
    users = FakeUsers([person()])
    await plan_dispatch(db_session, users, job)
    now = datetime.now(UTC)
    for i in range(16):
        db_session.add(EmailDelivery(
            dispatch_id=job.id, recipient_key=f"independent-backlog:{i}", profile_id=1000 + i,
            address=f"backlog{i}@example.test", content="test", message_id=f"<irip-backlog-{i}@mirea.ru>",
            status=backlog_status, smtp_message=b"retained-test-mime",
            accepted_at=now if backlog_status == "smtp_accepted" else None,
            sent_copy_status="pending", lease_until=now + timedelta(minutes=10),
        ))
    await db_session.commit()
    submitted = []
    worker = worker_for(db_session, users, submitted)
    assert not await worker.send_one() and not submitted
    if backlog_status == "smtp_accepted":
        worker.archive = lambda *args: ArchiveResult("saved", folder="Sent")
        assert await worker.archive_one()
    else:
        # Uncertain messages require deliberate reconciliation; no auto resend.
        row = await db_session.scalar(select(EmailDelivery).where(
            EmailDelivery.recipient_key == "independent-backlog:0"))
        row.smtp_message = None
        await db_session.commit()
    assert await worker.send_one() and len(submitted) == 1


@pytest.mark.asyncio
async def test_historical_accepted_reconstruction_is_archive_only_with_original_id_and_date(db_session):
    _, job, row, worker, submitted = await accepted_row(db_session)
    original_accepted = row.accepted_at
    row.smtp_message = None
    await db_session.commit()
    copied = []
    worker.archive = lambda config, message_id, mime, at: (
        copied.append((message_id, mime, at)) or ArchiveResult("saved", folder="Sent"))
    assert await worker.archive_one()
    parsed = BytesParser(policy=policy.default).parsebytes(copied[0][1])
    assert str(parsed["Message-ID"]) == row.message_id
    assert str(parsed["Subject"]) == job.snapshot["title"]
    assert parsed["Date"].datetime.replace(tzinfo=UTC) == original_accepted.replace(tzinfo=UTC, microsecond=0)
    assert copied[0][2].replace(tzinfo=UTC) == original_accepted.replace(tzinfo=UTC)
    assert len(submitted) == 1 and not await worker.send_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("actor_id,allowed_details", [(185, True), (999, True), (None, False)])
async def test_broadcast_read_allows_shared_mailbox_details_only_to_authorized_manager(
        db_session, monkeypatch, actor_id, allowed_details):
    broadcast, _, row, _, submitted = await accepted_row(db_session)
    class ReadService:
        users_client = None
        broadcast_repo = SimpleNamespace(session=db_session)
        async def get(self, broadcast_id):
            assert broadcast_id == broadcast.id
            return {"id": broadcast.id, "created_by_id": OWNER_ID, "status": "sent", "targets": []}
    monkeypatch.setattr(broadcast_routes, "get_settings", lambda: SimpleNamespace(email_enabled=True))
    response = await broadcast_routes.get_broadcast(
        broadcast.id, Request({"type": "http", "method": "GET", "path": "/"}),
        service=ReadService(), context=SenderContext(actor_id=actor_id, permissions={"system.admin"}),
    )
    assert response["email_available"] is allowed_details
    details = response["email_summary"]["recipients"]
    if allowed_details:
        item, = details
        assert item["address"] == row.address and item["profile_id"] == row.profile_id
    else:
        assert details == []
        assert row.address not in repr(response)
    assert len(submitted) == 1, "Reading summaries must never submit mail"

