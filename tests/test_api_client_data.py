"""Regression tests for the paginated, dashboard and document client paths."""

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from custom_components.octopus_spain import api


START = datetime(2025, 10, 1, tzinfo=api.MADRID)
END = START + timedelta(days=1)


def _client():
    return api.OctopusSpainClient(None, "user@example.invalid", "example")


def _readings(values, *, hourly=False, cursor=None, total=None):
    edges = []
    for index, value in enumerate(values):
        start = START + timedelta(hours=index) if hourly else START
        end = start + timedelta(hours=1) if hourly else END
        edges.append(
            {
                "node": {
                    "startAt": start.isoformat(),
                    "endAt": end.isoformat(),
                    "unit": "kwh",
                    "value": value,
                }
            }
        )
    connection = {
        "edges": edges,
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
        "totalCount": len(edges) if total is None else total,
    }
    return {"data": {"property": {"measurements": connection}}}


def _dashboard(client, previous=None):
    return asyncio.run(
        client.async_measurement_dashboard_data(
            "property", START, END, days=1, base_energy_price=0.1, previous=previous
        )
    )


def test_billing_uses_the_same_ledger_as_the_other_account_sections():
    client = _client()
    ledger = {"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "balance": 234}
    payload = {"data": {"accountBillingInfo": {"ledgers": [ledger]}}}
    client.async_graphql = AsyncMock(return_value=payload)
    assert asyncio.run(client.async_billing_info("account", "chosen")) == payload
    _, query, variables = client.async_graphql.await_args.args
    assert "ledgers(ledgerNumber: $ledgerNumber)" in query
    assert variables == {"accountNumber": "account", "ledgerNumber": "chosen"}
    payload["data"]["accountBillingInfo"]["ledgers"].append(ledger)
    with pytest.raises(api.OctopusSpainGraphQLError):
        asyncio.run(client.async_billing_info("account", "chosen"))


def test_unchanged_daily_checks_skip_hourly_work_without_deduplicating_periods():
    client = _client()
    client.async_graphql = AsyncMock(
        side_effect=[
            _readings([5, 5, 14]),
            _readings([1] * 24, hourly=True),
            _readings([14, 5, 5]),
            _readings([5, 14, 14]),
            _readings([10] + [1] * 23, hourly=True),
        ]
    )
    original = _dashboard(client)
    assert original["last_day_consumption_kwh"] == 24
    assert original["estimated_last_day_cost_eur"] == 2.4
    assert original["hourly_total_count"] == 24
    assert original["hourly_truncated"] is False
    assert _dashboard(client, original) is original
    assert client.async_graphql.await_count == 3
    changed = _dashboard(client, original)
    assert changed["last_day_consumption_kwh"] == 33
    assert changed["estimated_last_day_cost_eur"] == 3.3
    assert original["last_day_consumption_kwh"] == 24
    assert client.async_graphql.await_count == 5


@pytest.mark.parametrize(
    "flag", ["incomplete_hourly_days", "hourly_truncated", "truncated", "stale", "error"]
)
def test_incomplete_dashboard_cannot_be_reused(flag):
    client = _client()
    replies = [_readings([24]), _readings([1] * 24, hourly=True)]
    client.async_graphql = AsyncMock(side_effect=replies * 2)
    previous = _dashboard(client)
    result = _dashboard(client, {**previous, flag: True})
    assert result == previous
    assert client.async_graphql.await_count == 4


@pytest.mark.parametrize(("month", "expected_hours"), [(3, 839), (5, 840), (10, 841)])
def test_dashboard_requests_madrid_days_and_hours_concurrently(month, expected_hours):
    client = _client()
    requests = {}
    both_started = asyncio.Event()

    async def graphql(_operation, _query, variables):
        frequency = variables["utilityFilters"][0]["electricityFilters"]["readingFrequencyType"]
        requests[frequency] = variables
        if len(requests) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)
        return _readings([])

    client.async_graphql = graphql
    start = datetime(2025, month, 1, tzinfo=api.MADRID)
    asyncio.run(
        client.async_measurement_dashboard_data("property", start, start + timedelta(days=35), days=35)
    )
    assert requests["DAY_INTERVAL"]["first"] == 105
    assert requests["DAY_INTERVAL"]["includeCosts"] is True
    assert requests["HOUR_INTERVAL"]["first"] == expected_hours
    assert requests["HOUR_INTERVAL"]["includeCosts"] is False
    assert requests["HOUR_INTERVAL"]["startAt"] == start.astimezone(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z"
    )


