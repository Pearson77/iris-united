from __future__ import annotations

import logging
from pathlib import Path

from application.interfaces.repositories import HistoricalRepositoryProtocol
from infrastructure.parsers.historical_import import import_historical_file

logger = logging.getLogger(__name__)


def _repo_root() -> Path:

    return Path(__file__).resolve().parents[3]


class HistoricalApplicationService:
    def __init__(self, historical_repository: HistoricalRepositoryProtocol) -> None:
        self._historical_repository = historical_repository
        self._allowed_roots = [
            (_repo_root() / "data").resolve(),
            (_repo_root() / "backend" / "data").resolve(),
        ]

    def _resolve_allowed_path(self, path: str | Path) -> Path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = (_repo_root() / candidate).resolve()
        else:
            candidate = candidate.resolve()
        for root in self._allowed_roots:
            if root == candidate or root in candidate.parents:
                return candidate
        raise ValueError("historical import path is outside allowed directories")

    def import_historical(self, path: str | Path) -> dict[str, object]:
        resolved = self._resolve_allowed_path(path)
        logger.info("importing historical file path=%s", resolved)
        imported = import_historical_file(resolved)
        rows = self._historical_repository.add_many(imported.rows)
        return {"imported": len(rows)}

    def list_historical(self) -> dict[str, object]:
        return {
            "items": [
                {
                    "id": item.id,
                    "year": item.year,
                    "snapshot_date": item.snapshot_date.isoformat(),
                    "direction_name": item.direction_name,
                    "metric_key": item.metric_key,
                    "metric_value": item.metric_value,
                    "source_file_name": item.source_file_name,
                }
                for item in self._historical_repository.list()
            ]
        }

    def delete_historical(self, baseline_id: int) -> dict[str, object]:
        logger.info("deleting historical baseline baseline_id=%s", baseline_id)
        return {"deleted": self._historical_repository.delete(baseline_id)}

    def count_historical(self) -> int:
        return self._historical_repository.count()
