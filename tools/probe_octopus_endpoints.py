#!/usr/bin/env python3
"""Check the current integration and exploratory queries and write a redacted local JSON report."""

from __future__ import annotations

import json
from collections.abc import Awaitable
from datetime import UTC, datetime, time, timedelta
from typing import Any

import aiohttp

if __package__:
    from . import smoke_test_api as smoke
else:
    import smoke_test_api as smoke

from _octopus_spain_tools import api, mappers
from _octopus_spain_tools import graphql_queries as queries
from _octopus_spain_tools.const import DASHBOARD_DAYS, INVOICE_CACHE_LIMIT
from _octopus_spain_tools.pricing import measurement_prices

REPORT_PATH = smoke.ROOT / "docs" / "octopus-spain-api-probe-results.json"
OPTIONAL_FEATURES = {"SolarWallet", "KrakenFlex", "KrakenFlexDispatches"}


def dashboard_window(now: datetime) -> tuple[datetime, datetime]:
    """Match the coordinator's half-open Madrid window, including DST changes."""

    end = datetime.combine(now.astimezone(api.MADRID).date(), time.min, api.MADRID)
    return end - timedelta(days=DASHBOARD_DAYS), end


def summarize_credits(payload: dict[str, Any]) -> dict[str, Any]:
    """Count credit types in memory. Do not copy upstream keys into the report."""

    ledgers = payload["data"]["account"]["ledgers"]
    if len(ledgers) != 1:
        raise smoke.SmokeError("ambiguous_ledger")
    summary = mappers.summarize_credits(payload)
    return {"credit_edges_count": summary["count"], "reason_code_counts": summary["reason_code_counts"]}


def summarize_measurements(payload: dict[str, Any]) -> dict[str, Any]:
    """Describe a measurement page using flags, counters and known units only."""

    connection = payload["data"]["property"]["measurements"]
    nodes = [edge["node"] for edge in connection["edges"]]
    statistics = [
        stat
        for node in nodes
        for stat in (node.get("metaData") or {}).get("statistics") or []
        if isinstance(stat, dict)
    ]
    units = {str(node.get("unit")).lower() for node in nodes}
    return {
        "edges_count": len(nodes),
        "units": sorted(units.intersection({"kwh", "wh"})),
        "unexpected_unit": bool(units.difference({"kwh", "wh"})),
        "statistics_any_present": bool(statistics),
        "cost_incl_tax_present": any(
            (stat.get("costInclTax") or {}).get("estimatedAmount") is not None for stat in statistics
        ),
        "cost_excl_tax_present": any(
            (stat.get("costExclTax") or {}).get("estimatedAmount") is not None for stat in statistics
        ),
        "total_count_present": connection.get("totalCount") is not None,
        "end_cursor_present": bool((connection.get("pageInfo") or {}).get("endCursor")),
    }


