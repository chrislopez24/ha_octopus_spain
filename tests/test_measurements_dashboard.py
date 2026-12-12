"""Regression tests for Octopus energy aggregation with synthetic data."""

from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

import pytest

from custom_components.octopus_spain import mappers, measurements

MADRID = ZoneInfo("Europe/Madrid")
PRICES = {"punta": 0.30, "llano": 0.20, "valle": 0.10}


def _point(start, end, kwh, cost=None):
    return {
        "start_at": start.isoformat(),
        "end_at": end.isoformat(),
        "unit": "kWh",
        "value": kwh,
        "cost_incl_tax": cost,
    }


def _day(ymd, kwh, cost=None):
    start = datetime.fromisoformat(ymd).replace(tzinfo=MADRID)
    return _point(start, start + timedelta(days=1), kwh, cost)


def _hour(ymd, hour, kwh):
    start = datetime.fromisoformat(ymd).replace(hour=hour, tzinfo=MADRID)
    return _point(start, start + timedelta(hours=1), kwh)


def test_identical_tariff_rows_on_weekdays_are_separate_contributions():
    weekday = "2026-04-06"
    sunday = "2026-04-05"
    daily = [_day(weekday, 2, 0.4)] * 3 + [_day(sunday, 4, 0.5)]
    hourly = [_hour(weekday, h, 2) for h in (9, 15, 20)] + [_hour(sunday, 13, 4)]
    data = measurements.measurement_dashboard_data(daily, hourly, variable_prices=PRICES)

    assert data["points_count"] == data["complete_daily_points_count"] == 4
    assert data["complete_days_count"] == data["last_7_days_count"] == 2
    assert data["last_day_consumption_kwh"] == 6
    assert measurements.measurement_rollups(daily)["last_day_consumption_kwh"] == 6
    assert data["last_day_cost_eur"] == 1.2
    assert data["last_7_days_consumption_kwh"] == 10
    assert data["last_7_days_cost_eur"] == 1.7
    assert data["series"]["daily"] == [
        {"date": sunday, "kwh": 4, "cost_eur": 0.5},
        {"date": weekday, "kwh": 6, "cost_eur": 1.2},
    ]
    assert measurements.average_daily_consumption(data["series"], 7) == 5
    assert data["period_series"] == data["hourly_period_series"]
    assert data["period_series"]["daily"][-1] == {
        "date": weekday,
        "total_kwh": 6,
        "punta_kwh": 2,
        "llano_kwh": 4,
        "valle_kwh": 0,
    }
    assert data["incomplete_hourly_days"] == 0
    assert data["series_by_date"] == {sunday: 0.4, weekday: 1.4}
    assert data["cost_preference"] == "api"
    assert data["estimated_last_day_cost_eur"] == 1.4


def test_daily_only_service_retains_raw_readings_without_inventing_a_valle_split():
    day = "2026-04-06"
    rows = [_day(day, 1, 0.2), _day(day, 3, None), _day(day, 4, 0.4)]
    result = mappers.measurement_totals(rows, daily_only=True, total_count=3)
    assert result["points"] == rows
    assert result["total_count"] == result["points_count"] == 3
    assert result["complete_days_count"] == 1
    assert result["series"]["daily"] == [{"date": day, "kwh": 8, "cost_eur": None}]
    assert result["api_cost_available"] is False
    assert result["period_series"] == {"daily": [], "monthly": []}


def test_partial_daily_response_does_not_fall_back_to_hourly_as_complete_day():
    rows = [_hour("2026-04-06", 11, 2)]
    dashboard = measurements.measurement_dashboard_data(rows, rows, variable_prices=PRICES)
    assert dashboard["complete_days_count"] == dashboard["points_count"] == 0
    assert dashboard["last_day_consumption_kwh"] is None
    assert dashboard["estimated_last_day_cost_eur"] is None
    assert dashboard["series"]["daily"] == dashboard["hourly_period_series"]["daily"] == []
    hourly = mappers.measurement_totals(rows)
    assert hourly["last_day_consumption_kwh"] == 2
    assert hourly["complete_days_count"] == 0


