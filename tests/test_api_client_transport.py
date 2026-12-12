"""Transport, authentication and privacy regression tests using synthetic replies."""

import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.octopus_spain import api


def _client(session=None):
    return api.OctopusSpainClient(session, "user@example.invalid", "example")


def _error(code, message="Invalid data.", **extra):
    return {"errors": [{"message": message, "extensions": {"errorCode": code, **extra}}]}


def test_validate_login_uses_one_supply_query_and_no_personal_details():
    client = _client()
    account = {
        "number": "account",
        "ledgers": [{"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "number": "ledger"}],
        "properties": [
            {"id": identifier, "electricitySupplyPoints": [{"activeAgreement": {"id": "agreement"}}]}
            for identifier in ("first", "second")
        ],
    }
    client._post = AsyncMock(
        side_effect=[
            {"data": {"obtainKrakenToken": {"token": "new"}}},
            {"data": {"viewer": {"accounts": [account]}}},
        ]
    )
    selections = asyncio.run(client.async_validate_login())
    assert [s.property_id for s in selections] == ["first", "second"]
    login, supplies = client._post.await_args_list
    assert login.kwargs["include_auth"] is False
    assert supplies.kwargs["include_auth"] is True
    query = supplies.args[0]["query"]
    assert "ledgers" in query and "activeAgreement" in query
    assert all(field not in query for field in ("cups", "address", "email", "name", "phone"))


@pytest.mark.parametrize("fail", [False, True])
def test_parallel_operations_share_login_and_limit_requests(fail):
    client = _client()
    logins = active = peak = 0
    ready = asyncio.Event()

    async def post(payload, include_auth):
        nonlocal logins, active, peak
        if not include_auth:
            logins += 1
            await asyncio.sleep(0)
            if fail:
                raise api.OctopusSpainAuthError
            return {"data": {"obtainKrakenToken": {"token": "new"}}}
        active += 1
        peak = max(active, peak)
        if active == 3:
            ready.set()
        await asyncio.wait_for(ready.wait(), timeout=1)
        active -= 1
        return {"data": {"ok": True}}

    async def run():
        return await asyncio.gather(
            *(client.async_graphql("Test", "query", {}) for _ in range(10)),
            return_exceptions=True,
        )

    client._post = post
    results = asyncio.run(run())
    assert logins == 1
    if fail:
        assert peak == 0
        assert all(isinstance(result, api.OctopusSpainAuthError) for result in results)
    else:
        assert peak == 3
        assert all(result["data"]["ok"] for result in results)


def test_late_unauthorized_does_not_invalidate_a_new_session():
    client = _client()
    client._token = "old"
    refreshed = asyncio.Event()
    calls = []

    async def post(payload, include_auth):
        operation = payload["operationName"]
        calls.append(operation)
        if not include_auth:
            refreshed.set()
            return {"data": {"obtainKrakenToken": {"token": "fresh"}}}
        if calls.count(operation) == 1:
            if operation == "Slow":
                await refreshed.wait()
            raise api.OctopusSpainAuthError
        assert client._token == "fresh"
        return {"data": {"ok": True}}

    async def run():
        return await asyncio.gather(
            client.async_graphql("Slow", "query", {}), client.async_graphql("Fast", "query", {})
        )

    client._post = post
    results = asyncio.run(run())
    assert all(result["data"]["ok"] for result in results)
    assert calls.count("obtainKrakenToken") == 1
    assert calls.count("Slow") == calls.count("Fast") == 2


def test_invalid_refresh_token_falls_back_to_password_only_once():
    client = _client()
    client._refresh_token = "expired"
    calls = []

    async def post(payload, include_auth):
        if include_auth:
            return {"data": {"ok": True}}
        token_input = payload["variables"]["input"]
        calls.append(set(token_input))
        if "refreshToken" in token_input:
            return client._handle_graphql_response(payload["operationName"], _error("KT-CT-1134"))
        return {"data": {"obtainKrakenToken": {"token": "new"}}}

    client._post = post
    asyncio.run(client.async_graphql("Test", "query", {}))
    assert calls == [{"refreshToken"}, {"email", "password"}]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("KT-CT-1124", api.OctopusSpainAuthError),
        ("KT-CT-1139", api.OctopusSpainAuthError),
        ("KT-CT-1111", api.OctopusSpainPermissionError),
        ("KT-CT-1199", api.OctopusSpainRateLimitError),
        ("KT-CT-7899", api.OctopusSpainTemporaryError),
        ("UNKNOWN", api.OctopusSpainGraphQLError),
    ],
)
def test_kraken_error_codes_never_expose_response_text(code, expected, caplog):
    caplog.set_level(logging.DEBUG)
    payload = _error(code, "private-value", errorDescription="private-details")
    with pytest.raises(expected) as raised:
        _client()._handle_graphql_response("Test", payload)
    assert "private-" not in caplog.text + str(raised.value)


@pytest.mark.parametrize("payload", [None, [], {"data": None}, {"errors": [None]}, {"errors": "invalid"}])
def test_malformed_graphql_responses_are_typed_errors(payload):
    with pytest.raises(api.OctopusSpainError):
        _client()._handle_graphql_response("Test", payload)


@pytest.mark.parametrize("status", [429, 200])
def test_rate_limit_blocks_queued_queries_until_retry(monkeypatch, status):
    clock = 0
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: clock))
    limited = AsyncMock(status=status, headers={"Retry-After": "120"})
    limited.json.return_value = _error("KT-CT-1199")
    ok = AsyncMock(status=200)
    ok.json.return_value = {"data": {"ok": True}}
    session = SimpleNamespace(post=AsyncMock(side_effect=[limited, ok]))
    client = _client(session)
    client._token = "valid"
    for clock in (0, 119 if status == 429 else 59):
        with pytest.raises(api.OctopusSpainRateLimitError):
            asyncio.run(client.async_graphql("Test", "query", {}))
    assert session.post.await_count == 1
    clock += 1
    assert asyncio.run(client.async_graphql("Test", "query", {}))["data"]["ok"]
    assert session.post.await_args.kwargs["allow_redirects"] is False


def test_response_body_deadline_closes_the_connection(monkeypatch):
    async def read_body(**_kwargs):
        await asyncio.sleep(0)

    response = AsyncMock(status=200)
    response.json = read_body
    client = _client(SimpleNamespace(post=AsyncMock(return_value=response)))
    monkeypatch.setattr(api, "REQUEST_TIMEOUT_SECONDS", 0)
    with pytest.raises(api.OctopusSpainError, match="Cannot connect"):
        asyncio.run(client._post({}, include_auth=False))
    response.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("method", ["async_solar_wallet", "async_intelligent_go"])
def test_disabled_features_do_not_mask_temporary_failures(method):
    client = _client()
    call = getattr(client, method)
    client.async_graphql = AsyncMock(
        side_effect=[
            api.OctopusSpainPermissionError,
            api.OctopusSpainTemporaryError,
            api.OctopusSpainRateLimitError,
        ]
    )
    assert asyncio.run(call("account", "1"))["available"] is False
    with pytest.raises(api.OctopusSpainTemporaryError):
        asyncio.run(call("account", "1"))
    with pytest.raises(api.OctopusSpainRateLimitError):
        asyncio.run(call("account", "1"))