def _exploratory_summary(operation: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Only numeric counts and presence flags from these probes are publishable."""

    data = payload["data"]
    if operation == "Viewer":
        summary = mappers.summarize_viewer(payload)
        return {key: value for key, value in summary.items() if key.endswith("_count")}
    if operation == "LinkedSupplyPointAccounts":
        return mappers.summarize_linked_supply(payload)
    if operation == "getDevices":
        devices = data["devices"] or []
        return {
            "devices_count": len(devices),
            "status_present_count": sum(bool((row.get("status") or {}).get("current")) for row in devices),
        }
    if operation == "AccountReferrals":
        summary = mappers.summarize_referrals(payload)
        return {
            "total_count_present": summary["total_count"] is not None,
            "edge_count_present": summary["edge_count"] is not None,
            "referral_url_present": summary["referral_url_available"],
        }
    if operation == "ViewerAccount":
        accounts = data["viewer"]["accounts"]
        ledgers = [row for account in accounts for row in account.get("ledgers") or []]
        return {
            "accounts_count": len(accounts),
            "ledgers_count": len(ledgers),
            "balances_present": sum(row.get("balance") is not None for row in ledgers),
        }
    if operation == "ViewerProperty":
        props = [prop for account in data["viewer"]["accounts"] for prop in account.get("properties") or []]
        return {
            "properties_count": len(props),
            "active_electricity_agreements_count": sum(
                bool(supply.get("activeAgreement"))
                for prop in props
                for supply in prop.get("electricitySupplyPoints") or []
            ),
        }
    return {}


class ProbeClient(api.OctopusSpainClient):
    """Observe production queries, including automatic pagination and optional dispatches."""

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str) -> None:
        super().__init__(session, email, password)
        self.operations: dict[str, dict[str, Any]] = {}

    def _record_error(self, label: str, error: Exception) -> None:
        optional = label in OPTIONAL_FEATURES and isinstance(error, api.OctopusSpainPermissionError)
        self.operations[label] = {
            "status": "unavailable" if optional else "failed",
            "error": smoke.error_kind(error),
        }

    async def async_graphql(
        self, operation_name: str, query: str, variables: dict[str, Any]
    ) -> dict[str, Any]:
        label = operation_name
        if operation_name == "getAccountMeasurements":
            frequency = variables["utilityFilters"][0]["electricityFilters"]["readingFrequencyType"]
            period = "Daily" if frequency == "DAY_INTERVAL" else "Hourly"
            label = f"getAccountMeasurements{period}Consumption"
        try:
            payload = await super().async_graphql(operation_name, query, variables)
            record = self.operations.setdefault(label, {"status": "ok", "requests": 0})
            record["requests"] += 1
            if operation_name == "getAccountMeasurements":
                page = summarize_measurements(payload)
                record["edges_count"] = record.get("edges_count", 0) + page.pop("edges_count")
                record["units"] = sorted(set(record.get("units", [])) | set(page.pop("units")))
                for key, present in page.items():
                    record[key] = record.get(key, False) or present
                record["costs_requested"] = bool(variables["includeCosts"])
            elif operation_name == "AccountCreditsQuery":
                page = summarize_credits(payload)
                record["credit_edges_count"] = (
                    record.get("credit_edges_count", 0) + page["credit_edges_count"]
                )
            else:
                record.update(_exploratory_summary(operation_name, payload))
            return payload
        except Exception as error:
            self._record_error(label, error)
            raise

    async def check(self, label: str, request: Awaitable[Any]) -> Any:
        """Continue independent probes after failures, except on auth or throttling."""

        try:
            result = await request
        except Exception as error:
            self._record_error(label, error)
            if isinstance(error, (api.OctopusSpainAuthError, api.OctopusSpainRateLimitError)):
                raise
            return None
        self.operations.setdefault(label, {"status": "ok"})
        return result


async def _explore(client: ProbeClient, account: str) -> None:
    """Check optional schema surfaces that should stay out of automatic polling."""

    for label, query, variables in (
        ("ViewerAccount", queries.VIEWER_ACCOUNT_QUERY, {}),
        ("ViewerProperty", queries.VIEWER_PROPERTY_QUERY, {}),
        ("Viewer", queries.VIEWER_SAFE_QUERY, {}),
        ("LinkedSupplyPointAccounts", queries.LINKED_SUPPLY_SAFE_QUERY, {}),
        ("getDevices", queries.DEVICES_QUERY, {"accountNumber": account}),
        ("AccountReferrals", queries.REFERRALS_SAFE_QUERY, {"accountNumber": account, "first": 5}),
    ):
        await client.check(label, client.async_graphql(label, query, variables))


async def _map_supply(
    client: ProbeClient, selection: smoke.AccountSelection, now: datetime
) -> dict[str, Any]:
    """Exercise the actual HA data mappers without exporting their private values."""

    account, ledger = selection.account_number, selection.ledger_number
    agreement = await client.check("Agreement", client.async_agreement(selection.agreement_id))
    billing = await client.check("BillingInfo", client.async_billing_info(account, ledger))
    invoices = await client.check("Bills", client.async_bills(account, ledger, INVOICE_CACHE_LIMIT))
    credits = await client.check("AccountCreditsQuery", client.async_credits(account, ledger))
    solar = await client.check("SolarWallet", client.async_solar_wallet(account, ledger))
    go = await client.check("KrakenFlex", client.async_intelligent_go(account, selection.property_id))

    downloadable = [row for row in invoices or [] if row["document_available"] and not row["annulled"]]
    if downloadable:
        document = await client.check(
            "Bill", client.async_get_invoice_document(downloadable[0]["invoice_id_hash"])
        )
        if document:
            client.operations["Bill"]["pdf_url_present"] = bool(document.url)
    else:
        client.operations["Bill"] = {"status": "skipped"}

    data = mappers.build_data(
        selection,
        agreement or {},
        billing or {},
        invoices or [],
        credits or {},
        solar_wallet=solar,
        intelligent_go=go,
    )
    start, end = dashboard_window(now)
    measurements = await client.check(
        "dashboard",
        client.async_measurement_dashboard_data(
            selection.property_id, start, end, days=DASHBOARD_DAYS, **measurement_prices(data.tariff)
        ),
    )
    mapping = {
        "tariff_name_present": bool(data.tariff["name"]),
        "tariff_code_present": bool(data.tariff["code"]),
        "valid_to_present": bool(data.tariff["valid_to"]),
        "variable_terms_count": len(data.tariff["variable_prices"]),
        "variable_terms_with_taxes_count": len(data.tariff["variable_prices_with_taxes"]),
        "fixed_terms_count": len(data.tariff["fixed_prices"]),
        "fixed_terms_with_taxes_count": len(data.tariff["fixed_prices_with_taxes"]),
        "surplus_rate_present": data.tariff["surplus_rate"] is not None,
        "sun_club_enabled": bool(data.tariff["sun_club_enabled"]),
        "credit_balance_present": data.balances["credit_balance"] is not None,
        "last_invoice_amount_present": data.billing["last_invoice_amount"] is not None,
        "last_invoice_issued_present": bool(data.billing["last_invoice_issued"]),
        "invoice_edges_count": len(data.invoices),
        "invoice_documents_count": len(downloadable),
        "credit_reason_types_count": len(data.credits.get("reason_code_counts", {})),
        "credits_truncated": bool(data.credits.get("truncated")),
        "solar_wallet_available": bool(data.solar_wallet.get("available")),
        "has_solar_wallet": bool(data.solar_wallet.get("has_solar_wallet")),
        "intelligent_go_available": bool(data.intelligent_go.get("available")),
        "eligible_device_types_count": len(data.intelligent_go.get("eligible_device_types", [])),
        "registered_devices_count": data.intelligent_go.get("registered_devices_count", 0),
        "dispatches_available": bool(data.intelligent_go.get("dispatches_available")),
        "planned_dispatches_count": len(data.intelligent_go.get("planned_dispatches", [])),
        "window_days": DASHBOARD_DAYS,
        "window_hours": int((end.timestamp() - start.timestamp()) // 3600),
    }
    if measurements:
        for key in (
            "points_count",
            "complete_days_count",
            "hourly_points_count",
            "hourly_days_count",
            "incomplete_hourly_days",
            "api_cost_days_count",
            "estimated_cost_days_count",
            "truncated",
            "hourly_truncated",
        ):
            mapping[key] = measurements[key]
    return mapping


async def collect_report(
    client: ProbeClient, *, exploratory: bool, now: datetime | None = None
) -> dict[str, Any]:
    """Return only explicit safe metadata. Never include queries, variables or payloads."""

    now = now or datetime.now(UTC)
    report = {
        "generated_at": now.astimezone(UTC).isoformat(timespec="seconds"),
        "endpoint": api.GRAPHQL_ENDPOINT,
        "operations": client.operations,
    }
    try:
        await client.check("obtainKrakenToken", client.async_login())
        if client.operations["obtainKrakenToken"]["status"] != "ok":
            return report
        selection = await client.check("ViewerSupplies", smoke.discover(client))
        if selection is None:
            return report
        report["selection"] = {
            "account_hash": selection.account_hash,
            "property_hash": selection.property_hash,
            "ledger_present": bool(selection.ledger_number),
            "agreement_present": bool(selection.agreement_id),
        }
        report["mapping"] = await _map_supply(client, selection, now)
        if exploratory:
            await _explore(client, selection.account_number)
    except (api.OctopusSpainAuthError, api.OctopusSpainRateLimitError):
        # The operation has been recorded. Do not retry credentials or issue more calls.
        pass
    except Exception as error:  # noqa: BLE001 - never include private responses in CLI errors
        client.operations["mapping"] = {"status": "failed", "error": smoke.error_kind(error)}
    return report


def print_status(report: dict[str, Any]) -> int:
    """Print controlled operation labels and return a nonzero code on failures."""

    failed = False
    for name, result in report["operations"].items():
        print(name, result["status"], result.get("error", ""))
        failed |= result["status"] == "failed"
    return int(failed)


async def probe(client: ProbeClient) -> int:
    report = await collect_report(client, exploratory=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    exit_code = print_status(report)
    print("report:", REPORT_PATH.relative_to(smoke.ROOT))
    return exit_code


async def main() -> int:
    return await smoke.run(probe, ProbeClient)


if __name__ == "__main__":
    smoke.cli(__doc__, main)