def test_hourly_service_preserves_cost_fields_and_fall_clock_change():
    client = _client()
    client.async_graphql = AsyncMock(return_value=_readings([]))
    start = datetime(2025, 10, 26).date()
    asyncio.run(
        client.async_get_measurements_response("property", start, start + timedelta(days=1), "HOUR_INTERVAL")
    )
    variables = client.async_graphql.await_args.args[2]
    assert variables["first"] == 25
    assert variables["includeCosts"] is True


def test_long_hourly_service_does_not_block_the_event_loop(monkeypatch):
    import threading

    client = _client()
    monkeypatch.setattr(api, "MEASUREMENT_PAGE_SIZE", 2)
    thread_ids = []
    summarize = api.measurement_totals

    def observe(*args, **kwargs):
        thread_ids.append(threading.get_ident())
        return summarize(*args, **kwargs)

    monkeypatch.setattr(api, "measurement_totals", observe)
    final = _readings([1, 2, 3], hourly=True)
    final["data"]["property"]["measurements"]["edges"] = final["data"]["property"]["measurements"]["edges"][
        2:
    ]
    client.async_graphql = AsyncMock(
        side_effect=[_readings([1, 2], hourly=True, cursor="page2", total=3), final]
    )
    result = asyncio.run(
        client.async_get_measurements_response("property", START.date(), END.date(), "HOUR_INTERVAL")
    )
    assert result["total_consumption_kwh"] == 6
    assert thread_ids and threading.get_ident() not in thread_ids


def test_dashboard_does_not_hide_auth_failure_behind_other_failed_requests():
    client = _client()
    client.async_graphql = AsyncMock(side_effect=[api.OctopusSpainTemporaryError, api.OctopusSpainAuthError])
    with pytest.raises(api.OctopusSpainAuthError):
        _dashboard(client)
    assert client.async_graphql.await_count == 2


