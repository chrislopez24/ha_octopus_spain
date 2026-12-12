"""Configuration and credential renewal for Octopus Energy Spain."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import (
    OctopusSpainAuthError,
    OctopusSpainClient,
    OctopusSpainError,
    OctopusSpainRateLimitError,
)
from .const import (
    CONF_ACCOUNT_HASH,
    CONF_ACCOUNT_NUMBER,
    CONF_AGREEMENT_ID,
    CONF_LEDGER_NUMBER,
    CONF_PROPERTY_HASH,
    CONF_PROPERTY_ID,
    CONF_SUPPLY_KEY,
    DOMAIN,
    NAME,
)


def _schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Never send a submitted password back to the browser on an error."""

    return vol.Schema(
        {
            vol.Required(CONF_EMAIL, default=(defaults or {}).get(CONF_EMAIL, "")): TextSelector(
                TextSelectorConfig(type=TextSelectorType.EMAIL)
            ),
            vol.Required(CONF_PASSWORD): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        }
    )


def _selection_unique_id(data: dict[str, Any]) -> str:
    return f"{data[CONF_ACCOUNT_HASH]}_{data[CONF_PROPERTY_HASH]}"


async def _validate_input(hass: HomeAssistant, user_input: dict[str, Any]) -> list[dict[str, Any]]:
    email = user_input[CONF_EMAIL].strip()
    password = user_input[CONF_PASSWORD]
    client = OctopusSpainClient(async_get_clientsession(hass), email, password)
    selections = await client.async_validate_login()
    return [
        {
            CONF_EMAIL: email,
            CONF_PASSWORD: password,
            CONF_ACCOUNT_NUMBER: selection.account_number,
            CONF_PROPERTY_ID: selection.property_id,
            CONF_LEDGER_NUMBER: selection.ledger_number,
            CONF_AGREEMENT_ID: selection.agreement_id,
            CONF_ACCOUNT_HASH: selection.account_hash,
            CONF_PROPERTY_HASH: selection.property_hash,
        }
        for selection in selections
    ]


class OctopusSpainConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Connect an electricity supply or renew credentials for that same supply."""

    VERSION = 1

    def __init__(self) -> None:
        self._selection_candidates: list[dict[str, Any]] = []

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle initial setup."""

        return await self._async_credentials("user", user_input)

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Present only the candidate supplies validated by this flow."""

        choices = {
            str(index): f"{data[CONF_ACCOUNT_HASH]} · {data[CONF_PROPERTY_HASH]}"
            for index, data in enumerate(self._selection_candidates)
        }
        if user_input is not None:
            selection = user_input.get("selection")
            if not isinstance(selection, str) or selection not in choices:
                return self.async_abort(reason="no_usable_account")
            return await self._async_create_supply(self._selection_candidates[int(selection)])
        return self.async_show_form(
            step_id="account",
            data_schema=vol.Schema({vol.Required("selection"): vol.In(choices)}),
        )

    async def _async_create_supply(self, data: dict[str, Any]) -> config_entries.ConfigFlowResult:
        """Keep legacy account-only entries from being added a second time."""

        key = _selection_unique_id(data)
        await self.async_set_unique_id(key)
        self._abort_if_unique_id_configured()
        self._async_abort_entries_match(
            {CONF_ACCOUNT_HASH: data[CONF_ACCOUNT_HASH], CONF_PROPERTY_HASH: data[CONF_PROPERTY_HASH]}
        )
        title = f"{NAME} · {data[CONF_PROPERTY_HASH]}" if self._selection_candidates else NAME
        return self.async_create_entry(title=title, data={**data, CONF_SUPPLY_KEY: key})

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> config_entries.ConfigFlowResult:
        """Start reauthentication after a rejected login."""

        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Update expired credentials."""

        return await self._async_credentials("reauth_confirm", user_input, self._get_reauth_entry())

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Change login details without removing entities or their history."""

        return await self._async_credentials("reconfigure", user_input, self._get_reconfigure_entry())

    async def _async_credentials(
        self,
        step: str,
        user_input: dict[str, Any] | None,
        entry: config_entries.ConfigEntry | None = None,
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                selections = await _validate_input(self.hass, user_input)
            except OctopusSpainAuthError:
                errors["base"] = "invalid_auth"
            except OctopusSpainRateLimitError:
                errors["base"] = "rate_limited"
            except OctopusSpainError:
                errors["base"] = "cannot_connect"
            else:
                if entry is not None:
                    for data in selections:
                        if data[CONF_ACCOUNT_HASH] == entry.data.get(CONF_ACCOUNT_HASH) and data[
                            CONF_PROPERTY_HASH
                        ] == entry.data.get(CONF_PROPERTY_HASH):
                            # Entries created before 0.0.11 have an account-only unique ID.
                            key = _selection_unique_id(data)
                            if entry.unique_id == data[CONF_ACCOUNT_HASH]:
                                key = entry.unique_id
                            await self.async_set_unique_id(key)
                            self._abort_if_unique_id_mismatch(reason="wrong_account")
                            return self.async_update_reload_and_abort(entry, data_updates=data)
                    return self.async_abort(reason="wrong_account")
                if len(selections) == 1:
                    return await self._async_create_supply(selections[0])
                if selections:
                    self._selection_candidates = selections
                    return await self.async_step_account()
                errors["base"] = "no_usable_account"

        defaults = user_input or ({CONF_EMAIL: entry.data[CONF_EMAIL]} if entry else {})
        return self.async_show_form(step_id=step, data_schema=_schema(defaults), errors=errors)
