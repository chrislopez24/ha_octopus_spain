import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from tools import probe_octopus_endpoints as probe
from tools import smoke_test_api as smoke
from tools import smoke_test_web_flow as web
from tools import verify_ha_mapping as verify
from tools.probe_octopus_endpoints import summarize_credits, summarize_measurements


def test_summarize_credits_counts_arbitrary_reason_codes_without_user_values():
    payload = {
        "data": {
            "account": {
                "ledgers": [
                    {
                        "transactions": {
                            "edges": [
                                {
                                    "node": {
                                        "__typename": "Credit",
                                        "reasonCode": "REASON_A",
                                        "id": "internal-id-1",
                                        "amounts": {"gross": 1},
                                    }
                                },
                                {
                                    "node": {
                                        "__typename": "Credit",
                                        "reasonCode": "REASON_B",
                                        "id": "internal-id-2",
                                        "amounts": {"gross": 2},
                                    }
                                },
                                {
                                    "node": {
                                        "__typename": "Credit",
                                        "reasonCode": "REASON_A",
                                        "id": "internal-id-3",
                                        "amounts": {"gross": 3},
                                    }
                                },
                                {"node": {"__typename": "Debit", "reasonCode": "IGNORED"}},
                            ]
                        }
                    }
                ]
            }
        }
    }

    result = summarize_credits(payload)

    assert result["credit_edges_count"] == 3
    assert result["reason_code_counts"] == {"REASON_A": 2, "REASON_B": 1}


def test_summarize_measurements_reports_shape_and_cost_presence_for_any_user():
    payload = {
        "data": {
            "property": {
                "measurements": {
                    "edges": [
                        {
                            "node": {
                                "value": "1.5",
                                "unit": "kwh",
                                "startAt": "2026-01-01T00:00:00+01:00",
                                "endAt": "2026-01-02T00:00:00+01:00",
                                "metaData": {
                                    "statistics": [
                                        {
                                            "costInclTax": {"estimatedAmount": "0.30"},
                                            "costExclTax": {"estimatedAmount": "0.20"},
                                        }
                                    ]
                                },
                            }
                        },
                        {
                            "node": {
                                "value": "2.0",
                                "unit": "kwh",
                                "startAt": "2026-01-02T00:00:00+01:00",
                                "endAt": "2026-01-03T00:00:00+01:00",
                                "metaData": {"statistics": []},
                            }
                        },
                    ]
                }
            }
        }
    }

    result = summarize_measurements(payload)

    assert result["edges_count"] == 2
    assert result["units"] == ["kwh"]
    assert result["cost_incl_tax_present"] is True
    assert result["cost_excl_tax_present"] is True


