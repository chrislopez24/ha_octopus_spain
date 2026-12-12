"""Privacy-preserving diagnostics for Octopus Energy Spain."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import CONF_AGREEMENT_ID


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """Report refresh and coverage, never credentials, invoices or actual usage."""

    runtime = getattr(entry, "runtime_data", None)
    if runtime is None:
        return {"loaded": False}
    coordinator = runtime.coordinator
    data = coordinator.data
    measurements = data.measurements
    return {
        "loaded": True,
        "automatic_polling": not entry.pref_disable_polling,
        "last_update_success": coordinator.last_update_success,
        "agreement_changed": coordinator.selection.agreement_id != entry.data.get(CONF_AGREEMENT_ID),
        "last_refresh": coordinator.last_refresh,
        "stale_sections": list(data.stale_sections),
        "measurements": {
            key: measurements.get(key)
            for key in (
                "points_count",
                "total_count",
                "truncated",
                "complete_days_count",
                "last_7_days_count",
                "last_31_days_count",
                "hourly_points_count",
                "hourly_total_count",
                "hourly_truncated",
                "hourly_days_count",
                "incomplete_hourly_days",
                "api_cost_days_count",
                "estimated_cost_days_count",
            )
        },
        "period_prices_count": len(data.tariff.get("period_prices", {})),
        "invoices_count": len(data.invoices),
        "credits_truncated": data.credits.get("truncated"),
        "solar_wallet_available": data.solar_wallet.get("available"),
        "intelligent_go_available": data.intelligent_go.get("available"),
    }
