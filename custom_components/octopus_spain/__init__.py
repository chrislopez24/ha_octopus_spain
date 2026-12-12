"""Octopus Energy Spain custom integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import OctopusSpainClient
from .const import CONF_ACCOUNT_HASH, CONF_PROPERTY_HASH, CONF_SUPPLY_KEY, DOMAIN
from .coordinator import OctopusSpainCoordinator
from .entity import entity_unique_id
from .frontend import OctopusSpainInvoiceDownloadView
from .model import OctopusSpainRuntimeData
from .services import async_register_services

type OctopusSpainConfigEntry = ConfigEntry[OctopusSpainRuntimeData]

FRONTEND_PATH = Path(__file__).parent / "www"
FRONTEND_URL_PATH = f"/{DOMAIN}"
PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions and HTTP routes once, even if a login needs attention."""

    async_register_services(hass)
    hass.http.register_view(OctopusSpainInvoiceDownloadView())
    await hass.http.async_register_static_paths(
        [StaticPathConfig(FRONTEND_URL_PATH, str(FRONTEND_PATH), cache_headers=True)]
    )
    return True


def _resolve_legacy_supply(hass: HomeAssistant, entry: OctopusSpainConfigEntry) -> None:
    """Keep the original entity IDs on the property that owns the registry rows."""

    account = entry.data.get(CONF_ACCOUNT_HASH)
    if not account or CONF_SUPPLY_KEY in entry.data:
        return
    legacy = [
        item
        for item in hass.config_entries.async_entries(DOMAIN)
        if item.data.get(CONF_ACCOUNT_HASH) == account and CONF_SUPPLY_KEY not in item.data
    ]
    if len(legacy) < 2:
        return
    registry = er.async_get(hass)
    owner = registry.async_get_entity_id("sensor", DOMAIN, entity_unique_id(account, "tariff_name"))
    owner_id = registry.async_get(owner).config_entry_id if owner else legacy[0].entry_id
    if entry.entry_id != owner_id:
        key = f"{account}_{entry.data[CONF_PROPERTY_HASH]}"
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_SUPPLY_KEY: key})


async def async_setup_entry(hass: HomeAssistant, entry: OctopusSpainConfigEntry) -> bool:
    """Set up Octopus Energy Spain from a config entry."""

    _resolve_legacy_supply(hass, entry)
    client = OctopusSpainClient(
        async_get_clientsession(hass),
        entry.data[CONF_EMAIL],
        entry.data[CONF_PASSWORD],
    )
    coordinator = OctopusSpainCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = OctopusSpainRuntimeData(client=client, coordinator=coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    coordinator.async_start_aligned_refresh()
    entry.async_on_unload(coordinator.async_stop_aligned_refresh)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: OctopusSpainConfigEntry) -> bool:
    """Unload a config entry."""

    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
