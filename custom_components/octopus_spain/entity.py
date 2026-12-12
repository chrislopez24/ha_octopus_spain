"""Entity helpers for Octopus Energy Spain."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, NAME
from .coordinator import OctopusSpainCoordinator


def entity_unique_id(supply_key: str, key: str) -> str:
    """Keep existing registry keys while supporting multiple properties."""

    return f"{DOMAIN}_{supply_key}_{key}"


class OctopusSpainEntity(CoordinatorEntity[OctopusSpainCoordinator]):
    """Base entity for Octopus Spain coordinator entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: OctopusSpainCoordinator, key: str) -> None:
        """Initialize the entity."""

        super().__init__(coordinator, context=key)
        supply_key = getattr(coordinator, "supply_key", coordinator.selection.account_hash)
        self._attr_unique_id = entity_unique_id(supply_key, key)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, supply_key)},
            manufacturer=MANUFACTURER,
            name=NAME,
        )

    async def async_added_to_hass(self) -> None:
        """Only subscribe entities with time-dependent states to the local clock."""

        await super().async_added_to_hass()
        key = self.entity_description.key
        if key in {
            "current_energy_price",
            "current_period",
            "next_price_change",
            "sun_club_window",
            "measurement_delay",
            "data_problem",
        } or key.startswith("current_month_"):
            self.async_on_remove(self.coordinator.async_add_clock_listener(self.async_write_ha_state))

    async def async_update(self) -> None:
        """Force fresh data on manual updates, keeping coordinator debouncing."""

        if self.enabled:
            await self.coordinator.async_request_full_refresh()
