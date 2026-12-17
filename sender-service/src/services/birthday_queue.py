"""Annual MAX study-group greetings with durable, conservative send semantics."""
from __future__ import annotations

import calendar
import hashlib
import html
import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.db.models import BirthdayChatSlot, BirthdayDelivery, BirthdayMedia, BirthdaySchedule, Conversation
from src.services.callback_replies import message_ids
from src.services.template_engine import TemplateEngine

log = logging.getLogger(__name__)
MOSCOW = ZoneInfo("Europe/Moscow")
CATCHUP = timedelta(hours=1)


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def next_morning(now: datetime) -> datetime:
    local = utc(now).astimezone(MOSCOW)
    result = local.replace(hour=8, minute=0, second=0, microsecond=0)
    if result <= local:
        result += timedelta(days=1)
    return result.astimezone(UTC)


def birthday_on(birth_date, on: date) -> bool:
    try:
        born = date.fromisoformat(str(birth_date))
    except (ValueError, TypeError):
        return False
    if born > on:
        return False
    day = 28 if born.month == 2 and born.day == 29 and not calendar.isleap(on.year) else born.day
    return (born.month, day) == (on.month, on.day)


def _positive(value) -> int | None:
    if isinstance(value, bool):
        return None
    raw = str(value or "")
    return int(raw) if len(raw) <= 19 and raw.isascii() and raw.isdecimal() and 0 < int(raw) <= 2**63-1 else None


def valid_candidate(row, on: date) -> bool:
    return (isinstance(row, dict) and row.get("birthday_greetings_enabled") is True
        and row.get("is_active", True) is True and row.get("verified_student", True) is True
        and _positive(row.get("profile_id")) is not None and _positive(row.get("study_group_id")) is not None
        and birthday_on(row.get("birth_date"), on)
        and all(isinstance(row.get(key), str) and 0 < len(row[key].strip()) <= 255
            and row[key].isprintable()
            for key in ("first_name", "last_name")))


def greeting(row) -> str:
    official = " ".join(row[key].strip() for key in ("first_name", "last_name"))
    addressee = html.escape(official)
    user_id = _positive(row.get("max_user_id"))
    if user_id:
        # The MAX profile label follows the official database name inline.
        name = " ".join(str(row.get(key) or "").strip() for key in ("max_first_name", "max_last_name")).strip()
        if name:
            addressee += " " + TemplateEngine.max_profile_anchor(user_id, name)
        else:
            addressee += " " + TemplateEngine.max_profile_anchor(user_id, "Профиль в MAX")
            log.warning("Birthday MAX profile label unavailable: profile_id=%s", row.get("profile_id"))
    result = (f"🎉 {addressee}, с днём рождения! 🎂\n\n"
        "Желаем ярких идей, крутых возможностей и верных друзей рядом. "
        "Пусть учёба даётся легче, проекты радуют результатом, а на отдых и любимые дела "
        "всегда хватает времени. Смело мечтай — всё получится! ✨")
    if len(result) > 2800:
        raise ValueError("Birthday greeting exceeds the single-message limit")
    return result


