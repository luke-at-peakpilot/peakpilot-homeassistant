"""PeakPilot's sensors: what it's doing with the battery now, and when it last heard from PeakPilot."""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import PeakPilotCoordinator


def device_info(entry: ConfigEntry) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="PeakPilot", manufacturer="PeakPilot",
                      configuration_url="https://app.peakpilot.co.uk/")


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    c: PeakPilotCoordinator = hass.data[DOMAIN][entry.entry_id]
    add([PeakPilotStatus(c, entry), PeakPilotLastContact(c, entry)])


class _Base(CoordinatorEntity[PeakPilotCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(self, c: PeakPilotCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(c)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = device_info(entry)


class PeakPilotStatus(_Base):
    """What PeakPilot is doing: exporting, charging from the grid, holding, self-use, paused."""

    _attr_icon = "mdi:battery-sync"

    def __init__(self, c, entry) -> None:
        super().__init__(c, entry, "status")

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get("status")

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data or {}
        return {"problem": d.get("error"), "control": d.get("enabled")}


class PeakPilotLastContact(_Base):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, c, entry) -> None:
        super().__init__(c, entry, "last_contact")

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get("last_contact")
