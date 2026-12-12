"""Async Octopus Energy Spain GraphQL client."""

from __future__ import annotations

import asyncio
import base64
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import json
import logging
import time
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import ClientError, ClientSession
from yarl import URL

from .const import DASHBOARD_DAYS, GRAPHQL_ENDPOINT, INVOICE_CACHE_LIMIT
from .graphql_queries import (
    AGREEMENT_QUERY,
    AUTH_MUTATION,
    BILL_QUERY,
    BILLING_INFO_QUERY,
    BILLS_QUERY,
    CREDITS_QUERY,
    KRAKENFLEX_DISPATCHES_QUERY,
    KRAKENFLEX_QUERY,
    LEDGER_AGREEMENTS_QUERY,
    MEASUREMENTS_QUERY,
    SOLAR_WALLET_QUERY,
    VIEWER_ACCOUNT_QUERY,
    VIEWER_PROPERTY_QUERY,
    VIEWER_SUPPLIES_QUERY,
)
from .mappers import (
    account_selections,
    build_data,
    date_only,
    electricity_ledgers,
    measurement_point,
    measurement_totals,
    minor_amount_eur,
    select_default_account,
    summarize_credits,
    summarize_intelligent_go,
    summarize_solar_wallet,
)
from .measurements import measurement_dashboard_data
from .model import AccountSelection, InvoiceDocument
from .redaction import stable_hash

_LOGGER = logging.getLogger(__name__)
MADRID = ZoneInfo("Europe/Madrid")
MAX_CONCURRENT_QUERIES = 3
REQUEST_TIMEOUT_SECONDS = 30
RATE_LIMIT_BACKOFF_SECONDS = 60
TOKEN_REFRESH_MARGIN_SECONDS = 300
REFRESH_TOKEN_REFRESH_MARGIN_SECONDS = 86400
MAX_INVOICES = 24
_DOCUMENT_HOST_SUFFIXES = (".amazonaws.com", ".oees-kraken.energy", ".octopusenergy.es", ".cloudfront.net")
MEASUREMENT_PAGE_SIZE = DASHBOARD_DAYS * 24 + 1  # Include the autumn clock change.
MAX_MEASUREMENT_POINTS = 10_000
CREDIT_HISTORY_YEARS = 5
MAX_CREDIT_TRANSACTIONS = 5_000

# Kraken reports authentication failures under several different error types.
# Match its specific error codes before falling back to the generic categories.
_AUTH_CODES = {
    "UNAUTHENTICATED",
    "INVALID_TOKEN",
    "JWT_EXPIRED",
    "INVALID_CREDENTIALS",
    "KT-CT-1112",
    "KT-CT-1120",
    "KT-CT-1124",
    "KT-CT-1125",
    "KT-CT-1126",
    "KT-CT-1127",
    "KT-CT-1134",
    "KT-CT-1135",
    "KT-CT-1138",
    "KT-CT-1139",
    "KT-CT-1141",
    "KT-CT-1142",
    "KT-CT-1143",
    "KT-CT-1144",
    "KT-CT-1162",
    "KT-CT-1163",
    "KT-CT-1164",
    "KT-CT-1171",
}
_PERMISSION_CODES = {
    "FORBIDDEN",
    "PERMISSION_DENIED",
    "UNAUTHORIZED",
    "AUTHORIZATION",
    "KT-CT-1111",
    "KT-CT-1113",
    "KT-CT-1114",
}
_TEMPORARY_CODES = {
    "INTERNAL_SERVER_ERROR",
    "SERVICE_UNAVAILABLE",
    "TIMEOUT",
    "TEMPORARY_ERROR",
    "KT-CT-7899",
    "KT-CT-4340",
}


class OctopusSpainError(Exception):
    """Base error for Octopus Spain API failures."""


class OctopusSpainAuthError(OctopusSpainError):
    """Authentication failed or token expired."""


class OctopusSpainGraphQLError(OctopusSpainError):
    """GraphQL returned an application-level error."""


class OctopusSpainPermissionError(OctopusSpainGraphQLError):
    """Credentials are valid but the operation is not permitted."""


class OctopusSpainRateLimitError(OctopusSpainGraphQLError):
    """Kraken rate-limited the operation."""


class OctopusSpainTemporaryError(OctopusSpainGraphQLError):
    """Kraken reported a retryable temporary failure."""


class _PageTooLarge(OctopusSpainGraphQLError):
    """This connection enforces Kraken's default pagination limit."""