class BirthdayQueue:
    def __init__(self, session, users, maximum, *, card_path, bot_id: int, enabled=False, clock=None):
        self.session, self.users, self.maximum = session, users, maximum
        self.card_path, self.bot_id, self.enabled = Path(card_path), bot_id, enabled
        self.clock = clock or (lambda: datetime.now(UTC))

    def _insert(self, model):
        dialect = self.session.bind.dialect.name
        if dialect not in {"postgresql", "sqlite"}:
            raise RuntimeError("Birthday queue requires PostgreSQL or isolated SQLite tests")
        return (pg_insert if dialect == "postgresql" else sqlite_insert)(model)

    async def _activation(self, now):
        await self.session.execute(self._insert(BirthdaySchedule).values(id=1, enabled=False).on_conflict_do_nothing())
        state = await self.session.scalar(select(BirthdaySchedule).where(BirthdaySchedule.id == 1)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if state is None:
            await self.session.commit()
            return None
        state.last_tick_at = now
        if not self.enabled:
            state.enabled = False
        elif not state.enabled:
            state.enabled, state.first_due_at = True, next_morning(now)
            state.last_error = ""
        await self.session.commit()
        return state.first_due_at if state.enabled else None

    async def plan(self, now: datetime) -> int:
        if not self.enabled:
            return 0
        local = utc(now).astimezone(MOSCOW)
        due = local.replace(hour=8, minute=0, second=0, microsecond=0).astimezone(UTC)
        if not due <= now < due + CATCHUP:
            return 0
        # Serialize planners; network failures keep the day retryable.
        state = await self.session.scalar(select(BirthdaySchedule).where(BirthdaySchedule.id == 1)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if state is None:
            await self.session.commit()
            return 0
        if not state.enabled or state.first_due_at is None or utc(state.first_due_at) > now:
            await self.session.commit()
            return 0
        count = 0
        try:
            rows = await self.users.birthday_candidates(local.date())
            rows = [row for row in rows if valid_candidate(row, local.date())]
            groups = {int(row["study_group_id"]) for row in rows}
            chats = (await self.session.scalars(select(Conversation).where(Conversation.channel == "max",
                Conversation.chat_type.in_(("chat", "")), Conversation.is_active.is_(True), Conversation.bot_status == "active",
                Conversation.study_group_id.in_(groups)))).all()
            by_group = {chat.study_group_id: chat for chat in chats}
            for candidate in rows:
                chat = by_group.get(int(candidate["study_group_id"]))
                if chat is None or not self._chat_address(chat.max_chat_id):
                    continue
                created = await self.session.scalar(self._insert(BirthdayDelivery).values(
                    profile_id=int(candidate["profile_id"]), occurrence_year=local.year,
                    occurrence_date=local.date(), study_group_id=chat.study_group_id,
                    conversation_id=chat.id, max_chat_id=chat.max_chat_id,
                    available_at=due, deadline_at=due+CATCHUP).on_conflict_do_nothing().returning(BirthdayDelivery.id))
                count += created is not None
            state.last_planned_date, state.last_error = local.date(), ""
            await self.session.commit()
        except Exception as exc:
            await self.session.rollback()
            await self.session.execute(update(BirthdaySchedule).where(BirthdaySchedule.id == 1)
                .values(last_error=f"Birthday planning: {type(exc).__name__}"))
            await self.session.commit()
            log.warning("Birthday planning deferred: %s", type(exc).__name__)
        return count

    @staticmethod
    def _chat_address(value):
        value = str(value or "")
        return bool(re.fullmatch(r"-?[0-9]{1,19}", value)) and int(value) != 0 and -(2**63) <= int(value) <= 2**63-1

    async def _media(self, now, *, live_clock=False):
        if not _positive(self.bot_id):
            raise ValueError("BIRTHDAY_MAX_BOT_ID is required")
        content = self.card_path.read_bytes()
        if not content.startswith(b"\x89PNG\r\n\x1a\n") or not 0 < len(content) <= 8*1024*1024:
            raise ValueError("Birthday card must be a PNG up to8MiB")
        digest = hashlib.sha256(content).hexdigest()
        await self.session.execute(self._insert(BirthdayMedia).values(bot_id=self.bot_id, sha256=digest).on_conflict_do_nothing())
        media = await self.session.scalar(select(BirthdayMedia).where(BirthdayMedia.bot_id == self.bot_id,
            BirthdayMedia.sha256 == digest).with_for_update().execution_options(populate_existing=True))
        if not media.token:
            result = await self.maximum.upload_media("image", filename=self.card_path.name, content=content, content_type="image/png")
            token = result.get("token") if isinstance(result, dict) else None
            if not token and isinstance(result, dict):
                token = next((v.get("token") for v in (result.get("photos") or {}).values()
                    if isinstance(v, dict) and v.get("token")), None)
            if not isinstance(token, str) or not token:
                raise ValueError("MAX upload returned no image token")
            finished = utc(self.clock()) if live_clock else now
            media.token, media.ready_at = token, finished + timedelta(seconds=5)
        return media

    async def _defer(self, row, now, reason):
        row.preparation_attempts += 1
        row.status, row.lease_until, row.claim_token = "pending", None, None
        row.available_at = now + timedelta(seconds=min(300, 15*2**min(row.preparation_attempts, 4)))
        row.last_error = reason
        await self.session.commit()

    async def deliver(self, delivery_id: int, *, now=None):
        live_clock = now is None
        now = utc(self.clock() if live_clock else now)
        row = await self.session.scalar(select(BirthdayDelivery).where(BirthdayDelivery.id == delivery_id)
            .with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if row is None:
            return
        if row.status == "sending":
            if row.lease_until is None or utc(row.lease_until) <= now:
                row.status, row.last_error = "send_unknown", "Worker stopped before delivery acknowledgement; automatic replay forbidden"
            await self.session.commit()
            return
        if row.status != "pending" or utc(row.available_at) > now:
            await self.session.commit()
            return
        if not self.enabled:
            await self.session.commit()
            return
        first_due = await self.session.scalar(select(BirthdaySchedule.first_due_at).where(
            BirthdaySchedule.id == 1, BirthdaySchedule.enabled.is_(True)))
        local_due = now.astimezone(MOSCOW).replace(hour=8, minute=0, second=0, microsecond=0).astimezone(UTC)
        if first_due is None or utc(first_due) > now or now < local_due:
            await self.session.commit()
            return
        if utc(row.deadline_at) <= now or row.occurrence_date != now.astimezone(MOSCOW).date():
            row.status, row.last_error = "expired", "Birthday delivery window closed"
            await self.session.commit()
            return
        try:
            # Complete reusable media preparation before the final live user and
            # binding checks; an upload may take long enough for opt-out to change.
            media = await self._media(now, live_clock=live_clock)
            row.card_sha256 = media.sha256
            if media.ready_at and utc(media.ready_at) > now:
                row.available_at = utc(media.ready_at)
                await self.session.commit()
                return
            candidates = await self.users.birthday_candidates(row.occurrence_date, row.profile_id)
            candidate = next((p for p in candidates if valid_candidate(p, row.occurrence_date)
                and int(p["profile_id"]) == row.profile_id and int(p["study_group_id"]) == row.study_group_id), None)
            chat = await self.session.scalar(select(Conversation).where(Conversation.id == row.conversation_id,
                Conversation.max_chat_id == row.max_chat_id, Conversation.study_group_id == row.study_group_id,
                Conversation.channel == "max", Conversation.chat_type.in_(("chat", "")), Conversation.is_active.is_(True),
                Conversation.bot_status == "active").execution_options(populate_existing=True))
            if candidate is None or chat is None or not self._chat_address(row.max_chat_id):
                row.status, row.last_error = "skipped", "Preference, enrollment or active MAX group binding changed"
                await self.session.commit()
                return
            if not chat.chat_type:
                # Legacy MAX snapshots lack type. Confirm the exact group with
                # MAX before any message submission; never infer a DM as a group.
                verified = await self.maximum.get_chat(row.max_chat_id)
                snapshot = verified.get("chat") or {}
                if verified.get("status") not in ("ok", "not_found") or (
                    verified.get("status") == "ok" and (
                        verified.get("bot_is_member") is not True and verified.get("bot_is_member") is not False
                        or snapshot.get("type") not in ("chat", "dialog", "channel")
                        or snapshot.get("chat_id") is None)):
                    raise ValueError("MAX group verification unavailable")
                if (verified.get("status") != "ok" or verified.get("bot_is_member") is not True
                    or snapshot.get("type") != "chat"
                    or str(snapshot.get("chat_id")) != str(row.max_chat_id)):
                    row.status, row.last_error = "skipped", "MAX did not confirm the exact study-group chat"
                    await self.session.commit()
                    return
            row.body = greeting(candidate)
            attachments = [{"type": "image", "payload": {"token": media.token}}]
            await self.session.execute(self._insert(BirthdayChatSlot).values(max_chat_id=row.max_chat_id,
                next_send_at=now).on_conflict_do_nothing())
            slot = await self.session.scalar(select(BirthdayChatSlot).where(BirthdayChatSlot.max_chat_id == row.max_chat_id)
                .with_for_update().execution_options(populate_existing=True))
            if live_clock:
                now = utc(self.clock())
            if utc(row.deadline_at) <= now:
                row.status, row.last_error = "expired", "Birthday window closed during preparation"
                await self.session.commit()
                return
            if utc(slot.next_send_at) > now:
                row.available_at = utc(slot.next_send_at)
                await self.session.commit()
                return
            # Reserving the slot and committing send intent is one transaction.
            slot.next_send_at = now + timedelta(milliseconds=600)
        except Exception as exc:
            await self._defer(row, now, f"Before message submission: {type(exc).__name__}")
            return
        claim = str(uuid4())
        target, body = {"chat_id": row.max_chat_id}, row.body
        row.status, row.claim_token = "sending", claim
        row.lease_until, row.attempts = now+timedelta(minutes=10), row.attempts+1
        await self.session.commit()  # Durable intent precedes the external effect.
        row = await self.session.scalar(select(BirthdayDelivery).where(BirthdayDelivery.id == delivery_id)
            .with_for_update().execution_options(populate_existing=True))
        if row is None or row.status != "sending" or row.claim_token != claim:
            await self.session.commit()
            return
        if live_clock and utc(self.clock()) >= utc(row.deadline_at):
            # This invocation knows no POST was made, so cancelling its own
            # persisted intent is safe even if acquiring the lock took too long.
            row.status, row.last_error = "expired", "Birthday window closed before submission"
            row.lease_until, row.claim_token = None, None
            await self.session.commit()
            return
        try:
            response = await self.maximum.send_with_attachment_retry(target, body, attachments=attachments)
            ids = message_ids(response)
            row.message_ids = ids
            if len(ids) != 1:
                raise RuntimeError("MAX returned no unique message acknowledgement")
            row.status, row.sent_at, row.last_error = "sent", utc(self.clock()) if live_clock else now, ""
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            # The internal client exhausted only failures before it reached bot-service.
            await self._defer(row, now, f"Not submitted to bot-service: {type(exc).__name__}")
            return
        except Exception as exc:
            row.status, row.last_error = "send_unknown", f"Unconfirmed MAX outcome: {type(exc).__name__}; automatic replay forbidden"
            log.error("Birthday outcome unknown: delivery=%s, error=%s", row.id, type(exc).__name__)
        row.lease_until, row.claim_token = None, None
        await self.session.commit()

    async def tick(self, *, now=None, limit=20):
        live_clock = now is None
        now = utc(self.clock() if live_clock else now)
        first_due = await self._activation(now)
        await self.session.execute(update(BirthdayDelivery).where(BirthdayDelivery.status == "sending",
            or_(BirthdayDelivery.lease_until.is_(None), BirthdayDelivery.lease_until <= now))
            .values(status="send_unknown", last_error="Expired sending intent; automatic replay forbidden")
            .execution_options(synchronize_session="fetch"))
        await self.session.execute(update(BirthdayDelivery).where(BirthdayDelivery.status == "pending",
            BirthdayDelivery.deadline_at <= now).values(status="expired", last_error="Birthday delivery window closed")
            .execution_options(synchronize_session="fetch"))
        await self.session.commit()
        planned = await self.plan(now) if self.enabled and first_due and utc(first_due) <= now else 0
        ids = list(await self.session.scalars(select(BirthdayDelivery.id).where(BirthdayDelivery.status == "pending",
            BirthdayDelivery.available_at <= now).order_by(BirthdayDelivery.available_at, BirthdayDelivery.id).limit(limit))) if self.enabled and first_due and utc(first_due) <= now else []
        await self.session.commit()
        for delivery_id in ids:
            try:
                await self.deliver(delivery_id, now=None if live_clock else now)
            except Exception:
                await self.session.rollback()
                log.exception("Birthday delivery failed: delivery=%s", delivery_id)
        return {"planned": planned, "processed": len(ids), "first_due_at": utc(first_due).isoformat() if first_due else None}
