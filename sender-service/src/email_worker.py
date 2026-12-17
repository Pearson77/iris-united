"""Dedicated SMTP worker: python -m src.email_worker. Secret is file-only."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email import policy
from email.utils import format_datetime
from pathlib import Path

from sqlalchemy import func, select, update

from src.config import get_settings
from src.db.models import Broadcast, BroadcastRecurrence, EmailDelivery, EmailDispatch
from src.repositories.storage import Storage
from src.services.email_outbox import has_email_actor, plan_dispatch, freeze_attachment, LeaseLostError
from src.services.files_client import FilesClient
from src.services.email_transport import SmtpConfig, build_message, normalize_address, submit_message
from src.services.email_archive import archive_message
from src.services.email_quota import QUOTA_DEFERRED_ERROR, reserve_recipient
from src.services.users_client import UsersClient

log = logging.getLogger("email_worker")
PENDING = {"pending", "retrying"}


def backoff(attempts):
    return timedelta(seconds=min(900, 30 * (2 ** min(attempts, 5))))


def same_lease(left, right):
    return bool(left is not None and right is not None and
                left.replace(tzinfo=UTC) == right.replace(tzinfo=UTC))


class RecipientSuppressed(PermissionError):
    pass


class EmailWorker:
    def __init__(self, storage, users, smtp, submit=submit_message, files=None, archive=archive_message):
        self.storage, self.users, self.smtp, self.submit = storage, users, smtp, submit
        self.auth_pause_until = datetime.min.replace(tzinfo=UTC)
        self.files = files
        self.archive = archive

    async def recover(self, db, now):
        # A dead process may have handed DATA to SMTP. Never resend that case.
        await db.execute(update(EmailDelivery).where(
            EmailDelivery.status == "submitting", EmailDelivery.lease_until < now
        ).values(status="unknown", error="Процесс прервался во время SMTP; автоматический повтор запрещён", lease_until=None))
        await db.execute(update(EmailDelivery).where(
            EmailDelivery.status == "preparing", EmailDelivery.lease_until < now
        ).values(status="retrying", available_at=now, lease_until=None))
        await db.execute(update(EmailDispatch).where(
            EmailDispatch.status == "planning", EmailDispatch.lease_until < now
        ).values(status="retrying", available_at=now, lease_until=None))

    async def allowed(self, db, job):
        if not job or job.status in {"cancelled", "failed"} or not has_email_actor(job.actor_id):
            return False
        b = await db.get(Broadcast, job.broadcast_id)
        if b:
            await db.refresh(b)
        if b and b.recurrence_id:
            recurrence = await db.get(BroadcastRecurrence, b.recurrence_id)
            if recurrence:
                await db.refresh(recurrence)
            if not recurrence or not recurrence.email_enabled or recurrence.email_actor_id != job.actor_id:
                return False
            source = await db.get(Broadcast, recurrence.broadcast_id)
            if source:
                await db.refresh(source)
            if not source or not source.email_enabled or not has_email_actor(source.email_actor_id):
                return False
        is_self_test = bool(
            job.dispatch_key.startswith("test:")
            and job.snapshot.get("test_profile_id") == job.actor_id
            and job.snapshot.get("targets") == [
                {"type": "person", "id": job.actor_id, "variables": {}, "row": None}
            ]
        )
        return bool(b and b.email_enabled and
                    (b.email_actor_id == job.actor_id or is_self_test) and
                    b.status not in {"cancelled", "revoked"})

    async def plan_one(self):
        now = datetime.now(UTC)
        async with self.storage.database.session() as db:
            await self.recover(db, now)
            job = await db.scalar(select(EmailDispatch).where(
                EmailDispatch.status.in_(PENDING), EmailDispatch.available_at <= now
            ).order_by(EmailDispatch.id).with_for_update(skip_locked=True).limit(1))
            if not job:
                await db.commit()
                return False
            if not await self.allowed(db, job):
                job.status, job.error = "cancelled", "Почтовая отправка отменена или отключена"
                await db.commit()
                return True
            if job.attempts >= 5:
                job.status, job.error = "failed", "Превышено число попыток подготовки почты"
                await db.commit()
                return True
            job.status, job.lease_until = "planning", now + timedelta(minutes=5)
            lease = job.lease_until
            job.attempts += 1
            await db.commit()
            try:
                # All recipient rows commit together. A dependency failure cannot
                # leave half a plan and produce duplicates on the next attempt.
                await freeze_attachment(self.files, job)
                await plan_dispatch(db, self.users, job)
                await db.commit()
            except Exception as exc:
                jid = job.id
                await db.rollback()
                if isinstance(exc, LeaseLostError):
                    return True
                job = await db.scalar(select(EmailDispatch).where(EmailDispatch.id == jid).with_for_update().execution_options(populate_existing=True))
                if not job or job.status != "planning" or not same_lease(job.lease_until, lease):
                    return True
                permanent = isinstance(exc, (ValueError, PermissionError))
                job.status = "failed" if permanent or job.attempts >= 5 else "retrying"
                job.error = str(exc) if permanent else "Сервис почтовой аудитории временно недоступен"
                job.available_at, job.lease_until = now + backoff(job.attempts), None
                await db.commit()
            return True

    async def send_one(self):
        now = datetime.now(UTC)
        if now < self.auth_pause_until:
            return False
        async with self.storage.database.session() as db:
            # An unavailable IMAP server must not multiply attachment MIME
            # storage by an unlimited audience. Queue SMTP after at most 16
            # accepted copies awaiting archival; messenger workers are separate.
            backlog = await db.scalar(select(func.count()).select_from(EmailDelivery).where(
                EmailDelivery.smtp_message.is_not(None),
                (EmailDelivery.status.in_({"unknown", "submitting"})) |
                ((EmailDelivery.status == "smtp_accepted") &
                 EmailDelivery.sent_copy_status.in_({"pending", "retrying", "archiving"}))))
            if backlog >= 16:
                return False
            delivery = await db.scalar(select(EmailDelivery).where(
                EmailDelivery.status.in_(PENDING), EmailDelivery.available_at <= now
            ).order_by(EmailDelivery.id).with_for_update(skip_locked=True).limit(1))
            if not delivery:
                return False
            job = await db.get(EmailDispatch, delivery.dispatch_id)
            if not await self.allowed(db, job):
                delivery.status, delivery.error = "cancelled", "Почтовая отправка отменена или отключена"
                await db.commit()
                return True
            if delivery.attempts >= 5:
                delivery.status, delivery.error = "failed", "Превышено число попыток отправки почты"
                await db.commit()
                return True
            delivery.status, delivery.lease_until = "preparing", now + timedelta(minutes=5)
            lease = delivery.lease_until
            delivery.attempts += 1
            await db.commit()
            submission_started = False
            submission_lease = None
            try:
                if delivery.alias_address:
                    from src.services.email_routed_outbox import email_items, new_delivery
                    from src.services.mail_alias_routing import CONTROL_ADDRESS
                    live = await self.users.resolve_email_audience(email_items(job.snapshot), job.actor_id)
                    current = {}
                    for person in live["recipients"]:
                        ambiguous = {str(v).strip().casefold() for v in person.get("ambiguous_emails", [])}
                        for raw in person.get("emails", []):
                            try:
                                address = normalize_address(raw).casefold()
                                if address not in ambiguous:
                                    current.setdefault(int(person["profile_id"]), set()).add(address)
                            except (ValueError, TypeError, AttributeError):
                                pass
                    catalog = await self.users.resolve_mailing_catalog(job.actor_id)
                    alias = next((a for a in catalog["aliases"] if a["address"] == delivery.alias_address), None)
                    covered = delivery.covered_recipients or []
                    covered_addresses = {r["address"] for r in covered}
                    valid = bool(alias and alias.get("verified") is True and
                        alias.get("fingerprint") == delivery.alias_fingerprint and
                        set(alias.get("canonical_recipients", [])) - {CONTROL_ADDRESS} == covered_addresses - {CONTROL_ADDRESS} and
                        all(any(r["address"] in current.get(pid, set()) for pid in r.get("profile_ids", [r["profile_id"]])) for r in covered))
                    if not valid:
                        # Atomically replace an UNSENT stale alias by allowed
                        # canonical direct deliveries. Accepted aliases never
                        # enter this branch and cannot be duplicated on restart.
                        await db.refresh(delivery, with_for_update=True)
                        if delivery.status != "preparing" or not same_lease(delivery.lease_until, lease):
                            return True
                        await db.refresh(job)
                        if not await self.allowed(db, job):
                            raise PermissionError("Почтовая отправка отменена или отключена")
                        for member in covered:
                            allowed_pids = [pid for pid in member.get("profile_ids", [member["profile_id"]])
                                            if member["address"] in current.get(pid, set())]
                            if not allowed_pids:
                                continue
                            digest = hashlib.sha256(member["address"].encode()).hexdigest()
                            db.add(new_delivery(job, f"fallback:{delivery.id}:{digest}",
                                address=member["address"], content=delivery.content,
                                profile_id=allowed_pids[0], recipient_name=member.get("name", ""), covered_recipients=[member]))
                        delivery.status, delivery.lease_until = "skipped", None
                        delivery.error = "Состав списка изменился; разрешённые получатели поставлены в очередь напрямую"
                        await db.commit()
                        return True
                    addresses = {delivery.alias_address.casefold()}
                elif delivery.group_id is not None:
                    live = await self.users.resolve_group_email_audience([delivery.group_id], job.actor_id)
                    addresses = set()
                    for group in live["groups"]:
                        if group["group_id"] != delivery.group_id or group.get("ambiguous"):
                            continue
                        try:
                            normalized = normalize_address(group.get("mailing_email") or "").casefold()
                            if normalized.endswith("-iripnews@mirea.ru"):
                                addresses.add(normalized)
                        except (ValueError, TypeError, AttributeError):
                            pass
                else:
                    # Re-resolve the ORIGINAL audience, not a generic person
                    # lookup: a mixed staff/student must still have the selected
                    # student enrollment when a saved job finally sends.
                    from src.services.email_outbox import audience_items
                    targets = job.snapshot.get("targets") or []
                    items = audience_items(targets)
                    if job.snapshot.get("routing_version") == 2:
                        from src.services.email_routed_outbox import email_items
                        items = email_items(job.snapshot)
                    elif job.snapshot.get("chat_personal_email"):
                        items.extend({"type": "study_group", "ids": [t["group_id"]]}
                                     for t in targets if t["type"] == "conversation" and t.get("group_id"))
                    live = await self.users.resolve_email_audience(items, job.actor_id)
                    addresses = set()
                    selected_ids = {delivery.profile_id}
                    if job.snapshot.get("routing_version") == 2:
                        selected_ids.update(pid for r in (delivery.covered_recipients or []) for pid in r.get("profile_ids", []))
                    for recipient in live["recipients"]:
                        if recipient.get("profile_id") not in selected_ids:
                            continue
                        ambiguous = {str(a).strip().casefold() for a in recipient.get("ambiguous_emails", [])}
                        for address in recipient.get("emails", []):
                            try:
                                normalized = normalize_address(address).casefold()
                                if normalized not in ambiguous:
                                    addresses.add(normalized)
                            except (ValueError, TypeError, AttributeError):
                                pass
                if delivery.address.casefold() not in addresses:
                    raise RecipientSuppressed("Адрес или доступ к получателю изменился; письмо пропущено")
                snapshot = job.snapshot
                attachments = [(snapshot.get("filename") or "attachment", snapshot.get("content_type") or
                                "application/octet-stream", job.attachment)] if job.attachment is not None else []
                message = build_message(recipient=delivery.address, subject=snapshot["title"],
                                        content=delivery.content, message_id=delivery.message_id,
                                        attachments=attachments)
                # Freezes Date and generated multipart boundaries. SMTP's
                # send_message serializer emits these same canonical CRLF bytes.
                mime = message.as_bytes(policy=policy.SMTP)
                # Refresh cancellation after dependency/MIME work, immediately
                # before committing the irrevocable submission boundary.
                await db.refresh(job)
                if not await self.allowed(db, job):
                    raise PermissionError("Почтовая отправка отменена или отключена")
                # The global database lock is retained until the SAME commit as
                # submitting. A crash/unknown after this point keeps its slot.
                # No quota wait counts as an attempt or holds a delivery lease.
                quota = await reserve_recipient(db, delivery.address)
                if not quota.allowed:
                    await db.execute(update(EmailDelivery).where(
                        EmailDelivery.id == delivery.id, EmailDelivery.status == "preparing",
                        EmailDelivery.lease_until == lease,
                    ).values(status="retrying", available_at=quota.resets_at,
                             attempts=EmailDelivery.attempts - 1, lease_until=None,
                             error=QUOTA_DEFERRED_ERROR))
                    await db.commit()
                    return True
                # MAIL, RCPT, DATA and its final reply each have a socket wait.
                # Recovery must not steal a still-running submission.
                submission_lease = datetime.now(UTC) + timedelta(seconds=max(300, 4 * self.smtp.submission_timeout + 60))
                claimed = await db.scalar(update(EmailDelivery).where(
                    EmailDelivery.id == delivery.id, EmailDelivery.status == "preparing",
                    EmailDelivery.lease_until == lease,
                ).values(status="submitting", lease_until=submission_lease, smtp_message=mime).returning(EmailDelivery.id))
                if claimed is None:
                    await db.rollback()
                    return True
                await db.commit()
                submission_started = True
                result = await asyncio.to_thread(self.submit, replace(self.smtp, quota_date=quota.quota_date), message)
                values = {"status": result.status, "error": result.error, "lease_until": None}
                if result.status == "smtp_accepted":
                    values["accepted_at"] = datetime.now(UTC)
                elif result.status == "quota_deferred":
                    # Transport guarantees this is BEFORE send_message/DATA.
                    # Recheck the new day's ledger now, not one day later.
                    values.update(status="retrying", available_at=datetime.now(UTC),
                                  attempts=EmailDelivery.attempts - 1)
                elif result.status == "retrying":
                    values["status"] = "failed" if delivery.attempts >= 5 else "retrying"
                    values["available_at"] = datetime.now(UTC) + backoff(delivery.attempts)
                if result.status not in {"smtp_accepted", "unknown"}:
                    values["smtp_message"] = None
                if result.category in {"authentication", "tls", "configuration"}:
                    # A wrong secret/certificate must not hammer AUTH for the
                    # entire audience; protect the mailbox from lockout.
                    self.auth_pause_until = datetime.now(UTC) + timedelta(minutes=15)
                await db.execute(update(EmailDelivery).where(
                    EmailDelivery.id == delivery.id, EmailDelivery.status == "submitting",
                    EmailDelivery.lease_until == submission_lease,
                ).values(**values))
                await db.commit()
            except Exception as exc:
                did = delivery.id
                # Once status=submitting was committed, any local failure is
                # uncertain, including a failure to persist SMTP's acceptance.
                await db.rollback()
                delivery = await db.scalar(select(EmailDelivery).where(EmailDelivery.id == did).with_for_update().execution_options(populate_existing=True))
                expected_status = "submitting" if submission_started else "preparing"
                expected_lease = submission_lease if submission_started else lease
                if not delivery or delivery.status != expected_status or not same_lease(delivery.lease_until, expected_lease):
                    return True
                if submission_started:
                    delivery.status, delivery.error = "unknown", "Не удалось зафиксировать результат SMTP; автоматический повтор запрещён"
                else:
                    permanent = isinstance(exc, (ValueError, PermissionError))
                    delivery.status = "skipped" if isinstance(exc, RecipientSuppressed) else "failed" if permanent or delivery.attempts >= 5 else "retrying"
                    delivery.error = str(exc) if permanent else "Подготовка почты временно недоступна"
                    delivery.available_at = datetime.now(UTC) + backoff(delivery.attempts)
                delivery.lease_until = None
                await db.commit()
            return True

    async def archive_one(self):
        """Independent accepted-mail history operation. Never calls SMTP."""
        now = datetime.now(UTC)
        async with self.storage.database.session() as db:
            await db.execute(update(EmailDelivery).where(
                EmailDelivery.sent_copy_status == "archiving", EmailDelivery.sent_copy_lease_until < now,
            ).values(sent_copy_status="retrying", sent_copy_available_at=now, sent_copy_lease_until=None))
            delivery = await db.scalar(select(EmailDelivery).join(
                EmailDispatch, EmailDispatch.id == EmailDelivery.dispatch_id
            ).where(EmailDelivery.status == "smtp_accepted", EmailDispatch.actor_id > 0,
                    EmailDelivery.sent_copy_status.in_(PENDING), EmailDelivery.sent_copy_available_at <= now
            ).order_by(EmailDelivery.id).with_for_update(skip_locked=True).limit(1))
            if delivery is None:
                await db.commit()
                return False
            if delivery.sent_copy_attempts >= 5:
                delivery.sent_copy_status = "failed"
                delivery.sent_copy_error = "Превышено число попыток сохранения в «Отправленные»; письмо уже отправлено"
                delivery.smtp_message = None
                await db.commit()
                return True
            job = await db.get(EmailDispatch, delivery.dispatch_id)
            mime = delivery.smtp_message
            if mime is None:
                # Historical accepted rows predate canonical MIME storage. This
                # reconstructs their content, never re-submits an email. The
                # original self-test MIME can be restored by maintenance first.
                snapshot = job.snapshot
                attachments = [(snapshot.get("filename") or "attachment", snapshot.get("content_type") or
                                "application/octet-stream", job.attachment)] if job.attachment is not None else []
                try:
                    message = build_message(recipient=delivery.address, subject=snapshot["title"],
                                            content=delivery.content, message_id=delivery.message_id, attachments=attachments)
                    if delivery.accepted_at is not None:
                        message.replace_header("Date", format_datetime(delivery.accepted_at.replace(tzinfo=UTC)))
                    mime = message.as_bytes(policy=policy.SMTP)
                except ValueError:
                    delivery.sent_copy_status = "failed"
                    delivery.sent_copy_error = "Не удалось восстановить копию исторического письма"
                    await db.commit()
                    return True
            lease = now + timedelta(minutes=5)
            delivery.sent_copy_status, delivery.sent_copy_lease_until = "archiving", lease
            delivery.sent_copy_attempts += 1
            delivery.smtp_message = mime
            did, message_id, accepted_at, attempts = delivery.id, delivery.message_id, delivery.accepted_at, delivery.sent_copy_attempts
            await db.commit()
            try:
                result = await asyncio.to_thread(self.archive, self.smtp, message_id, mime, accepted_at or now)
                status = result.status
                if status not in {"saved", "retrying", "failed"}:
                    status = "retrying"
                if status == "retrying" and attempts >= 5:
                    status = "failed"
                values = {"sent_copy_status": status, "sent_copy_error": result.error,
                          "sent_copy_lease_until": None, "sent_copy_folder": result.folder,
                          "sent_copy_available_at": datetime.now(UTC) + backoff(attempts)}
                if status == "saved":
                    values.update(sent_copied_at=datetime.now(UTC), smtp_message=None, sent_copy_error="")
                elif status == "failed":
                    values["smtp_message"] = None
                await db.execute(update(EmailDelivery).where(
                    EmailDelivery.id == did, EmailDelivery.status == "smtp_accepted",
                    EmailDelivery.sent_copy_status == "archiving", EmailDelivery.sent_copy_lease_until == lease
                ).values(**values))
                await db.commit()
            except Exception:
                await db.rollback()
                await db.execute(update(EmailDelivery).where(
                    EmailDelivery.id == did, EmailDelivery.status == "smtp_accepted",
                    EmailDelivery.sent_copy_status == "archiving", EmailDelivery.sent_copy_lease_until == lease
                ).values(sent_copy_status="retrying", sent_copy_error="Сохранение копии временно недоступно",
                         sent_copy_available_at=datetime.now(UTC) + backoff(attempts), sent_copy_lease_until=None))
                await db.commit()
            return True


async def main():
    settings = get_settings()
    if not settings.email_enabled:
        raise RuntimeError("EMAIL_ENABLED выключен")
    password = Path(os.getenv("SMTP_PASSWORD_FILE", "/run/secrets/mirea_smtp_password")).read_text(encoding="utf-8").strip()
    storage = Storage(settings)
    users = UsersClient.from_settings(settings)
    files = FilesClient.from_settings(settings)
    worker = EmailWorker(storage, users, SmtpConfig(password=password), files=files)
    try:
        while True:
            await worker.plan_one()
            await worker.send_one()
            await worker.archive_one()
            await asyncio.sleep(max(2, float(os.getenv("EMAIL_INTERVAL_SECONDS", "2"))))
    finally:
        await users.close()
        await files.close()
        await storage.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