def _object(parent: Any, key: str) -> dict[str, Any]:
    """Reject missing response objects instead of replacing good data with zeroes."""

    value = parent.get(key) if isinstance(parent, dict) else None
    if not isinstance(value, dict):
        raise OctopusSpainGraphQLError(f"Octopus returned an invalid {key} object")
    return value


def _rows(parent: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Read an array of objects from a Kraken response."""

    rows = parent.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise OctopusSpainGraphQLError(f"Octopus returned an invalid {key} list")
    return rows


def _ledger(payload: dict[str, Any]) -> dict[str, Any]:
    """Read the specific ledger selected by the request."""

    ledgers = _rows(_object(payload.get("data"), "account"), "ledgers")
    if len(ledgers) != 1:
        raise OctopusSpainGraphQLError("Octopus did not return the selected ledger")
    return ledgers[0]


@dataclass(slots=True)
class _Pagination:
    """Track forward progress and bounds for a single GraphQL connection."""

    limit: int
    cursor: str | None = None
    total_count: int | None = None
    truncated: bool = False
    _received: int = 0
    _seen: set[str] = field(default_factory=set)

    def consume(self, connection: dict[str, Any]) -> list[dict[str, Any]]:
        """Return this page's edges and validate the cursor before requesting more."""

        edges = _rows(connection, "edges")
        page = _object(connection, "pageInfo")
        more = page.get("hasNextPage")
        if not isinstance(more, bool):
            raise OctopusSpainGraphQLError("Octopus did not return valid pagination metadata")
        total = connection.get("totalCount")
        if type(total) is int and total >= 0:
            self.total_count = total
        remaining = self.limit - self._received
        self._received += min(len(edges), remaining)
        if not more or self._received >= self.limit:
            self.cursor = None
            self.truncated = more or len(edges) > remaining or (self.total_count or 0) > self._received
            return edges[:remaining]
        cursor = page.get("endCursor")
        if not edges or not isinstance(cursor, str) or not cursor or cursor in self._seen:
            raise OctopusSpainGraphQLError("Octopus pagination did not advance")
        self._seen.add(cursor)
        self.cursor = cursor
        return edges


def _iso_z(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


async def _aggregate(
    calculate: Callable[..., dict[str, Any]], *series: list[dict[str, Any]], **options: Any
) -> dict[str, Any]:
    """Keep long service requests of up to 10,000 points off the HA event loop."""

    if any(len(points) > MEASUREMENT_PAGE_SIZE for points in series):
        return await asyncio.to_thread(calculate, *series, **options)
    return calculate(*series, **options)


def _same_daily_points(current: list[dict[str, Any]], previous: list[dict[str, Any]]) -> bool:
    """Compare unordered readings without merging equal-valued tariff periods."""

    if current == previous:
        return True
    if len(current) != len(previous):
        return False
    try:
        return Counter(frozenset(row.items()) for row in current) == Counter(
            frozenset(row.items()) for row in previous
        )
    except TypeError:
        # A non-scalar upstream field is not a valid match for a cached reading.
        return False


def _hourly_data_complete(data: dict[str, Any]) -> bool:
    """Never carry forward a partial or failed hourly breakdown."""

    return bool(
        data.get("points")
        and data.get("points_count") == len(data["points"])
        and data.get("total_count") in (None, data["points_count"])
        and data.get("complete_days_count")
        and data.get("hourly_points_count")
        and data.get("incomplete_hourly_days") == 0
        and data.get("hourly_total_count") in (None, data["hourly_points_count"])
        and not any(data.get(key) for key in ("truncated", "hourly_truncated", "stale", "error"))
    )


def _invoice_period_label(period_start: str | None, period_end: str | None) -> str | None:
    if period_start and period_end:
        return f"{period_start} a {period_end}"
    return period_start or period_end


def _document_id(value: Any) -> int | None:
    """The Bill query requires a positive GraphQL Int, not an arbitrary ID."""

    if isinstance(value, str) and len(value) <= 10 and value.isdecimal():
        value = int(value)
    if type(value) is int and 0 < value <= 2_147_483_647:
        return value
    return None


def _is_document_url(value: Any) -> bool:
    """Allow only HTTPS document hosts. Preserve the original signed query string."""

    if not isinstance(value, str) or not value.isascii() or not value.isprintable() or "\\" in value:
        return False
    try:
        url = URL(value, encoded=True)
        return bool(
            url.scheme == "https"
            and url.raw_host
            and url.raw_host.lower().endswith(_DOCUMENT_HOST_SUFFIXES)
            and url.raw_user is None
            and url.raw_password is None
            and url.port == 443
            and not url.fragment
        )
    except ValueError:
        return False


class OctopusSpainClient:
    """Purpose-built async client for the observed Kraken GraphQL API."""

    def __init__(self, session: ClientSession, email: str, password: str) -> None:
        """Initialize the client."""

        self._session = session
        self._email = email
        self._password = password
        self._token: str | None = None
        self._token_generation = 0
        self._token_expires_at: int | None = None
        self._refresh_token: str | None = None
        self._refresh_expires_at: int | None = None
        self._query_slots = asyncio.Semaphore(MAX_CONCURRENT_QUERIES)
        self._login_lock = asyncio.Lock()
        self._login_failure: tuple[float, type[OctopusSpainError]] | None = None
        self._rate_limit_until = 0.0
        self._measurement_page_size = MEASUREMENT_PAGE_SIZE
        self._invoice_id_cache: dict[str, int] = {}
        self._invoice_hashes: list[str] = []
        self._account_number: str | None = None
        self._ledger_number: str | None = None

    @property
    def session(self) -> ClientSession:
        """Return the shared HTTP session."""

        return self._session

    @property
    def retry_after(self) -> float:
        """Return the remaining server-requested backoff, including during setup."""

        return max(0.0, self._rate_limit_until - time.monotonic())

    async def async_login(self, *, force_password: bool = False) -> None:
        """Authenticate and keep the Kraken token in memory only."""

        async with self._login_lock:
            if not force_password and not self._token_expires_soon():
                return
            # A failed login must not trigger another attempt for every queued query.
            if not force_password and self._login_failure:
                until, failure = self._login_failure
                if time.monotonic() < until:
                    raise failure("Octopus login failed recently")
            self._login_failure = None
            try:
                if not force_password and self._can_use_refresh_token():
                    try:
                        await self._async_obtain_token(
                            {"refreshToken": self._refresh_token}, used_refresh_token=True
                        )
                        return
                    except OctopusSpainAuthError:
                        self._refresh_token = None
                        self._refresh_expires_at = None

                await self._async_obtain_token(
                    {"email": self._email, "password": self._password},
                    used_refresh_token=False,
                )
            except OctopusSpainError as err:
                self._login_failure = (time.monotonic() + RATE_LIMIT_BACKOFF_SECONDS, type(err))
                raise

    async def _async_obtain_token(self, token_input: dict[str, Any], *, used_refresh_token: bool) -> None:
        """Obtain a Kraken JWT and optional refresh token."""

        data = await self._post(
            {
                "operationName": "obtainKrakenToken",
                "query": AUTH_MUTATION,
                "variables": {"input": token_input},
            },
            include_auth=False,
        )
        auth_data = _object(data.get("data"), "obtainKrakenToken")
        token = auth_data.get("token")
        if not isinstance(token, str) or not token or not token.isprintable():
            raise OctopusSpainAuthError("Octopus did not return an authentication token")
        self._token = token
        self._token_generation += 1
        self._token_expires_at = self._jwt_expiration(token)

        refresh_token = auth_data.get("refreshToken")
        if isinstance(refresh_token, str) and refresh_token:
            self._refresh_token = refresh_token
        elif not used_refresh_token:
            self._refresh_token = None

        refresh_expires_at = self._coerce_timestamp(auth_data.get("refreshExpiresIn"))
        if refresh_expires_at:
            self._refresh_expires_at = refresh_expires_at
        elif not used_refresh_token:
            self._refresh_expires_at = None

    async def async_validate_login(self) -> list[AccountSelection]:
        """Validate credentials and return every usable account selection."""

        payload = await self.async_graphql("ViewerSupplies", VIEWER_SUPPLIES_QUERY, {})
        for account in _rows(_object(payload.get("data"), "viewer"), "accounts"):
            if account.get("number") and len(electricity_ledgers(account.get("ledgers"))) > 1:
                details = await self.async_graphql(
                    "LedgerAgreements", LEDGER_AGREEMENTS_QUERY, {"accountNumber": account["number"]}
                )
                account["ledgers"] = _rows(_object(details.get("data"), "account"), "ledgers")
        return account_selections(payload, payload)

    async def async_viewer_account(self) -> dict[str, Any]:
        """Fetch account/ledger data."""

        return await self.async_graphql("ViewerAccount", VIEWER_ACCOUNT_QUERY, {})

    async def async_viewer_property(self) -> dict[str, Any]:
        """Fetch property/supply point data without requesting CUPS."""

        return await self.async_graphql("ViewerProperty", VIEWER_PROPERTY_QUERY, {})

    async def async_agreement(self, agreement_id: str | None) -> dict[str, Any]:
        """Fetch tariff agreement data."""

        if not agreement_id:
            return {}
        payload = await self.async_graphql("Agreement", AGREEMENT_QUERY, {"id": agreement_id})
        _object(_object(payload.get("data"), "agreement"), "product")
        return payload

    async def async_billing_info(self, account_number: str, ledger_number: str | None) -> dict[str, Any]:
        """Fetch latest billing statement details."""

        if not ledger_number:
            raise OctopusSpainError("Missing electricity ledger")
        payload = await self.async_graphql(
            "BillingInfo",
            BILLING_INFO_QUERY,
            {"accountNumber": account_number, "ledgerNumber": ledger_number},
        )
        ledgers = _rows(_object(payload.get("data"), "accountBillingInfo"), "ledgers")
        if len(ledgers) != 1 or ledgers[0].get("ledgerType") != "SPAIN_ELECTRICITY_LEDGER":
            raise OctopusSpainGraphQLError("Octopus did not return the selected billing ledger")
        return payload

    async def async_bills(
        self, account_number: str, ledger_number: str | None, limit: int = INVOICE_CACHE_LIMIT
    ) -> list[dict[str, Any]]:
        """Fetch recent invoices and cache their IDs without requesting signed URLs."""

        if not ledger_number:
            return []
        payload = await self._async_bills_payload(
            account_number, ledger_number, max(1, min(limit, MAX_INVOICES))
        )
        return self._redact_invoice_payload(payload, account_number, ledger_number)

    def has_invoice(self, invoice_id_hash: str) -> bool:
        """Return whether this client can resolve a redacted invoice identifier."""

        return invoice_id_hash in self._invoice_id_cache

    async def async_get_invoices_response(
        self, account_number: str, ledger_number: str | None, limit: int = INVOICE_CACHE_LIMIT
    ) -> dict[str, Any]:
        """Return redacted invoice list for a Home Assistant response service."""

        invoices = await self.async_bills(account_number, ledger_number, limit)
        return {"count": len(invoices), "invoices": invoices}

    async def async_get_invoice_document(self, invoice_id_hash: str) -> InvoiceDocument:
        """Return a fresh temporary signed invoice URL."""

        invoice_id = self._invoice_id_cache.get(invoice_id_hash)
        if not invoice_id or not self._account_number or not self._ledger_number:
            raise OctopusSpainError("Invoice document is not available; refresh invoices first")
        url = await self._async_fetch_bill_url(self._account_number, self._ledger_number, invoice_id)
        return InvoiceDocument(invoice_id_hash=invoice_id_hash, url=url)

    async def async_get_invoice_document_by_index(self, index: int) -> InvoiceDocument:
        """Return a temporary signed invoice URL by recent invoice index."""

        if index < 0 or index >= len(self._invoice_hashes):
            raise OctopusSpainError("Invoice index is not available; refresh invoices first")
        return await self.async_get_invoice_document(self._invoice_hashes[index])

    async def async_credits(self, account_number: str, ledger_number: str | None) -> dict[str, Any]:
        """Fetch credit transaction summary without exposing transaction IDs."""

        if not ledger_number:
            return {}
        page = _Pagination(MAX_CREDIT_TRANSACTIONS)
        edges: list[dict[str, Any]] = []
        from_date = date(datetime.now(MADRID).year - CREDIT_HISTORY_YEARS, 1, 1).isoformat()
        while True:
            payload = await self.async_graphql(
                "AccountCreditsQuery",
                CREDITS_QUERY,
                {
                    "accountNumber": account_number,
                    "ledgerNumber": ledger_number,
                    "fromDate": from_date,
                    "after": page.cursor,
                },
            )
            edges.extend(page.consume(_object(_ledger(payload), "transactions")))
            if page.cursor is None:
                return summarize_credits(self._credits_payload(edges, truncated=page.truncated))

    async def async_solar_wallet(self, account_number: str, ledger_number: str | None) -> dict[str, Any]:
        """Fetch Solar Wallet fields when Kraken exposes them for the account."""

        del ledger_number
        try:
            payload = await self.async_graphql(
                "SolarWallet",
                SOLAR_WALLET_QUERY,
                {"accountNumber": account_number},
            )
        except OctopusSpainPermissionError:
            return {"available": False, "error": "unavailable"}
        account = _object(payload.get("data"), "account")
        if "ledgers" in account and account["ledgers"] is None:
            return {"available": False, "error": "unavailable"}
        _rows(account, "ledgers")
        return {"available": True, **summarize_solar_wallet(payload)}

    async def async_intelligent_go(self, account_number: str, property_id: str | None) -> dict[str, Any]:
        """Fetch read-only KrakenFlex/Intelligent Go fields if present."""

        try:
            payload = await self.async_graphql(
                "KrakenFlex",
                KRAKENFLEX_QUERY,
                {
                    "accountNumber": account_number,
                    "propertyId": self._property_id_int(property_id),
                    "propertyIdString": property_id,
                },
            )
        except OctopusSpainPermissionError:
            return {"available": False, "error": "unavailable"}

        data = _object(payload, "data")
        # A nullable devices list is valid for accounts without any registrations.
        devices = [] if "devices" in data and data["devices"] is None else _rows(data, "devices")
        dispatches_payload = None
        device = devices[0] if devices else {}
        device_id = device.get("id")
        if device_id:
            try:
                result = await self.async_graphql(
                    "KrakenFlexDispatches",
                    KRAKENFLEX_DISPATCHES_QUERY,
                    {"deviceId": device_id},
                )
                dispatches = _object(result, "data")
                if dispatches.get("flexPlannedDispatches") is not None:
                    _rows(dispatches, "flexPlannedDispatches")
                    dispatches_payload = result
            except OctopusSpainPermissionError:
                pass
        return {
            "available": True,
            "dispatches_available": dispatches_payload is not None,
            **summarize_intelligent_go(payload, dispatches_payload),
        }

    async def async_measurements(
        self,
        property_id: str | None,
        start_at: datetime,
        end_at: datetime,
        frequency: str = "DAY_INTERVAL",
        first: int = 31,
    ) -> dict[str, Any]:
        """Fetch consumption/cost measurements as safe aggregate data."""

        if not property_id:
            return {}
        points, page = await self._async_measurement_points(property_id, start_at, end_at, frequency, first)
        return await _aggregate(
            measurement_totals,
            points,
            total_count=page.total_count,
            truncated=page.truncated,
            daily_only=frequency == "DAY_INTERVAL",
        )

    async def _async_measurement_points(
        self,
        property_id: str,
        start_at: datetime,
        end_at: datetime,
        frequency: str,
        first: int,
        *,
        include_costs: bool = True,
    ) -> tuple[list[dict[str, Any]], _Pagination]:
        """Map one page at a time, keeping only the fields needed for aggregation."""

        if end_at.timestamp() <= start_at.timestamp():
            raise OctopusSpainError("end_date must be after start_date")
        page = _Pagination(MAX_MEASUREMENT_POINTS)
        points: list[dict[str, Any]] = []
        variables = self._measurement_variables(
            property_id, start_at, end_at, frequency, first, include_costs=include_costs
        )
        while True:
            size = min(self._measurement_page_size, variables["first"])
            try:
                payload = await self.async_graphql(
                    "getAccountMeasurements",
                    MEASUREMENTS_QUERY,
                    {**variables, "first": size, "after": page.cursor},
                )
            except _PageTooLarge:
                if size <= 100:
                    raise
                self._measurement_page_size = 100
                continue
            connection = _object(_object(payload.get("data"), "property"), "measurements")
            for edge in page.consume(connection):
                point = measurement_point(_object(edge, "node"))
                if point is not None:
                    points.append(point)
            if page.cursor is None:
                return points, page

    async def async_measurement_dashboard_data(
        self,
        property_id: str | None,
        start_at: datetime,
        end_at: datetime,
        variable_prices: dict[str, float] | None = None,
        base_energy_price: float | None = None,
        sun_club_enabled: bool = False,
        sun_club_discount: float = 0.0,
        sun_club_start_hour: int = 12,
        sun_club_end_hour: int = 18,
        days: int = 31,
        previous: dict[str, Any] | None = None,
        valid_from: str | None = None,
        valid_to: str | None = None,
    ) -> dict[str, Any]:
        """Build a dashboard, optionally checking a previous snapshot for the same range and tariff."""

        if not property_id:
            return {}
        # A weekday may have a separate daily reading for each of P1, P2 and P3.
        hours = int((end_at.timestamp() - start_at.timestamp()) // 3600)
        daily_request = self._async_measurement_points(
            property_id, start_at, end_at, "DAY_INTERVAL", days * 3
        )
        if previous and _hourly_data_complete(previous):
            daily, daily_page = await daily_request
            if (
                not daily_page.truncated
                and daily_page.total_count == previous.get("total_count")
                and _same_daily_points(daily, previous["points"])
            ):
                return previous
            hourly, hourly_page = await self._async_measurement_points(
                property_id, start_at, end_at, "HOUR_INTERVAL", hours, include_costs=False
            )
        else:
            # Await both requests even on failure. A failed login always takes precedence.
            day_result, hour_result = await asyncio.gather(
                daily_request,
                self._async_measurement_points(
                    property_id, start_at, end_at, "HOUR_INTERVAL", hours, include_costs=False
                ),
                return_exceptions=True,
            )
            if isinstance(hour_result, OctopusSpainAuthError):
                raise hour_result
            if isinstance(day_result, BaseException):
                raise day_result
            if isinstance(hour_result, BaseException):
                raise hour_result
            daily, daily_page = day_result
            hourly, hourly_page = hour_result

        summary = await _aggregate(
            measurement_dashboard_data,
            daily,
            hourly,
            variable_prices=variable_prices,
            base_energy_price=base_energy_price,
            valid_from=valid_from,
            valid_to=valid_to,
            sun_club_enabled=sun_club_enabled,
            sun_club_discount=sun_club_discount,
            sun_club_start_hour=sun_club_start_hour,
            sun_club_end_hour=sun_club_end_hour,
        )
        return {
            **summary,
            "points": daily,
            "total_count": daily_page.total_count,
            "truncated": daily_page.truncated,
            "hourly_total_count": hourly_page.total_count,
            "hourly_truncated": hourly_page.truncated,
        }

    async def async_get_measurements_response(
        self,
        property_id: str | None,
        start_date: date,
        end_date: date,
        frequency: str,
    ) -> dict[str, Any]:
        """Return redacted measurements for a Home Assistant response service."""

        start_at = datetime.combine(start_date, datetime.min.time(), MADRID)
        end_at = datetime.combine(end_date, datetime.min.time(), MADRID)
        if end_at <= start_at:
            raise OctopusSpainError("end_date must be after start_date")
        first = (
            int((end_at.timestamp() - start_at.timestamp()) // 3600)
            if frequency == "HOUR_INTERVAL"
            else (end_date - start_date).days * 3
        )
        data = await self.async_measurements(property_id, start_at, end_at, frequency, first)
        return {"frequency": frequency, **data}

    async def async_graphql(
        self, operation_name: str, query: str, variables: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute an authenticated GraphQL operation."""

        async with self._query_slots:
            if self._token_expires_soon():
                await self.async_login()
            payload = {"operationName": operation_name, "query": query, "variables": variables}
            generation = self._token_generation
            try:
                return await self._post(payload, include_auth=True)
            except OctopusSpainAuthError:
                # A late 401 must not invalidate another in-flight request's new token.
                if generation == self._token_generation:
                    self._token = None
                    self._token_expires_at = None
                await self.async_login()
                return await self._post(payload, include_auth=True)

    async def _post(self, payload: dict[str, Any], include_auth: bool) -> dict[str, Any]:
        if time.monotonic() < self._rate_limit_until:
            raise OctopusSpainRateLimitError("Octopus rate limit exceeded")
        headers = {"content-type": "application/json"}
        if include_auth:
            if not self._token:
                raise OctopusSpainAuthError("Missing authentication token")
            headers["authorization"] = self._token
        retry_after = RATE_LIMIT_BACKOFF_SECONDS
        try:
            # The deadline covers the body as well as connection establishment.
            async with asyncio.timeout(REQUEST_TIMEOUT_SECONDS):
                response = await self._session.post(
                    GRAPHQL_ENDPOINT, json=payload, headers=headers, allow_redirects=False
                )
                async with response:
                    if response.status == 401:
                        raise OctopusSpainAuthError("Octopus rejected the current credentials")
                    if response.status == 403:
                        raise OctopusSpainPermissionError("Octopus denied this operation")
                    if response.status == 429:
                        header = response.headers.get("Retry-After", "")
                        if header.isdecimal() and len(header) <= 6:
                            retry_after = max(1, int(header))
                        raise OctopusSpainRateLimitError("Octopus rate limit exceeded")
                    if response.status >= 500:
                        raise OctopusSpainTemporaryError("Octopus is temporarily unavailable")
                    if not 200 <= response.status < 300:
                        raise OctopusSpainError(f"Octopus HTTP error {response.status}")
                    try:
                        data = await response.json(content_type=None)
                    except (ValueError, TypeError) as err:
                        _LOGGER.debug(
                            "Invalid Octopus JSON for %s (%s)",
                            payload.get("operationName"),
                            type(err).__name__,
                        )
                        raise OctopusSpainError("Octopus returned an invalid response") from None
            return self._handle_graphql_response(payload.get("operationName"), data)
        except OctopusSpainRateLimitError:
            self._rate_limit_until = max(self._rate_limit_until, time.monotonic() + retry_after)
            raise
        except (ClientError, TimeoutError):
            _LOGGER.debug("Octopus GraphQL transport error for %s", payload.get("operationName"))
            raise OctopusSpainError("Cannot connect to Octopus") from None

    def _handle_graphql_response(self, operation_name: str | None, data: Any) -> dict[str, Any]:
        """Classify Kraken errors without putting response text in exceptions or logs."""

        if not isinstance(data, dict):
            raise OctopusSpainError("Octopus returned an invalid response")
        errors = data.get("errors")
        if not errors:
            _object(data, "data")
            return data
        messages: list[str] = []
        codes: set[str] = set()
        for error in _rows(data, "errors"):
            extensions = error.get("extensions") or {}
            if not isinstance(extensions, dict):
                extensions = {}
            codes.update(
                value.upper()
                for key in ("code", "errorCode", "errorType")
                if isinstance(value := extensions.get(key), str)
            )
            for message in (error.get("message"), extensions.get("errorDescription")):
                if isinstance(message, str):
                    messages.append(message.lower())
        text = " ".join(messages)
        _LOGGER.debug("Octopus rejected %s (%d GraphQL errors)", operation_name, len(errors))
        if codes & {"RATE_LIMITED", "TOO_MANY_REQUESTS", "THROTTLED", "KT-CT-1199"}:
            raise OctopusSpainRateLimitError("Octopus rate limit exceeded")
        if codes & _AUTH_CODES:
            raise OctopusSpainAuthError("Octopus authentication failed")
        if codes & _PERMISSION_CODES:
            raise OctopusSpainPermissionError("Octopus denied this operation")
        if codes & _TEMPORARY_CODES:
            raise OctopusSpainTemporaryError("Octopus is temporarily unavailable")
        if "rate limit" in text or "too many requests" in text:
            raise OctopusSpainRateLimitError("Octopus rate limit exceeded")
        if "permission denied" in text:
            raise OctopusSpainPermissionError("Octopus denied this operation")
        if operation_name == "getAccountMeasurements" and (
            "page size" in text
            or "maximum number of results" in text
            or ("first" in text and ("at most" in text or "maximum" in text or "too many" in text))
        ):
            raise _PageTooLarge("Octopus requested a smaller page")
        if any(
            marker in text
            for marker in (
                "jwt has expired",
                "jwt expired",
                "invalid token",
                "authentication failed",
                "token has expired",
            )
        ):
            raise OctopusSpainAuthError("Octopus authentication failed")
        raise OctopusSpainGraphQLError("Octopus GraphQL operation failed")

    def _token_expires_soon(self) -> bool:
        if not self._token:
            return True
        if self._token_expires_at is None:
            return False
        return self._token_expires_at <= int(time.time()) + TOKEN_REFRESH_MARGIN_SECONDS

    def _can_use_refresh_token(self) -> bool:
        if not self._refresh_token:
            return False
        if self._refresh_expires_at is None:
            return True
        return self._refresh_expires_at > int(time.time()) + REFRESH_TOKEN_REFRESH_MARGIN_SECONDS

    @staticmethod
    def _jwt_expiration(token: str) -> int | None:
        parts = token.split(".")
        if len(parts) < 2:
            return None
        try:
            payload_segment = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_segment.encode()).decode())
        except (json.JSONDecodeError, TypeError, UnicodeDecodeError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        return OctopusSpainClient._coerce_timestamp(payload.get("exp"))

    @staticmethod
    def _coerce_timestamp(value: Any) -> int | None:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, (int, float)) or isinstance(value, str) and value.isdecimal():
            try:
                return int(value)
            except (ValueError, OverflowError):
                return None
        return None

    @staticmethod
    def _property_id_int(value: str | None) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    async def _async_bills_payload(
        self, account_number: str, ledger_number: str, limit: int
    ) -> dict[str, Any]:
        return await self.async_graphql(
            "Bills",
            BILLS_QUERY,
            {"accountNumber": account_number, "ledgerNumber": ledger_number, "first": limit, "after": None},
        )

    async def _async_fetch_bill_url(self, account_number: str, ledger_number: str, invoice_id: int) -> str:
        payload = await self.async_graphql(
            "Bill",
            BILL_QUERY,
            {
                "accountNumber": account_number,
                "ledgerNumber": ledger_number,
                "statementId": invoice_id,
                "after": None,
            },
        )
        ledger = _ledger(payload)
        for connection in ("invoices", "statements"):
            if ledger.get(connection) is None:
                continue
            edges = _rows(_object(ledger, connection), "edges")
            if not edges:
                continue
            node = _object(edges[0], "node")
            if _document_id(node.get("id")) == invoice_id and _is_document_url(node.get("pdfUrl")):
                return node["pdfUrl"]
        raise OctopusSpainError("Invoice document URL was not returned")

    def _redact_invoice_payload(
        self, payload: dict[str, Any], account_number: str, ledger_number: str
    ) -> list[dict[str, Any]]:
        connection = _object(_ledger(payload), "invoices")
        invoices = _rows(connection, "edges")[:MAX_INVOICES]
        redacted = []
        ids: dict[str, int] = {}
        for index, edge in enumerate(invoices):
            node = _object(edge, "node")
            raw_id = _document_id(node.get("id"))
            invoice = self._redact_invoice_node(index, node, raw_id)
            if raw_id is not None:
                ids[invoice["invoice_id_hash"]] = raw_id
            redacted.append(invoice)

        # A short service query should not break downloads in an open dashboard.
        # Replace the cache atomically, retaining only this account's recent IDs.
        hashes = [invoice["invoice_id_hash"] for invoice in redacted]
        page = _object(connection, "pageInfo") if "pageInfo" in connection else {}
        if (
            account_number == self._account_number
            and ledger_number == self._ledger_number
            and page.get("hasNextPage")
        ):
            hashes.extend(key for key in self._invoice_hashes if key not in hashes)
            hashes = hashes[:MAX_INVOICES]
            ids = {**self._invoice_id_cache, **ids}
        self._invoice_id_cache = {key: ids[key] for key in hashes if key in ids}
        self._invoice_hashes = hashes
        self._account_number = account_number
        self._ledger_number = ledger_number
        return redacted

    @staticmethod
    def _redact_invoice_node(index: int, node: dict[str, Any], raw_id: int | None) -> dict[str, Any]:
        invoice_hash = stable_hash(str(node.get("id") or node.get("number") or ""))
        period_start = date_only(node.get("fromDate") or node.get("consumptionStartDate"))
        period_end = date_only(node.get("toDate") or node.get("consumptionEndDate"))
        period_label = _invoice_period_label(period_start, period_end)
        return {
            "index": index,
            "invoice_id_hash": invoice_hash,
            "label": f"Factura {period_label}" if period_label else f"Factura #{index + 1}",
            "period_label": period_label,
            "period_start": period_start,
            "period_end": period_end,
            "issued_date": date_only(node.get("issuedDate")),
            "amount_eur": minor_amount_eur(node.get("invoicedAmount")),
            "annulled": bool(node.get("annulledBy")),
            "held": bool(node.get("isHeld")),
            "document_available": raw_id is not None,
        }

    @staticmethod
    def _measurement_variables(
        property_id: str,
        start_at: datetime,
        end_at: datetime,
        frequency: str,
        first: int,
        after: str | None = None,
        *,
        include_costs: bool = True,
    ) -> dict[str, Any]:
        return {
            "propertyId": property_id,
            "first": max(1, min(first, MEASUREMENT_PAGE_SIZE)),
            "after": after,
            "includeCosts": include_costs,
            "startAt": _iso_z(start_at),
            "endAt": _iso_z(end_at),
            "timezone": "Europe/Madrid",
            "utilityFilters": [
                {"electricityFilters": {"readingDirection": "CONSUMPTION", "readingFrequencyType": frequency}}
            ],
        }

    @staticmethod
    def _credits_payload(edges: list[dict[str, Any]], *, truncated: bool) -> dict[str, Any]:
        return {
            "data": {"account": {"ledgers": [{"transactions": {"edges": edges, "truncated": truncated}}]}}
        }

    select_default_account = staticmethod(select_default_account)
    build_data = staticmethod(build_data)
