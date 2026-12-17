from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any


@dataclass(slots=True)
class DirectionSource:
    id: str
    name: str
    slug: str
    source_url: str
    source_type: str
    competition_id: str | None = None
    edu_level: int | None = None
    edu_form_id: int | None = None
    org_unit_id: str | None = None
    target_plan: int | None = None
    target_applications: int | None = None
    enabled: bool = True
    sort_order: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass(slots=True)
class EntrantRow:
    external_entrant_id: str
    snils_hash: str | None
    super_code: str | None
    priority: int | None
    final_mark: float | None
    entrance_mark: float | None
    achievement_mark: float | None
    average_score: float | None
    marks: str | None
    place: int | None
    has_consent: bool
    has_original: bool
    need_dormitory: bool | None
    raw_flags_json: dict[str, Any] = field(default_factory=dict)
    verification_notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class DailySnapshot:
    direction_source_id: str
    snapshot_date: date
    captured_at: datetime
    source_updated_at: datetime | None
    total_applications: int
    priority_1_count: int
    priority_2_count: int
    consent_count: int
    original_priority_1_count: int
    original_priority_2_count: int
    consent_priority_1_count: int = 0
    consent_priority_2_count: int = 0
    plan: int | None = None
    target_plan: int | None = None
    target_applications: int = 0
    app_original_count: int | None = None
    is_final_for_day: bool = False
    verification_status: str = "verified"
    verification_notes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class HistoricalBaseline:
    id: int | None
    year: int
    snapshot_date: date
    direction_name: str
    direction_source_id: str | None
    metric_key: str
    metric_value: float
    # Тип приёма, к которому относится baseline: "budget" (бюджет) или "paid"
    # (платка). Старые импортированные строки без этого поля считаются бюджетными.
    admission_type: str = "budget"
    source_file_name: str | None = None
    source_row_json: dict[str, Any] = field(default_factory=dict)
    imported_at: datetime | None = None


@dataclass(slots=True)
class MetricComparison:
    metric_key: str
    current_value: int
    delta_to_2024: int
    delta_to_2023: int
