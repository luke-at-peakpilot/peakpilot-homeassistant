"""A switch to pause PeakPilot: off hands the battery back to its own settings."""
from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import PeakPilotCoordinator
from .sensor import device_info


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    add([PeakPilotControl(hass.data[DOMAIN][entry.entry_id], entry)])


class PeakPilotControl(CoordinatorEntity[PeakPilotCoordinator], SwitchEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "control"
    _attr_icon = "mdi:auto-mode"

    def __init__(self, c: PeakPilotCoordinator, entry: ConfigEntry) -> None:
        super().__init__(c)
        self._attr_unique_id = f"{entry.entry_id}_control"
        self._attr_device_info = device_info(entry)

    @property
    def is_on(self) -> bool:
        return self.coordinator.enabled

    async def async_turn_on(self, **kwargs) -> None:
        await self.coordinator.async_set_enabled(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self.coordinator.async_set_enabled(False)
