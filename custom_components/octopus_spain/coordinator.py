"""Aligned polling and local time changes for Octopus Energy Spain."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
import logging
from time import perf_counter
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import OctopusSpainAuthError, OctopusSpainClient, OctopusSpainError, OctopusSpainRateLimitError
from .const import (
    CONF_ACCOUNT_HASH,
    CONF_ACCOUNT_NUMBER,
    CONF_AGREEMENT_ID,
    CONF_LEDGER_NUMBER,
    CONF_PROPERTY_HASH,
    CONF_PROPERTY_ID,
    CONF_SUPPLY_KEY,
    DASHBOARD_DAYS,
    DOMAIN,
    FULL_REFRESH_HOURS,
    INVOICE_CACHE_LIMIT,
)
from .mappers import build_data
from .measurements import MADRID, spanish_period
from .model import AccountSelection, OctopusData
from .pricing import measurement_prices, sun_club_active, tariff_current

_LOGGER = logging.getLogger(__name__)


class OctopusSpainCoordinator(DataUpdateCoordinator[OctopusData]):
    """Share one comparable snapshot and one hourly timer across all entities."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: OctopusSpainClient,
    ) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry, always_update=False)
        self.client = client
        self.selection = self._selection_from_entry(entry)
        self.supply_key = entry.data.get(CONF_SUPPLY_KEY, self.selection.account_hash)
        self._aligned_refresh_active = False
        self._unsub_aligned_refresh: Callable[[], None] | None = None
        self._clock_listeners: set[Callable[[], None]] = set()
        self._last_boundary = datetime.now(MADRID)
        self._last_full_slot: tuple[date, int] | None = None
        self._tariff_agreement_id: str | None = None
        self._billing_ledger: str | None = None
        self._force_refresh = False
        self.last_refresh: dict[str, Any] = {}

    @callback
    def async_add_clock_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Subscribe only entities derived from the local calendar or tariff clock."""

        self._clock_listeners.add(listener)
        return lambda: self._clock_listeners.discard(listener)

    @callback
    def async_start_aligned_refresh(self) -> None:
        """Start the clock even if automatic cloud polling is disabled."""

        self._aligned_refresh_active = True
        self._schedule_next_aligned_refresh()

    @callback
    def async_stop_aligned_refresh(self) -> None:
        """Stop the aligned timer, including during an in-flight refresh."""

        self._aligned_refresh_active = False
        if self._unsub_aligned_refresh is not None:
            self._unsub_aligned_refresh()
            self._unsub_aligned_refresh = None

    @callback
    def _schedule_next_aligned_refresh(self) -> None:
        if not self._aligned_refresh_active or self.hass.is_stopping:
            return
        if self._unsub_aligned_refresh is not None:
            self._unsub_aligned_refresh()
        self._unsub_aligned_refresh = async_track_point_in_time(
            self.hass, self._async_aligned_refresh, next_madrid_hour()
        )

    async def _async_aligned_refresh(self, now: datetime) -> None:
        """Publish local price changes immediately, independent of network latency."""

        self._unsub_aligned_refresh = None
        if not self._aligned_refresh_active or self.hass.is_stopping:
            return
        try:
            now = now.astimezone(MADRID)
            previous, self._last_boundary = self._last_boundary, now
            tariff = self.data.tariff if self.data else {}
            if (
                previous.date() != now.date()
                or tariff_current(tariff, previous) != tariff_current(tariff, now)
                or spanish_period(previous) != spanish_period(now)
                or sun_club_active(tariff, previous) != sun_club_active(tariff, now)
            ):
                for listener in tuple(self._clock_listeners):
                    try:
                        listener()
                    except Exception:
                        _LOGGER.exception("Error updating an Octopus time-dependent entity")
            if not self.config_entry.pref_disable_polling and any(self.async_contexts()):
                await self.async_request_refresh()
        finally:
            self._schedule_next_aligned_refresh()

    async def async_request_full_refresh(self) -> None:
        """Let the standard update_entity action bypass the scheduled cache."""

        self._force_refresh = True
        await self.async_request_refresh()

    async def _async_update_data(self) -> OctopusData:
        """Run a bounded group of requests and publish the result atomically."""

        started = perf_counter()
        now = datetime.now(MADRID)
        previous = self.data
        slot = (now.date(), now.hour // FULL_REFRESH_HOURS)
        manual, self._force_refresh = self._force_refresh, False
        full = (
            manual
            or not previous
            or self._last_full_slot != slot
            or bool(previous.stale_sections)
            or not self.last_update_success
        )
        stale: set[str] = set()
        try:
            if (
                manual
                or self._last_full_slot is None
                or self._last_full_slot[0] != now.date()
                or "supply" in previous.stale_sections
                or not self.last_update_success
                or (full and not tariff_current(previous.tariff, now))
            ):
                await self._async_refresh_selection(stale)
            data = await self._async_account_data(full, stale)
            end_at = datetime.combine(now.date(), time.min, MADRID)
            # On ordinary polls, the client can reuse verified hourly data only
            # after checking that every daily reading is still identical.
            cached = previous.measurements if previous and not full else None
            data.measurements = await self._optional_data(
                "measurements",
                self.client.async_measurement_dashboard_data(
                    self.selection.property_id,
                    end_at - timedelta(days=DASHBOARD_DAYS),
                    end_at,
                    days=DASHBOARD_DAYS,
                    previous=cached,
                    **measurement_prices(data.tariff),
                ),
                {},
                stale,
            )
        except OctopusSpainAuthError as err:
            self.async_stop_aligned_refresh()
            raise ConfigEntryAuthFailed("Octopus credentials need reauthentication") from err
        except OctopusSpainError as err:
            failure = UpdateFailed(f"Octopus update failed ({type(err).__name__})")
            if isinstance(err, OctopusSpainRateLimitError) and hasattr(failure, "retry_after"):
                failure.retry_after = self.client.retry_after
            raise failure from err

        data.stale_sections = tuple(sorted(stale))
        if full and "supply" not in stale:
            self._last_full_slot = slot
        if full and "agreement" not in stale:
            self._tariff_agreement_id = self.selection.agreement_id
        if full:
            self._billing_ledger = self.selection.ledger_number
        self.last_refresh = {
            "time": now.isoformat(timespec="seconds"),
            "duration_ms": round((perf_counter() - started) * 1000),
            "full": full,
            "hourly_reused": cached is not None and data.measurements is cached,
        }
        return data

    async def _async_refresh_selection(self, stale: set[str]) -> None:
        """Pick up contract renewals, never silently switch to another supply."""

        selections = await self._optional_data("supply", self.client.async_validate_login(), None, stale)
        if selections is None:
            return
        for item in selections:
            if item.account_number == self.selection.account_number and str(item.property_id) == str(
                self.selection.property_id
            ):
                self.selection = item
                return
        raise UpdateFailed("The configured Octopus electricity supply is no longer active")

    async def _async_account_data(self, full: bool, stale: set[str]) -> OctopusData:
        """Refresh slow-changing sections together and active products every hour."""

        previous = self.data
        account = self.selection.account_number
        ledger = self.selection.ledger_number
        requests: dict[str, Awaitable[Any]] = {}
        if full:
            requests.update(
                agreement=self.client.async_agreement(self.selection.agreement_id),
                billing=self.client.async_billing_info(account, ledger),
                invoices=self._optional_data(
                    "invoices", self.client.async_bills(account, ledger, INVOICE_CACHE_LIMIT), [], stale
                ),
                credits=self._optional_data("credits", self.client.async_credits(account, ledger), {}, stale),
            )
        if full or previous.solar_wallet.get("has_solar_wallet"):
            requests["solar_wallet"] = self._optional_data(
                "solar_wallet", self.client.async_solar_wallet(account, ledger), {"available": False}, stale
            )
        if full or (previous.intelligent_go.get("registered_device") or {}).get("present"):
            requests["intelligent_go"] = self._optional_data(
                "intelligent_go",
                self.client.async_intelligent_go(account, self.selection.property_id),
                {"available": False},
                stale,
            )
        # Wait for siblings on failure so a late request cannot mutate the
        # invoice cache after the coordinator has already reported an error.
        results = await asyncio.gather(*requests.values(), return_exceptions=True)
        for result in results:
            if isinstance(result, OctopusSpainAuthError):
                raise result
        sections = dict(zip(requests, results, strict=True))
        for name, result in sections.items():
            if not isinstance(result, BaseException):
                continue
            if (
                not isinstance(result, OctopusSpainError)
                or name not in ("agreement", "billing")
                or (
                    name == "agreement"
                    and (not previous or self._tariff_agreement_id != self.selection.agreement_id)
                )
            ):
                raise result
            # Keep only the previously mapped section, never the raw GraphQL payload.
            stale.add(name)
            sections[name] = {}
            if not previous or name not in previous.stale_sections:
                _LOGGER.warning("Octopus %s unavailable (%s)", name, type(result).__name__)
        if not full:
            return replace(previous, **sections)
        data = build_data(
            self.selection,
            sections["agreement"],
            sections["billing"],
            sections["invoices"],
            sections["credits"],
            solar_wallet=sections["solar_wallet"],
            intelligent_go=sections["intelligent_go"],
        )
        if "agreement" in stale:
            data.tariff = previous.tariff
        if "billing" in stale and previous and self._billing_ledger == ledger:
            data.balances = previous.balances
            if not any(not row.get("annulled") for row in data.invoices):
                data.billing = previous.billing
        return data

    async def _optional_data(
        self, name: str, request: Awaitable[Any], empty: Any, stale: set[str] | None = None
    ) -> Any:
        """Keep valid values, including an empty invoice list, on transient errors."""

        try:
            return await request
        except OctopusSpainAuthError:
            raise
        except OctopusSpainError as err:
            if stale is not None:
                stale.add(name)
            previous = self.data
            if name not in getattr(previous, "stale_sections", ()):
                _LOGGER.warning("Octopus %s unavailable (%s)", name, type(err).__name__)
            value = getattr(previous, name, None)
            if (
                name in ("invoices", "credits")
                and previous
                and self._billing_ledger != self.selection.ledger_number
            ):
                return empty
            if value is None:
                return empty
            if isinstance(value, dict):
                return {**value, "stale": True, "error": "unavailable"}
            return value

    @staticmethod
    def _selection_from_entry(entry: ConfigEntry) -> AccountSelection:
        return AccountSelection(
            account_number=entry.data[CONF_ACCOUNT_NUMBER],
            property_id=entry.data.get(CONF_PROPERTY_ID),
            ledger_number=entry.data.get(CONF_LEDGER_NUMBER),
            agreement_id=entry.data.get(CONF_AGREEMENT_ID),
            account_hash=entry.data.get(CONF_ACCOUNT_HASH, "unknown"),
            property_hash=entry.data.get(CONF_PROPERTY_HASH, "unknown"),
        )


def next_madrid_hour(now: datetime | None = None) -> datetime:
    """Advance in UTC so March skips the gap and October visits both 02:00s."""

    utc_now = (now or datetime.now(UTC)).astimezone(UTC)
    return (utc_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).astimezone(MADRID)
