from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime

from application.interfaces.repositories import (
    ActionLogRepositoryProtocol,
    SnapshotRepositoryProtocol,
    SourceRepositoryProtocol,
)
from config import get_settings
from core.datetime import utcnow
from core.sync_lock import AuthGuard
from domain.metrics import calculate_daily_metrics, map_entrant_row
from infrastructure.clients.mirea_client import MireaClient, MireaClientError
from infrastructure.parsers.html_fallback_adapter import parse_html_entrants
from infrastructure.parsers.source_parser import ENTRANTS_API_PREFIX, general_api_url
from workers.scheduler import localize

from .mirea_program_matching import (
    applications_total_for_programs,
    budget_admission_competitions_for_programs,
    budget_plan_for_competitions,
    budget_plan_for_programs,
    competition_ids,
    matched_programs_for_source,
    paid_applications_total_for_programs,
    paid_competitions_for_programs,
    paid_plan_for_competitions,
    target_totals_for_programs,
)
from .source_url_policy import validate_source_url

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _SourceSyncPayload:
    entrants: list[object]
    plan: int | None
    target_plan: int | None
    target_applications: int | None
    source_updated_at: datetime


def _is_past_final_cutoff() -> bool:
    try:
        from ...workers.scheduler import is_after_cutoff

        settings = get_settings()
        return is_after_cutoff(
            utcnow(), settings.final_snapshot_time, settings.app_timezone
        )
    except Exception:
        return False


def _local_snapshot_date() -> date:
    settings = get_settings()
    return localize(utcnow(), settings.app_timezone).date()


def _snapshot_date_from_source_updated_at(
    source_updated_at: datetime | None, fallback: date
) -> date:
    if source_updated_at is None:
        return fallback
    settings = get_settings()
    return localize(source_updated_at, settings.app_timezone).date()


