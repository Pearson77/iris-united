"""Денежная сторона заявки на обмен баллов на приз.

Заявку ведёт requests-service и при каждой смене её статуса сообщает сюда, в
каком состоянии должны быть баллы: отложены (`held`), списаны (`committed`) или
возвращены (`released`). Вызов идемпотентен — повтор ничего не меняет.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from src.services.canonical_identities import canonical_id

from src.db.models import (
    RESERVATION_COMMITTED,
    RESERVATION_HELD,
    RESERVATION_RELEASED,
    RESERVATION_STATE_TITLES,
    RESERVATION_STATES,
    SEMESTER_ACTIVE,
    Prize,
    PrizeReservation,
    Semester,
    now_utc,
)
from src.services.ledger import active_semester, balance, lock_profile

MAX_QUANTITY = 10


class ReservationError(RuntimeError):
    """Отказ, который надо показать человеку как есть."""


@dataclass(slots=True)
class ReservationResult:
    reservation: PrizeReservation | None
    available: int

    def as_dict(self) -> dict[str, Any]:
        row = self.reservation
        if row is None:
            return {"state": RESERVATION_RELEASED, "available": self.available}
        return {
            "request_id": row.request_id,
            "state": row.state,
            "state_title": RESERVATION_STATE_TITLES.get(row.state, row.state),
            "prize_id": row.prize_id,
            "prize_title": row.prize_title,
            "quantity": row.quantity,
            "points": row.points,
            "available": self.available,
        }


async def _lock_prize(session: AsyncSession, prize_id: int) -> Prize | None:
    return await session.scalar(
        select(Prize).where(Prize.id == prize_id).with_for_update()
    )


async def _ensure_affordable(
    session: AsyncSession, row: PrizeReservation, exclude_id: int | None
) -> None:
    current = await balance(
        session, row.semester_id, row.profile_id, exclude_reservation_id=exclude_id
    )
    if current.available < row.points:
        raise ReservationError(
            f"Недостаточно баллов: нужно {row.points}, доступно {float(max(current.available, 0)):g}"
        )


def _take_stock(prize: Prize, quantity: int) -> None:
    if prize.stock is None:
        return
    if prize.stock < quantity:
        raise ReservationError(
            f"«{prize.title}» закончился" if prize.stock <= 0
            else f"«{prize.title}» осталось только {prize.stock} шт."
        )
    prize.stock -= quantity


def _return_stock(prize: Prize | None, quantity: int) -> None:
    if prize is not None and prize.stock is not None:
        prize.stock += quantity


async def apply_reservation(
    session: AsyncSession,
    *,
    request_id: int,
    profile_id: int,
    prize_id: int,
    quantity: int,
    state: str,
) -> ReservationResult:
    profile_id = await canonical_id(session, profile_id)
    if state not in RESERVATION_STATES:
        raise ReservationError(f"Неизвестное состояние резерва: {state}")
    await lock_profile(session, profile_id)
    row = await session.scalar(
        select(PrizeReservation)
        .where(PrizeReservation.request_id == request_id)
        .with_for_update()
    )

    if row is None:
        if state == RESERVATION_RELEASED:
            semester = await active_semester(session)
            available = (
                (await balance(session, semester.id, profile_id)).available if semester else 0
            )
            return ReservationResult(None, available)
        if not 1 <= quantity <= MAX_QUANTITY:
            raise ReservationError(f"Количество — от 1 до {MAX_QUANTITY}")
        semester = await active_semester(session)
        if semester is None:
            raise ReservationError("Сейчас нет идущего семестра — обмен баллов закрыт")
        prize = await _lock_prize(session, prize_id)
        if prize is None or not prize.is_active:
            raise ReservationError("Этого приза нет в каталоге")
        row = PrizeReservation(
            request_id=request_id,
            semester_id=semester.id,
            profile_id=profile_id,
            prize_id=prize.id,
            prize_title=prize.title,
            quantity=quantity,
            points=prize.price * quantity,
            state=RESERVATION_HELD,
            created_at=now_utc(),
        )
        await _ensure_affordable(session, row, exclude_id=None)
        _take_stock(prize, quantity)
        session.add(row)
    elif row.profile_id != profile_id:
        raise ReservationError("Резерв принадлежит другому студенту")

    if row.state != state:
        prize = await _lock_prize(session, row.prize_id)
        if state == RESERVATION_RELEASED:
            _return_stock(prize, row.quantity)
        elif row.state == RESERVATION_RELEASED:
            # Отменённую заявку вернули в работу: баллы и приз надо найти заново,
            # а баллы закрытого семестра уже не действуют.
            semester = await session.get(Semester, row.semester_id)
            if semester is None or semester.status != SEMESTER_ACTIVE:
                raise ReservationError(
                    "Семестр этой заявки закрыт — его баллы больше не действуют"
                )
            await _ensure_affordable(session, row, exclude_id=row.id)
            if prize is None:
                raise ReservationError("Этого приза нет в каталоге")
            _take_stock(prize, row.quantity)
        row.state = state
        row.updated_at = now_utc()

    await session.flush()
    current = await balance(session, row.semester_id, profile_id)
    return ReservationResult(row, current.available)
