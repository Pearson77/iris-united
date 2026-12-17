"""Состав проведённых мероприятий — в «Инициативного студента».

Статус и участники мероприятия меняются в десятке мест: карточка, документы,
служебная записка, правка списка, импорт плана, удаление. Чтобы не забыть ни
одного, изменения ловятся на уровне сессии: при каждой записи запоминаются
затронутые мероприятия, а после коммита их актуальный состав уходит в
proactive-students фоновой задачей.

Отправляется всегда текущее состояние: проведённое или закрытое мероприятие —
с сопоставленными участниками, остальное (план, отмена, удалено) — пустым
составом, и баллы за него снимаются.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from src.core.database import Database
from src.db.models import (
    RESOLVED_MATCH_STATUSES,
    STATUS_CLOSED,
    STATUS_HELD,
    Event,
    EventParticipant,
)

logger = logging.getLogger(__name__)

PENDING_KEY = "proactive_event_ids"
COUNTED_STATUSES = frozenset({STATUS_HELD, STATUS_CLOSED})
# Поля мероприятия, от которых зависят баллы.
WATCHED_FIELDS = ("status", "held_on", "title")


def _touched_events(session: Session) -> set[int]:
    ids: set[int] = set()
    for obj in session.new:
        # Новое запланированное мероприятие (импорт плана) баллов не даёт —
        # незачем звать соседа сотни раз.
        if isinstance(obj, Event) and obj.status in COUNTED_STATUSES:
            ids.add(obj.id)
        elif isinstance(obj, EventParticipant) and obj.event_id:
            ids.add(obj.event_id)
    for obj in session.dirty:
        if isinstance(obj, Event) and obj.id:
            state = inspect(obj)
            if any(state.attrs[name].history.has_changes() for name in WATCHED_FIELDS):
                ids.add(obj.id)
        elif isinstance(obj, EventParticipant) and obj.event_id:
            # dirty also includes assignments that leave all column values unchanged.
            if session.is_modified(obj, include_collections=False):
                ids.add(obj.event_id)
    for obj in session.deleted:
        if isinstance(obj, Event) and obj.id:
            ids.add(obj.id)
        elif isinstance(obj, EventParticipant) and obj.event_id:
            ids.add(obj.event_id)
    return ids


def event_payload(event: Event | None) -> dict[str, Any]:
    if event is None or event.status not in COUNTED_STATUSES:
        return {
            "title": event.title if event else "",
            "held_on": event.held_on.isoformat() if event and event.held_on else None,
            "participants": [],
        }
    seen: set[int] = set()
    participants = []
    for item in event.participants:
        if item.profile_id is None or item.match_status not in RESOLVED_MATCH_STATUSES:
            continue
        if item.profile_id in seen:
            continue
        seen.add(item.profile_id)
        participants.append(
            {
                "profile_id": item.profile_id,
                "full_name": item.full_name,
                "study_group_id": item.study_group_id,
                "study_group_title": item.study_group_title,
            }
        )
    return {
        "title": event.title,
        "held_on": event.held_on.isoformat() if event.held_on else None,
        "participants": participants,
    }


class ProactiveSync:
    def __init__(self, database: Database, client_getter: Callable[[], Any]) -> None:
        self.database = database
        self.client_getter = client_getter
        self._tasks: set[asyncio.Task] = set()
        # Отправки идут по одной: иначе состав, прочитанный раньше, мог бы
        # прийти позже свежего и откатить баллы назад.
        self._lock = asyncio.Lock()

    def install(self) -> None:
        sa_event.listen(Session, "after_flush", self._after_flush)
        sa_event.listen(Session, "after_commit", self._after_commit)
        sa_event.listen(Session, "after_rollback", self._after_rollback)

    def uninstall(self) -> None:
        sa_event.remove(Session, "after_flush", self._after_flush)
        sa_event.remove(Session, "after_commit", self._after_commit)
        sa_event.remove(Session, "after_rollback", self._after_rollback)

    def _after_flush(self, session: Session, _context) -> None:
        # После записи у новых строк уже есть id, а списки new/dirty/deleted и
        # история атрибутов ещё показывают то, что было записано.
        touched = _touched_events(session)
        if touched:
            session.info.setdefault(PENDING_KEY, set()).update(touched)

    def _after_rollback(self, session: Session) -> None:
        session.info.pop(PENDING_KEY, None)

    def _after_commit(self, session: Session) -> None:
        ids = session.info.pop(PENDING_KEY, None)
        if not ids:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.push(sorted(ids)))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def push(self, event_ids: list[int]) -> None:
        client = self.client_getter()
        if client is None:
            return
        async with self._lock:
            try:
                async with self.database.session(readonly=True) as session:
                    for event_id in event_ids:
                        event = await session.get(Event, event_id)
                        await client.sync_event(event_id, event_payload(event))
            except Exception:  # noqa: BLE001 — баллы не должны ронять мероприятия
                logger.exception("proactive sync failed for events %s", event_ids)

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
