"""Global, durable quota for the one shared SMTP account.

The accounting boundary is the start of SMTP send_message, not its eventual
response. Reserve with the delivery's submitting transition in ONE transaction;
do not release a reservation on SMTP failure/unknown. All authors, aliases and
self-tests share this ledger. The hard ceiling cannot be raised by environment.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.db.models import EmailQuotaLock, EmailQuotaRecipient
from src.services.email_transport import normalize_address

DAILY_RECIPIENT_LIMIT = 100
MOSCOW = ZoneInfo("Europe/Moscow")
QUOTA_DEFERRED_ERROR = "Дневной лимит 100 разных почтовых адресов исчерпан; письмо ожидает следующих суток (Москва)"


@dataclass(frozen=True)
class QuotaReservation:
    allowed: bool
    quota_date: date
    resets_at: datetime
    used: int


def quota_window(now: datetime) -> tuple[date, datetime]:
    if now.tzinfo is None:
        raise ValueError("Quota clock must be timezone aware")
    local_day = now.astimezone(MOSCOW).date()
    midnight = datetime.combine(local_day + timedelta(days=1), time.min, MOSCOW)
    return local_day, midnight.astimezone(UTC)


async def reserve_recipient(db, address: str, *, now: datetime | None = None) -> QuotaReservation:
    """Lock, count and reserve; caller commits this with submitting or deferral.

    An INSERT ON CONFLICT and UPDATE of the singleton serialize first-use and
    all subsequent workers on PostgreSQL and SQLite. No process-local lock or
    count-then-insert race, and a transaction rollback releases the reservation.
    PostgreSQL's wall clock is read AFTER obtaining the lock (not transaction
    CURRENT_TIMESTAMP, which may refer to a day before a long lock wait).
    """
    normalized = normalize_address(address).casefold()
    dialect = db.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError("Unsupported email quota database")
    await db.execute(insert(EmailQuotaLock).values(id=1).on_conflict_do_nothing(index_elements=["id"]))
    await db.execute(update(EmailQuotaLock).where(EmailQuotaLock.id == 1).values(id=1))
    if now is None:
        now = await db.scalar(select(func.clock_timestamp())) if dialect == "postgresql" else datetime.now(UTC)
    day, resets_at = quota_window(now)
    existing = await db.scalar(select(EmailQuotaRecipient.address).where(
        EmailQuotaRecipient.quota_date == day, EmailQuotaRecipient.address == normalized,
    ))
    used = await db.scalar(select(func.count()).select_from(EmailQuotaRecipient).where(
        EmailQuotaRecipient.quota_date == day,
    )) or 0
    if existing is not None:
        return QuotaReservation(True, day, resets_at, used)
    if used >= DAILY_RECIPIENT_LIMIT:
        return QuotaReservation(False, day, resets_at, used)
    db.add(EmailQuotaRecipient(quota_date=day, address=normalized, reserved_at=now))
    await db.flush()
    return QuotaReservation(True, day, resets_at, used + 1)


async def quota_summary(db, *, now: datetime | None = None) -> dict:
    """Aggregate-only status: never exposes recipients to another staff member."""
    if now is None:
        now = await db.scalar(select(func.clock_timestamp())) if db.get_bind().dialect.name == "postgresql" else datetime.now(UTC)
    day, resets_at = quota_window(now)
    used = await db.scalar(select(func.count()).select_from(EmailQuotaRecipient).where(
        EmailQuotaRecipient.quota_date == day,
    )) or 0
    return {"limit": DAILY_RECIPIENT_LIMIT, "used": used,
            "remaining": max(0, DAILY_RECIPIENT_LIMIT - used),
            "timezone": "Europe/Moscow", "resets_at": resets_at.isoformat()}
