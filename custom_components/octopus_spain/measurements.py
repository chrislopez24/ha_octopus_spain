"""Graph-friendly measurement helpers for Octopus Energy Spain."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import groupby
from math import fsum, isfinite
from typing import Any
from zoneinfo import ZoneInfo

MADRID = ZoneInfo("Europe/Madrid")
_ONE_HOUR = timedelta(hours=1)
_PERIODS = ("punta", "llano", "valle")

# CNMC Circular 3/2020 art. 7.3 and RD 2001/1983 art. 45.1 (a-c).
# Only fixed, non-substitutable national holidays plus 6 January. Regional,
# transferred and movable holidays (including Good Friday) do not qualify.
_OFF_PEAK_DATES = frozenset(
    {
        (1, 1),
        (1, 6),
        (5, 1),
        (8, 15),
        (10, 12),
        (11, 1),
        (12, 6),
        (12, 8),
        (12, 25),
    }
)


@dataclass(frozen=True, slots=True)
class MeasurementPoint:
    """Normalized safe measurement point in Europe/Madrid."""

    start: datetime
    end: datetime | None
    kwh: float
    cost_eur: float | None
    hourly: bool = False


def measurement_summary(points: list[dict[str, Any]], *, daily_only: bool = False) -> dict[str, Any]:
    """Normalize once and summarize the full requested range for services."""

    normalized = normalize_measurement_points(points, complete_daily_only=daily_only)
    daily = normalized if daily_only else [p for p in normalized if _is_complete_daily_point(p)]
    use_daily = daily_only or bool(daily)
    selected = daily if use_daily else normalized
    days = _daily_totals(selected)
    api_cost = _sum_cost(days)
    return {
        **_rollups(days, len(selected), use_daily),
        "series": _graph_series(days),
        "period_series": {"daily": [], "monthly": []} if use_daily else _hourly_breakdown(selected)[0],
        "complete_daily_points_count": len(daily),
        "complete_days_count": len(days) if use_daily else 0,
        "total_consumption_kwh": _sum_kwh(days),
        "total_cost_eur": api_cost,
        "api_cost_available": api_cost is not None,
        "api_cost_days_count": sum(day.cost_eur is not None for day in days),
    }


def measurement_dashboard_data(
    daily_points: list[dict[str, Any]],
    hourly_points: list[dict[str, Any]],
    **tariff: Any,
) -> dict[str, Any]:
    """Join daily and hourly readings without building unused hourly rollups."""

    daily = measurement_summary(daily_points, daily_only=True)
    hourly = normalize_measurement_points(hourly_points)
    periods, estimates = _dashboard_breakdown(daily["series"]["daily"], hourly, **tariff)
    matched = periods["daily"]
    return {
        **daily,
        **estimates,
        "hourly_points_count": sum(point.hourly for point in hourly),
        "hourly_days_count": len(matched),
        "incomplete_hourly_days": daily["complete_days_count"] - len(matched),
        "latest_hourly_date": matched[-1]["date"] if matched else None,
        # Keep both Lovelace keys, but derive both from actual interval data.
        "period_series": periods,
        "hourly_period_series": periods,
        "cost_preference": "api" if daily["api_cost_available"] else "estimated",
    }


def measurement_rollups(
    points: list[dict[str, Any]], *, complete_daily_only: bool = False, bucket_same_day: bool = True
) -> dict[str, Any]:
    """Return rolling totals anchored to the latest date with readings."""

    normalized = normalize_measurement_points(points, complete_daily_only=complete_daily_only)
    days = _daily_totals(normalized) if bucket_same_day or complete_daily_only else normalized
    return _rollups(days, len(normalized), complete_daily_only)


def _rollups(days: list[MeasurementPoint], points_count: int, complete_daily_only: bool) -> dict[str, Any]:
    latest = days[-1] if days else None
    result = {
        "last_day_consumption_kwh": _round_or_none(latest.kwh) if latest else None,
        "last_day_cost_eur": _round_or_none(latest.cost_eur) if latest else None,
        "latest_period_start": latest.start.isoformat() if latest else None,
        "latest_period_end": latest.end.isoformat() if latest and latest.end else None,
        "points_count": points_count,
        "complete_daily_only": complete_daily_only,
    }
    for count in (7, 31, 365):
        window = _points_in_last_days(days, count)
        result[f"last_{count}_days_consumption_kwh"] = _sum_kwh(window)
        result[f"last_{count}_days_cost_eur"] = _sum_cost(window)
        result[f"last_{count}_days_count"] = len(window)
    return result


def measurement_graph_series(
    points: list[dict[str, Any]], *, complete_daily_only: bool = False
) -> dict[str, list[dict[str, Any]]]:
    """Return graph series with one row per local calendar day."""

    normalized = normalize_measurement_points(points, complete_daily_only=complete_daily_only)
    return _graph_series(_daily_totals(normalized))


def _daily_totals(points: list[MeasurementPoint]) -> list[MeasurementPoint]:
    """Combine all same-day readings, including equal-valued tariff periods."""

    days: list[MeasurementPoint] = []
    for _, group in groupby(points, key=lambda point: point.start.date()):
        # Kraken can send three identical midnight-to-midnight intervals on
        # weekdays (P1, P2, P3). All three contribute to the total.
        readings = list(group)
        if len(readings) == 1:
            days.append(readings[0])
            continue
        costs = [point.cost_eur for point in readings if point.cost_eur is not None]
        days.append(
            MeasurementPoint(
                start=readings[0].start,
                end=readings[-1].end,
                kwh=fsum(point.kwh for point in readings),
                cost_eur=fsum(costs) if len(costs) == len(readings) else None,
            )
        )
    return days


def _graph_series(days: list[MeasurementPoint]) -> dict[str, list[dict[str, Any]]]:
    return {
        "daily": [
            {
                "date": point.start.date().isoformat(),
                "kwh": round(point.kwh, 6),
                "cost_eur": _round_or_none(point.cost_eur),
            }
            for point in days
        ],
        "weekly": _bucket_series(days, _week_key),
        "monthly": _bucket_series(days, lambda point: point.start.date().isoformat()[:7]),
        "yearly": _bucket_series(days, lambda point: str(point.start.year)),
    }


def measurement_period_series(points: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Return hourly readings split into Spanish 2.0TD periods."""

    return _hourly_breakdown(normalize_measurement_points(points))[0]


