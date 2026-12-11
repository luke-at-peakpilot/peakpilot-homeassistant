"""Setting up PeakPilot: the token from the PeakPilot Account page, the battery type, then which of the
battery integration's sensors and controls to use (filled in for you where they can be found)."""
from __future__ import annotations

import re
from typing import Any

import aiohttp
import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import selector

from . import core
from .const import (CONF_BATTERY_POSITIVE, CONF_BATTERY_POWER, CONF_CHARGE_FROM_GRID, CONF_DEVICE_ID, CONF_GRID_POSITIVE,
                    CONF_GRID_POWER, CONF_LOAD_POWER, CONF_MAX_CHARGE_W, CONF_MAX_DISCHARGE_W, CONF_PROFILE,
                    CONF_PV_POWER, CONF_SERVER, CONF_SOC, CONF_TOKEN, DOMAIN, GUESSES, HUAWEI, PROFILES, SIGNS,
                    SOLAREDGE)
from .coordinator import TokenRefused, exchange


def _entity(domain: str) -> selector.EntitySelector:
    return selector.EntitySelector(selector.EntitySelectorConfig(domain=domain))


def _choice(*options: str, key: str) -> selector.SelectSelector:
    return selector.SelectSelector(selector.SelectSelectorConfig(options=list(options), translation_key=key))


def _watts() -> selector.NumberSelector:
    return selector.NumberSelector(selector.NumberSelectorConfig(min=500, max=30000, step=100, unit_of_measurement="W",
                                                                 mode=selector.NumberSelectorMode.BOX))


READINGS = {
    vol.Required(CONF_SOC): _entity("sensor"),
    vol.Required(CONF_BATTERY_POWER): _entity("sensor"),
    vol.Required(CONF_BATTERY_POSITIVE): _choice("charging", "discharging", key="battery_positive"),
    vol.Required(CONF_GRID_POWER): _entity("sensor"),
    vol.Required(CONF_GRID_POSITIVE): _choice("import", "export", key="grid_positive"),
    vol.Optional(CONF_PV_POWER): _entity("sensor"),
    vol.Optional(CONF_LOAD_POWER): _entity("sensor"),
}

STEP_SCHEMAS = {
    SOLAREDGE: vol.Schema({
        **READINGS,
        vol.Required("control_mode"): _entity("select"),
        vol.Required("command_mode"): _entity("select"),
        vol.Optional("default_mode"): _entity("select"),
        vol.Optional("ac_charge_policy"): _entity("select"),
        vol.Optional("charge_limit"): _entity("number"),
        vol.Optional("discharge_limit"): _entity("number"),
        vol.Optional("command_timeout"): _entity("number"),
    }),
    HUAWEI: vol.Schema({
        **READINGS,
        vol.Required(CONF_DEVICE_ID): selector.DeviceSelector(selector.DeviceSelectorConfig(integration="huawei_solar")),
        vol.Optional(CONF_CHARGE_FROM_GRID): _entity("switch"),
    }),
}


def guess(entity_ids: list[str], must: list[str], mustnt: list[str]) -> str | None:
    """The first entity whose ID matches every pattern in `must` and none in `mustnt`."""
    for eid in sorted(entity_ids):
        if all(re.search(p, eid) for p in must) and not any(re.search(p, eid) for p in mustnt):
            return eid
    return None


def check_controls(profile: str, data: dict, options) -> dict[str, str]:
    """Errors for controls that can't do what PeakPilot needs (e.g. a select with no "remote" option)."""
    errors = {}
    if profile == SOLAREDGE:
        need = {"control_mode": ["remote", core.SELF_USE], "command_mode": [core.SELF_USE, core.CHARGE, core.HOLD, core.EXPORT],
                "default_mode": [core.SELF_USE], "ac_charge_policy": ["always"]}
        for key, rules in need.items():
            ent = data.get(key)
            if ent and any(core.pick_option(options(ent), r) is None for r in rules):
                errors[key] = "wrong_select"
    return errors


class PeakPilotConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    async def _check_token(self, server: str, token: str) -> str | None:
        try:
            await exchange(self.hass, server, token, {"live": None, "status": {"version": core.VERSION, "mode": "setting up"}})
        except TokenRefused:
            return "invalid_auth"
        except (aiohttp.ClientError, TimeoutError, ValueError):
            return "cannot_connect"
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)  # one PeakPilot battery per Home Assistant
        self._abort_if_unique_id_configured()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_TOKEN] = user_input[CONF_TOKEN].strip()
            server = user_input.get(CONF_SERVER) or core.DEFAULT_SERVER
            err = await self._check_token(server, user_input[CONF_TOKEN])
            if err:
                errors["base"] = err
            else:
                self._data = {**user_input, CONF_SERVER: server}
                return await self.async_step_battery()
        schema = {
            vol.Required(CONF_TOKEN): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
            vol.Required(CONF_PROFILE, default=SOLAREDGE): _choice(*PROFILES, key="profile"),
            vol.Required(CONF_MAX_CHARGE_W, default=5000): _watts(),
            vol.Required(CONF_MAX_DISCHARGE_W, default=5000): _watts(),
        }
        if self.show_advanced_options:
            schema[vol.Optional(CONF_SERVER, default=core.DEFAULT_SERVER)] = str
        return self.async_show_form(step_id="user", data_schema=vol.Schema(schema), errors=errors)

    def _options(self, entity_id: str) -> list[str]:
        s = self.hass.states.get(entity_id)
        return list(s.attributes.get("options") or []) if s else []

    async def async_step_battery(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        profile = self._data[CONF_PROFILE]
        schema = STEP_SCHEMAS[profile]
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = check_controls(profile, user_input, self._options)
            if not errors:
                return self.async_create_entry(title=f"PeakPilot ({PROFILES[profile].split(' (')[0]})",
                                               data={**self._data, **user_input})
            suggested = user_input
        else:
            suggested = dict(SIGNS[profile])
            for key, (domain, must, mustnt) in GUESSES[profile].items():
                found = guess(self.hass.states.async_entity_ids(domain), must, mustnt)
                if found:
                    suggested[key] = found
        return self.async_show_form(step_id="battery", data_schema=self.add_suggested_values_to_schema(schema, suggested),
                                    errors=errors, description_placeholders={"battery": PROFILES[profile]})

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            token = user_input[CONF_TOKEN].strip()
            err = await self._check_token(entry.data.get(CONF_SERVER) or core.DEFAULT_SERVER, token)
            if err:
                errors["base"] = err
            else:
                return self.async_update_reload_and_abort(entry, data_updates={CONF_TOKEN: token})
        return self.async_show_form(step_id="reauth_confirm", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_TOKEN): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD))}))