def _parse_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def _parse_datetime(value: object) -> datetime | None:
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class SyncApplicationService:
    def __init__(
        self,
        *,
        source_repository: SourceRepositoryProtocol,
        snapshot_repository: SnapshotRepositoryProtocol,
        action_log_repository: ActionLogRepositoryProtocol,
        client: MireaClient | None = None,
        paid_snapshot_repository: SnapshotRepositoryProtocol | None = None,
    ) -> None:
        self._source_repository = source_repository
        self._snapshot_repository = snapshot_repository
        self._action_log_repository = action_log_repository
        self._client = client or MireaClient()
        if paid_snapshot_repository is None:
            from infrastructure.repositories.snapshot_repository import (
                PaidSnapshotRepository,
            )

            paid_snapshot_repository = PaidSnapshotRepository()
        self._paid_snapshot_repository = paid_snapshot_repository
        self._general_programs_cache: dict[int, list[dict[str, object]]] = {}
        self._competition_fetch_cache: dict[str, object] = {}

    def _general_programs(self, edu_level: int | None = 2) -> list[dict[str, object]]:
        # Кэш общей страницы — по уровню образования: у бакалавриата (2) и
        # магистратуры (5) разные competitions_api-страницы, но обе нужны в одном
        # прогоне синка, если источники обоих уровней включены.
        level = int(edu_level or 2)
        cached = self._general_programs_cache.get(level)
        if cached is None:
            payload = self._client.fetch(general_api_url(level)).raw_json
            cached = (
                [item for item in payload if isinstance(item, dict)]
                if isinstance(payload, list)
                else []
            )
            self._general_programs_cache[level] = cached
        return cached

    def _resolve_target_totals(self, source) -> tuple[int | None, int | None]:
        try:
            programs = self._general_programs(source.edu_level)
        except Exception as exc:
            logger.info(
                "target totals refresh skipped (general api unavailable): %s", exc
            )
            return source.target_plan, source.target_applications
        matched = matched_programs_for_source(source, programs)
        if not matched:
            return source.target_plan, source.target_applications
        return target_totals_for_programs(matched)

    def _resolve_budget_plan(self, source) -> int | None:
        """План бюджетных мест из общей competitions_api-страницы: сумма plan по
        бюджетным конкурсам (общий конкурс + особая квота + целевое + отдельная
        квота). None — если общая страница недоступна или программа не сматчилась;
        тогда остаётся plan общего конкурса из entrants-ссылки."""
        try:
            programs = self._general_programs(source.edu_level)
        except Exception as exc:
            logger.info(
                "budget plan refresh skipped (general api unavailable): %s", exc
            )
            return None
        matched = matched_programs_for_source(source, programs)
        if not matched:
            return None
        return budget_plan_for_programs(matched)

    def _resolve_total_applications(self, source) -> int | None:
        """Всего заявлений (с квотами и целевиками) из общей competitions_api-страницы.

        Отдельные entrants-ссылки дают только общий конкурс, поэтому «ВСЕГО»
        считаем как сумму applicationsCount по всем бюджетным конкурсам программы.
        None — если общая страница недоступна или программа не сматчилась; тогда
        calculate_daily_metrics откатывается на число строк общего конкурса."""
        try:
            programs = self._general_programs(source.edu_level)
        except Exception as exc:
            logger.info(
                "total applications refresh skipped (general api unavailable): %s", exc
            )
            return None
        matched = matched_programs_for_source(source, programs)
        if not matched:
            return None
        return applications_total_for_programs(matched)

    def _entrants_url(self, competition_id: str, edu_level: int | None) -> str:
        return f"{ENTRANTS_API_PREFIX}?competitions[]={competition_id}&edu_level={edu_level or 2}"

    def _fetch_competition_payload(
        self, competition_id: str, edu_level: int | None
    ) -> dict[str, object]:
        cache_key = f"{edu_level or 2}:{competition_id}"
        if cache_key not in self._competition_fetch_cache:
            competition_fetch = self._client.fetch(
                self._entrants_url(competition_id, edu_level)
            )
            raw = competition_fetch.raw_json
            data = raw.get("data", []) if isinstance(raw, dict) else []
            self._competition_fetch_cache[cache_key] = (
                data[0] if data and isinstance(data[0], dict) else {}
            )
        cached = self._competition_fetch_cache[cache_key]
        return cached if isinstance(cached, dict) else {}

    def _fetch_resolved_budget_competitions(
        self,
        source,
    ) -> tuple[list[object], int | None, int | None, int | None, datetime | None]:
        matched_programs = matched_programs_for_source(
            source, self._general_programs(source.edu_level)
        )
        # Все бюджетные конкурсы {2,3,4,7}, а не только общий (4): иначе приоритеты
        # и согласия квотных абитуриентов теряются, а «ВСЕГО»/«Бюджетных мест» уже
        # считаются по этому набору.
        budget_competitions = budget_admission_competitions_for_programs(
            matched_programs
        )
        target_plan, target_applications = target_totals_for_programs(matched_programs)
        entrants = []
        source_updated_at_values = []
        for competition in budget_competitions:
            for competition_id in competition_ids(competition):
                competition_payload = self._fetch_competition_payload(
                    competition_id, source.edu_level
                )
                entrants_payload = (
                    competition_payload.get("entrants", [])
                    if competition_payload
                    else []
                )
                entrants.extend(
                    map_entrant_row(row)
                    for row in entrants_payload
                    if isinstance(row, dict)
                )
                source_updated_at = _parse_datetime(
                    competition_payload.get("updatedAt")
                )
                if source_updated_at is not None:
                    source_updated_at_values.append(source_updated_at)
        return (
            entrants,
            budget_plan_for_competitions(budget_competitions),
            target_plan,
            target_applications,
            max(source_updated_at_values) if source_updated_at_values else None,
        )

    def _fetch_resolved_paid_competitions(
        self,
        source,
    ) -> tuple[list[object], int | None, int | None, datetime | None]:
        """Платный приём той же программы: списки общих платных конкурсов (тип 6)
        плюс «всего заявлений на платное» по типам 5/6 с общей страницы."""
        matched_programs = matched_programs_for_source(
            source, self._general_programs(source.edu_level)
        )
        paid_competitions = paid_competitions_for_programs(matched_programs)
        entrants = []
        source_updated_at_values = []
        for competition in paid_competitions:
            for competition_id in competition_ids(competition):
                competition_payload = self._fetch_competition_payload(
                    competition_id, source.edu_level
                )
                entrants_payload = (
                    competition_payload.get("entrants", [])
                    if competition_payload
                    else []
                )
                entrants.extend(
                    map_entrant_row(row)
                    for row in entrants_payload
                    if isinstance(row, dict)
                )
                source_updated_at = _parse_datetime(
                    competition_payload.get("updatedAt")
                )
                if source_updated_at is not None:
                    source_updated_at_values.append(source_updated_at)
        return (
            entrants,
            paid_plan_for_competitions(paid_competitions),
            paid_applications_total_for_programs(matched_programs),
            max(source_updated_at_values) if source_updated_at_values else None,
        )

    def _sync_paid_snapshot(
        self, source, now, fallback_snapshot_date: date, is_final: bool
    ):
        """Срез платного приёма направления — хранится отдельно (paid_snapshots),
        чтобы не смешиваться с бюджетной статистикой. Программа без платных
        конкурсов — не ошибка, среза просто нет."""
        entrants, paid_plan, paid_total, source_updated_at = (
            self._fetch_resolved_paid_competitions(source)
        )
        if paid_plan is None and not entrants:
            return None
        snapshot_date = _snapshot_date_from_source_updated_at(
            source_updated_at, fallback_snapshot_date
        )
        snapshot = calculate_daily_metrics(
            source.id,
            snapshot_date,
            now,
            entrants,
            source_updated_at=source_updated_at,
            plan=paid_plan,
            total_applications=paid_total,
            is_final_for_day=is_final,
        )
        return self._paid_snapshot_repository.add(snapshot)

    def _log_action(self, payload: dict[str, object]) -> None:
        try:
            self._action_log_repository.add(payload)
        except Exception as exc:
            logger.warning("action log write skipped: %s", exc)

    def _record_snapshot(
        self,
        source_id: str,
        snapshot_date: date,
        captured_at,
        entrants,
        *,
        source_updated_at=None,
        plan: int | None = None,
        target_plan: int | None = None,
        target_applications: int | None = None,
        total_applications: int | None = None,
        is_final_for_day: bool = False,
    ):
        snapshot = calculate_daily_metrics(
            source_id,
            snapshot_date,
            captured_at,
            entrants,
            source_updated_at=source_updated_at,
            plan=plan,
            target_plan=target_plan,
            target_applications=target_applications,
            total_applications=total_applications,
            is_final_for_day=is_final_for_day,
        )
        return self._snapshot_repository.add(snapshot)

    def _entrants_api_payload(
        self, source, raw: object, now: datetime
    ) -> _SourceSyncPayload:
        data = raw.get("data", []) if isinstance(raw, dict) else []
        competition = data[0] if data and isinstance(data[0], dict) else {}
        entrants_payload = competition.get("entrants", []) if competition else []
        entrants = [
            map_entrant_row(row) for row in entrants_payload if isinstance(row, dict)
        ]
        plan = _parse_int(competition.get("plan"))
        source_updated_at = _parse_datetime(competition.get("updatedAt")) or now
        target_plan, target_applications = self._resolve_target_totals(source)

        # Приоритеты/согласия бюджета считаются по всем бюджетным конкурсам. Прямой
        # entrants URL остаётся фолбэком, если общая страница недоступна.
        try:
            (
                aggregated_entrants,
                aggregated_plan,
                aggregated_target_plan,
                aggregated_target_applications,
                aggregated_updated_at,
            ) = self._fetch_resolved_budget_competitions(source)
        except Exception as exc:
            logger.info(
                "budget entrants aggregation skipped (general api unavailable): %s",
                exc,
            )
        else:
            if aggregated_entrants:
                entrants = aggregated_entrants
                plan = aggregated_plan
                target_plan = aggregated_target_plan
                target_applications = aggregated_target_applications
                source_updated_at = aggregated_updated_at or source_updated_at
        return _SourceSyncPayload(
            entrants=entrants,
            plan=plan,
            target_plan=target_plan,
            target_applications=target_applications,
            source_updated_at=source_updated_at,
        )

    def _source_payload(self, source, fetch, now: datetime) -> _SourceSyncPayload:
        if source.source_type == "entrants_api":
            return self._entrants_api_payload(source, fetch.raw_json, now)
        if source.source_type == "html_fallback":
            entrants = [
                map_entrant_row(row) for row in parse_html_entrants(fetch.raw_text)
            ]
        else:
            entrants = []
        target_plan, target_applications = self._resolve_target_totals(source)
        return _SourceSyncPayload(
            entrants=entrants,
            plan=None,
            target_plan=target_plan,
            target_applications=target_applications,
            source_updated_at=now,
        )

    def _run_source_impl(
        self, source_id: str, actor: dict[str, object] | None = None
    ):
        source = self._source_repository.get(source_id)
        if source is None:
            raise KeyError(source_id)
        validate_source_url(source.source_url)
        if source.source_type == "html_fallback":
            fetch = self._client.fetch_text(source.source_url)
        else:
            fetch = self._client.fetch(source.source_url)
        now = utcnow()
        fallback_snapshot_date = _local_snapshot_date()
        is_final = _is_past_final_cutoff()
        payload = self._source_payload(source, fetch, now)

        snapshot_date = _snapshot_date_from_source_updated_at(
            payload.source_updated_at, fallback_snapshot_date
        )
        total_applications = self._resolve_total_applications(source)
        # «Бюджетных мест» = сумма plan по бюджетным конкурсам с общей страницы
        # (общий конкурс + особая квота + целевое + отдельная квота), а не plan
        # одного общего конкурса из entrants-ссылки. Фолбэк на прежний plan, если
        # общая страница недоступна или программа не сматчилась.
        resolved_plan = self._resolve_budget_plan(source)
        if resolved_plan is not None:
            payload.plan = resolved_plan

        snapshot = self._record_snapshot(
            source.id,
            snapshot_date,
            now,
            payload.entrants,
            source_updated_at=payload.source_updated_at,
            plan=payload.plan,
            target_plan=payload.target_plan,
            target_applications=payload.target_applications,
            total_applications=total_applications,
            is_final_for_day=is_final,
        )
        paid_snapshot = None
        try:
            paid_snapshot = self._sync_paid_snapshot(
                source, now, fallback_snapshot_date, is_final
            )
        except MireaClientError:
            # Платный срез — дополнение к бюджетному: его сбой не должен ронять
            # основную синхронизацию, если внешняя страница временно недоступна.
            logger.exception("paid sync failed for source_id=%s", source.id)

        self._log_action(
            {
                **(actor or {}),
                "action": "sync_source",
                "entity_type": "direction_source",
                "entity_id": source.id,
                "summary": f"sync ok for {source.name}",
                "created_at": utcnow().isoformat(),
            }
        )
        return {
            "snapshot": snapshot,
            "paid_snapshot": paid_snapshot,
            "fetch": {
                "url": fetch.url,
                "status_code": fetch.status_code,
                "checksum": fetch.checksum,
            },
        }

    def run_all(
        self,
        edu_level: int | None = None,
        *,
        actor: dict[str, object] | None = None,
    ) -> dict[str, object]:
        logger.info("running sync for all sources (edu_level=%s)", edu_level)
        results = []
        for source in self._source_repository.list():
            if not source.enabled:
                continue
            # edu_level=None — все уровни (как раньше); при 2/5 синкаем только
            # источники этого уровня. У источника без edu_level уровень считается
            # бакалаврским (2), как и везде в сервисе.
            if edu_level is not None and int(source.edu_level or 2) != edu_level:
                continue
            try:
                results.append(self.run_source(source.id, actor=actor)["result"])
            except Exception as exc:
                logger.exception("sync failed for source_id=%s", source.id)
                self._log_action(
                    {
                        **(actor or {}),
                        "action": "sync_source_failed",
                        "entity_type": "direction_source",
                        "entity_id": source.id,
                        "summary": str(exc),
                        "created_at": utcnow().isoformat(),
                    }
                )
        return {"results": results, "requested_at": utcnow().isoformat()}

    def run_source(
        self, source_id: str, *, actor: dict[str, object] | None = None
    ) -> dict[str, object]:
        logger.info("running sync for source_id=%s", source_id)
        if not AuthGuard.acquire(source_id):
            raise RuntimeError(
                f"synchronization already running for source {source_id}"
            )
        try:
            return {"result": self._run_source_impl(source_id, actor)}
        finally:
            AuthGuard.release(source_id)

    def status(self) -> dict[str, object]:
        """Возвращает состояние синхронизации."""
        latest_snapshot = self._snapshot_repository.latest()
        return {
            "latest_snapshot_at": None
            if latest_snapshot is None
            else latest_snapshot.captured_at.isoformat(),
            "snapshot_count": self._snapshot_repository.count(),
        }

    def enabled_sources_count(self) -> int:
        """Возвращает число включённых источников."""
        return len(
            [source for source in self._source_repository.list() if source.enabled]
        )

    def latest_snapshot_captured_at(self) -> datetime | None:
        latest_snapshot = self._snapshot_repository.latest()
        return None if latest_snapshot is None else latest_snapshot.captured_at
