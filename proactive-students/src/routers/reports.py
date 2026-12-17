"""Итоги семестра для преподавателей: баллы и категории активности студентов."""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.api_serialization import semester_payload
from src.authorization import ProactiveContext, require_reports
from src.dependencies import get_readonly_session, require_section_access, get_users_client
from src.services.report_access import visible_profiles
from src.routers.common import resolve_semester
from src.services import exports
from src.services.ledger import Standing, ACTIVITY_CATEGORIES, standings

router = APIRouter(prefix="/reports", tags=["reports"])

NO_LEVEL = "Без категории"


async def _rows(
    session: AsyncSession,
    semester_id: int | None,
    study_group_id: int | None,
    level: str,
    context, users_client,
):
    semester = await resolve_semester(session, semester_id)
    if semester is None:
        return None, [], []
    rows = await standings(session, semester)
    allowed = await visible_profiles(context, [r.profile_id for r in rows], users_client)
    rows = [r for r in rows if r.profile_id in allowed]
    from src.services.ledger import _rank
    rows = _rank(rows)
    groups = sorted(
        {(row.study_group_id, row.study_group_title) for row in rows if row.study_group_id},
        key=lambda item: item[1],
    )
    if study_group_id is not None:
        rows = [row for row in rows if row.study_group_id == study_group_id]
    if level:
        rows = [row for row in rows if (row.level_title or NO_LEVEL) == level]
    return semester, rows, groups


def _item(row: Standing) -> dict:
    payload = row.as_dict()
    payload["level_title"] = row.level_title or NO_LEVEL
    return payload


@router.get("/semester")
async def semester_report(
    semester_id: int | None = Query(default=None),
    study_group_id: int | None = Query(default=None),
    level: str = Query(default="", max_length=120),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    users_client=Depends(get_users_client),
):
    require_reports(context)
    semester, rows, groups = await _rows(session, semester_id, study_group_id, level, context, users_client)
    if semester is None:
        return {"semester": None, "items": [], "levels": [], "groups": []}
    counts = Counter(row.level_title or NO_LEVEL for row in rows)
    level_titles = list(ACTIVITY_CATEGORIES)
    if semester.status != "active":
        # У закрытого семестра категории — снимок; пороги могли с тех пор смениться.
        level_titles = sorted({row.level_title for row in rows if row.level_title})
    return {
        "semester": semester_payload(semester),
        "items": [_item(row) for row in rows],
        "levels": [
            {"title": title, "count": counts.get(title, 0)}
            for title in [*level_titles, NO_LEVEL]
        ],
        "groups": [{"id": group_id, "title": title} for group_id, title in groups],
    }


@router.get("/semester/export")
async def semester_report_export(
    semester_id: int | None = Query(default=None),
    study_group_id: int | None = Query(default=None),
    level: str = Query(default="", max_length=120),
    context: ProactiveContext = Depends(require_section_access),
    session: AsyncSession = Depends(get_readonly_session),
    users_client=Depends(get_users_client),
):
    require_reports(context)
    semester, rows, _groups = await _rows(session, semester_id, study_group_id, level, context, users_client)
    title = semester.title if semester else "Итоги"
    content = exports.build_results_workbook(title, [_item(row) for row in rows])
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in title).strip("-")
    return exports.export_payload(file_name=f"proactive-{safe or 'itogi'}.xlsx", content=content)
