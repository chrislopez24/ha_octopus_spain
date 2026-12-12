#!/usr/bin/env python3
"""Check the direct Kraken login and core electricity queries without printing private values."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import aiohttp

ROOT = Path(__file__).resolve().parents[1]

# Load the real client and mappers as a private namespace package. Their normal
# package __init__ registers Home Assistant views and requires HA to be installed.
_sources = ModuleType("_octopus_spain_tools")
_sources.__path__ = [str(ROOT / "custom_components" / "octopus_spain")]
sys.modules.setdefault(_sources.__name__, _sources)

from _octopus_spain_tools import api, mappers  # noqa: E402
from _octopus_spain_tools import graphql_queries as queries  # noqa: E402
from _octopus_spain_tools.model import AccountSelection  # noqa: E402


class SmokeError(Exception):
    """A fixed diagnostic code, never arbitrary text from a remote server."""


def error_kind(error: Exception) -> str:
    """Only allow local, fixed labels into stdout or an exported report."""

    if (
        isinstance(error, SmokeError)
        and error.args
        and error.args[0]
        in (
            "missing_credentials",
            "no_usable_supply",
            "multiple_supplies",
            "ambiguous_ledger",
            "ambiguous_agreement",
            "web_login_failed",
            "web_session_missing",
        )
    ):
        return error.args[0]
    for exception_type, label in (
        (api.OctopusSpainAuthError, "authentication"),
        (api.OctopusSpainPermissionError, "permission"),
        (api.OctopusSpainRateLimitError, "rate_limit"),
        (api.OctopusSpainTemporaryError, "temporary"),
        (api.OctopusSpainGraphQLError, "graphql"),
        (api.OctopusSpainError, "api"),
        (aiohttp.ClientError, "transport"),
        (TimeoutError, "timeout"),
        (OSError, "io"),
    ):
        if isinstance(error, exception_type):
            return label
    return "invalid_response"


def load_env(path: Path) -> dict[str, str]:
    """Read the repository's optional KEY=VALUE file without executing it."""

    if not path.is_file():
        return {}
    values = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        key, separator, value = raw.strip().partition("=")
        if not separator or key.strip() not in ("OCTOPUS_EMAIL", "OCTOPUS_PASSWORD"):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[0] == value[-1]:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def require_credentials(values: dict[str, str]) -> tuple[str, str]:
    """Abort before creating any HTTP session if credentials are missing."""

    email = values.get("OCTOPUS_EMAIL", "")
    password = values.get("OCTOPUS_PASSWORD", "")
    if not email or not password:
        raise SmokeError("missing_credentials")
    return email, password


def select_default(
    account_data: dict[str, Any], property_data: dict[str, Any] | None = None
) -> AccountSelection:
    """Refuse to guess a supply, ledger or active agreement in noninteractive tools."""

    properties = property_data if property_data is not None else account_data
    candidates = mappers.account_selections(account_data, properties)
    if not candidates:
        raise SmokeError("no_usable_supply")
    if len(candidates) != 1:
        raise SmokeError("multiple_supplies")
    (selection,) = candidates
    ledgers = [
        ledger
        for account in account_data["data"]["viewer"]["accounts"]
        if account and account.get("number") == selection.account_number
        for ledger in account.get("ledgers") or []
        if ledger and ledger.get("ledgerType") == "SPAIN_ELECTRICITY_LEDGER"
    ]
    if len(ledgers) != 1:
        raise SmokeError("ambiguous_ledger")
    agreements = [
        supply
        for account in properties["data"]["viewer"]["accounts"]
        if account and account.get("number") == selection.account_number
        for prop in account.get("properties") or []
        if prop and prop.get("id") == selection.property_id
        for supply in prop.get("electricitySupplyPoints") or []
        if supply and supply.get("activeAgreement")
    ]
    if len(agreements) != 1:
        raise SmokeError("ambiguous_agreement")
    return selection


async def discover(client: api.OctopusSpainClient) -> AccountSelection:
    """Check all supply candidates before making any account-specific requests."""

    return select_default(await client.async_graphql("ViewerSupplies", queries.VIEWER_SUPPLIES_QUERY, {}))


async def smoke_test(client: api.OctopusSpainClient) -> int:
    """Use exactly the same operations for the direct and web smoke checks."""

    await client.async_login()
    print("login: ok")
    selection = await discover(client)
    print("account_hash:", selection.account_hash)
    print("property_hash:", selection.property_hash)
    account, ledger = selection.account_number, selection.ledger_number
    agreement = await client.async_agreement(selection.agreement_id)
    billing = await client.async_billing_info(account, ledger)
    invoices = await client.async_bills(account, ledger, limit=3)
    credits = await client.async_credits(account, ledger)
    data = mappers.build_data(selection, agreement, billing, invoices, credits)
    print("tariff_name_present:", bool(data.tariff["name"]))
    print("tariff_code_present:", bool(data.tariff["code"]))
    print("base_energy_price_present:", data.tariff["base_energy_price"] is not None)
    print("last_invoice_amount_present:", data.billing["last_invoice_amount"] is not None)
    print("last_invoice_issued_present:", bool(data.billing["last_invoice_issued"]))
    print("recent_invoices:", len(invoices))
    print("invoice_documents:", sum(row["document_available"] for row in invoices))
    print("credit_transactions:", credits["count"])
    print("credits_truncated:", credits["truncated"])
    return 0


async def run(
    check: Callable[[api.OctopusSpainClient], Awaitable[int]],
    client_type: type[api.OctopusSpainClient] = api.OctopusSpainClient,
) -> int:
    """Keep local paths, upstream messages, HTTP bodies and secrets out of errors."""

    try:
        credentials = require_credentials(load_env(ROOT / ".env"))
        async with aiohttp.ClientSession() as session:
            return await check(client_type(session, *credentials))
    except Exception as error:  # noqa: BLE001 - never include private responses in CLI errors
        print("failed:", error_kind(error))
        return 1


def cli(description: str, main: Callable[[], Awaitable[int]]) -> None:
    """Allow offline --help without touching credentials or opening a session."""

    parser = argparse.ArgumentParser(description=description, allow_abbrev=False)
    if sys.argv[1:] and sys.argv[1:] not in (["-h"], ["--help"]):
        # argparse's default error message echoes arbitrary command-line arguments.
        parser.error("Use .env for credentials. This tool only accepts --help.")
    parser.parse_args()
    raise SystemExit(asyncio.run(main()))


async def main() -> int:
    return await run(smoke_test)


if __name__ == "__main__":
    cli(__doc__, main)
