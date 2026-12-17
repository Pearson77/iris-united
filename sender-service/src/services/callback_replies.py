"""Broadcast callback outbox; independent of broadcast message edit/recall."""
from __future__ import annotations
import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from sqlalchemy import and_, or_, select
from src.config import get_settings
from src.db.models import CallbackReply

logger = logging.getLogger(__name__)


def message_ids(packet: Any) -> list[str]:
    """Only message IDs; never accidentally collect a recipient's user/chat id."""
    found = []
    if isinstance(packet, list):
        for item in packet:
            found.extend(message_ids(item))
    elif isinstance(packet, dict):
        for key in ("mid", "message_id", "messageId"):
            if packet.get(key) not in (None, ""):
                found.append(str(packet[key]))
                break
        else:
            for key in ("message", "body", "responses", "result"):
                if key in packet:
                    found.extend(message_ids(packet[key]))
    return list(dict.fromkeys(found))


def bonus_text(result: dict | None) -> str:
    result = result or {}
    status = result.get("status")
    if status == "awarded" and isinstance(result.get("points"), int) and result["points"] > 0:
        n = result["points"]
        word = "бонус" if n % 10 == 1 and n % 100 != 11 else "бонуса" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else "бонусов"
        return f"Вам начислено {n} {word} за инициативность. В скором времени вы сможете обменять их на сувениры института."
    if status == "already_awarded":
        return "Бонусы за этот опрос уже начислены ранее."
    if status == "no_semester":
        return "Бонусы за инициативность не начислены: сейчас нет открытого семестра."
    if status == "not_student":
        return "Бонусы за инициативность за этот опрос начисляются только студентам."
    if status == "not_found":
        return "Начисление бонусов не подтверждено: профиль не найден."
    return "Начисление бонусов за инициативность пока не подтверждено. Повторная проверка будет выполнена автоматически."


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class CallbackReplyService:
    def __init__(self, session, channels, proactive_client=None, *, ttl=None):
        self.session = session
        self.channels = channels
        self.proactive_client = proactive_client
        self.ttl = ttl if ttl is not None else get_settings().callback_group_ttl_seconds

    async def _award(self, row, now):
        row.award_attempts += 1
        try:
            if self.proactive_client is None:
                result = {"status": "unavailable", "points": 0}
            else:
                result = await self.proactive_client.survey_answer_result(
                    broadcast_id=row.broadcast_id, profile_id=row.profile_id,
                    points=row.survey_points, title=row.survey_title)
            row.award_result = result
            row.award_pending = result.get("status") == "unavailable"
        except Exception:
            logger.exception("Callback award failed: reply=%s", row.id)
            row.award_result = {"status": "unavailable", "points": 0}
            row.award_pending = True
        row.award_available_at = now + timedelta(seconds=min(3600, 30 * 2 ** min(row.award_attempts, 7)))

    async def deliver(self, reply_id: int, *, now=None) -> CallbackReply | None:
        now = now or datetime.now(UTC)
        row = await self.session.scalar(select(CallbackReply).where(CallbackReply.id == reply_id).with_for_update(skip_locked=True).execution_options(populate_existing=True))
        if row is None:
            return None
        if row.award_pending and utc(row.award_available_at) <= now:
            await self._award(row, now)
        if row.status == "pending" and utc(row.available_at) <= now:
            channel = self.channels.get(row.channel)
            target = {"chat_id": row.chat_id} if row.chat_id else {"user_id": row.user_id}
            if row.thread_id is not None and row.channel == "telegram":
                target["message_thread_id"] = row.thread_id
            body = row.reply_text
            if row.survey_points:
                body += "\n\n" + bonus_text(row.award_result)
            # Persist send intent before contacting the external messenger. If the
            # process dies after sending, recovery must not blindly send a duplicate.
            row.status = "sending"
            row.attempts += 1
            row.available_at = now + timedelta(minutes=10)
            await self.session.commit()
            row = await self.session.scalar(select(CallbackReply).where(CallbackReply.id == reply_id).with_for_update().execution_options(populate_existing=True))
            if row is None:
                return None
            try:
                response = await asyncio.wait_for(channel.client.send_message(target, body, keyboard=row.keyboard), timeout=90)
                ids = message_ids(response)
                if not ids:
                    raise RuntimeError("Messenger returned no message IDs; send outcome needs investigation")
                row.message_ids = ids
                row.sent_at = datetime.now(UTC)
                row.available_at = row.sent_at
                row.delete_at = row.sent_at + timedelta(seconds=self.ttl) if row.chat_id else None
                row.status = "sent" if row.chat_id else "done"
                row.last_error = ""
            except Exception as exc:
                # A timeout/502 may happen after delivery. Retrying it could leak
                # extra untracked group messages. Keep an explicit alert state.
                row.status = "send_unknown"
                row.last_error = str(exc)[:1000]
                logger.exception("Callback reply send outcome unknown: reply=%s", row.id)
        elif row.status == "sending" and utc(row.available_at) <= now:
            row.status = "send_unknown"
            row.last_error = "Sender restarted before delivery confirmation; do not resend automatically"
            logger.error("Unconfirmed callback reply: reply=%s", row.id)
        elif row.status == "sent" and row.delete_at and utc(row.delete_at) <= now and utc(row.available_at) <= now:
            remaining = list(row.message_ids)
            row.attempts += 1
            channel = self.channels.get(row.channel)
            for mid in list(remaining):
                try:
                    result = await asyncio.wait_for(channel.delete(mid, chat_id=row.chat_id), timeout=20)
                    if isinstance(result, dict) and result.get("success") is False:
                        raise RuntimeError(str(result.get("message") or "Deletion rejected"))
                except Exception as exc:
                    error = str(exc).lower()
                    # Only definite 'this message is absent' responses are success;
                    # a missing chat, missing permissions, 403 or generic 404 are not.
                    if not any(marker in error for marker in ("message to delete not found", "message.not.found", "message_not_found")):
                        row.last_error = str(exc)[:1000]
                        row.available_at = now + timedelta(seconds=min(300, 10 * 2 ** min(row.attempts, 5)))
                        logger.warning("Callback reply delete retry: reply=%s", row.id)
                        break
                remaining.remove(mid)
                row.message_ids = list(remaining)
                await self.session.flush()
                if row.channel == "max":
                    await asyncio.sleep(0.55)
            if not remaining:
                row.status = "done"
                row.last_error = ""
        await self.session.commit()
        return row

    async def tick(self, *, now=None, limit=30):
        now = now or datetime.now(UTC)
        ids = list(await self.session.scalars(select(CallbackReply.id).where(or_(
            and_(CallbackReply.status.in_(["pending", "sending"]), CallbackReply.available_at <= now),
            and_(CallbackReply.status == "sent", CallbackReply.delete_at <= now, CallbackReply.available_at <= now),
            and_(CallbackReply.award_pending.is_(True), CallbackReply.award_available_at <= now),
        )).order_by(CallbackReply.delete_at.asc().nulls_last(), CallbackReply.id).limit(limit)))
        await self.session.commit()
        for reply_id in ids:
            try:
                await self.deliver(reply_id, now=now)
            except Exception:
                await self.session.rollback()
                logger.exception("Callback outbox job failed: reply=%s", reply_id)
        return {"processed": len(ids)}