def test_hours_must_match_daily_energy_and_missing_latest_cost_does_not_shift_dates():
    daily = [_day("2026-04-06", 2), _day("2026-04-07", 5)]
    hourly = [
        _hour("2026-04-05", 23, 100),
        _hour("2026-04-06", 12, 2),
        _hour("2026-04-07", 8, 1),
    ]
    data = measurements.measurement_dashboard_data(daily, hourly, base_energy_price=0.1)
    assert data["last_day_consumption_kwh"] == 5
    assert data["series_by_date"] == {"2026-04-06": 0.2}
    assert data["estimated_last_day_cost_eur"] is None
    assert data["estimated_last_7_days_cost_eur"] == 0.2
    assert data["estimated_last_7_days_count"] == data["hourly_days_count"] == 1
    assert data["incomplete_hourly_days"] == 1
    assert data["latest_hourly_date"] == "2026-04-06"
    assert (
        measurements.latest_period_consumption(
            data["hourly_period_series"], "total", data["latest_period_start"]
        )
        is None
    )
    assert data["hourly_period_series"]["monthly"][0]["total_kwh"] == 2


def test_costs_and_averages_use_calendar_windows_even_with_missing_days():
    daily = [_day("2026-04-01", 100), _day("2026-04-03", 2), _day("2026-04-08", 6)]
    hourly = [_hour("2026-04-01", 10, 100), _hour("2026-04-03", 13, 2)]
    result = measurements.measurement_dashboard_data(daily, hourly, base_energy_price=0.15)
    assert result["last_7_days_consumption_kwh"] == 8
    assert result["last_7_days_count"] == 2
    assert result["estimated_last_7_days_cost_eur"] == 0.3
    assert measurements.average_daily_consumption(result["series"], 7) == 4
    assert measurements.average_daily_cost(result["series_by_date"], 7, result["latest_period_start"]) == 0.3
    assert measurements.average_daily_cost(result["series_by_date"], 0) is None


def test_meter_rounding_tolerance_does_not_hide_larger_discrepancies():
    daily = [_day("2026-04-06", 1), _day("2026-04-07", 1)]
    hourly = [_hour("2026-04-06", 13, 0.999), _hour("2026-04-07", 15, 0.998)]
    data = measurements.measurement_dashboard_data(daily, hourly, base_energy_price=0.1)
    assert data["incomplete_hourly_days"] == 1
    assert data["series_by_date"] == {"2026-04-06": 0.0999}


def test_misaligned_hour_cannot_be_charged_at_just_one_tariff():
    start = datetime(2026, 4, 6, 9, 30, tzinfo=MADRID)
    point = _point(start, start + timedelta(hours=1), 1)
    result = measurements.measurement_dashboard_data([_day("2026-04-06", 1)], [point], variable_prices=PRICES)
    assert result["hourly_points_count"] == 0
    assert result["incomplete_hourly_days"] == 1
    assert result["period_series"]["daily"] == []
    assert result["estimated_last_day_cost_eur"] is None


@pytest.mark.parametrize(("ymd", "hours"), [("2026-03-29", 23), ("2026-10-25", 25)])
def test_utc_intervals_follow_the_real_madrid_day_across_dst(ymd, hours):
    start = datetime.fromisoformat(ymd).replace(tzinfo=MADRID).astimezone(timezone.utc)
    end = start + timedelta(hours=hours)
    daily = [_point(start, end, hours)]
    hourly = [
        _point(start + timedelta(hours=h), start + timedelta(hours=h + 1), 1) for h in reversed(range(hours))
    ]
    data = measurements.measurement_dashboard_data(
        daily, hourly, variable_prices=PRICES, sun_club_enabled=True, sun_club_discount=0.45
    )
    assert data["complete_days_count"] == data["hourly_days_count"] == 1
    assert data["series"]["daily"] == [{"date": ymd, "kwh": hours, "cost_eur": None}]
    assert data["hourly_points_count"] == hours
    assert data["period_series"]["daily"][0]["valle_kwh"] == hours
    assert data["estimated_last_day_cost_eur"] == pytest.approx((hours - 6 * 0.45) * 0.1)
    assert data["latest_period_start"] == start.astimezone(MADRID).isoformat()
    assert data["latest_period_end"] == end.astimezone(MADRID).isoformat()


