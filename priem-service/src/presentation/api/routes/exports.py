from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from application.services.export_application_service import ExportApplicationService
from presentation.api.dependencies import (
    get_export_application_service,
    require_admission_view,
)

router = APIRouter(prefix="/exports", tags=["exports"])


@router.post("/daily", dependencies=[Depends(require_admission_view)])
def exports_daily(
    format: str = "xlsx",
    date_value: str | None = Query(default=None, alias="date"),
    edu_level: int = Query(default=2),
    service: ExportApplicationService = Depends(get_export_application_service),
) -> dict[str, object]:
    parsed_date = None if date_value is None else date.fromisoformat(date_value)
    result = service.create_daily_export(
        format, snapshot_date=parsed_date, edu_level=edu_level
    )
    return {**result, **service.file_payload(result)}


@router.post("/paid/daily", dependencies=[Depends(require_admission_view)])
def exports_paid_daily(
    format: str = "xlsx",
    date_value: str | None = Query(default=None, alias="date"),
    edu_level: int = Query(default=2),
    service: ExportApplicationService = Depends(get_export_application_service),
) -> dict[str, object]:
    parsed_date = None if date_value is None else date.fromisoformat(date_value)
    result = service.create_daily_export(
        format, snapshot_date=parsed_date, scope="paid", edu_level=edu_level
    )
    return {**result, **service.file_payload(result)}


@router.post("/comparison", dependencies=[Depends(require_admission_view)])
def exports_comparison(
    format: str = "xlsx",
    date_value: str | None = Query(default=None, alias="date"),
    baseline_year: int | None = None,
    service: ExportApplicationService = Depends(get_export_application_service),
) -> dict[str, object]:
    parsed_date = None if date_value is None else date.fromisoformat(date_value)
    result = service.create_comparison_export(
        format, snapshot_date=parsed_date, baseline_year=baseline_year
    )
    return {**result, **service.file_payload(result)}


@router.post("/paid/comparison", dependencies=[Depends(require_admission_view)])
def exports_paid_comparison(
    format: str = "xlsx",
    date_value: str | None = Query(default=None, alias="date"),
    baseline_year: int | None = None,
    service: ExportApplicationService = Depends(get_export_application_service),
) -> dict[str, object]:
    parsed_date = None if date_value is None else date.fromisoformat(date_value)
    result = service.create_comparison_export(
        format, snapshot_date=parsed_date, baseline_year=baseline_year, scope="paid"
    )
    return {**result, **service.file_payload(result)}
