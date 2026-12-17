from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.app_logger import get_app_logger
from src.authorization import EventsContext, require_plan_manage
from src.config import Settings, get_settings
from src.db.models import Event, PlanImport
from src.dependencies import get_db_session, get_users_client, require_section_access
from src.repositories.event_repository import EventRepository
from src.services import event_service
from src.services.academic_year import current_academic_year
from src.services.plan_import import PlanParseError, PlanRow, apply_row, parse_plan
from src.services.responsible import resolve_responsibles
from src.services.users_client import UsersServiceError
from src.services.integration_jobs import queue_integration
from src.services.cloud_folder import allocate_folder

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/plan", tags=["plan"])


def _row_payload(row: PlanRow, outcome: str) -> dict:
    return {
        "row_number": row.row_number,
        "title": row.title,
        "subdivision_name": row.subdivision_name,
        "subdivision_id": row.subdivision_id,
        "direction": row.direction,
        "level": row.level,
        "period_text": row.period_text,
        "planned_from": row.planned_from.isoformat() if row.planned_from else None,
        "planned_to": row.planned_to.isoformat() if row.planned_to else None,
        "target_headcount": row.target_headcount,
        "industrial_partner": row.industrial_partner,
        "venue": row.venue,
        "responsible_name": row.responsible_name,
        "academic_year": row.academic_year,
        "outcome": outcome,
        "issues": row.issues,
    }


@router.post("/import")
async def import_plan(
    file: UploadFile = File(...),
    dry_run: bool = Form(default=True),
    academic_year: str = Form(default=""),
    session: AsyncSession = Depends(get_db_session),
    users_client=Depends(get_users_client),
    settings: Settings = Depends(get_settings),
    context: EventsContext = Depends(require_section_access),
) -> dict:
    """Импорт плана мероприятий из XLSX.

    По умолчанию `dry_run` — файл разбирается и показывается, что получится, но
    в базу ничего не пишется. Импорт трогает сотни строк сразу, и делать это
    вслепую нельзя: неверно угаданная колонка испортит весь план, а заметят это
    через месяц.
    """
    require_plan_manage(context)

    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Файл пуст"
        )
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Файл плана слишком большой",
        )

    # Справочник кафедр нужен, чтобы сопоставить «Кафедра цифровых и аддитивных
    # технологий» с записью. Без него импортировать можно — имена сохранятся
    # снимком, — но каждая строка уйдёт с замечанием, и человек должен понимать,
    # почему.
    subdivisions: list[dict] = []
    directory_warning = ""
    if users_client is not None:
        try:
            subdivisions = await users_client.list_subdivisions()
        except UsersServiceError as exc:
            logger.warning("subdivision directory is unavailable: %s", exc)
            directory_warning = (
                "Справочник кафедр недоступен: названия сохранятся, "
                "но привязка к кафедрам не выполнится"
            )

    target_year = academic_year.strip() or current_academic_year()
    try:
        rows = parse_plan(
            content, subdivisions=subdivisions, default_academic_year=target_year
        )
    except PlanParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    repository = EventRepository(session)
    created = updated = skipped = 0
    outcomes: list[tuple[PlanRow, str]] = []
    # Мероприятие каждой строки -- настоящее при записи и временное, вне
    # сессии, при проверке: по нему ответственный сопоставляется с сотрудником.
    targets: list[tuple[PlanRow, Event]] = []

    for row in rows:
        if not row.is_importable:
            skipped += 1
            outcomes.append((row, "skipped"))
            continue

        year = row.academic_year or target_year
        existing = await repository.exists_same_plan_row(
            title=row.title, academic_year=year, subdivision_id=row.subdivision_id
        )

        if existing is not None:
            updated += 1
            outcome = "updated"
            if not dry_run:
                apply_row(existing, row)
                event_service.recompute_status(existing)
                targets.append((row, existing))
            else:
                preview = Event(title=row.title, academic_year=year)
                apply_row(preview, row)
                if " ".join(row.responsible_name.split()) == " ".join(
                    (existing.responsible_name or "").split()
                ):
                    preview.responsible_profile_id = existing.responsible_profile_id
                targets.append((row, preview))
        else:
            created += 1
            outcome = "created"
            event = Event(title=row.title, academic_year=year)
            apply_row(event, row)
            if not dry_run:
                event.created_by_profile_id = context.actor_id
                event_service.recompute_status(event)
                repository.add(event)
            targets.append((row, event))

        outcomes.append((row, outcome))

    # Ответственных сопоставляем одной пачкой на весь файл. Не нашёлся -- не
    # ошибка: ФИО сохранится текстом, но человек должен знать, что ссылки на
    # профиль в таблице не будет.
    statuses = await resolve_responsibles(
        [event for _row, event in targets], users_client, force=True
    )
    for row, event in targets:
        status_ = statuses.get(id(event))
        if status_ == "not_found":
            row.issues.append(
                f"ответственный «{row.responsible_name}» не найден среди сотрудников"
            )
        elif status_ == "ambiguous":
            row.issues.append(
                f"ответственному «{row.responsible_name}» подходят несколько сотрудников — "
                "укажите ФИО полностью"
            )

    payload_rows = [_row_payload(row, outcome) for row, outcome in outcomes]

    if not dry_run:
        await session.flush()
        if settings.cloud_folders_enabled:
            directory = {item['id']:item for item in subdivisions}
            for _row, event in targets:
                unit = directory.get(event.subdivision_id,{})
                event.subdivision_short_name = unit.get('short_name') or event.subdivision_short_name or ''
                if not event.cloud_folder_path:
                    await allocate_folder(session,event)
                queue_integration(session,event)

    record = PlanImport(
        academic_year=target_year,
        file_name=(file.filename or "")[:255],
        dry_run=dry_run,
        rows_total=len(rows),
        rows_created=created,
        rows_updated=updated,
        rows_skipped=skipped,
        issues_json=json.dumps(
            [r for r in payload_rows if r["issues"]], ensure_ascii=False
        )[:100000],
        actor_profile_id=context.actor_id,
        actor_name=context.actor_name,
    )
    session.add(record)
    await session.flush()

    if not dry_run:
        get_app_logger().action(
            actor_type="user",
            actor_id=context.actor_id,
            actor_name=context.actor_name,
            action="events_plan_import",
            entity_type="plan_import",
            entity_id=record.id,
            summary=(
                f"Импорт плана «{file.filename}» за {target_year}: "
                f"{created} новых, {updated} обновлено, {skipped} пропущено"
            ),
            details_json={
                "academic_year": target_year,
                "rows_total": len(rows),
                "created": created,
                "updated": updated,
                "skipped": skipped,
            },
        )

    return {
        "dry_run": dry_run,
        "academic_year": target_year,
        "file_name": file.filename,
        "rows_total": len(rows),
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "issues_total": sum(1 for r in payload_rows if r["issues"]),
        "directory_warning": directory_warning,
        "rows": payload_rows,
    }
