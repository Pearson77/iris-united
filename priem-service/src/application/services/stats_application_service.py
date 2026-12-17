from __future__ import annotations

import logging
from datetime import date

from application.interfaces.repositories import (
    SnapshotRepositoryProtocol,
    SourceRepositoryProtocol,
)

logger = logging.getLogger(__name__)

FINAL_PERIOD_FROM = date(2026, 7, 12)
FINAL_PERIOD_TO = date(2026, 8, 12)


class StatsApplicationService:
    def __init__(
        self,
        snapshot_repository: SnapshotRepositoryProtocol,
        source_repository: SourceRepositoryProtocol,
    ) -> None:
        self._snapshot_repository = snapshot_repository
        self._source_repository = source_repository

    def _allowed_source_ids(self, edu_level: int = 2) -> set[str]:
        # id источников выбранного уровня (бакалавриат=2, магистратура=5). Срезы
        # обоих уровней лежат в одной таблице, страницы разделяются этим фильтром.
        level = int(edu_level or 2)
        return {
            item.id
            for item in self._source_repository.list()
            if int(item.edu_level or 2) == level
        }

    def _latest_for_date(self, snapshot_date: date):
        items = self._snapshot_repository.list_by_date(snapshot_date)
        if not items:
            return None
        return max(items, key=lambda item: item.captured_at)

    def _daily_range_items(
        self,
        from_date: date | None = None,
        to_date: date | None = None,
        allowed_ids: set[str] | None = None,
    ):
        items = self._snapshot_repository.all()
        filtered = [
            item
            for item in items
            if (from_date is None or item.snapshot_date >= from_date)
            and (to_date is None or item.snapshot_date <= to_date)
            and (allowed_ids is None or item.direction_source_id in allowed_ids)
        ]
        latest_by_source_and_date = {}
        for item in filtered:
            key = (item.direction_source_id, item.snapshot_date)
            current = latest_by_source_and_date.get(key)
            if current is None or item.captured_at > current.captured_at:
                latest_by_source_and_date[key] = item
        return sorted(
            latest_by_source_and_date.values(),
            key=lambda item: (
                item.snapshot_date,
                item.direction_source_id,
                item.captured_at,
            ),
        )

    def _snapshot_payload(
        self, item, sources: dict[str, str], *, include_date: bool = True
    ) -> dict[str, object]:
        payload: dict[str, object] = {
            "direction_source_id": item.direction_source_id,
            "direction_name": sources.get(
                item.direction_source_id, item.direction_source_id
            ),
            "captured_at": item.captured_at.isoformat(),
            "total_applications": item.total_applications,
            "plan": item.plan,
            "priority_1_count": item.priority_1_count,
            "priority_2_count": item.priority_2_count,
            "consent_priority_1_count": item.consent_priority_1_count,
            "consent_priority_2_count": item.consent_priority_2_count,
            "target_plan": item.target_plan,
            "target_applications": item.target_applications,
            "consent_count": item.consent_count,
            "original_priority_1_count": item.original_priority_1_count,
            "original_priority_2_count": item.original_priority_2_count,
            "verification_status": item.verification_status,
        }
        if include_date:
            payload["snapshot_date"] = item.snapshot_date.isoformat()
        return payload

    def daily_stats_by_date(
        self, snapshot_date_str: str | None = None, edu_level: int = 2
    ) -> dict[str, object]:
        snaps = self._daily_range_items(allowed_ids=self._allowed_source_ids(edu_level))
        if snapshot_date_str:
            target_date = date.fromisoformat(snapshot_date_str)
            snaps = [item for item in snaps if item.snapshot_date == target_date]
        elif snaps:
            target_date = max(item.snapshot_date for item in snaps)
            snaps = [item for item in snaps if item.snapshot_date == target_date]
        else:
            return {"snapshot_date": None, "items": []}

        sources = {item.id: item.name for item in self._source_repository.list()}
        logger.info(
            "building daily stats table snapshot_date=%s rows=%s",
            target_date,
            len(snaps),
        )
        return {
            "snapshot_date": target_date.isoformat(),
            "items": [
                self._snapshot_payload(item, sources, include_date=False)
                for item in snaps
            ],
        }

    def latest_daily_stats(self, edu_level: int = 2) -> dict[str, object]:
        allowed = self._allowed_source_ids(edu_level)
        items = [
            item
            for item in self._snapshot_repository.all()
            if item.direction_source_id in allowed
        ]
        if not items:
            return {"snapshot": None}
        latest = max(items, key=lambda item: (item.snapshot_date, item.captured_at))
        sources = {item.id: item.name for item in self._source_repository.list()}
        return {"snapshot": self._snapshot_payload(latest, sources)}

    def daily_range(
        self,
        from_date: date | None = None,
        to_date: date | None = None,
        edu_level: int = 2,
    ) -> dict[str, object]:
        items = self._daily_range_items(
            from_date=from_date,
            to_date=to_date,
            allowed_ids=self._allowed_source_ids(edu_level),
        )
        sources = {item.id: item.name for item in self._source_repository.list()}
        return {"items": [self._snapshot_payload(item, sources) for item in items]}

    def final_period(self, edu_level: int = 2) -> dict[str, object]:
        """Возвращает зафиксированный период завершённой кампании."""
        items = self._daily_range_items(
            from_date=FINAL_PERIOD_FROM,
            to_date=FINAL_PERIOD_TO,
            allowed_ids=self._allowed_source_ids(edu_level),
        )
        sources = {item.id: item.name for item in self._source_repository.list()}
        return {
            "from": FINAL_PERIOD_FROM.isoformat(),
            "to": FINAL_PERIOD_TO.isoformat(),
            "items": [self._snapshot_payload(item, sources) for item in items],
        }

    def direction_detail(self, source_id: str) -> dict[str, object]:
        snapshots = self._snapshot_repository.list_by_source(source_id)
        latest = snapshots[-1] if snapshots else None
        return {
            "source_id": source_id,
            "latest": None
            if latest is None
            else self._snapshot_payload(latest, {source_id: source_id}),
            "items": [
                self._snapshot_payload(item, {source_id: source_id})
                for item in snapshots
            ],
        }
