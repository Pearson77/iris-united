from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Iterable

from .models import DailySnapshot, EntrantRow, MetricComparison


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    NEEDS_VERIFICATION = "needs_verification"


def _parse_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    return text in {"1", "true", "yes", "y", "да", "ок"}


def _parse_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _parse_float(value: object) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def map_entrant_row(raw: dict[str, object]) -> EntrantRow:
    raw_flags = {
        "accepted": raw.get("accepted"),
        "iHP": raw.get("iHP"),
        "iHPO": raw.get("iHPO"),
        "appOriginalCount": raw.get("appOriginalCount"),
        "pc": raw.get("pc"),
        "ioi": raw.get("ioi"),
    }
    verification_notes: list[str] = []

    accepted = _parse_bool(raw.get("accepted"))
    has_original = _parse_bool(raw.get("iHP")) or _parse_bool(raw.get("iHPO"))

    if raw.get("appOriginalCount") is not None:
        app_original_count = _parse_int(raw.get("appOriginalCount"))
        if app_original_count is not None:
            if has_original and app_original_count == 0:
                verification_notes.append("appOriginalCount contradicts original flags")
            if not has_original and app_original_count > 0:
                verification_notes.append(
                    "appOriginalCount suggests original flags but entrant flags are empty"
                )

    return EntrantRow(
        external_entrant_id=str(raw.get("id") or raw.get("external_entrant_id") or ""),
        snils_hash=None,
        super_code=str(raw.get("superCode") or "") or None,
        priority=_parse_int(raw.get("priority")),
        final_mark=_parse_float(raw.get("finalMark")),
        entrance_mark=_parse_float(raw.get("entranceMark")),
        achievement_mark=_parse_float(raw.get("achievementMark")),
        average_score=_parse_float(raw.get("averageScore")),
        marks=str(raw.get("marks") or "") or None,
        place=_parse_int(raw.get("place")),
        has_consent=accepted,
        has_original=has_original,
        need_dormitory=_parse_bool(raw.get("needDormitory"))
        if raw.get("needDormitory") is not None
        else None,
        raw_flags_json=raw_flags,
        verification_notes=verification_notes,
    )


@dataclass(slots=True)
class DailyMetricsResult:
    snapshot: DailySnapshot
    entrants: list[EntrantRow]


def calculate_daily_metrics(
    direction_source_id: str,
    snapshot_date: date,
    captured_at,
    entrants: Iterable[EntrantRow],
    *,
    source_updated_at=None,
    plan: int | None = None,
    app_original_count: int | None = None,
    target_plan: int | None = None,
    target_applications: int | None = None,
    total_applications: int | None = None,
    is_final_for_day: bool = False,
) -> DailySnapshot:
    items = list(entrants)
    # "ВСЕГО с квотами и целевиками" берём из общей страницы (сумма заявлений по
    # бюджетным конкурсам). Фолбэк на число строк общего конкурса, если не задано.
    resolved_total_applications = (
        len(items) if total_applications is None else int(total_applications)
    )
    priority_1_count = sum(1 for item in items if item.priority == 1)
    priority_2_count = sum(1 for item in items if item.priority == 2)
    consent_count = sum(1 for item in items if item.has_consent)
    consent_priority_1_count = sum(
        1 for item in items if item.has_consent and item.priority == 1
    )
    consent_priority_2_count = sum(
        1 for item in items if item.has_consent and item.priority == 2
    )
    original_priority_1_count = sum(
        1 for item in items if item.has_original and item.priority == 1
    )
    original_priority_2_count = sum(
        1 for item in items if item.has_original and item.priority == 2
    )
    resolved_target_applications = (
        0 if target_applications is None else target_applications
    )
    if target_plan is None or target_plan <= 0:
        resolved_target_applications = 0

    verification_notes: list[str] = []
    verification_status = VerificationStatus.VERIFIED

    if app_original_count is not None:
        derived_originals = sum(1 for item in items if item.has_original)
        if derived_originals != app_original_count:
            verification_status = VerificationStatus.NEEDS_VERIFICATION
            verification_notes.append(
                f"appOriginalCount={app_original_count} does not match derived original rows={derived_originals}"
            )

    if any(note for item in items for note in item.verification_notes):
        verification_status = VerificationStatus.NEEDS_VERIFICATION
        verification_notes.extend(
            note for item in items for note in item.verification_notes
        )

    return DailySnapshot(
        direction_source_id=direction_source_id,
        snapshot_date=snapshot_date,
        captured_at=captured_at,
        source_updated_at=source_updated_at,
        total_applications=resolved_total_applications,
        priority_1_count=priority_1_count,
        priority_2_count=priority_2_count,
        consent_count=consent_count,
        original_priority_1_count=original_priority_1_count,
        original_priority_2_count=original_priority_2_count,
        consent_priority_1_count=consent_priority_1_count,
        consent_priority_2_count=consent_priority_2_count,
        plan=plan,
        target_plan=target_plan,
        target_applications=resolved_target_applications,
        app_original_count=app_original_count,
        is_final_for_day=is_final_for_day,
        verification_status=verification_status,
        verification_notes=verification_notes,
    )


def snapshot_delta(
    current: DailySnapshot, previous: DailySnapshot | None, metric_name: str
) -> int | None:
    if previous is None:
        return None
    return int(getattr(current, metric_name)) - int(getattr(previous, metric_name))


def compare_with_baselines(
    metric_key: str,
    current_value: float | int | None,
    values_by_year: dict[int, float | int | None],
) -> MetricComparison:
    current = 0 if current_value is None else int(current_value)
    value_2024 = 0 if values_by_year.get(2024) is None else int(values_by_year[2024])
    value_2023 = 0 if values_by_year.get(2023) is None else int(values_by_year[2023])
    return MetricComparison(
        metric_key=metric_key,
        current_value=current,
        delta_to_2024=current - value_2024,
        delta_to_2023=current - value_2023,
    )