def estimated_energy_costs_from_hourly(
    daily_points: list[dict[str, Any]],
    hourly_points: list[dict[str, Any]],
    **tariff: Any,
) -> dict[str, Any]:
    """Estimate energy-only costs over days reconciled with hourly consumption."""

    days = measurement_graph_series(daily_points, complete_daily_only=True)["daily"]
    return _dashboard_breakdown(days, normalize_measurement_points(hourly_points), **tariff)[1]


def _dashboard_breakdown(
    days: list[dict[str, Any]],
    hourly: list[MeasurementPoint],
    **tariff: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    daily_kwh = {day["date"]: day["kwh"] for day in days}
    periods, costs = _hourly_breakdown(hourly, daily_kwh=daily_kwh, **tariff)
    # Anchor estimates to the same date as consumption. If the latest day is
    # missing hourly data, never substitute the previous day's cost.
    latest = days[-1]["date"] if days else None
    estimates = {
        "estimated_last_day_cost_eur": costs.get(latest) if latest else None,
        "estimated_cost_source": "estimated_from_hourly_consumption_and_tariff" if costs else "unavailable",
        "estimated_cost_days_count": len(costs),
        "estimated_cost_includes_power": False,
        "estimated_cost_includes_taxes": False,
        "series_by_date": costs,
    }
    for count in (7, 31, 365):
        values = _window_values(costs, count, latest)
        estimates[f"estimated_last_{count}_days_cost_eur"] = round(fsum(values), 6) if values else None
        estimates[f"estimated_last_{count}_days_count"] = len(values)
    return periods, estimates


def _hourly_breakdown(
    hourly: list[MeasurementPoint],
    *,
    daily_kwh: dict[str, float] | None = None,
    variable_prices: dict[str, float] | None = None,
    base_energy_price: float | None = None,
    valid_from: str | None = None,
    valid_to: str | None = None,
    sun_club_enabled: bool = False,
    sun_club_discount: float = 0.0,
    sun_club_start_hour: int = 12,
    sun_club_end_hour: int = 18,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, float]]:
    """Compute period totals and energy estimates in the same pass."""

    prices = {
        period: _float_or_none(variable_prices.get(period) if variable_prices else base_energy_price)
        for period in _PERIODS
    }
    priced = all(price is not None for price in prices.values())
    daily: list[dict[str, Any]] = []
    monthly: dict[str, dict[str, float]] = {}
    costs: dict[str, float] = {}

    for day, group in groupby(hourly, key=lambda point: point.start.date()):
        key = day.isoformat()
        if daily_kwh is not None and key not in daily_kwh:
            continue
        totals = dict.fromkeys(_PERIODS, 0.0)
        cost = 0.0
        has_hours = False
        for point in group:
            if not point.hourly:
                continue
            has_hours = True
            period = spanish_period(point.start)
            totals[period] += point.kwh
            price = prices[period]
            if priced and price is not None:
                if sun_club_enabled and sun_club_start_hour <= point.start.hour < sun_club_end_hour:
                    price *= 1 - sun_club_discount
                cost += point.kwh * price

        # A missing zero interval need not invalidate a 23/24/25-hour day.
        # Reject days with missing energy, allowing 1 Wh of rounding error.
        if not has_hours or (
            daily_kwh is not None and abs(round(fsum(totals.values()) - daily_kwh[key], 6)) > 0.001
        ):
            continue
        daily.append(_period_row("date", key, totals))
        month = monthly.setdefault(key[:7], dict.fromkeys(_PERIODS, 0.0))
        for period in _PERIODS:
            month[period] += totals[period]
        if priced and (not valid_from or key >= valid_from) and (not valid_to or key < valid_to):
            costs[key] = round(cost, 6)

    return {
        "daily": daily,
        "monthly": [_period_row("period", key, totals) for key, totals in monthly.items()],
    }, costs