def _account():
    return {
        "number": "private-account",
        "ledgers": [
            {"ledgerType": "SOLAR_WALLET_LEDGER", "number": "private-solar"},
            {"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "number": "private-electricity"},
        ],
        "properties": [
            {
                "id": "private-property",
                "electricitySupplyPoints": [{"activeAgreement": {"id": "private-agreement"}}],
            }
        ],
    }


@pytest.mark.parametrize("extra", ["account", "property", "ledger", "agreement", "no_electricity"])
def test_noninteractive_scripts_reject_ambiguous_or_missing_supply(extra):
    account = _account()
    accounts = [account]
    if extra == "account":
        accounts.append({**_account(), "number": "another-account"})
    elif extra == "property":
        account["properties"].append({**deepcopy(account["properties"][0]), "id": "another-property"})
    elif extra == "ledger":
        account["ledgers"].append({"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "number": "second"})
    elif extra == "agreement":
        account["properties"][0]["electricitySupplyPoints"].append({"activeAgreement": {"id": "second"}})
    else:
        account["ledgers"].pop()
    with pytest.raises(smoke.SmokeError):
        smoke.select_default({"data": {"viewer": {"accounts": accounts}}})


@pytest.mark.parametrize(("month", "expected_hours"), [(4, 839), (6, 840), (11, 841)])
def test_diagnostics_use_complete_madrid_days_including_both_clock_changes(month, expected_hours):
    now = datetime(2025, month, 4, 23, 30, tzinfo=UTC)
    start, end = probe.dashboard_window(now)
    assert end.date().day == 5
    assert start.hour == end.hour == start.minute == end.minute == 0
    assert (end - start).days == 35
    assert (end.timestamp() - start.timestamp()) / 3600 == expected_hours


class _Reply:
    """Support both await and async with like aiohttp requests."""

    status = 200

    def __init__(self, data):
        self.headers = {}
        self.data = data

    def __await__(self):
        return self.__aenter__().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    async def json(self, **_kwargs):
        return self.data


class _Session:
    """Run the actual client and mappers against offline, deliberately private fixtures."""

    def __init__(self, failures=None):
        self.failures = failures or {}
        self.requests = []
        self.cookie_jar = {"session": "private-cookie"}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return None

    def post(self, url, *, json, allow_redirects, **_kwargs):
        assert allow_redirects is False
        if url == web.LOGIN_ENDPOINT:
            return _Reply(self.failures.get("web", {"success": True}))
        self.requests.append(json)
        name, variables = json["operationName"], json["variables"]
        if name in self.failures:
            return _Reply(self.failures[name])
        if name == "obtainKrakenToken":
            result = {name: {"token": "private-token"}}
        elif name in {
            "Viewer",
            "ViewerAccount",
            "ViewerProperty",
            "ViewerSupplies",
            "LinkedSupplyPointAccounts",
        }:
            result = {"viewer": {"accounts": [_account()]}}
        elif name == "Agreement":
            result = {
                "agreement": {
                    "product": {
                        "displayName": "private-product",
                        "code": "private-code",
                        "prices": {"variableTerm": [0.1]},
                    }
                }
            }
        elif name == "BillingInfo":
            result = {
                "accountBillingInfo": {
                    "ledgers": [{"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "balance": 749130586}]
                }
            }
        elif name in {"Bills", "Bill"}:
            node = {"id": "749130586", "invoicedAmount": 749130586, "issuedDate": "2025-10-02"}
            if name == "Bill":
                node["pdfUrl"] = "https://bucket.s3.amazonaws.com/private-file?signature=private-signature"
            result = {"account": {"ledgers": [{"invoices": {"edges": [{"node": node}]}}]}}
        elif name == "AccountCreditsQuery":
            result = {
                "account": {
                    "ledgers": [
                        {
                            "transactions": {
                                "pageInfo": {"hasNextPage": False},
                                "edges": [{"node": {"__typename": "Credit", "reasonCode": "private-reason"}}],
                            }
                        }
                    ]
                }
            }
        elif name == "SolarWallet":
            result = {"account": {"ledgers": _account()["ledgers"]}}
        elif name in {"KrakenFlex", "getDevices"}:
            result = {"devices": [], "eligibleDeviceTypes": ["private-device"]}
        elif name == "AccountReferrals":
            result = {"account": {"activeReferralSchemes": {"domestic": {"referralUrl": "private-referral"}}}}
        elif name == "getAccountMeasurements":
            result = self._measurements(variables)
        else:
            raise AssertionError(name)
        return _Reply({"data": result})

    @staticmethod
    def _measurements(variables):
        hourly = (
            variables["utilityFilters"][0]["electricityFilters"]["readingFrequencyType"] == "HOUR_INTERVAL"
        )
        start = datetime.fromisoformat(variables["startAt"])
        second = bool(variables["after"])
        step = timedelta(hours=1) if hourly else timedelta(days=1)
        edges = []
        for index in range(12 if hourly else 3):
            point = start + step * (index + (12 if second else 0)) if hourly else start
            edges.append(
                {
                    "node": {
                        "startAt": point.isoformat(),
                        "endAt": (point + step).isoformat(),
                        "value": 1 if hourly else 8,
                        "unit": "kwh",
                    }
                }
            )
        return {
            "property": {
                "measurements": {
                    "edges": edges,
                    "totalCount": 24 if hourly else 3,
                    "pageInfo": {"hasNextPage": hourly and not second, "endCursor": "private-cursor"},
                }
            }
        }


def test_probes_follow_current_queries_and_paginate_the_full_window():
    session = _Session()
    client = probe.ProbeClient(session, "private-email", "private-password")
    now = datetime(2025, 11, 4, 23, 30, tzinfo=UTC)
    report = asyncio.run(probe.collect_report(client, exploratory=True, now=now))
    assert probe.print_status(report) == 0
    assert "private-" not in json.dumps(report)
    assert "749130586" not in json.dumps(report)
    assert report["mapping"]["complete_days_count"] == 1
    assert report["mapping"]["hourly_days_count"] == 1
    assert report["mapping"]["last_invoice_amount_present"]
    assert report["mapping"]["eligible_device_types_count"] == 1
    assert report["mapping"]["dispatches_available"] is False
    assert report["operations"]["Bill"]["pdf_url_present"]
    assert report["operations"]["getAccountMeasurementsHourlyConsumption"]["requests"] == 2
    assert report["operations"]["getAccountMeasurementsHourlyConsumption"]["edges_count"] == 24
    (billing,) = [r for r in session.requests if r["operationName"] == "BillingInfo"]
    assert billing["query"] == smoke.queries.BILLING_INFO_QUERY
    assert billing["variables"] == {"accountNumber": "private-account", "ledgerNumber": "private-electricity"}
    readings = [r for r in session.requests if r["operationName"] == "getAccountMeasurements"]
    assert all(r["query"] == smoke.queries.MEASUREMENTS_QUERY for r in readings)
    variables = [r["variables"] for r in readings]
    assert {v["startAt"] for v in variables} == {"2025-09-30T22:00:00.000Z"}
    assert {v["endAt"] for v in variables} == {"2025-11-04T23:00:00.000Z"}
    assert [(v["first"], v["includeCosts"]) for v in variables] == [(105, True), (841, False), (841, False)]


@pytest.mark.parametrize("script", [smoke, web, probe, verify])
@pytest.mark.parametrize("failure", [False, True])
def test_all_cli_paths_are_redacted_offline(script, failure, monkeypatch, capsys):
    failures = (
        {
            "Agreement": {
                "errors": [
                    {
                        "message": "private-message",
                        "extensions": {"errorCode": "private-text", "errorDescription": "private-detail"},
                    }
                ]
            }
        }
        if failure
        else {}
    )
    session = _Session(failures)
    monkeypatch.setattr(
        smoke,
        "load_env",
        lambda _: {
            "OCTOPUS_EMAIL": "private-email",
            "OCTOPUS_PASSWORD": "private-password",
        },
    )
    monkeypatch.setattr(smoke.aiohttp, "ClientSession", lambda: session)
    reports = []
    path = SimpleNamespace(
        write_text=lambda body, **_: reports.append(body), relative_to=lambda _: "test-report.json"
    )
    monkeypatch.setattr(probe, "REPORT_PATH", path)
    assert asyncio.run(script.main()) == int(failure)
    captured = capsys.readouterr()
    output = captured.out + captured.err + "".join(reports)
    assert "private-" not in output
    assert "749130586" not in output
    assert bool(reports) == (script is probe)
    if script is web:
        assert all(r["operationName"] != "obtainKrakenToken" for r in session.requests)
    if script is verify:
        assert "mapping.window_days 35" in output
        assert all(r["operationName"] != "AccountReferrals" for r in session.requests)


def test_rate_limited_probe_stops_before_querying_other_endpoints():
    error = {"errors": [{"message": "private-message", "extensions": {"errorCode": "KT-CT-1199"}}]}
    session = _Session({"Agreement": error})
    client = probe.ProbeClient(session, "private-email", "private-password")
    report = asyncio.run(probe.collect_report(client, exploratory=True))
    assert report["operations"]["Agreement"] == {"status": "failed", "error": "rate_limit"}
    assert [r["operationName"] for r in session.requests] == [
        "obtainKrakenToken",
        "ViewerSupplies",
        "Agreement",
    ]


def test_optional_permissions_do_not_hide_dashboard_results():
    denied = {"errors": [{"message": "Permission denied for private-user"}]}
    session = _Session({"SolarWallet": denied, "KrakenFlex": denied})
    client = probe.ProbeClient(session, "private-email", "private-password")
    now = datetime(2025, 6, 4, 22, 30, tzinfo=UTC)
    report = asyncio.run(probe.collect_report(client, exploratory=False, now=now))
    assert probe.print_status(report) == 0
    assert report["operations"]["KrakenFlex"]["status"] == "unavailable"
    assert report["mapping"]["solar_wallet_available"] is False
    assert report["mapping"]["intelligent_go_available"] is False
    assert report["mapping"]["complete_days_count"] == 1
    assert "private-" not in json.dumps(report)


def test_cli_rejects_and_redacts_accidental_arguments(monkeypatch, capsys):
    monkeypatch.setattr(smoke.sys, "argv", ["smoke_test_api.py", "--password", "private-input"])
    with pytest.raises(SystemExit) as result:
        smoke.cli(smoke.__doc__, smoke.main)
    assert result.value.code == 2
    assert "private-" not in capsys.readouterr().err
