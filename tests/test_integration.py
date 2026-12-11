"""The PeakPilot integration inside a real (test) Home Assistant: setup screens, the 30-second round
against a simulated PeakPilot, and the service calls it makes for SolarEdge and Huawei batteries."""
from __future__ import annotations

from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.peakpilot import core
from custom_components.peakpilot.const import DOMAIN

URL = core.DEFAULT_SERVER + core.API_PATH
PLAN = {"discharge": [{"start_time": "16:00", "end_time": "19:00", "enabled": True}], "dis_power": 100, "dis_stop": 20,
        "charge": [{"start_time": "23:30", "end_time": "05:30", "enabled": True}], "chg_power": 100, "chg_stop": 90,
        "from_grid": True}
SE_CONTROL = ["Disabled", "Maximize Self Consumption", "Time of Use", "Backup Only", "Remote Control"]
SE_COMMAND = ["Off", "Charge from Clipped Solar Power", "Charge from Solar Power", "Charge from Solar Power and Grid",
              "Maximize Export", "Discharge to Minimize Import", "Maximize Self Consumption"]
SE_AC = ["Disabled", "Always Allowed", "Fixed Energy Limit", "Percent of Production"]


def at(h, m=0):
    """Pretend it's this UK time."""
    return patch("custom_components.peakpilot.coordinator.datetime",
                 wraps=datetime, now=lambda tz=None: datetime(2026, 12, 11, h, m, tzinfo=ZoneInfo("Europe/London")))


def solaredge_states(hass):
    hass.states.async_set("sensor.solaredge_se5000h_battery1_state_of_energy", "80", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.solaredge_se5000h_battery1_dc_power", "-1500", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.solaredge_se5000h_m1_ac_power", "0.4", {"unit_of_measurement": "kW"})
    hass.states.async_set("sensor.solaredge_se5000h_dc_power", "3000", {"unit_of_measurement": "W"})
    hass.states.async_set("select.solaredge_se5000h_storage_control_mode", "Maximize Self Consumption", {"options": SE_CONTROL})
    hass.states.async_set("select.solaredge_se5000h_storage_command_mode", "Off", {"options": SE_COMMAND})
    hass.states.async_set("select.solaredge_se5000h_storage_default_mode", "Off", {"options": SE_COMMAND})
    hass.states.async_set("select.solaredge_se5000h_storage_ac_charge_policy", "Disabled", {"options": SE_AC})
    hass.states.async_set("number.solaredge_se5000h_storage_charge_limit", "5000", {})
    hass.states.async_set("number.solaredge_se5000h_storage_discharge_limit", "5000", {})


def record(hass, domain, service):
    got = []

    async def handler(call: ServiceCall):
        got.append((domain, service, dict(call.data)))
        if domain == "select":
            hass.states.async_set(call.data["entity_id"], call.data["option"],
                                  hass.states.get(call.data["entity_id"]).attributes)
    hass.services.async_register(domain, service, handler)
    return got


async def test_setup_screens_find_the_solaredge_controls(hass: HomeAssistant, aioclient_mock):
    solaredge_states(hass)
    aioclient_mock.post(URL, status=401)
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM and r["step_id"] == "user"
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"token": "bad", "profile": "solaredge",
                                                                      "max_charge_w": 5000, "max_discharge_w": 5000})
    assert r["errors"] == {"base": "invalid_auth"}
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, json={"ok": True, "plan": {}})
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"token": " good ", "profile": "solaredge",
                                                                      "max_charge_w": 5000, "max_discharge_w": 5000})
    assert r["step_id"] == "battery"
    # the boxes are filled in from what's in Home Assistant
    sugg = {str(k): k.description["suggested_value"] for k in r["data_schema"].schema if k.description}
    assert sugg["soc_entity"] == "sensor.solaredge_se5000h_battery1_state_of_energy"
    assert sugg["battery_power_entity"] == "sensor.solaredge_se5000h_battery1_dc_power"
    assert sugg["grid_power_entity"] == "sensor.solaredge_se5000h_m1_ac_power"
    assert sugg["pv_power_entity"] == "sensor.solaredge_se5000h_dc_power"
    assert sugg["control_mode"] == "select.solaredge_se5000h_storage_control_mode"
    assert sugg["charge_limit"] == "number.solaredge_se5000h_storage_charge_limit"
    assert sugg["discharge_limit"] == "number.solaredge_se5000h_storage_discharge_limit"
    assert sugg["battery_positive"] == "discharging"
    data = {k: v for k, v in sugg.items() if v}
    # a wrong select is caught
    r2 = await hass.config_entries.flow.async_configure(r["flow_id"], {**data, "control_mode": "select.solaredge_se5000h_storage_command_mode"})
    assert r2["errors"] == {"control_mode": "wrong_select"}
    with patch("custom_components.peakpilot.async_setup_entry", return_value=True):
        r3 = await hass.config_entries.flow.async_configure(r["flow_id"], data)
    assert r3["type"] is FlowResultType.CREATE_ENTRY and r3["data"]["token"] == "good"
    assert r3["data"]["command_mode"] == "select.solaredge_se5000h_storage_command_mode"