def _period_row(key_name: str, key: str, totals: dict[str, float]) -> dict[str, Any]:
    return {
        key_name: key,
        "total_kwh": round(fsum(totals.values()), 6),
        **{f"{period}_kwh": round(value, 6) for period, value in totals.items()},
    }


def spanish_period(value: datetime) -> str:
    """Return the peninsular/Balearic 2.0TD energy period in Madrid time."""

    local = _in_madrid(value)
    if local.hour < 8 or local.weekday() >= 5 or (local.month, local.day) in _OFF_PEAK_DATES:
        return "valle"
    if 10 <= local.hour < 14 or 18 <= local.hour < 22:
        return "punta"
    return "llano"


def latest_period_consumption(
    period_series: dict[str, Any], period: str, latest_period_start: str | None = None
) -> float | None:
    """Return the period consumption on the date of the latest daily reading."""

    rows = period_series.get("daily") or []
    if latest_period_start:
        row = _row_by_key(rows, "date", latest_period_start[:10])
    else:
        row = max(rows, key=lambda row: row.get("date") or "", default={})
    return _period_consumption_value(row, period)


def current_month_period_consumption(
    period_series: dict[str, Any], period: str, now: datetime | None = None
) -> float | None:
    """Return current month consumption for a period split."""

    month_key = _in_madrid(now or datetime.now(MADRID)).date().isoformat()[:7]
    row = _row_by_key(period_series.get("monthly") or [], "period", month_key)
    return _period_consumption_value(row, period)


def current_month_estimated_cost(costs_by_date: dict[str, Any], now: datetime | None = None) -> float | None:
    """Return estimated energy-only cost for complete days in the current month."""

    month_key = _in_madrid(now or datetime.now(MADRID)).date().isoformat()[:7]
    costs = [
        cost
        for key, value in costs_by_date.items()
        if str(key).startswith(f"{month_key}-") and (cost := _float_or_none(value)) is not None
    ]
    return round(fsum(costs), 6) if costs else None


def average_daily_consumption(series: dict[str, Any], days: int) -> float | None:
    """Average available days inside the same calendar window as the total."""

    readings: dict[str, float] = {}
    for row in series.get("daily") or []:
        if row.get("date") and (kwh := _float_or_none(row.get("kwh"))) is not None:
            readings[row["date"]] = readings.get(row["date"], 0.0) + kwh
    values = _window_values(readings, days)
    return round(fsum(values) / len(values), 6) if values else None


def average_daily_cost(
    costs_by_date: dict[str, Any], days: int, latest_period_start: str | None = None
) -> float | None:
    """Average estimated costs within the consumption window, ignoring gaps."""

    values = _window_values(costs_by_date, days, latest_period_start)
    return round(fsum(values) / len(values), 6) if values else None


