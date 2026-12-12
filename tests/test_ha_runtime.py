"""Integration checks with Home Assistant's actual service registry and HTTP types."""

import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

pytest.importorskip("homeassistant.helpers.http", reason="Requires an installed Home Assistant Core")

import voluptuous as vol  # noqa: E402
from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.core import Context, HomeAssistant  # noqa: E402
from homeassistant.exceptions import ServiceValidationError, Unauthorized  # noqa: E402

from custom_components import octopus_spain  # noqa: E402
from custom_components.octopus_spain import config_flow, frontend, services  # noqa: E402
from custom_components.octopus_spain.model import AccountSelection, InvoiceDocument, OctopusData  # noqa: E402

DOMAIN = "octopus_spain"
INVOICE = "a1234567bcde"
EXAMPLE_DOCUMENT = InvoiceDocument(INVOICE, "https://bucket.s3.amazonaws.com/document?test=private")


def entry(key="primary"):
    client = SimpleNamespace(
        has_invoice=lambda invoice: invoice == INVOICE,
        async_get_invoice_document=AsyncMock(return_value=EXAMPLE_DOCUMENT),
        async_get_invoice_document_by_index=AsyncMock(return_value=EXAMPLE_DOCUMENT),
        async_get_invoices_response=AsyncMock(return_value={"count": 1}),
        async_measurement_dashboard_data=AsyncMock(return_value={"complete_days_count": 1}),
        async_get_measurements_response=AsyncMock(return_value={"frequency": "HOUR_INTERVAL"}),
    )
    coordinator = SimpleNamespace(
        selection=AccountSelection(key, "property", "ledger"),
        supply_key=key,
        data=OctopusData(
            key,
            "supply",
            invoices=[
                {"invoice_id_hash": "0" * 12, "annulled": True},
                {"invoice_id_hash": INVOICE, "label": "January / February"},
            ],
        ),
    )
    return SimpleNamespace(
        entry_id=key,
        state=ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(client=client, coordinator=coordinator),
    )


def test_response_actions_with_home_assistant(tmp_path):
    async def run():
        hass = HomeAssistant(str(tmp_path))
        first = entry()
        records = [first]
        hass.config_entries = SimpleNamespace(async_entries=lambda _: records)
        hass.auth = SimpleNamespace(async_get_user=AsyncMock(return_value=None))
        services.async_register_services(hass)

        async def call(name, data=None, user=None):
            return await hass.services.async_call(
                DOMAIN, name, data or {}, blocking=True, return_response=True, context=Context(user_id=user)
            )

        try:
            assert await call("get_invoices") == {"count": 1}
            client = first.runtime_data.client
            client.async_get_invoices_response.assert_awaited_once_with("primary", "ledger", 12)
            document = await call("get_latest_invoice_document")
            assert document["index"] == 1
            assert document["invoice_id_hash"] == INVOICE
            client.async_get_invoice_document.assert_awaited_once_with(INVOICE)
            assert (await call("get_invoice_document_by_index", {"index": 1}))["index"] == 1
            assert (await call("get_invoice_document", {"invoice_id_hash": INVOICE}))[
                "invoice_id_hash"
            ] == INVOICE
            dates = {"start_date": "2026-03-29", "end_date": "2026-03-30"}
            assert await call("get_measurements", dates) == {
                "frequency": "DAY_INTERVAL",
                "complete_days_count": 1,
            }
            args = client.async_measurement_dashboard_data.await_args.args
            assert args[2].timestamp() - args[1].timestamp() == 23 * 3600
            await call("get_measurements", {**dates, "frequency": "hour_interval"})
            client.async_get_measurements_response.assert_awaited_once_with(
                "property", date(2026, 3, 29), date(2026, 3, 30), "HOUR_INTERVAL"
            )
            with pytest.raises(ServiceValidationError):
                await call("get_measurements", {"start_date": "2026-05-01", "end_date": "2026-05-01"})
            client.async_measurement_dashboard_data.assert_awaited_once()
            with pytest.raises(vol.Invalid):
                await call("get_invoice_document", {"invoice_id_hash": "../document"})
            with pytest.raises(vol.Invalid):
                await call("get_invoices", {"limit": 25})
            with pytest.raises(Unauthorized):
                await call("get_invoices", user="unknown")
            client.async_get_invoices_response.assert_awaited_once()

            records.append(entry("another"))
            with pytest.raises(ServiceValidationError):
                await call("get_invoices")
            with pytest.raises(ServiceValidationError):
                await call("get_invoice_document", {"invoice_id_hash": INVOICE})
            assert (await call("get_invoices", {"config_entry_id": "another"}))["count"] == 1
            records[1].state = ConfigEntryState.NOT_LOADED
            assert (await call("get_invoices"))["count"] == 1
            with pytest.raises(ServiceValidationError):
                await call("get_invoices", {"config_entry_id": "another"})
        finally:
            await hass.async_stop(force=True)

    asyncio.run(run())


