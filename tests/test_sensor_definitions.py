import json
from pathlib import Path

from custom_components.octopus_spain import binary_sensor, sensor


ROOT = Path(__file__).parents[1]


def test_all_sensor_translation_keys_are_present():
    keys = {description.translation_key for description in sensor.SENSORS}

    for path in (
        "custom_components/octopus_spain/strings.json",
        "custom_components/octopus_spain/translations/es.json",
        "custom_components/octopus_spain/translations/en.json",
    ):
        payload = json.loads((ROOT / path).read_text(encoding="utf-8"))
        assert keys == payload["entity"]["sensor"].keys()


def test_all_binary_sensor_translation_keys_are_present():
    keys = {
        binary_sensor.SUN_CLUB_DESCRIPTION.translation_key,
        binary_sensor.SOLAR_WALLET_DESCRIPTION.translation_key,
        binary_sensor.INTELLIGENT_GO_DEVICE_DESCRIPTION.translation_key,
        binary_sensor.DATA_PROBLEM_DESCRIPTION.translation_key,
    }

    for path in (
        "custom_components/octopus_spain/strings.json",
        "custom_components/octopus_spain/translations/es.json",
        "custom_components/octopus_spain/translations/en.json",
    ):
        payload = json.loads((ROOT / path).read_text(encoding="utf-8"))
        assert keys == payload["entity"]["binary_sensor"].keys()


def test_dashboard_grade_sensor_set_keeps_invoice_opportunistic_and_estimated_costs():
    keys = {description.key for description in sensor.SENSORS}

    assert "last_invoice_amount" in keys
    assert "last_invoice_issued" in keys
    assert "last_complete_day_consumption" in keys
    assert "last_complete_day_estimated_cost" in keys
    assert "week_estimated_cost" in keys
    assert "month_estimated_cost" in keys
    assert "measurement_series" in keys
    assert "solar_wallet_available_credit" in keys
    assert "intelligent_go_device_status" in keys


def test_credit_balance_sensor_exposes_euros():
    descriptions = {description.key: description for description in sensor.SENSORS}

    assert descriptions["credit_balance"].native_unit_of_measurement == "EUR"
    assert descriptions["credit_balance"].suggested_display_precision == 2


def test_dashboard_sensors_use_supported_state_classes():
    descriptions = {description.key: description for description in sensor.SENSORS}
    expected = {
        "current_energy_price",
        "last_complete_day_period_total_consumption",
        "last_complete_day_punta_consumption",
        "last_complete_day_llano_consumption",
        "last_complete_day_valle_consumption",
        "current_month_period_total_consumption",
        "current_month_punta_consumption",
        "current_month_llano_consumption",
        "current_month_valle_consumption",
        "current_month_estimated_cost",
        "average_daily_consumption_7d",
        "average_daily_consumption_31d",
        "average_daily_estimated_cost_7d",
        "average_daily_estimated_cost_31d",
    }

    assert expected <= descriptions.keys()
    prices = {key for key, desc in descriptions.items() if desc.state_class == "measurement"}
    assert prices == {
        "current_energy_price",
        "base_energy_price",
        "power_price_period_1",
        "power_price_period_2",
        "surplus_rate",
    }
    for description in sensor.SENSORS:
        if description.device_class in {"energy", "monetary"}:
            assert description.state_class is None


def test_dashboard_arrays_are_not_recorded_as_event_history():
    assert {
        "series",
        "period_series",
        "hourly_period_series",
        "estimated_cost_series_by_date",
        "recent_credits",
        "recent_invoices",
        "planned_dispatches",
    } <= sensor.OctopusSensor._unrecorded_attributes


def test_sensor_keys_and_unique_ids_remain_distinct():
    assert len({description.key for description in sensor.SENSORS}) == len(sensor.SENSORS)


def test_all_translation_files_cover_the_same_actions_errors_and_states():
    component = ROOT / "custom_components" / "octopus_spain"
    base = json.loads((component / "strings.json").read_text(encoding="utf-8"))
    english = json.loads((component / "translations/en.json").read_text(encoding="utf-8"))
    spanish = json.loads((component / "translations/es.json").read_text(encoding="utf-8"))

    def schema(value):
        if isinstance(value, dict):
            return {key: schema(child) for key, child in value.items()}
        assert isinstance(value, str) and value.strip()
        return str

    assert english == base
    assert schema(english) == schema(spanish)