def test_service_totals_cover_the_entire_leap_year_and_daily_series_are_grouped():
    start = datetime(2024, 1, 1, tzinfo=MADRID)
    daily = [_point(start + timedelta(days=n), start + timedelta(days=n + 1), 1, 0.2) for n in range(366)]
    result = mappers.measurement_totals(daily, daily_only=True)
    assert result["total_consumption_kwh"] == result["complete_days_count"] == 366
    assert result["last_365_days_consumption_kwh"] == 365
    assert result["total_cost_eur"] == 73.2
    assert result["last_365_days_cost_eur"] == 73
    hours = [_hour("2026-04-06", 12, 2), _hour("2026-04-06", 11, 5)]
    result = mappers.measurement_totals(hours)
    assert result["points_count"] == 2
    assert result["series"]["daily"] == [{"date": "2026-04-06", "kwh": 7, "cost_eur": None}]


@pytest.mark.parametrize(
    "ymd",
    [
        "2026-01-01",
        "2026-01-06",
        "2026-05-01",
        "2025-08-15",
        "2026-10-12",
        "2027-11-01",
        "2027-12-06",
        "2026-12-08",
        "2026-12-25",
    ],
)
def test_fixed_national_holidays_are_off_peak_even_on_weekdays(ymd):
    local = datetime.fromisoformat(ymd).replace(hour=12, tzinfo=MADRID)
    assert local.weekday() < 5
    assert measurements.spanish_period(local) == "valle"
    result = measurements.measurement_dashboard_data(
        [_day(ymd, 1)],
        [_hour(ymd, 12, 1)],
        variable_prices=PRICES,
        sun_club_enabled=True,
        sun_club_discount=0.45,
    )
    assert result["estimated_last_day_cost_eur"] == 0.055


@pytest.mark.parametrize("day", ["2026-03-19", "2026-04-03", "2026-11-02", "2026-12-07"])
def test_movable_substitutable_and_transferred_holidays_keep_weekday_prices(day):
    assert measurements.spanish_period(datetime.fromisoformat(day).replace(hour=12)) == "punta"


def test_madrid_month_and_time_of_use_are_independent_of_host_timezone():
    utc = datetime.fromisoformat("2026-04-30T22:30:00Z")
    costs = {"2026-04-30": 5, "2026-05-01": 0.5}
    assert measurements.current_month_estimated_cost(costs, utc) == 0.5
    periods = {"monthly": [{"period": "2026-05", "valle_kwh": 2}]}
    assert measurements.current_month_period_consumption(periods, "valle", utc) == 2
    assert measurements.spanish_period(datetime.fromisoformat("2026-04-06T08:00:00Z")) == "punta"


def test_weekday_changes_period_at_the_start_of_the_billing_hour():
    periods = [measurements.spanish_period(datetime(2026, 4, 6, hour)) for hour in range(24)]
    assert periods == (
        ["valle"] * 8 + ["llano"] * 2 + ["punta"] * 4 + ["llano"] * 4 + ["punta"] * 4 + ["llano"] * 2
    )


def test_invalid_values_intervals_and_tariffs_never_leak_non_finite_json():
    valid = _day("2026-04-06", 0, "Infinity")
    invalid = [{**valid, "value": value} for value in (True, "NaN", "inf", "-Infinity", -1, 10**400)]
    invalid += [
        {**valid, "start_at": 123},
        {**valid, "end_at": "bad date"},
        {**valid, "end_at": valid["start_at"]},
        {**valid, "end_at": "2026-04-01T00:00:00Z"},
    ]
    result = measurements.measurement_dashboard_data(
        [valid, *invalid], [_hour("2026-04-06", 13, 0)], base_energy_price=float("nan")
    )
    assert result["points_count"] == 1
    assert result["last_day_consumption_kwh"] == 0
    assert result["last_day_cost_eur"] is None
    assert result["estimated_cost_source"] == "unavailable"
    assert result["hourly_period_series"]["daily"][0]["total_kwh"] == 0
    json.dumps(result, allow_nan=False)
