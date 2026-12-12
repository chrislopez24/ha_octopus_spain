"""Time a synthetic Octopus dashboard locally, without Home Assistant or a network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
import sys
from timeit import repeat
import tracemalloc
from zoneinfo import ZoneInfo

# Import only the standalone helpers. The integration package imports HA on startup.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "octopus_spain"))
from measurements import measurement_dashboard_data  # noqa: E402

MADRID = ZoneInfo("Europe/Madrid")
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)


def _point(start: datetime, end: datetime, kwh: float) -> dict:
    return {
        "start_at": start.astimezone(MADRID).isoformat(),
        "end_at": end.astimezone(MADRID).isoformat(),
        "value": round(kwh, 6),
        "unit": "kWh",
        "cost_incl_tax": None,
    }


def _synthetic_month() -> tuple[list[dict], list[dict]]:
    """October 2026 has 745 hours, 21 working days and a national holiday."""

    daily, hourly = [], []
    for day in range(1, 32):
        start = datetime(2026, 10, day, tzinfo=MADRID)
        end = start + DAY
        instant = start.astimezone(UTC)
        stop = end.astimezone(UTC)
        values = []
        while instant < stop:
            values.append((instant.hour + 1) / 100)
            hourly.append(_point(instant, instant + HOUR, values[-1]))
            instant += HOUR

        # Mimic three same-date rows on weekdays and a single row on 12 October
        # and weekends. The order of the daily rows is immaterial.
        groups = (values[:8], values[8:16], values[16:]) if start.weekday() < 5 and day != 12 else (values,)
        daily.extend(_point(start, end, sum(group)) for group in groups)
    return daily, hourly


def main() -> None:
    """Exclude input generation, network I/O and memory tracing from the timings."""

    daily, hourly = _synthetic_month()
    tariff = {
        "variable_prices": {"punta": 0.20, "llano": 0.15, "valle": 0.12},
        "sun_club_enabled": True,
        "sun_club_discount": 0.45,
        "sun_club_start_hour": 12,
        "sun_club_end_hour": 18,
    }

    def calculate():
        return measurement_dashboard_data(daily, hourly, **tariff)

    result = calculate()
    if result["estimated_cost_days_count"] != 31 or result["hourly_points_count"] != 745:
        raise RuntimeError("The benchmark did not process the complete synthetic month")

    iterations = 15
    timings = repeat(calculate, number=iterations, repeat=7)
    tracemalloc.start()
    try:
        calculate()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    print(f"{median(timings) * 1000 / iterations:.3f} ms median per dashboard (7 x {iterations} runs)")
    print(f"{peak / 1024:.1f} KiB peak traced Python allocations per dashboard")


if __name__ == "__main__":
    main()