def test_authentication_and_bounded_streaming(monkeypatch):
    async def run():
        record = entry()
        runtime = record.runtime_data
        permissions = Mock()
        permissions.check_entity.return_value = False
        user = SimpleNamespace(is_admin=False, permissions=permissions)
        hass = SimpleNamespace(config_entries=SimpleNamespace(async_entries=lambda _: [record]))
        registry = Mock()
        registry.async_get_entity_id.return_value = "sensor.custom_invoices"
        monkeypatch.setattr(services.er, "async_get", lambda _: registry)
        document = b"%PDF-1.6\n" + b"example" * 20480
        reply = {"body": document}
        calls = []

        async def upstream(request):
            calls.append(request.path)
            if reply.get("chunked"):
                response = web.StreamResponse()
                await response.prepare(request)
                await response.write(reply["body"])
                await response.write_eof()
                return response
            return web.Response(body=reply["body"], status=reply.get("status", 200))

        source = web.Application()
        source.router.add_get("/mock", upstream)
        async with TestClient(TestServer(source)) as transport:
            runtime.client.session = transport.session
            runtime.client.async_get_invoice_document.return_value = InvoiceDocument(
                INVOICE, str(transport.make_url("/mock?test=private"))
            )
            app = web.Application()
            app[frontend.KEY_HASS] = hass
            view = frontend.OctopusSpainInvoiceDownloadView()
            assert view.requires_auth

            async def endpoint(request):
                request[frontend.KEY_HASS_USER] = user
                return await view.get(request, request.match_info["invoice_id_hash"])

            app.router.add_get(view.url, endpoint)
            async with TestClient(TestServer(app)) as browser:
                path = view.url.format(invoice_id_hash=INVOICE)
                assert (await browser.get(view.url.format(invoice_id_hash="0" * 12))).status == 404
                assert (await browser.get(view.url.format(invoice_id_hash="broken"))).status == 404
                assert (await browser.get(path)).status == 403
                permissions.check_entity.assert_called_once_with("sensor.custom_invoices", "read")
                assert not calls
                runtime.client.async_get_invoice_document.assert_not_awaited()
                permissions.check_entity.return_value = True
                for chunked in (False, True):
                    reply["chunked"] = chunked
                    async with browser.get(path) as output:
                        assert output.status == 200
                        assert output.headers["Cache-Control"] == "private, no-store"
                        assert output.headers["Content-Type"] == "application/pdf"
                        assert "January_February.pdf" in output.headers["Content-Disposition"]
                        assert await output.read() == document

                monkeypatch.setattr(frontend, "MAX_PDF_BYTES", 100)
                for chunked in (True, False):
                    reply["chunked"] = chunked
                    assert (await browser.get(path)).status == 502
                for bad in (b"text/html", b"tiny"):
                    reply["body"] = bad
                    async with browser.get(path) as output:
                        assert output.status == 502
                        assert "private" not in await output.text()
                reply.update(body=b"%PDF-1.6", status=302)
                assert (await browser.get(path)).status == 502

    asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)


def test_legacy_properties_keep_their_registry_owner(monkeypatch):
    first = entry("a")
    second = entry("b")
    first.data = {"account_hash": "account", "property_hash": "one"}
    second.data = {"account_hash": "account", "property_hash": "two"}
    records = [first, second]
    registry = Mock()
    registry.async_get_entity_id.return_value = "sensor.preexisting"
    registry.async_get.return_value.config_entry_id = second.entry_id
    monkeypatch.setattr(octopus_spain.er, "async_get", lambda _: registry)
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_entries=lambda _: records,
            async_update_entry=lambda item, data: setattr(item, "data", data),
        )
    )
    octopus_spain._resolve_legacy_supply(hass, second)
    octopus_spain._resolve_legacy_supply(hass, first)
    assert "supply_key" not in second.data
    assert first.data["supply_key"] == "account_one"
    registry.async_get_entity_id.assert_called_with("sensor", DOMAIN, "octopus_spain_account_tariff_name")


def test_reauth_handles_old_account_entry_and_rejects_another_property(monkeypatch):
    async def run():
        flow = config_flow.OctopusSpainConfigFlow()
        flow.hass = SimpleNamespace()
        flow.async_set_unique_id = AsyncMock()
        flow._abort_if_unique_id_mismatch = Mock()
        flow.async_update_reload_and_abort = Mock(return_value={"type": "abort"})
        flow.async_abort = Mock(side_effect=lambda **kwargs: kwargs)
        account = {"account_hash": "account", "property_hash": "original", "email": "user@example.invalid"}
        credentials = {"email": account["email"], "password": "do-not-echo"}
        record = SimpleNamespace(unique_id="account", data=account)
        candidates = [{**account, **credentials, "property_hash": "other"}]
        monkeypatch.setattr(config_flow, "_validate_input", AsyncMock(return_value=candidates))
        assert await flow._async_credentials("reauth_confirm", credentials, record) == {
            "reason": "wrong_account"
        }
        flow.async_update_reload_and_abort.assert_not_called()
        candidates.append({**account, **credentials})
        await flow._async_credentials("reauth_confirm", credentials, record)
        flow.async_set_unique_id.assert_awaited_once_with("account")
        flow.async_update_reload_and_abort.assert_called_once_with(record, data_updates=candidates[1])
        with pytest.raises(vol.Invalid):
            config_flow._schema(credentials)({"email": account["email"]})

    asyncio.run(run())