SE_ENTRY = {"token": "good", "server": core.DEFAULT_SERVER, "profile": "solaredge", "max_charge_w": 5000,
            "max_discharge_w": 5000, "soc_entity": "sensor.solaredge_se5000h_battery1_state_of_energy",
            "battery_power_entity": "sensor.solaredge_se5000h_battery1_dc_power", "battery_positive": "discharging",
            "grid_power_entity": "sensor.solaredge_se5000h_m1_ac_power", "grid_positive": "export",
            "pv_power_entity": "sensor.solaredge_se5000h_dc_power",
            "control_mode": "select.solaredge_se5000h_storage_control_mode",
            "command_mode": "select.solaredge_se5000h_storage_command_mode",
            "default_mode": "select.solaredge_se5000h_storage_default_mode",
            "ac_charge_policy": "select.solaredge_se5000h_storage_ac_charge_policy",
            "charge_limit": "number.solaredge_se5000h_storage_charge_limit",
            "discharge_limit": "number.solaredge_se5000h_storage_discharge_limit"}


async def test_solaredge_round_reports_and_runs_the_plan(hass: HomeAssistant, aioclient_mock):
    solaredge_states(hass)
    selects = record(hass, "select", "select_option")
    numbers = record(hass, "number", "set_value")
    aioclient_mock.post(URL, json={"ok": True, "plan": PLAN, "every": 30})
    entry = MockConfigEntry(domain=DOMAIN, data=SE_ENTRY, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with at(17):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    # the report PeakPilot got
    _, _, sent, headers = aioclient_mock.mock_calls[-1]
    assert headers["X-Token"] == "good"
    live = sent["live"]
    assert live["soc"] == 80 and live["battery_charge"] == 1.5 and live["grid_export"] == 0.4 and live["pv"] == 3.0
    # it took control and is exporting
    assert hass.states.get("select.solaredge_se5000h_storage_control_mode").state == "Remote Control"
    assert hass.states.get("select.solaredge_se5000h_storage_command_mode").state == "Maximize Export"
    assert hass.states.get("select.solaredge_se5000h_storage_ac_charge_policy").state == "Always Allowed"
    assert ("number", "set_value", {"entity_id": "number.solaredge_se5000h_storage_discharge_limit", "value": 5000}) in numbers
    assert hass.states.get("sensor.peakpilot_battery_plan").state == "exporting"
    n = len(selects)
    # the next round changes nothing, so writes nothing
    coord = hass.data[DOMAIN][entry.entry_id]
    with at(17, 1):
        await coord.async_refresh()
    assert len(selects) == n
    # switched off: the battery gets its own settings back
    await hass.services.async_call("switch", "turn_off", {"entity_id": "switch.peakpilot_let_peakpilot_run_the_battery"},
                                   blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("select.solaredge_se5000h_storage_control_mode").state == "Maximize Self Consumption"
    assert hass.states.get("select.solaredge_se5000h_storage_ac_charge_policy").state == "Disabled"
    assert hass.states.get("sensor.peakpilot_battery_plan").state == "paused"


async def test_peakpilot_unreachable_keeps_running_the_saved_plan(hass: HomeAssistant, aioclient_mock):
    solaredge_states(hass)
    record(hass, "select", "select_option")
    record(hass, "number", "set_value")
    aioclient_mock.post(URL, json={"ok": True, "plan": PLAN})
    entry = MockConfigEntry(domain=DOMAIN, data=SE_ENTRY, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with at(12):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("sensor.peakpilot_battery_plan").state == "self-use"
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, exc=TimeoutError())
    coord = hass.data[DOMAIN][entry.entry_id]
    with at(0, 30):
        await coord.async_refresh()
    assert hass.states.get("select.solaredge_se5000h_storage_command_mode").state == "Charge from Solar Power and Grid"
    assert "couldn't reach PeakPilot" in coord.data["error"]


async def test_unloading_hands_the_battery_back(hass: HomeAssistant, aioclient_mock):
    solaredge_states(hass)
    record(hass, "select", "select_option")
    record(hass, "number", "set_value")
    aioclient_mock.post(URL, json={"ok": True, "plan": PLAN})
    entry = MockConfigEntry(domain=DOMAIN, data=SE_ENTRY, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with at(17):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert hass.states.get("select.solaredge_se5000h_storage_control_mode").state == "Remote Control"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert hass.states.get("select.solaredge_se5000h_storage_control_mode").state == "Maximize Self Consumption"


async def test_a_refused_token_hands_the_battery_back_and_asks_for_a_new_one(hass: HomeAssistant, aioclient_mock):
    solaredge_states(hass)
    record(hass, "select", "select_option")
    record(hass, "number", "set_value")
    aioclient_mock.post(URL, json={"ok": True, "plan": PLAN})
    entry = MockConfigEntry(domain=DOMAIN, data=SE_ENTRY, unique_id=DOMAIN)
    entry.add_to_hass(hass)
    with at(17):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    aioclient_mock.clear_requests()
    aioclient_mock.post(URL, status=401)
    with at(17, 1):
        await hass.data[DOMAIN][entry.entry_id].async_refresh()
        await hass.async_block_till_done()
    assert hass.states.get("select.solaredge_se5000h_storage_control_mode").state == "Maximize Self Consumption"
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == "reauth" for f in flows)


async def test_huawei_round(hass: HomeAssistant, aioclient_mock):
    hass.states.async_set("sensor.battery_state_of_capacity", "40", {"unit_of_measurement": "%"})
    hass.states.async_set("sensor.battery_charge_discharge_power", "0", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.power_meter_active_power", "-800", {"unit_of_measurement": "W"})
    hass.states.async_set("switch.battery_charge_from_grid", "off")
    charges = record(hass, "huawei_solar", "forcible_charge")
    record(hass, "huawei_solar", "stop_forcible_charge")
    switches = record(hass, "switch", "turn_on")
    record(hass, "switch", "turn_off")
    aioclient_mock.post(URL, json={"ok": True, "plan": PLAN})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data={
        "token": "good", "server": core.DEFAULT_SERVER, "profile": "huawei", "max_charge_w": 5000, "max_discharge_w": 5000,
        "soc_entity": "sensor.battery_state_of_capacity", "battery_power_entity": "sensor.battery_charge_discharge_power",
        "battery_positive": "charging", "grid_power_entity": "sensor.power_meter_active_power", "grid_positive": "export",
        "device_id": "dev1", "charge_from_grid": "switch.battery_charge_from_grid"})
    entry.add_to_hass(hass)
    with at(1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert switches == [("switch", "turn_on", {"entity_id": ["switch.battery_charge_from_grid"]})] or \
        switches == [("switch", "turn_on", {"entity_id": "switch.battery_charge_from_grid"})]
    assert charges == [("huawei_solar", "forcible_charge", {"device_id": "dev1", "duration": 60, "power": "5000"})]
    _, _, sent, _ = aioclient_mock.mock_calls[-1]
    assert sent["live"]["grid_import"] == 0.8 and sent["status"]["profile"] == "huawei"
    assert hass.states.get("sensor.peakpilot_battery_plan").state == "charging from the grid"


async def test_missing_battery_integration_is_reported(hass: HomeAssistant, aioclient_mock):
    hass.states.async_set("sensor.battery_state_of_capacity", "40", {"unit_of_measurement": "%"})
    aioclient_mock.post(URL, json={"ok": True, "plan": PLAN})
    entry = MockConfigEntry(domain=DOMAIN, unique_id=DOMAIN, data={
        "token": "good", "server": core.DEFAULT_SERVER, "profile": "huawei", "soc_entity": "sensor.battery_state_of_capacity",
        "battery_power_entity": "sensor.x", "battery_positive": "charging", "grid_power_entity": "sensor.y",
        "grid_positive": "export", "device_id": "dev1"})
    entry.add_to_hass(hass)
    with at(1):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coord = hass.data[DOMAIN][entry.entry_id]
    assert "huawei_solar.forcible_charge" in coord.data["error"]
    assert hass.states.get("sensor.peakpilot_battery_plan").attributes["problem"]
