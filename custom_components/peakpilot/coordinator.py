"""Every 30 seconds: read the battery, swap the reading for the plan with PeakPilot, run the plan."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from . import core
from .const import (CONF_BATTERY_POSITIVE, CONF_BATTERY_POWER, CONF_GRID_POSITIVE, CONF_GRID_POWER, CONF_LOAD_POWER,
                    CONF_PROFILE, CONF_PV_POWER, CONF_SERVER, CONF_SOC, CONF_TOKEN, DOMAIN)

_LOGGER = logging.getLogger(__name__)
UK = ZoneInfo("Europe/London")


class TokenRefused(Exception):
    """PeakPilot didn't accept the token."""


async def exchange(hass: HomeAssistant, server: str, token: str, report: dict) -> dict:
    """Send a report to PeakPilot and get the plan back."""
    session = async_get_clientsession(hass)
    async with session.post(server.rstrip("/") + core.API_PATH, json=report, timeout=aiohttp.ClientTimeout(total=20),
                            headers={"X-Token": token, "User-Agent": f"peakpilot-home-assistant/{core.VERSION}"}) as r:
        if r.status in (401, 403):
            raise TokenRefused
        r.raise_for_status()
        return await r.json(content_type=None) or {}


class PeakPilotCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=core.EVERY_S), config_entry=entry)
        self.entry = entry
        self.cfg = {**entry.data, **entry.options}
        self.ctl = core.Controller(self.cfg[CONF_PROFILE], self.cfg)
        self.enabled = True
        self._store: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        self.ctl.state = saved.get("ctl") or {}
        self.enabled = saved.get("enabled", True)

    async def _save(self) -> None:
        await self._store.async_save({"ctl": self.ctl.state, "enabled": self.enabled})

    # --- reading Home Assistant ---
    def _state(self, key: str):
        ent = self.cfg.get(key)
        return self.hass.states.get(ent) if ent else None

    def _kw(self, key: str) -> float | None:
        s = self._state(key)
        return None if s is None else core.to_kw(s.state, s.attributes.get("unit_of_measurement"))

    def _options(self, entity_id: str) -> list[str]:
        s = self.hass.states.get(entity_id)
        return list(s.attributes.get("options") or []) if s else []

    def _current(self, entity_id: str) -> str | None:
        s = self.hass.states.get(entity_id)
        return s.state if s else None

    def read(self) -> tuple[dict | None, str | None]:
        soc_state = self._state(CONF_SOC)
        soc = core.percent(soc_state.state) if soc_state else None
        if soc is None:
            return None, f"can't read the battery level ({self.cfg.get(CONF_SOC)})"
        return core.reading(soc, self._kw(CONF_BATTERY_POWER), self.cfg.get(CONF_BATTERY_POSITIVE, "charging"),
                            self._kw(CONF_GRID_POWER), self.cfg.get(CONF_GRID_POSITIVE, "export"),
                            self._kw(CONF_PV_POWER), self._kw(CONF_LOAD_POWER),
                            datetime.now(timezone.utc).isoformat(timespec="seconds")), None

    # --- carrying out the plan ---
    async def _run(self, calls) -> str | None:
        for domain, service, data in calls:
            if not self.hass.services.has_service(domain, service):
                return f"Home Assistant has no {domain}.{service} (is the battery's own integration set up?)"
            try:
                await self.hass.services.async_call(domain, service, dict(data), blocking=True)
            except Exception as e:  # noqa: BLE001 (report anything the battery's integration raises)
                return f"{domain}.{service} failed: {e}"
        return None

    async def _act(self, now: float, soc) -> str | None:
        try:
            calls = self.ctl.step(now, datetime.now(UK).time(), soc, self.enabled, self._options, self._current)
        except core.ControlError as e:
            return str(e)
        if calls:
            _LOGGER.debug("PeakPilot: %s", calls)
        err = await self._run(calls)
        if err:
            self.ctl.mark_failed()
        return err

    async def async_release(self) -> None:
        """Give the battery back to its own settings (control switched off, add-on removed)."""
        async with self._lock:
            calls = self.ctl.step(time.time(), datetime.now(UK).time(), None, False, self._options, self._current)
            err = await self._run(calls)
            if err:
                _LOGGER.warning("PeakPilot couldn't hand the battery back: %s", err)
            await self._save()

    async def async_set_enabled(self, on: bool) -> None:
        self.enabled = on
        await self._save()
        await self.async_request_refresh()

    async def _async_update_data(self) -> dict:
        async with self._lock:
            now = time.time()
            reading, read_error = self.read()
            status = {"version": core.VERSION, "profile": self.cfg[CONF_PROFILE], "control": self.enabled,
                      "mode": self.ctl.status(), "error": read_error or self.ctl.state.get("error")}
            contact_error = None
            try:
                reply = await exchange(self.hass, self.cfg.get(CONF_SERVER) or core.DEFAULT_SERVER, self.cfg[CONF_TOKEN],
                                       {"live": reading, "status": status, "plan": self.ctl.state.get("plan")})
                if isinstance(reply.get("plan"), dict):
                    self.ctl.new_plan(reply["plan"], now)
                    self.ctl.state["contact"] = now
            except TokenRefused as e:
                self.enabled = False
                calls = self.ctl.step(now, datetime.now(UK).time(), None, False, self._options, self._current)
                await self._run(calls)
                await self._save()
                raise ConfigEntryAuthFailed("PeakPilot didn't accept the token") from e
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                contact_error = f"couldn't reach PeakPilot: {e}"
                _LOGGER.info("PeakPilot: %s (running the saved plan)", contact_error)
            act_error = await self._act(now, (reading or {}).get("soc"))
            self.ctl.state["error"] = act_error
            await self._save()
            contact = self.ctl.state.get("contact")
            return {"status": self.ctl.status(), "soc": (reading or {}).get("soc"), "enabled": self.enabled,
                    "error": act_error or read_error or contact_error,
                    "last_contact": datetime.fromtimestamp(contact, timezone.utc) if contact else None,
                    "plan": self.ctl.usable_plan(now)}