def _window_values(readings: dict[str, Any], days: int, anchor: str | None = None) -> list[float]:
    if not readings or days <= 0:
        return []
    values = {}
    for key, raw in readings.items():
        try:
            day = date.fromisoformat(key).toordinal()
        except (TypeError, ValueError):
            continue
        if (value := _float_or_none(raw)) is not None:
            values[day] = value
    if not values:
        return []
    last = date.fromisoformat(anchor[:10]).toordinal() if anchor else max(values)
    return [value for day, value in values.items() if last - days < day <= last]


def normalize_measurement_points(
    points: list[dict[str, Any]], *, complete_daily_only: bool = False
) -> list[MeasurementPoint]:
    """Normalize raw mapper points and drop invalid/sensitive fields."""

    normalized: list[MeasurementPoint] = []
    for point in points:
        parsed = _normalized_point(point)
        if parsed is None or (complete_daily_only and not _is_complete_daily_point(parsed)):
            continue
        normalized.append(parsed)
    normalized.sort(key=lambda point: point.start.timestamp())
    return normalized


def _normalized_point(point: dict[str, Any]) -> MeasurementPoint | None:
    if not isinstance(point, dict) or str(point.get("unit") or "").lower() != "kwh":
        return None
    kwh = _float_or_none(point.get("value"))
    if kwh is None or kwh < 0:
        return None
    try:
        start = _parse_datetime(point.get("start_at"))
        raw_end = point.get("end_at")
        end = _parse_datetime(raw_end) if raw_end is not None else None
        if end is not None and end <= start:
            return None
        # Compare absolute times before applying the shared Madrid timezone.
        # This preserves both 02:00 readings in October and 01:00–03:00 in March.
        hourly = end is not None and end - start == _ONE_HOUR
        start = start.astimezone(MADRID)
        hourly = hourly and start.minute == start.second == start.microsecond == 0
        end = end.astimezone(MADRID) if end else None
    except (TypeError, ValueError, OverflowError):
        return None
    cost = _float_or_none(point.get("cost_incl_tax"))
    if cost is not None and cost < 0:
        cost = None
    return MeasurementPoint(start=start, end=end, kwh=kwh, cost_eur=cost, hourly=hourly)


def _is_complete_daily_point(point: MeasurementPoint) -> bool:
    if point.end is None:
        return False
    return (
        point.start.hour == point.start.minute == point.start.second == point.start.microsecond == 0
        and point.end.hour == point.end.minute == point.end.second == point.end.microsecond == 0
        and (point.end.date() - point.start.date()).days == 1
    )


def _points_in_last_days(points: list[MeasurementPoint], days: int) -> list[MeasurementPoint]:
    if not points:
        return []
    first_date = points[-1].start.date().toordinal() - days + 1
    return [point for point in points if point.start.date().toordinal() >= first_date]


def _bucket_series(
    points: list[MeasurementPoint], key_fn: Callable[[MeasurementPoint], str]
) -> list[dict[str, Any]]:
    rows = []
    for period, group in groupby(points, key=key_fn):
        bucket = list(group)
        rows.append({"period": period, "kwh": _sum_kwh(bucket), "cost_eur": _sum_cost(bucket)})
    return rows


def _week_key(point: MeasurementPoint) -> str:
    year, week, _weekday = point.start.isocalendar()
    return f"{year}-W{week:02d}"


def _sum_kwh(points: list[MeasurementPoint]) -> float | None:
    return round(fsum(point.kwh for point in points), 6) if points else None


def _sum_cost(points: Iterable[MeasurementPoint]) -> float | None:
    values = [point.cost_eur for point in points if point.cost_eur is not None]
    return round(fsum(values), 6) if values else None


def _row_by_key(rows: list[dict[str, Any]], key: str, value: str) -> dict[str, Any]:
    return next((row for row in reversed(rows) if row.get(key) == value), {})


def _period_consumption_value(row: dict[str, Any], period: str) -> float | None:
    key = "total_kwh" if period == "total" else f"{period}_kwh"
    return _float_or_none(row.get(key))


def _round_or_none(value: float | None) -> float | None:
    return round(value, 6) if value is not None else None


def _in_madrid(value: datetime) -> datetime:
    if value.tzinfo is MADRID:
        return value
    if value.tzinfo is None:
        return value.replace(tzinfo=MADRID)
    return value.astimezone(MADRID)


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=MADRID).astimezone(UTC)
    return parsed


def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None
