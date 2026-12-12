"""Exercise the polling policy with a simulated account and a Madrid clock."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.octopus_spain import api, coordinator, diagnostics
from custom_components.octopus_spain.model import AccountSelection

MADRID = coordinator.MADRID


class Clock(datetime):
    instant = datetime(2026, 1, 5, 6, 1, tzinfo=MADRID)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz)


def setup_polling(monkeypatch):
    monkeypatch.setattr(coordinator, "datetime", Clock)
    monkeypatch.setattr(Clock, "instant", datetime(2026, 1, 5, 6, 1, tzinfo=MADRID))
    selection = AccountSelection(
        "private-number", "123", "ledger", "renewed", "private-hash", "property-hash"
    )
    entry = SimpleNamespace(
        data={
            "account_hash": selection.account_hash,
            "property_hash": selection.property_hash,
            "account_number": selection.account_number,
            "property_id": 123,
            "ledger_number": "ledger",
            "agreement_id": "expired",
        },
        pref_disable_polling=False,
        async_on_unload=Mock(),
    )
    client = SimpleNamespace(
        async_validate_login=AsyncMock(return_value=[selection]),
        async_agreement=AsyncMock(
            return_value={"data": {"agreement": {"product": {"prices": {"variableTerm": [0.2]}}}}}
        ),
        async_billing_info=AsyncMock(
            return_value={
                "data": {
                    "accountBillingInfo": {
                        "ledgers": [
                            {
                                "ledgerType": "SPAIN_ELECTRICITY_LEDGER",
                                "balance": 2345,
                            }
                        ]
                    }
                }
            }
        ),
        async_bills=AsyncMock(return_value=[{"amount_eur": 22.33, "invoice_id_hash": "private-invoice"}]),
        async_credits=AsyncMock(return_value={"count": 1}),
        async_solar_wallet=AsyncMock(return_value={"has_solar_wallet": False}),
        async_intelligent_go=AsyncMock(return_value={"registered_device": {"present": False}}),
        async_measurement_dashboard_data=AsyncMock(
            return_value={"points_count": 35, "secret": "private-data"}
        ),
    )
    hass = SimpleNamespace(loop=asyncio.get_running_loop(), is_stopping=False)
    instance = coordinator.OctopusSpainCoordinator(hass, entry, client)
    entry.runtime_data = SimpleNamespace(coordinator=instance)
    return instance, client, entry


async def poll(instance):
    instance.data = await instance._async_update_data()
    return instance.data


def test_full_checks_renewals_hourly_cache_and_manual_refresh(monkeypatch):
    async def run():
        instance, client, entry = setup_polling(monkeypatch)
        first = await poll(instance)
        assert instance.always_update is False
        assert instance.supply_key == "private-hash"
        assert instance.last_refresh["full"]
        client.async_agreement.assert_awaited_once_with("renewed")
        args, kwargs = client.async_measurement_dashboard_data.await_args
        assert args[1].hour == args[2].hour == 0
        assert args[2] - args[1] == timedelta(days=35)
        assert kwargs["previous"] is None
        assert kwargs["base_energy_price"] == 0.2

        Clock.instant += timedelta(hours=1)
        second = await poll(instance)
        assert first == second
        assert instance.last_refresh["hourly_reused"]
        assert not instance.last_refresh["full"]
        assert client.async_agreement.await_count == client.async_bills.await_count == 1
        assert client.async_solar_wallet.await_count == client.async_intelligent_go.await_count == 1
        assert client.async_measurement_dashboard_data.await_args.kwargs["previous"] is first.measurements

        Clock.instant += timedelta(hours=5)
        await poll(instance)
        assert instance.last_refresh["full"]
        assert client.async_agreement.await_count == 2
        assert client.async_validate_login.await_count == 1
        assert client.async_measurement_dashboard_data.await_args.kwargs["previous"] is None

        Clock.instant += timedelta(hours=12)
        await poll(instance)
        assert client.async_validate_login.await_count == 2
        assert client.async_measurement_dashboard_data.await_args.args[2].date() == Clock.instant.date()
        instance.async_request_refresh = AsyncMock(side_effect=lambda: None)
        await instance.async_request_full_refresh()
        instance.async_request_refresh.assert_awaited_once()
        await poll(instance)
        assert client.async_validate_login.await_count == 3
        assert client.async_agreement.await_count == 4
        report = await diagnostics.async_get_config_entry_diagnostics(None, entry)
        assert report["measurements"]["points_count"] == 35
        assert "private" not in repr(report)
        assert "22.33" not in repr(report)

    asyncio.run(run())


def test_missing_balance_does_not_block_usage_or_reuse_an_old_ledger(monkeypatch):
    async def run():
        instance, client, _ = setup_polling(monkeypatch)
        client.async_billing_info.side_effect = api.OctopusSpainTemporaryError()
        first = await poll(instance)
        assert first.balances["credit_balance"] is None
        assert first.billing["last_invoice_amount"] == 22.33
        assert first.measurements["points_count"] == 35
        assert first.stale_sections == ("billing",)
        client.async_billing_info.side_effect = None
        assert (await poll(instance)).balances["credit_balance"] == 23.45
        client.async_validate_login.return_value = [
            AccountSelection("private-number", "123", "new-ledger", "renewed")
        ]
        instance._force_refresh = True
        for request in (client.async_billing_info, client.async_bills, client.async_credits):
            request.side_effect = api.OctopusSpainTemporaryError()
        rotated = await poll(instance)
        assert rotated.balances["credit_balance"] is None
        assert not rotated.invoices and not rotated.credits
        assert rotated.billing["last_invoice_amount"] is None

    asyncio.run(run())


def test_retry_stale_sections_and_never_switch_supply(monkeypatch):
    async def run():
        instance, client, _ = setup_polling(monkeypatch)
        original = await poll(instance)
        instance._force_refresh = True
        for request in (
            client.async_validate_login,
            client.async_billing_info,
            client.async_agreement,
            client.async_bills,
            client.async_measurement_dashboard_data,
        ):
            request.side_effect = api.OctopusSpainTemporaryError()
        stale = await poll(instance)
        assert stale.stale_sections == ("agreement", "billing", "invoices", "measurements", "supply")
        assert stale.tariff == original.tariff
        assert stale.balances == {"credit_balance": 23.45}
        assert stale.billing["last_invoice_amount"] == 22.33
        assert stale.measurements["stale"] is True
        assert "stale" not in original.measurements
        for request in vars(client).values():
            request.side_effect = None
        current = await poll(instance)
        assert current == original
        assert client.async_validate_login.await_count == 3
        assert client.async_measurement_dashboard_data.await_args.kwargs["previous"] is None

        instance._force_refresh = True
        client.async_validate_login.return_value = [AccountSelection("private-number", "other")]
        with pytest.raises(coordinator.UpdateFailed):
            await poll(instance)
        assert client.async_bills.await_count == 3

    asyncio.run(run())


def test_rejected_login_stops_timer_and_never_reuses_previous_agreement(monkeypatch):
    async def run():
        instance, client, _ = setup_polling(monkeypatch)
        await poll(instance)
        instance._force_refresh = True
        client.async_validate_login.return_value = [
            AccountSelection("private-number", "123", "ledger", "new")
        ]
        client.async_agreement.side_effect = api.OctopusSpainTemporaryError()
        with pytest.raises(coordinator.UpdateFailed):
            await poll(instance)
        unsub = Mock()
        instance._aligned_refresh_active = True
        instance._unsub_aligned_refresh = unsub
        instance._force_refresh = True
        client.async_bills.side_effect = api.OctopusSpainAuthError()
        with pytest.raises(coordinator.ConfigEntryAuthFailed):
            await poll(instance)
        unsub.assert_called_once()
        assert instance._aligned_refresh_active is False

    asyncio.run(run())


def test_time_updates_even_if_polling_disabled_and_stops_cleanly(monkeypatch):
    async def run():
        instance, client, entry = setup_polling(monkeypatch)
        await poll(instance)
        timers = []

        def schedule(*args):
            timers.append(Mock())
            return timers[-1]

        monkeypatch.setattr(coordinator, "async_track_point_in_time", schedule)
        instance.async_contexts = Mock(return_value=("current_energy_price",))
        instance.async_request_refresh = AsyncMock()
        listener = Mock()
        unsubscribe = instance.async_add_clock_listener(listener)
        instance.async_start_aligned_refresh()
        entry.pref_disable_polling = True
        await instance._async_aligned_refresh(datetime(2026, 1, 5, 8, tzinfo=MADRID))
        listener.assert_called_once()
        instance.async_request_refresh.assert_not_called()
        entry.pref_disable_polling = False
        await instance._async_aligned_refresh(datetime(2026, 1, 5, 9, tzinfo=MADRID))
        listener.assert_called_once()
        instance.async_request_refresh.assert_awaited_once()
        unsubscribe()
        instance.async_contexts.return_value = ()
        await instance._async_aligned_refresh(datetime(2026, 1, 5, 10, tzinfo=MADRID))
        listener.assert_called_once()
        instance.async_request_refresh.assert_awaited_once()
        instance.async_stop_aligned_refresh()
        timers[-1].assert_called_once()
        await instance._async_aligned_refresh(datetime(2026, 1, 5, 11, tzinfo=MADRID))
        assert len(timers) == 4

    asyncio.run(run())


def test_active_optional_products_are_checked_on_intermediate_polls(monkeypatch):
    async def run():
        instance, client, _ = setup_polling(monkeypatch)
        client.async_intelligent_go.return_value = {"registered_device": {"present": True}}
        client.async_solar_wallet.return_value = {"has_solar_wallet": True}
        await poll(instance)
        await poll(instance)
        assert client.async_intelligent_go.await_count == client.async_solar_wallet.await_count == 2
        assert client.async_credits.await_count == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    ("instant", "expected"),
    [
        ("2026-03-29T01:58:00+01:00", "2026-03-29T03:00:00+02:00"),
        ("2026-10-25T02:25:00+02:00", "2026-10-25T02:00:00+01:00"),
        ("2026-10-25T02:30:00+01:00", "2026-10-25T03:00:00+01:00"),
    ],
)
def test_hourly_clock_visits_both_real_autumn_hours(instant, expected):
    assert coordinator.next_madrid_hour(datetime.fromisoformat(instant)).isoformat() == expected