@pytest.mark.parametrize("devices", [[], None])
def test_ordinary_account_without_solar_or_devices_is_a_valid_response(devices):
    client = _client()
    electric = {"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "creditTransferPermissionsData": None}
    client.async_graphql = AsyncMock(
        side_effect=[
            {"data": {"account": {"ledgers": [electric]}}},
            {"data": {"devices": devices, "eligibleDeviceTypes": ["ELECTRIC_VEHICLES"]}},
        ]
    )
    solar = asyncio.run(client.async_solar_wallet("account", "ledger"))
    intelligent = asyncio.run(client.async_intelligent_go("account", "1"))
    assert solar["available"] and not solar["has_solar_wallet"]
    assert intelligent["available"] and not intelligent["registered_device"]["present"]
    assert intelligent["planned_dispatches"] == []
    assert not intelligent["dispatches_available"]
    assert client.async_graphql.await_count == 2


@pytest.mark.parametrize(
    ("dispatches", "expected"),
    [(api.OctopusSpainPermissionError(), False), (None, False), ([], True)],
)
def test_no_planned_dispatches_is_distinct_from_inaccessible_dispatches(dispatches, expected):
    client = _client()
    client.async_graphql = AsyncMock(
        side_effect=[
            {"data": {"devices": [{"id": "device", "deviceType": "EV"}]}},
            dispatches
            if isinstance(dispatches, Exception)
            else {"data": {"flexPlannedDispatches": dispatches}},
        ]
    )
    result = asyncio.run(client.async_intelligent_go("account", "1"))
    assert result["registered_device"]["present"]
    assert result["dispatches_available"] is expected
    assert result["planned_dispatches"] == []


@pytest.mark.parametrize("operation", ["measurements", "credits"])
@pytest.mark.parametrize("failure", ["cycle", "empty"])
def test_pagination_must_make_progress(operation, failure):
    client = _client()
    pages = []
    for cursor in ("one", "two", "one"):
        page = _readings([1] if failure == "cycle" else [], cursor=cursor)
        if operation == "credits":
            ledger = {"transactions": page["data"]["property"]["measurements"]}
            page = {"data": {"account": {"ledgers": [ledger]}}}
        pages.append(page)
    client.async_graphql = AsyncMock(side_effect=pages)
    with pytest.raises(api.OctopusSpainGraphQLError):
        if operation == "measurements":
            asyncio.run(client.async_measurements("property", START, END))
        else:
            asyncio.run(client.async_credits("account", "ledger"))
    assert client.async_graphql.await_count == (3 if failure == "cycle" else 1)


def test_truncated_when_page_bound_or_reported_count_is_inconsistent(monkeypatch):
    client = _client()
    monkeypatch.setattr(api, "MAX_MEASUREMENT_POINTS", 2)
    client.async_graphql = AsyncMock(side_effect=[_readings([1, 2, 3]), _readings([1], total=3)])
    for count in (2, 1):
        result = asyncio.run(client.async_measurements("property", START, END))
        assert result["total_count"] == 3
        assert result["points_count"] == count
        assert result["truncated"] is True


def _invoices(ids, *, url=None, more=True):
    invoices = {
        "edges": [{"node": {"id": identifier, "pdfUrl": url}} for identifier in ids],
        "pageInfo": {"hasNextPage": more},
    }
    return {"data": {"account": {"ledgers": [{"invoices": invoices}]}}}


def test_invoice_cache_handles_short_services_boundaries_and_account_changes():
    client = _client()
    original = client._redact_invoice_payload(_invoices(range(24, 0, -1)), "account", "ledger")
    client._redact_invoice_payload(_invoices([25]), "account", "ledger")
    assert client.has_invoice(original[0]["invoice_id_hash"])
    assert not client.has_invoice(original[-1]["invoice_id_hash"])
    client._redact_invoice_payload(_invoices([26]), "account", "new-ledger")
    assert not client.has_invoice(original[0]["invoice_id_hash"])
    with pytest.raises(api.OctopusSpainError):
        asyncio.run(client.async_get_invoice_document(original[0]["invoice_id_hash"]))


def test_invoice_urls_are_requested_only_on_download_and_signatures_are_preserved():
    client = _client()
    signed = "https://bucket.s3.amazonaws.com/invoice.pdf?test=abc%2Fdef%2Bghi"
    client.async_graphql = AsyncMock(
        side_effect=[
            _invoices(["123", "nonnumeric", None]),
            _invoices(["123"], url=signed),
        ]
    )
    invoices = asyncio.run(client.async_bills("account", "ledger"))
    assert "pdfUrl" not in client.async_graphql.await_args.args[1]
    assert [row["document_available"] for row in invoices] == [True, False, False]
    assert "amazonaws.com" not in str(invoices)
    document = asyncio.run(client.async_get_invoice_document_by_index(0))
    assert "pdfUrl" in client.async_graphql.await_args.args[1]
    assert document.url == signed
    with pytest.raises(api.OctopusSpainError):
        asyncio.run(client.async_get_invoice_document_by_index(1))


@pytest.mark.parametrize(
    ("identifier", "url"),
    [
        (456, "https://bucket.s3.amazonaws.com/invoice.pdf"),
        (123, "http://bucket.s3.amazonaws.com/invoice.pdf"),
        (123, "https://bucket.s3.amazonaws.com.example.invalid/invoice.pdf"),
        (123, "https://otheramazonaws.com/invoice.pdf"),
        (123, "https://user@bucket.s3.amazonaws.com/invoice.pdf"),
        (123, "https://bucket.s3.amazonaws.com:8123/invoice.pdf"),
        (123, "https://127.0.0.1/invoice.pdf"),
        (123, "https://[invalid/invoice.pdf"),
    ],
)
def test_document_must_match_requested_id_and_trusted_host(identifier, url):
    client = _client()
    client.async_graphql = AsyncMock(return_value=_invoices([identifier], url=url))
    client._redact_invoice_payload(_invoices([123]), "account", "ledger")
    with pytest.raises(api.OctopusSpainError) as raised:
        asyncio.run(client.async_get_invoice_document_by_index(0))
    assert url not in str(raised.value)


def test_several_ledgers_are_mapped_by_agreement_and_never_by_order():
    def ledger(number, agreement):
        return {
            "ledgerType": "SPAIN_ELECTRICITY_LEDGER",
            "number": number,
            "agreements": {"edges": [{"node": {"id": agreement}}]},
        }

    def prop(name, agreement):
        return {"id": name, "electricitySupplyPoints": [{"activeAgreement": {"id": agreement}}]}

    account = {
        "number": "account",
        "ledgers": [ledger("two", None), ledger("one", None)],
        "properties": [prop("A", "A1"), prop("B", "B1"), prop("C", "unmatched")],
    }
    client = _client()
    client.async_graphql = AsyncMock(
        side_effect=[
            {"data": {"viewer": {"accounts": [account]}}},
            {"data": {"account": {"ledgers": [ledger("two", "B1"), ledger("one", "A1")]}}},
        ]
    )
    supplies = asyncio.run(client.async_validate_login())
    assert [(s.property_id, s.ledger_number) for s in supplies] == [("A", "one"), ("B", "two")]
    assert client.async_graphql.await_count == 2


def test_page_limit_retries_once_and_uses_the_smaller_size_for_later_requests():
    client = _client()
    requests = []

    async def graphql(operation, query, variables):
        requests.append(variables["first"])
        if variables["first"] > 100:
            client._handle_graphql_response(
                operation, {"errors": [{"message": "The maximum page size is 100"}]}
            )
        return _readings([1])

    client.async_graphql = graphql
    for _ in range(2):
        asyncio.run(client.async_measurements("property", START, END, "HOUR_INTERVAL", 840))
    assert requests == [840, 100, 100]
