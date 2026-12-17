from __future__ import annotations

import logging

from application.interfaces.repositories import SourceRepositoryProtocol
from domain.metrics import map_entrant_row
from infrastructure.clients.mirea_client import MireaClient
from infrastructure.parsers.html_fallback_adapter import parse_html_entrants
from .source_url_policy import validate_source_url

logger = logging.getLogger(__name__)


def _parse_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


class SourceApplicationService:
    def __init__(
        self,
        source_repository: SourceRepositoryProtocol,
        client: MireaClient | None = None,
    ) -> None:
        self._source_repository = source_repository
        self._client = client or MireaClient()

    def list_sources(self) -> list[dict[str, object]]:
        return [
            {
                "id": item.id,
                "name": item.name,
                "slug": item.slug,
                "source_url": item.source_url,
                "source_type": item.source_type,
                "competition_id": item.competition_id,
                "edu_level": item.edu_level,
                "edu_form_id": item.edu_form_id,
                "org_unit_id": item.org_unit_id,
                "target_plan": item.target_plan,
                "target_applications": item.target_applications,
                "enabled": item.enabled,
                "sort_order": item.sort_order,
            }
            for item in self._source_repository.list()
        ]

    def update_source(
        self, source_id: str, payload: dict[str, object] | None = None
    ) -> dict[str, object]:
        payload = payload or {}
        source = self._source_repository.get(source_id)
        if source is None:
            return {"error": "Источник не найден"}
        if "name" in payload:
            source.name = str(payload["name"])
        if "enabled" in payload:
            source.enabled = bool(payload["enabled"])
        if "sort_order" in payload:
            source.sort_order = int(payload["sort_order"])
        if "source_url" in payload:
            source.source_url = validate_source_url(str(payload["source_url"]))
        self._source_repository.upsert(source)
        logger.info("updated source id=%s enabled=%s", source.id, source.enabled)
        return {"id": source.id, "name": source.name, "enabled": source.enabled}

    def test_fetch_source(self, source_id: str) -> dict[str, object]:
        """Проверяет загрузку и разбор источника."""
        source = self._source_repository.get(source_id)
        if source is None:
            return {"error": "Источник не найден"}
        validate_source_url(source.source_url)
        try:
            if source.source_type == "html_fallback":
                fetch = self._client.fetch_text(source.source_url)
            else:
                fetch = self._client.fetch(source.source_url)

            if source.source_type == "entrants_api":
                raw = fetch.raw_json
                data = raw.get("data", []) if isinstance(raw, dict) else []
                entrants_payload = data[0].get("entrants", []) if data else []
                entrants = [
                    map_entrant_row(row)
                    for row in entrants_payload
                    if isinstance(row, dict)
                ]
            elif source.source_type == "html_fallback":
                entrants = [
                    map_entrant_row(row) for row in parse_html_entrants(fetch.raw_text)
                ]
            else:
                entrants = []

            return {
                "http_status": fetch.status_code,
                "checksum": fetch.checksum,
                "entrant_count": len(entrants),
                "sample": [
                    {
                        "external_entrant_id": item.external_entrant_id,
                        "priority": item.priority,
                        "has_consent": item.has_consent,
                        "has_original": item.has_original,
                        "final_mark": item.final_mark,
                    }
                    for item in entrants[:3]
                ],
                "error": None,
            }
        except Exception as exc:
            logger.warning(
                "source test fetch failed source_id=%s error=%s", source_id, exc
            )
            return {
                "http_status": None,
                "entrant_count": 0,
                "sample": [],
                "error": str(exc),
            }
