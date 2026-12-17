from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.services.recurrence_service import RecurrenceService, compute_next_run

MSK = ZoneInfo("Europe/Moscow")


def test_daily_same_day_when_time_still_ahead():
    after = datetime(2026, 7, 11, 7, 0, tzinfo=UTC)  # 10:00 MSK
    nxt = compute_next_run("daily", "11:00", [], after=after)
    local = nxt.astimezone(MSK)
    assert (local.hour, local.minute) == (11, 0)
    assert local.date() == after.astimezone(MSK).date()


def test_daily_rolls_to_next_day_when_passed():
    after = datetime(2026, 7, 11, 9, 0, tzinfo=UTC)  # 12:00 MSK
    nxt = compute_next_run("daily", "11:00", [], after=after)
    local = nxt.astimezone(MSK)
    assert (local.hour, local.minute) == (11, 0)
    assert local.date() == after.astimezone(MSK).date() + timedelta(days=1)


def test_daily_exact_slot_rolls_forward():
    after = datetime(2026, 7, 11, 8, 0, tzinfo=UTC)
    nxt = compute_next_run("daily", "11:00", [], after=after)
    assert nxt.astimezone(MSK).date() == after.astimezone(MSK).date() + timedelta(
        days=1
    )


def test_naive_after_is_treated_as_utc():
    naive = datetime(2026, 7, 11, 7, 0)  # 10:00 MSK
    nxt = compute_next_run("daily", "11:00", [], after=naive)
    local = nxt.astimezone(MSK)
    assert (local.hour, local.minute) == (11, 0)


def test_weekly_all_days_fires_today_when_ahead():
    after = datetime(2026, 7, 11, 7, 0, tzinfo=UTC)  # 10:00 MSK
    nxt = compute_next_run("weekly", "11:00", [0, 1, 2, 3, 4, 5, 6], after=after)
    local = nxt.astimezone(MSK)
    assert (local.hour, local.minute) == (11, 0)
    assert local.date() == after.astimezone(MSK).date()


def test_weekly_specific_day_three_days_ahead():
    after = datetime(2026, 7, 11, 7, 0, tzinfo=UTC)
    after_local = after.astimezone(MSK)
    target_day = (after_local.weekday() + 3) % 7
    nxt = compute_next_run("weekly", "09:00", [target_day], after=after)
    local = nxt.astimezone(MSK)
    assert local.weekday() == target_day
    assert (local.hour, local.minute) == (9, 0)
    assert (local.date() - after_local.date()).days == 3


def test_weekly_same_day_but_passed_rolls_a_full_week():
    after = datetime(2026, 7, 11, 9, 0, tzinfo=UTC)  # 12:00 MSK
    after_local = after.astimezone(MSK)
    today = after_local.weekday()
    nxt = compute_next_run("weekly", "11:00", [today], after=after)
    local = nxt.astimezone(MSK)
    assert local.weekday() == today
    assert (local.date() - after_local.date()).days == 7


def test_weekly_with_no_days_returns_none():
    after = datetime(2026, 7, 11, 7, 0, tzinfo=UTC)
    assert compute_next_run("weekly", "11:00", [], after=after) is None


@pytest.mark.parametrize("bad_time", ["25:00", "11:60", "abc", "11", "11:00:00"])
def test_validate_rejects_bad_run_time(bad_time):
    with pytest.raises(ValueError):
        RecurrenceService._validate("daily", bad_time, [])


def test_validate_weekly_requires_at_least_one_day():
    with pytest.raises(ValueError):
        RecurrenceService._validate("weekly", "11:00", [])


def test_validate_rejects_unknown_frequency():
    with pytest.raises(ValueError):
        RecurrenceService._validate("hourly", "11:00", [])


def test_validate_normalizes_and_dedupes_days():
    days = RecurrenceService._validate("weekly", "11:00", [3, 1, 1, 0])
    assert days == [0, 1, 3]
