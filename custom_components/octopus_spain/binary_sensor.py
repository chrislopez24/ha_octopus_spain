"""Binary sensor platform for Octopus Energy Spain."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .coordinator import OctopusSpainCoordinator
from .entity import OctopusSpainEntity
from .measurements import MADRID
from .pricing import sun_club_active, tariff_current

PARALLEL_UPDATES = 0

SUN_CLUB_DESCRIPTION = BinarySensorEntityDescription(
    key="sun_club_window",
    translation_key="sun_club_window",
    icon="mdi:white-balance-sunny",
)
SOLAR_WALLET_DESCRIPTION = BinarySensorEntityDescription(
    key="solar_wallet",
    translation_key="solar_wallet",
    icon="mdi:solar-power-variant",
)
INTELLIGENT_GO_DEVICE_DESCRIPTION = BinarySensorEntityDescription(
    key="intelligent_go_device",
    translation_key="intelligent_go_device",
    icon="mdi:ev-plug-type2",
)
DATA_PROBLEM_DESCRIPTION = BinarySensorEntityDescription(
    key="data_problem",
    translation_key="data_problem",
    device_class=BinarySensorDeviceClass.PROBLEM,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Octopus Spain binary sensors."""

    coordinator: OctopusSpainCoordinator = entry.runtime_data.coordinator
    async_add_entities(
        [
            OctopusSunClubWindowSensor(coordinator),
            OctopusSolarWalletSensor(coordinator),
            OctopusIntelligentGoDeviceSensor(coordinator),
            OctopusDataProblemSensor(coordinator),
        ]
    )


class OctopusSunClubWindowSensor(OctopusSpainEntity, BinarySensorEntity):
    """Indicate whether the regular Sun Club discount window is active."""

    entity_description = SUN_CLUB_DESCRIPTION

    def __init__(self, coordinator: OctopusSpainCoordinator) -> None:
        """Initialize the binary sensor."""

        super().__init__(coordinator, SUN_CLUB_DESCRIPTION.key)

    @property
    def is_on(self) -> bool | None:
        """Return true only for a contracted Sun Club product in its window."""

        tariff = self.coordinator.data.tariff if self.coordinator.data else {}
        now = datetime.now(MADRID)
        if not tariff or not tariff_current(tariff, now):
            return None
        return sun_club_active(tariff, now)


class OctopusSolarWalletSensor(OctopusSpainEntity, BinarySensorEntity):
    """Indicate whether Kraken reports Solar Wallet on the account."""

    entity_description = SOLAR_WALLET_DESCRIPTION

    def __init__(self, coordinator: OctopusSpainCoordinator) -> None:
        """Initialize the binary sensor."""

        super().__init__(coordinator, SOLAR_WALLET_DESCRIPTION.key)

    @property
    def is_on(self) -> bool | None:
        """Return true when the account has Solar Wallet."""

        solar_wallet = self.coordinator.data.solar_wallet if self.coordinator.data else {}
        value = solar_wallet.get("has_solar_wallet")
        return value if isinstance(value, bool) else None


class OctopusIntelligentGoDeviceSensor(OctopusSpainEntity, BinarySensorEntity):
    """Indicate whether Kraken reports a registered KrakenFlex device."""

    entity_description = INTELLIGENT_GO_DEVICE_DESCRIPTION

    def __init__(self, coordinator: OctopusSpainCoordinator) -> None:
        """Initialize the binary sensor."""

        super().__init__(coordinator, INTELLIGENT_GO_DEVICE_DESCRIPTION.key)

    @property
    def is_on(self) -> bool | None:
        """Return true when KrakenFlex device details are present."""

        intelligent_go = self.coordinator.data.intelligent_go if self.coordinator.data else {}
        if intelligent_go.get("available") is False:
            return None
        device = intelligent_go.get("registered_device") or {}
        return bool(device.get("present"))


class OctopusDataProblemSensor(OctopusSpainEntity, BinarySensorEntity):
    """Distinguish failed requests and mismatches from normal publishing delay."""

    entity_description = DATA_PROBLEM_DESCRIPTION

    def __init__(self, coordinator: OctopusSpainCoordinator) -> None:
        super().__init__(coordinator, DATA_PROBLEM_DESCRIPTION.key)

    @property
    def is_on(self) -> bool:
        """Return whether a group failed, was truncated or could not be reconciled."""

        return any(self.extra_state_attributes.values())

    @property
    def extra_state_attributes(self) -> dict:
        """Point to the affected section without exposing account details."""

        data = self.coordinator.data
        return {
            "stale_sections": list(data.stale_sections),
            "outside_agreement": not tariff_current(data.tariff, datetime.now(MADRID)),
            "incomplete_hourly_days": data.measurements.get("incomplete_hourly_days", 0),
            "truncated": bool(data.measurements.get("truncated")),
            "hourly_truncated": bool(data.measurements.get("hourly_truncated")),
            "credits_truncated": bool(data.credits.get("truncated")),
        }
