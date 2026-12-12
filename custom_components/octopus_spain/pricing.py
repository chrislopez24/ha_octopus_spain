"""Local time-of-use prices, independent of the cloud refresh interval."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from typing import Any

from .const import SUN_CLUB_DISCOUNT, SUN_CLUB_END_HOUR, SUN_CLUB_START_HOUR
from .measurements import MADRID, spanish_period


def tariff_current(tariff: dict[str, Any], now: datetime) -> bool:
    """Respect exact cutovers, including contracts ending late in the day."""

    day = now.astimezone(MADRID).date().isoformat()
    start, end = tariff.get("valid_from"), tariff.get("valid_to")
    start_at, end_at = tariff.get("valid_from_at"), tariff.get("valid_to_at")
    started = now >= start_at if start_at else not start or start <= day
    active = now < end_at if end_at else not end or day < end
    return started and active


def sun_club_active(tariff: dict[str, Any], now: datetime) -> bool:
    """Return whether consumption now qualifies for the later Sun Club credit."""

    return (
        bool(tariff.get("sun_club_enabled"))
        and tariff_current(tariff, now)
        and (SUN_CLUB_START_HOUR <= now.astimezone(MADRID).hour < SUN_CLUB_END_HOUR)
    )


def energy_price(tariff: dict[str, Any], now: datetime) -> float | None:
    """Estimate the energy-only rate after any promotional credit, before taxes."""

    if not tariff_current(tariff, now):
        return None
    prices = tariff.get("period_prices") or {}
    price = prices.get(spanish_period(now)) if prices else tariff.get("base_energy_price")
    if price is not None and sun_club_active(tariff, now):
        return round(price * (1 - SUN_CLUB_DISCOUNT), 6)
    return price


def next_price_change(tariff: dict[str, Any], now: datetime) -> tuple[datetime | None, float | None]:
    """Find the next actual price change, skipping flat periods and holidays."""

    current = energy_price(tariff, now)
    if current is None:
        return None, None
    local = now.astimezone(MADRID)
    # 2.0TD boundaries are outside the DST gap and fold. Check a full week
    # to cover long weekends, returning no prediction past this agreement.
    for offset in range(8):
        day = local.date() + timedelta(days=offset)
        for hour in (0, 8, 10, SUN_CLUB_START_HOUR, 14, SUN_CLUB_END_HOUR, 22):
            candidate = datetime.combine(day, time(hour), MADRID)
            if candidate <= local:
                continue
            price = energy_price(tariff, candidate)
            if price != current:
                return (candidate, price) if price is not None else (None, None)
    return None, None


def measurement_prices(tariff: dict[str, Any]) -> dict[str, Any]:
    """Use the same tariff parameters for the dashboard and response actions."""

    # Do not price a whole day using a contract that covered only part of it.
    start, end = tariff.get("valid_from"), tariff.get("valid_to")
    start_at, end_at = tariff.get("valid_from_at"), tariff.get("valid_to_at")
    if start_at and start_at.time() != time.min:
        start = (start_at.date() + timedelta(days=1)).isoformat()
    if end_at and end_at.time() >= time(23, 59, 59):
        end = (end_at.date() + timedelta(days=1)).isoformat()
    return {
        "variable_prices": tariff.get("period_prices"),
        "base_energy_price": tariff.get("base_energy_price"),
        "valid_from": start,
        "valid_to": end,
        "sun_club_enabled": bool(tariff.get("sun_club_enabled")),
        "sun_club_discount": SUN_CLUB_DISCOUNT,
        "sun_club_start_hour": SUN_CLUB_START_HOUR,
        "sun_club_end_hour": SUN_CLUB_END_HOUR,
    }
