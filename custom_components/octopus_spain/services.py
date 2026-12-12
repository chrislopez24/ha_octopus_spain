"""Response actions and account-scoped access for Octopus Energy Spain."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.auth.permissions.const import POLICY_READ
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .api import MAX_INVOICES, OctopusSpainError
from .const import DOMAIN, INVOICE_CACHE_LIMIT
from .entity import entity_unique_id
from .model import OctopusSpainRuntimeData
from .pricing import measurement_prices
from .service_helpers import madrid_midnight_range, select_runtime_data, service_date_range

CONFIG_ENTRY_FIELD = {vol.Optional("config_entry_id"): cv.string}
GET_INVOICE_DOCUMENT_SCHEMA = vol.Schema(
    {vol.Required("invoice_id_hash"): vol.All(cv.string, vol.Match(r"^[0-9a-f]{12}\Z")), **CONFIG_ENTRY_FIELD}
)
GET_INVOICE_DOCUMENT_BY_INDEX_SCHEMA = vol.Schema(
    {vol.Required("index"): vol.All(int, vol.Range(min=0, max=MAX_INVOICES - 1)), **CONFIG_ENTRY_FIELD}
)
GET_INVOICES_SCHEMA = vol.Schema(
    {
        vol.Optional("limit", default=INVOICE_CACHE_LIMIT): vol.All(int, vol.Range(min=1, max=MAX_INVOICES)),
        **CONFIG_ENTRY_FIELD,
    }
)
GET_MEASUREMENTS_SCHEMA = vol.Schema(
    {
        vol.Optional("start_date"): cv.date,
        vol.Optional("end_date"): cv.date,
        vol.Optional("frequency", default="DAY_INTERVAL"): vol.All(
            cv.string, str.upper, vol.In(["DAY_INTERVAL", "HOUR_INTERVAL"])
        ),
        **CONFIG_ENTRY_FIELD,
    }
)


@callback
def async_register_services(hass: HomeAssistant) -> None:
    """Register actions independently of loaded accounts."""

    async def get_document(call: ServiceCall) -> ServiceResponse:
        """Resolve only a known hash and always check the selected supply."""

        invoice_hash = call.data["invoice_id_hash"]
        runtime = runtime_data_for_invoice_hash(hass, invoice_hash, call.data.get("config_entry_id"))
        await _async_check_call(hass, runtime, call, "invoices")
        try:
            document = await runtime.client.async_get_invoice_document(invoice_hash)
        except OctopusSpainError as err:
            raise _unavailable("invoice_document_unavailable") from err
        return {"invoice_id_hash": document.invoice_id_hash, "url": document.url}

    async def get_document_by_index(call: ServiceCall) -> ServiceResponse:
        """Use the displayed order, excluding cancelled invoices for the latest action."""

        runtime = runtime_data_for_call(hass, call.data)
        await _async_check_call(hass, runtime, call, "invoices")
        invoices = runtime.coordinator.data.invoices
        index = call.data.get("index")
        try:
            if index is None:
                index = next((i for i, row in enumerate(invoices) if not row.get("annulled")), None)
                if index is None:
                    raise OctopusSpainError("No current invoice")
            if index < len(invoices):
                document = await runtime.client.async_get_invoice_document(invoices[index]["invoice_id_hash"])
            else:
                document = await runtime.client.async_get_invoice_document_by_index(index)
        except OctopusSpainError as err:
            raise _unavailable("invoice_document_unavailable") from err
        return {"index": index, "invoice_id_hash": document.invoice_id_hash, "url": document.url}

    async def get_invoices(call: ServiceCall) -> ServiceResponse:
        """Return a redacted list of recent invoices."""

        runtime = runtime_data_for_call(hass, call.data)
        await _async_check_call(hass, runtime, call, "invoices")
        selection = runtime.coordinator.selection
        try:
            return await runtime.client.async_get_invoices_response(
                selection.account_number, selection.ledger_number, call.data["limit"]
            )
        except OctopusSpainError as err:
            raise _unavailable("invoices_unavailable") from err

    async def get_measurements(call: ServiceCall) -> ServiceResponse:
        """Return data in a half-open date range, rejecting invalid input before I/O."""

        runtime = runtime_data_for_call(hass, call.data)
        await _async_check_call(hass, runtime, call, "measurement_series")
        selection = runtime.coordinator.selection
        try:
            requested = service_date_range(call.data)
        except ValueError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="invalid_date_range"
            ) from err
        frequency = call.data["frequency"]
        try:
            if frequency == "DAY_INTERVAL":
                start_at, end_at = madrid_midnight_range(requested)
                result = await runtime.client.async_measurement_dashboard_data(
                    selection.property_id,
                    start_at,
                    end_at,
                    days=(requested.end - requested.start).days,
                    **measurement_prices(runtime.coordinator.data.tariff),
                )
                return {"frequency": frequency, **result}
            return await runtime.client.async_get_measurements_response(
                selection.property_id, requested.start, requested.end, frequency
            )
        except OctopusSpainError as err:
            raise _unavailable("measurements_unavailable") from err

    for name, handler, schema in (
        ("get_invoice_document", get_document, GET_INVOICE_DOCUMENT_SCHEMA),
        ("get_invoices", get_invoices, GET_INVOICES_SCHEMA),
        ("get_latest_invoice_document", get_document_by_index, vol.Schema(CONFIG_ENTRY_FIELD)),
        ("get_invoice_document_by_index", get_document_by_index, GET_INVOICE_DOCUMENT_BY_INDEX_SCHEMA),
        ("get_measurements", get_measurements, GET_MEASUREMENTS_SCHEMA),
    ):
        hass.services.async_register(
            DOMAIN, name, handler, schema=schema, supports_response=SupportsResponse.ONLY
        )


def _unavailable(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


def check_read_access(hass: HomeAssistant, runtime: OctopusSpainRuntimeData, user: Any, key: str) -> None:
    """Honor entity read permissions even if a sensor has been renamed."""

    if user is None:
        raise Unauthorized()
    if user.is_admin:
        return
    unique_id = entity_unique_id(runtime.coordinator.supply_key, key)
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)
    if not entity_id or not user.permissions.check_entity(entity_id, POLICY_READ):
        raise Unauthorized(entity_id=entity_id, permission=POLICY_READ)


async def _async_check_call(
    hass: HomeAssistant, runtime: OctopusSpainRuntimeData, call: ServiceCall, key: str
) -> None:
    """System automations have no user. User-triggered calls must have sensor access."""

    if user_id := call.context.user_id:
        check_read_access(hass, runtime, await hass.auth.async_get_user(user_id), key)


def runtime_data_for_call(hass: HomeAssistant, data: Mapping[str, Any]) -> OctopusSpainRuntimeData:
    """Require an explicit target when there are multiple loaded supplies."""

    try:
        entries = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
        ]
        return select_runtime_data(entries, data)
    except ValueError as err:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="select_entry") from err


def runtime_data_for_invoice_hash(
    hass: HomeAssistant, invoice_id_hash: str, entry_id: str | None = None
) -> OctopusSpainRuntimeData:
    """Never send an unknown invoice to the first configured account."""

    if entry_id:
        runtime = runtime_data_for_call(hass, {"config_entry_id": entry_id})
        if runtime.client.has_invoice(invoice_id_hash):
            return runtime
    else:
        matches = [
            entry.runtime_data
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
            and entry.runtime_data.client.has_invoice(invoice_id_hash)
        ]
        if matches:
            # Properties billed together can legitimately share the same invoice.
            owners = {
                (item.coordinator.selection.account_number, item.coordinator.selection.ledger_number)
                for item in matches
            }
            if len(owners) == 1:
                return matches[0]
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="invoice_document_unavailable")
