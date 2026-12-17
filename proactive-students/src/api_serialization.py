"""Сущности раздела в JSON для фронтенда: коды плюс русские подписи рядом."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from src.authorization import ProactiveContext
from src.services.achievement_scoring import LEVELS, INVOLVEMENTS, category_rules
from src.db.models import (
    ACHIEVEMENT_PENDING,
    ACHIEVEMENT_APPROVED,
    ACHIEVEMENT_STATUS_TITLES,
    RESERVATION_STATE_TITLES,
    SEMESTER_STATUS_TITLES,
    SOURCE_TITLES,
    Achievement,
    AchievementCategory,
    PointTransaction,
    Prize,
    PrizeReservation,
    Semester,
    TrackedEvent,
)


def iso(value: datetime | date | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime) and value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def semester_payload(semester: Semester | None) -> dict[str, Any] | None:
    if semester is None:
        return None
    return {
        "id": semester.id,
        "title": semester.title,
        "starts_on": iso(semester.starts_on),
        "ends_on": iso(semester.ends_on),
        "status": semester.status,
        "status_title": SEMESTER_STATUS_TITLES.get(semester.status, semester.status),
        "closed_at": iso(semester.closed_at),
    }


def category_payload(category: AchievementCategory, *, show_scoring: bool = True) -> dict[str, Any]:
    rules = category_rules(category.code)
    if not show_scoring:
        rules["subtypes"] = [{**item, "points": None} for item in rules["subtypes"]]
    return {
        "id": category.id,
        "code": category.code,
        **rules,
        "title": category.title,
        "description": category.description,
        "default_points": category.default_points if show_scoring else None,
        "is_active": category.is_active,
        "sort": category.sort,
    }


def transaction_source_url(source: str, ref: str) -> str:
    # Only construct known local routes; source_ref is never a supplied URL.
    if source == "event" and str(ref).isdigit():
        return f"/events/{int(ref)}"
    if source == "survey" and str(ref).startswith("broadcast:") and str(ref)[10:].isdigit():
        return f"/communications/broadcasts/{int(str(ref)[10:])}"
    if source == "achievement" and str(ref).isdigit():
        return f"/proactive/achievements/{int(ref)}"
    return ""


def transaction_payload(row: PointTransaction) -> dict[str, Any]:
    return {
        "id": row.id,
        "semester_id": row.semester_id,
        "profile_id": row.profile_id,
        "full_name": row.full_name,
        "study_group_title": row.study_group_title,
        "source": row.source,
        "source_title": SOURCE_TITLES.get(row.source, row.source),
        "source_ref": row.source_ref,
        "source_url": transaction_source_url(row.source, row.source_ref),
        "points": float(row.points),
        "title": row.title,
        "comment": row.comment,
        "actor_name": row.actor_name,
        "created_at": iso(row.created_at),
    }


def reservation_payload(row: PrizeReservation) -> dict[str, Any]:
    return {
        "id": row.id,
        "request_id": row.request_id,
        "semester_id": row.semester_id,
        "prize_id": row.prize_id,
        "prize_title": row.prize_title,
        "quantity": row.quantity,
        "points": row.points,
        "state": row.state,
        "state_title": RESERVATION_STATE_TITLES.get(row.state, row.state),
        "created_at": iso(row.created_at),
        "updated_at": iso(row.updated_at),
    }


def prize_image_url(prize: Prize) -> str | None:
    if prize.image_file_id is None:
        return None
    # Версия в адресе: новое фото не прячется за кэшем браузера.
    return f"/api/proactive/prizes/{prize.id}/image?v={prize.image_file_id}"


def prize_payload(prize: Prize) -> dict[str, Any]:
    return {
        "id": prize.id,
        "title": prize.title,
        "description": prize.description,
        "price": prize.price,
        "stock": prize.stock,
        "in_stock": prize.stock is None or prize.stock > 0,
        "image_url": prize_image_url(prize),
        "is_active": prize.is_active,
        "sort": prize.sort,
    }


def tracked_event_payload(row: TrackedEvent, default_points: int) -> dict[str, Any]:
    return {
        "event_id": row.event_id,
        "title": row.title,
        "held_on": iso(row.held_on),
        "semester_id": row.semester_id,
        "points": row.points,
        "effective_points": row.points if row.points is not None else default_points,
        "participants_count": row.participants_count,
        "updated_at": iso(row.updated_at),
    }


def attachment_url(achievement_id: int, attachment_id: int) -> str:
    return f"/api/proactive/achievements/{achievement_id}/attachments/{attachment_id}/content"


def achievement_summary(row: Achievement, *, show_scoring: bool = False) -> dict[str, Any]:
    return {
        "id": row.id,
        "semester_id": row.semester_id,
        "profile_id": row.profile_id,
        "full_name": row.full_name,
        "study_group_title": row.study_group_title,
        "category_id": row.category_id,
        "category_title": row.category_title,
        "base_points": row.base_points if show_scoring else None,
        "scoring_mode": row.scoring_mode,
        "subtype_code": row.subtype_code,
        "subtype_title": row.subtype_title,
        "level_code": row.level_code,
        "level_title": dict((code, title) for code, title, _ in LEVELS).get(row.level_code, ""),
        "involvement_code": row.involvement_code,
        "involvement_title": dict((code, title) for code, title, _ in INVOLVEMENTS).get(row.involvement_code, ""),
        "level_coefficient": float(row.level_coefficient) if show_scoring and row.level_coefficient is not None else None,
        "involvement_coefficient": float(row.involvement_coefficient) if show_scoring and row.involvement_coefficient is not None else None,
        "calculated_points": float(row.calculated_points) if show_scoring and row.calculated_points is not None else None,
        "title": row.title,
        "activity_date": iso(row.activity_date),
        "status": row.status,
        "status_title": ACHIEVEMENT_STATUS_TITLES.get(row.status, row.status),
        "awarded_points": float(row.awarded_points) if row.status == ACHIEVEMENT_APPROVED and row.awarded_points is not None else None,
        "attachments_count": len(row.attachments),
        "created_at": iso(row.created_at),
        "reviewed_at": iso(row.reviewed_at),
    }


def achievement_detail(
    row: Achievement, context: ProactiveContext, *, suggested_points: int | None, show_scoring: bool = False
) -> dict[str, Any]:
    payload = achievement_summary(row, show_scoring=show_scoring)
    payload.update(
        {
            "description": row.description,
            "reviewer_name": row.reviewer_name,
            "review_comment": row.review_comment,
            "suggested_points": float(suggested_points) if show_scoring and suggested_points is not None else None,
            "attachments": [
                {
                    "id": item.id,
                    "file_name": item.file_name,
                    "content_type": item.content_type,
                    "size_bytes": item.size_bytes,
                    "url": attachment_url(row.id, item.id),
                }
                for item in row.attachments
            ],
            "can_review": context.can_review,
            "can_withdraw": context.actor_id == row.profile_id
            and row.status == ACHIEVEMENT_PENDING,
        }
    )
    return payload
