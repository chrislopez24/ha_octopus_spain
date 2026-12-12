"""Sensor platform for Octopus Energy Spain."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CURRENCY_EURO, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import ATTR_RECENT_INVOICES, SUN_CLUB_DISCOUNT
from .coordinator import OctopusSpainCoordinator
from .entity import OctopusSpainEntity
from .measurements import (
    MADRID,
    current_month_estimated_cost,
    current_month_period_consumption,
    latest_period_consumption,
    spanish_period,
)
from .pricing import energy_price, next_price_change, sun_club_active, tariff_current

PARALLEL_UPDATES = 0

ValueFn = Callable[[OctopusSpainCoordinator], Any]
AttributesFn = Callable[[OctopusSpainCoordinator], dict[str, Any]]


@dataclass(frozen=True, kw_only=True)
class OctopusSensorEntityDescription(SensorEntityDescription):
    """Description for an Octopus sensor."""

    value_fn: ValueFn
    attrs_fn: AttributesFn | None = None


def _value(group: str, key: str) -> ValueFn:
    return lambda coordinator: getattr(coordinator.data, group).get(key)


def _date_value(group: str, key: str) -> ValueFn:
    def get_date(coordinator: OctopusSpainCoordinator) -> date | None:
        value = getattr(coordinator.data, group).get(key)
        if not value:
            return None
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return None

    return get_date


def _current_energy_price(coordinator: OctopusSpainCoordinator) -> float | None:
    return energy_price(coordinator.data.tariff, datetime.now(MADRID))


def _price_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    tariff = coordinator.data.tariff
    now = datetime.now(MADRID)
    period = spanish_period(now)
    return {
        "period": period,
        "price_before_credit": (tariff.get("period_prices") or {}).get(period)
        if tariff_current(tariff, now)
        else None,
        "stale": "agreement" in coordinator.data.stale_sections,
        "sun_club_credit_percent": round(SUN_CLUB_DISCOUNT * 100) if sun_club_active(tariff, now) else 0,
        "includes_taxes": False,
    }


def _next_price_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    tariff = coordinator.data.tariff
    change, price = next_price_change(tariff, datetime.now(MADRID))
    return {
        "next_price_eur_kwh": price,
        "next_period": spanish_period(change) if change else None,
        "sun_club_active": sun_club_active(tariff, change) if change else None,
    }


def _measurement_delay(coordinator: OctopusSpainCoordinator) -> int | None:
    latest = _latest_measurement_date(coordinator)
    return (datetime.now(MADRID).date() - latest).days if latest else None


_latest_measurement_date = _date_value("measurements", "latest_period_start")


def _invoice_count(coordinator: OctopusSpainCoordinator) -> int | None:
    data = coordinator.data
    if not data.invoices and "invoices" in data.stale_sections:
        return None
    return len(data.invoices)


def _invoice_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    invoices = coordinator.data.invoices
    latest = next((row for row in invoices if not row.get("annulled")), {})
    return {
        "latest_period_start": latest.get("period_start"),
        "latest_period_end": latest.get("period_end"),
        "latest_document_available": latest.get("document_available"),
        "stale": "invoices" in coordinator.data.stale_sections,
        ATTR_RECENT_INVOICES: invoices,
    }


def _measurement_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    measurements = coordinator.data.measurements if coordinator.data else {}
    return {
        "stale": "measurements" in coordinator.data.stale_sections,
        "complete_days_count": measurements.get("complete_days_count"),
        "last_7_days_count": measurements.get("last_7_days_count"),
        "last_31_days_count": measurements.get("last_31_days_count"),
        "hourly_days_count": measurements.get("hourly_days_count"),
        "hourly_points_count": measurements.get("hourly_points_count"),
        "hourly_total_count": measurements.get("hourly_total_count"),
        "hourly_truncated": measurements.get("hourly_truncated", False),
        "incomplete_hourly_days": measurements.get("incomplete_hourly_days"),
        "latest_period_start": measurements.get("latest_period_start"),
        "latest_period_end": measurements.get("latest_period_end"),
        "api_cost_available": measurements.get("api_cost_available"),
        "total_count": measurements.get("total_count"),
        "truncated": measurements.get("truncated", False),
        "cost_preference": measurements.get("cost_preference"),
        "estimated_cost_source": measurements.get("estimated_cost_source"),
        "estimated_cost_includes_power": measurements.get("estimated_cost_includes_power"),
        "estimated_cost_includes_taxes": measurements.get("estimated_cost_includes_taxes"),
    }


def _estimated_cost_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    measurements = coordinator.data.measurements if coordinator.data else {}
    return {
        "stale": "measurements" in coordinator.data.stale_sections,
        "estimated_last_7_days_count": measurements.get("estimated_last_7_days_count"),
        "estimated_last_31_days_count": measurements.get("estimated_last_31_days_count"),
        "estimated_cost_source": measurements.get("estimated_cost_source"),
        "estimated_cost_includes_power": measurements.get("estimated_cost_includes_power"),
        "estimated_cost_includes_taxes": measurements.get("estimated_cost_includes_taxes"),
    }


def _series_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    measurements = coordinator.data.measurements if coordinator.data else {}
    return {
        "stale": "measurements" in coordinator.data.stale_sections,
        "incomplete_hourly_days": measurements.get("incomplete_hourly_days", 0),
        "series": measurements.get("series", {}),
        "period_series": measurements.get("period_series", {}),
        "hourly_period_series": measurements.get("hourly_period_series", {}),
        "estimated_cost_series_by_date": measurements.get("series_by_date", {}),
    }


def _credit_value(reason_code: str) -> Callable[[OctopusSpainCoordinator], Any]:
    return lambda coordinator: (
        (coordinator.data.credits if coordinator.data else {}).get("reason_code_amounts") or {}
    ).get(reason_code)


def _credit_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    credits = coordinator.data.credits if coordinator.data else {}
    return {
        "stale": "credits" in coordinator.data.stale_sections,
        "truncated": credits.get("truncated", False),
        "reason_code_counts": credits.get("reason_code_counts", {}),
        "reason_code_amounts": credits.get("reason_code_amounts", {}),
        "recent_credits": credits.get("recent_credits", []),
    }


def _solar_wallet_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    solar_wallet = coordinator.data.solar_wallet if coordinator.data else {}
    return {
        "stale": "solar_wallet" in coordinator.data.stale_sections,
        "available": solar_wallet.get("available"),
        "has_solar_wallet": solar_wallet.get("has_solar_wallet"),
        "relationships_count": solar_wallet.get("relationships_count"),
        "relationships": solar_wallet.get("relationships", []),
    }


def _intelligent_go_registered_device(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    intelligent_go = coordinator.data.intelligent_go if coordinator.data else {}
    return intelligent_go.get("registered_device") or {}


def _intelligent_go_device_value(key: str) -> Callable[[OctopusSpainCoordinator], Any]:
    return lambda coordinator: _intelligent_go_registered_device(coordinator).get(key)


def _intelligent_go_device_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    intelligent_go = coordinator.data.intelligent_go if coordinator.data else {}
    device = _intelligent_go_registered_device(coordinator)
    return {
        "stale": "intelligent_go" in coordinator.data.stale_sections,
        "available": intelligent_go.get("available"),
        "eligible_device_types": intelligent_go.get("eligible_device_types", []),
        "registered_device": device,
    }


def _intelligent_go_dispatch_count(coordinator: OctopusSpainCoordinator) -> int | None:
    intelligent_go = coordinator.data.intelligent_go if coordinator.data else {}
    if intelligent_go.get("available") is False or (
        intelligent_go.get("dispatches_available") is False
        and (intelligent_go.get("registered_device") or {}).get("present")
    ):
        return None
    return len(intelligent_go.get("planned_dispatches") or [])


def _intelligent_go_dispatch_attrs(coordinator: OctopusSpainCoordinator) -> dict[str, Any]:
    intelligent_go = coordinator.data.intelligent_go if coordinator.data else {}
    return {
        "stale": "intelligent_go" in coordinator.data.stale_sections,
        "available": intelligent_go.get("available"),
        "dispatches_available": intelligent_go.get("dispatches_available"),
        "planned_dispatches": intelligent_go.get("planned_dispatches", []),
    }


def _eligible_count(coordinator: OctopusSpainCoordinator) -> int | None:
    data = coordinator.data.intelligent_go
    return None if data.get("available") is False else len(data.get("eligible_device_types") or [])


def _last_complete_day_period_value(period: str) -> ValueFn:
    def get_period(coordinator: OctopusSpainCoordinator) -> float | None:
        data = coordinator.data.measurements
        return latest_period_consumption(
            data.get("hourly_period_series", {}), period, data.get("latest_period_start")
        )

    return get_period


def _current_month_period_value(period: str) -> ValueFn:
    return lambda coordinator: current_month_period_consumption(
        coordinator.data.measurements.get("hourly_period_series", {}), period, datetime.now(MADRID)
    )


def _current_month_estimated_cost_value(coordinator: OctopusSpainCoordinator) -> float | None:
    return current_month_estimated_cost(
        coordinator.data.measurements.get("series_by_date", {}), datetime.now(MADRID)
    )


def _average(days: int, *, cost: bool = False) -> ValueFn:
    prefix = f"{'estimated_' if cost else ''}last_{days}_days"
    total_key = f"{prefix}_{'cost_eur' if cost else 'consumption_kwh'}"

    def average(coordinator: OctopusSpainCoordinator) -> float | None:
        data = coordinator.data.measurements
        count = data.get(f"{prefix}_count")
        total = data.get(total_key)
        return round(total / count, 6) if count and total is not None else None

    return average


def _sensor(
    key: str, value_fn: ValueFn, attrs_fn: AttributesFn | None = None, **metadata: Any
) -> OctopusSensorEntityDescription:
    return OctopusSensorEntityDescription(
        key=key, translation_key=key, value_fn=value_fn, attrs_fn=attrs_fn, **metadata
    )


# A historical amount or a moving window is neither a live measurement
# nor a cumulative meter. Only the current unit prices produce statistics.
_ENERGY = {
    "device_class": SensorDeviceClass.ENERGY,
    "native_unit_of_measurement": "kWh",
    "suggested_display_precision": 3,
}
_MONEY = {
    "device_class": SensorDeviceClass.MONETARY,
    "native_unit_of_measurement": "EUR",
    "suggested_display_precision": 2,
}
_PRICE = {
    "icon": "mdi:lightning-bolt",
    "native_unit_of_measurement": f"{CURRENCY_EURO}/kWh",
    "suggested_display_precision": 4,
    "state_class": SensorStateClass.MEASUREMENT,
}
_POWER = {**_PRICE, "icon": "mdi:transmission-tower", "native_unit_of_measurement": f"{CURRENCY_EURO}/kW/d"}

SENSORS: tuple[OctopusSensorEntityDescription, ...] = (
    _sensor("tariff_name", _value("tariff", "name"), icon="mdi:tag-outline"),
    _sensor("tariff_code", _value("tariff", "code"), icon="mdi:barcode"),
    _sensor("tariff_valid_to", _date_value("tariff", "valid_to"), device_class=SensorDeviceClass.DATE),
    _sensor("base_energy_price", _value("tariff", "base_energy_price"), **_PRICE),
    _sensor("current_energy_price", _current_energy_price, _price_attrs, **_PRICE),
    _sensor("power_price_period_1", _value("tariff", "power_price_period_1"), **_POWER),
    _sensor("power_price_period_2", _value("tariff", "power_price_period_2"), **_POWER),
    _sensor("surplus_rate", _value("tariff", "surplus_rate"), **_PRICE),
    _sensor("last_invoice_amount", _value("billing", "last_invoice_amount"), **_MONEY),
    _sensor(
        "last_invoice_issued",
        _date_value("billing", "last_invoice_issued"),
        device_class=SensorDeviceClass.DATE,
    ),
    _sensor(
        "last_invoice_period_start",
        _date_value("billing", "last_invoice_period_start"),
        device_class=SensorDeviceClass.DATE,
    ),
    _sensor(
        "last_invoice_period_end",
        _date_value("billing", "last_invoice_period_end"),
        device_class=SensorDeviceClass.DATE,
    ),
    _sensor("credit_balance", _value("balances", "credit_balance"), **_MONEY),
    _sensor("sun_club_credits", _credit_value("SUN_CLUB"), _credit_attrs, **_MONEY),
    _sensor("referral_credits", _credit_value("REFERRAL_REWARD"), _credit_attrs, **_MONEY),
    _sensor(
        "solar_wallet_available_credit",
        _value("solar_wallet", "available_credit_eur"),
        _solar_wallet_attrs,
        **_MONEY,
    ),
    _sensor(
        "solar_wallet_credit_left", _value("solar_wallet", "credit_left_eur"), _solar_wallet_attrs, **_MONEY
    ),
    _sensor(
        "solar_wallet_relationships",
        _value("solar_wallet", "relationships_count"),
        _solar_wallet_attrs,
        icon="mdi:account-multiple-outline",
    ),
    _sensor(
        "intelligent_go_eligible_device_types",
        _eligible_count,
        _intelligent_go_device_attrs,
        icon="mdi:ev-station",
    ),
    _sensor(
        "intelligent_go_device_status",
        _intelligent_go_device_value("status"),
        _intelligent_go_device_attrs,
        icon="mdi:ev-plug-type2",
    ),
    _sensor(
        "intelligent_go_planned_dispatches",
        _intelligent_go_dispatch_count,
        _intelligent_go_dispatch_attrs,
        icon="mdi:calendar-clock",
    ),
    _sensor(
        "last_complete_day_consumption",
        _value("measurements", "last_day_consumption_kwh"),
        _measurement_attrs,
        **_ENERGY,
    ),
    _sensor(
        "last_complete_day_api_cost",
        _value("measurements", "last_day_cost_eur"),
        _measurement_attrs,
        **_MONEY,
    ),
    _sensor(
        "last_complete_day_estimated_cost",
        _value("measurements", "estimated_last_day_cost_eur"),
        _estimated_cost_attrs,
        **_MONEY,
    ),
    _sensor(
        "week_consumption",
        _value("measurements", "last_7_days_consumption_kwh"),
        _measurement_attrs,
        **_ENERGY,
    ),
    _sensor(
        "week_estimated_cost",
        _value("measurements", "estimated_last_7_days_cost_eur"),
        _estimated_cost_attrs,
        **_MONEY,
    ),
    _sensor(
        "month_consumption",
        _value("measurements", "last_31_days_consumption_kwh"),
        _measurement_attrs,
        **_ENERGY,
    ),
    _sensor(
        "month_estimated_cost",
        _value("measurements", "estimated_last_31_days_cost_eur"),
        _estimated_cost_attrs,
        **_MONEY,
    ),
    _sensor(
        "last_complete_day_period_total_consumption", _last_complete_day_period_value("total"), **_ENERGY
    ),
    _sensor("last_complete_day_punta_consumption", _last_complete_day_period_value("punta"), **_ENERGY),
    _sensor("last_complete_day_llano_consumption", _last_complete_day_period_value("llano"), **_ENERGY),
    _sensor("last_complete_day_valle_consumption", _last_complete_day_period_value("valle"), **_ENERGY),
    _sensor("current_month_period_total_consumption", _current_month_period_value("total"), **_ENERGY),
    _sensor("current_month_punta_consumption", _current_month_period_value("punta"), **_ENERGY),
    _sensor("current_month_llano_consumption", _current_month_period_value("llano"), **_ENERGY),
    _sensor("current_month_valle_consumption", _current_month_period_value("valle"), **_ENERGY),
    _sensor(
        "current_month_estimated_cost", _current_month_estimated_cost_value, _estimated_cost_attrs, **_MONEY
    ),
    _sensor("average_daily_consumption_7d", _average(7), **_ENERGY),
    _sensor("average_daily_consumption_31d", _average(31), **_ENERGY),
    _sensor("average_daily_estimated_cost_7d", _average(7, cost=True), _estimated_cost_attrs, **_MONEY),
    _sensor("average_daily_estimated_cost_31d", _average(31, cost=True), _estimated_cost_attrs, **_MONEY),
    _sensor(
        "measurement_points",
        _value("measurements", "points_count"),
        _measurement_attrs,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:counter",
    ),
    _sensor(
        "measurement_series", _value("measurements", "points_count"), _series_attrs, icon="mdi:chart-bar"
    ),
    _sensor("invoices", _invoice_count, _invoice_attrs, icon="mdi:file-document-multiple-outline"),
    _sensor(
        "current_period",
        lambda _: spanish_period(datetime.now(MADRID)),
        device_class=SensorDeviceClass.ENUM,
        options=["punta", "llano", "valle"],
        icon="mdi:clock-outline",
    ),
    _sensor(
        "next_price_change",
        lambda coordinator: next_price_change(coordinator.data.tariff, datetime.now(MADRID))[0],
        _next_price_attrs,
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:clock-fast",
    ),
    _sensor("latest_measurement_date", _latest_measurement_date, device_class=SensorDeviceClass.DATE),
    _sensor(
        "measurement_delay",
        _measurement_delay,
        entity_category=EntityCategory.DIAGNOSTIC,
        native_unit_of_measurement="d",
        icon="mdi:calendar-clock",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Octopus Spain sensors."""

    coordinator: OctopusSpainCoordinator = entry.runtime_data.coordinator
    async_add_entities(OctopusSensor(coordinator, description) for description in SENSORS)


class OctopusSensor(OctopusSpainEntity, SensorEntity):
    """Octopus Spain sensor."""

    entity_description: OctopusSensorEntityDescription

    # Live Lovelace attributes stay available; snapshots of whole charts and
    # documents must not be duplicated in the history database on each change.
    _unrecorded_attributes = frozenset(
        {
            "series",
            "period_series",
            "hourly_period_series",
            "estimated_cost_series_by_date",
            ATTR_RECENT_INVOICES,
            "recent_credits",
            "relationships",
            "registered_device",
            "planned_dispatches",
        }
    )

    def __init__(
        self,
        coordinator: OctopusSpainCoordinator,
        description: OctopusSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""

        self.entity_description = description
        super().__init__(coordinator, description.key)

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""

        return self.entity_description.value_fn(self.coordinator)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return redacted extra attributes."""

        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator)
