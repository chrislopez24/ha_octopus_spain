"""Customer-visible tariff boundaries, response amounts and data quality."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from custom_components.octopus_spain import binary_sensor, mappers, measurements, pricing, sensor
from custom_components.octopus_spain.model import OctopusData

MULTI = {"period_prices": {"punta": 0.3, "llano": 0.2, "valle": 0.1}}
SUN = {"base_energy_price": 0.2, "sun_club_enabled": True}


@pytest.mark.parametrize(
    ("stamp", "tariff", "price", "change", "next_rate"),
    [
        ("2026-01-05T08:30:00+01:00", MULTI, 0.2, "2026-01-05T10:00:00+01:00", 0.3),
        ("2026-01-06T11:00:00+01:00", MULTI, 0.1, "2026-01-07T08:00:00+01:00", 0.2),
        ("2026-03-28T07:00:00+01:00", MULTI, 0.1, "2026-03-30T08:00:00+02:00", 0.2),
        ("2026-10-25T02:25:00+02:00", MULTI, 0.1, "2026-10-26T08:00:00+01:00", 0.2),
        ("2026-04-04T11:59:59+02:00", SUN, 0.2, "2026-04-04T12:00:00+02:00", 0.11),
        ("2026-04-04T10:00:00Z", SUN, 0.11, "2026-04-04T18:00:00+02:00", 0.2),
        ("2026-04-04T18:00:00+02:00", SUN, 0.2, "2026-04-05T12:00:00+02:00", 0.11),
        ("2026-04-04T13:00:00+02:00", {"base_energy_price": 0}, 0, None, None),
        ("2026-04-04T13:00:00+02:00", {**MULTI, "valid_to": "2026-04-05"}, 0.1, None, None),
        ("2026-04-04T13:00:00+02:00", {**SUN, "valid_to": "2026-04-04"}, None, None, None),
        ("2026-04-04T13:00:00+02:00", {**SUN, "valid_from": "2026-04-05"}, None, None, None),
        ("2026-04-04T13:00:00+02:00", {}, None, None, None),
    ],
)
def test_real_changes_only_within_the_selected_agreement(stamp, tariff, price, change, next_rate):
    instant = datetime.fromisoformat(stamp)
    assert pricing.energy_price(tariff, instant) == price
    at, rate = pricing.next_price_change(tariff, instant)
    assert (at.isoformat() if at else None) == change
    assert rate == next_rate


def test_a_renewal_never_reprices_old_consumption():
    daily = [
        {"start_at": f"2026-05-0{d}", "end_at": f"2026-05-0{d + 1}", "unit": "kwh", "value": 1}
        for d in (1, 2, 3)
    ]
    hourly = [
        {"start_at": f"2026-05-0{d}T12:00", "end_at": f"2026-05-0{d}T13:00", "unit": "kwh", "value": 1}
        for d in (1, 2, 3)
    ]
    result = measurements.measurement_dashboard_data(
        daily,
        hourly,
        **pricing.measurement_prices({**SUN, "valid_from": "2026-05-02", "valid_to": "2026-05-03"}),
    )
    assert result["total_consumption_kwh"] == 3
    assert result["series_by_date"] == {"2026-05-02": 0.11}
    assert result["estimated_last_day_cost_eur"] is None
    assert result["estimated_last_7_days_count"] == 1


def test_agreement_preserves_time_of_day_and_only_prices_whole_days():
    agreement = {"validFrom": "2026-04-02T12:00:00+02:00", "validTo": "2026-04-04T23:59:59+02:00"}
    tariff = mappers.tariff_data({"code": "SUN_CLUB"}, agreement, {}, [0.2], [])
    assert pricing.energy_price(tariff, datetime.fromisoformat("2026-04-02T09:00:00+02:00")) is None
    assert pricing.energy_price(tariff, datetime.fromisoformat("2026-04-04T12:00:00+02:00")) == 0.11
    assert pricing.energy_price(tariff, datetime.fromisoformat("2026-04-05T00:00:00+02:00")) is None
    assert pricing.measurement_prices(tariff)["valid_from"] == "2026-04-03"
    assert pricing.measurement_prices(tariff)["valid_to"] == "2026-04-05"


def test_costs_use_fractional_euro_cents_and_skip_unrelated_charges():
    def stat(kind, amount, currency="EUR"):
        return {"type": kind, "costInclTax": {"estimatedAmount": amount, "costCurrency": currency}}

    standing = stat("STANDING_CHARGE", 3)
    energy = stat("CONSUMPTION_COST", "123.456")
    buckets = [stat("TOU_BUCKET_COST", "23.1"), stat("TOU_BUCKET_COST", "32.2")]
    assert mappers.measurement_cost([standing, *buckets, energy], "costInclTax") == 1.23456
    assert mappers.measurement_cost([standing, *buckets], "costInclTax") == 0.553
    assert mappers.measurement_cost([standing], "costInclTax") is None
    assert mappers.measurement_cost([*buckets, stat("TOU_BUCKET_COST", None)], "costInclTax") is None
    assert mappers.measurement_cost([stat("CONSUMPTION_COST", 3, "GBP")], "costInclTax") is None
    assert mappers.measurement_cost([stat("CONSUMPTION_COST", 0)], "costInclTax") == 0


def test_null_supply_nodes_and_other_ledgers_are_not_selected():
    ledger = {"ledgerType": "SPAIN_ELECTRICITY_LEDGER", "number": "electricity"}
    wallet = {"ledgerType": "SOLAR_WALLET_LEDGER", "number": "solar"}
    prop = {"id": 789, "electricitySupplyPoints": [None, {}, {"activeAgreement": {"id": "new"}}]}
    account = {"number": "number", "ledgers": [None, wallet, ledger], "properties": [None, prop]}
    payload = {"data": {"viewer": {"accounts": [account]}}}
    (selected,) = mappers.account_selections(payload, payload)
    assert (selected.ledger_number, selected.property_id, selected.agreement_id) == (
        "electricity",
        789,
        "new",
    )
    account["ledgers"] = [wallet]
    assert not mappers.account_selections(payload, payload)


def test_date_and_number_validation():
    assert mappers.date_only("2026-09-10T22:00:00Z") == "2026-09-11"
    assert mappers.date_only("2026-02-31") is None
    for value in (True, "infinity", "NaN", "1e1000", {}, []):
        assert mappers.amount_value(value) is None


def test_problem_sensor_and_live_attributes_survive_recorder_filtering():
    data = OctopusData("account", "property", tariff=MULTI, invoices=[{"amount_eur": 99}])
    instance = SimpleNamespace(selection=data, data=data, supply_key="registered", last_update_success=True)
    problem = binary_sensor.OctopusDataProblemSensor(instance)
    assert not problem.is_on
    data.measurements = {"incomplete_hourly_days": 1}
    assert problem.is_on
    data.measurements.clear()
    data.stale_sections = ("invoices",)
    assert problem.is_on
    invoices = sensor.OctopusSensor(instance, next(s for s in sensor.SENSORS if s.key == "invoices"))
    assert invoices.extra_state_attributes["recent_invoices"] == data.invoices
    assert invoices.extra_state_attributes["stale"] is True
    assert {"recent_invoices", "series", "hourly_period_series"} <= invoices._unrecorded_attributes
