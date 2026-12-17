"""Правила жизненного цикла мероприятия.

Статус здесь не поле, которое кто-то выставляет, а следствие того, что уже
собрано. Человек управляет фактами — датой проведения, документами, ссылкой на
новость, — а статус пересчитывается. Единственное решение, которое статус
принять не может, это «мероприятие не состоялось»: его ставят руками.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from src.db.models import (
    REVIEW_ACCEPTED,
    REVIEW_NONE,
    REVIEW_PENDING,
    REVIEW_REWORK,
    STATUS_CANCELLED,
    STATUS_CLOSED,
    STATUS_HELD,
    STATUS_PLANNED,
    Event,
)
from src.services.academic_year import academic_year_for


def recompute_status(event: Event) -> str:
    """Пересчитывает статус по фактам и возвращает его.

    Отменённое мероприятие не трогается: это решение человека, и наличие
    документов его не отменяет.
    """
    if event.status == STATUS_CANCELLED:
        return event.status

    if event.held_on is None:
        event.status = STATUS_PLANNED
    elif event.is_complete:
        event.status = STATUS_CLOSED
    else:
        event.status = STATUS_HELD

    _sync_review(event)
    return event.status


def _sync_review(event: Event) -> None:
    """Держит приёмку в согласии со статусом.

    Мероприятие стало закрытым — оно само встаёт в очередь на приёмку. Из него
    что-то убрали (сняли ошибочный документ) — очередь снимается: принимать
    нечего. Уже принятое повторно на приёмку не встаёт: дирекция приняла именно
    этот комплект, и добавленный сверху «прочий» файл не должен отматывать
    решение назад.
    """
    if event.status == STATUS_CLOSED:
        if event.review_status in (REVIEW_NONE, REVIEW_REWORK):
            event.review_status = REVIEW_PENDING
        return
    if event.review_status == REVIEW_PENDING:
        event.review_status = REVIEW_NONE


def mark_held(event: Event, held_on: date) -> None:
    """Проставляет фактическую дату проведения."""
    from src.services.historical_source_details import actual_dates, HistoricalSourceMetadataError
    historical_dates = actual_dates(event)
    if historical_dates and held_on.isoformat() != historical_dates['held_on_index']:
        raise HistoricalSourceMetadataError('Дата-индекс должна совпадать с первой подтверждённой фактической датой')
    event.held_on = held_on
    # Учебный год до сих пор мог быть посчитан по плану. Факт важнее плана:
    # мероприятие, перенесённое с августа на сентябрь, относится к новому году.
    event.academic_year = academic_year_for(held_on)
    recompute_status(event)


def cancel(event: Event, reason: str = "") -> None:
    event.status = STATUS_CANCELLED
    event.cancel_reason = reason.strip()[:512]
    # Отменённое не ждёт приёмки: принимать нечего.
    event.review_status = REVIEW_NONE


def restore(event: Event) -> None:
    """Возвращает отменённое мероприятие в работу."""
    event.cancel_reason = ""
    event.status = STATUS_PLANNED
    recompute_status(event)


def accept(event: Event, *, profile_id: int | None, name: str) -> None:
    event.review_status = REVIEW_ACCEPTED
    event.review_comment = ""
    event.reviewed_by_profile_id = profile_id
    event.reviewed_by_name = name[:255]
    event.reviewed_at = datetime.now(timezone.utc)


def send_to_rework(
    event: Event, *, profile_id: int | None, name: str, comment: str
) -> None:
    """Возвращает мероприятие кафедре.

    Комментарий обязателен на уровне API: «на доработку» без объяснения — это
    задача без условия, и заведующий всё равно придёт спрашивать голосом.
    """
    event.review_status = REVIEW_REWORK
    event.review_comment = comment.strip()
    event.reviewed_by_profile_id = profile_id
    event.reviewed_by_name = name[:255]
    event.reviewed_at = datetime.now(timezone.utc)


def is_overdue(event: Event, *, today: date, grace_days: int) -> bool:
    """Мероприятие прошло давно, а документов так и нет."""
    if event.status in (STATUS_CLOSED, STATUS_CANCELLED) or event.held_on is None:
        return False
    return (today - event.held_on).days > grace_days


def plan_is_overdue(event: Event, *, today: date) -> bool:
    """Плановый период закончился, а мероприятие так и не провели."""
    if event.status != STATUS_PLANNED or event.planned_to is None:
        return False
    return event.planned_to < today
