"""Тексты уведомлений автору заявки.

Автор узнаёт о заявке в мессенджере: что она принята под номером, что её взяли
в работу и чем всё закончилось. Отзыв собственной заявки уведомления не
порождает — человек и так знает, что сделал.
"""

from __future__ import annotations

from src.db.models import (
    STATUS_CANCELLED,
    STATUS_DONE,
    STATUS_IN_PROGRESS,
    STATUS_PENDING,
    Request,
)
from src.request_types.registry import get_type, type_title


def _subject(request: Request) -> str:
    return f"Заявка № {request.id} «{type_title(request.type)}: {request.title}»"


def _link(request: Request, public_base_url: str) -> str:
    base = (public_base_url or "").strip().rstrip("/")
    return f"\n\nПодробнее: {base}/requests/{request.id}" if base else ""


def created_text(request: Request, public_base_url: str) -> str:
    return (
        f"{_subject(request)} создана. Статус — «В ожидании». "
        "Мы сообщим, когда по ней будет решение."
        f"{_link(request, public_base_url)}"
    )


def status_text(request: Request, comment: str, public_base_url: str) -> str:
    """Сообщение о смене статуса; `comment` — то, что рассматривающий написал сейчас."""
    lines: list[str] = []
    if request.status == STATUS_IN_PROGRESS:
        lines.append(f"{_subject(request)} взята в работу.")
    elif request.status == STATUS_DONE:
        lines.append(f"{_subject(request)} выполнена.")
        request_type = get_type(request.type)
        if request.result_url:
            label = (
                request_type.result_label if request_type and request_type.result_label
                else "Ссылка на результат"
            )
            lines.append(f"{label}: {request.result_url}")
        if request_type is not None and request_type.done_note:
            lines.append(request_type.done_note)
    elif request.status == STATUS_CANCELLED:
        lines.append(f"{_subject(request)} отменена.")
        request_type = get_type(request.type)
        if request_type is not None and request_type.cancelled_note:
            lines.append(request_type.cancelled_note)
    elif request.status == STATUS_PENDING:
        lines.append(f"{_subject(request)} снова в ожидании.")
    if comment.strip():
        lines.append(f"Комментарий: {comment.strip()}")
    return "\n".join(lines) + _link(request, public_base_url)
