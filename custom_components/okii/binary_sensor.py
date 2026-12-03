"""binary_sensor 平台：是否在运动 / 是否在线 / 是否低电量。"""
from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import OkiiCoordinator
from .const import CONF_WATCH_ID, DOMAIN


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: OkiiCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        OkiiMotion(coordinator, entry),
        OkiiOnline(coordinator, entry),
        OkiiLowBattery(coordinator, entry),
    ])


class _OkiiBinaryBase(CoordinatorEntity, BinarySensorEntity):
    _attr_has_entity_name = True
    _suffix = ""

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        wid = self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)
        return f"{DOMAIN}_{wid}{self._suffix}"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)


class OkiiMotion(_OkiiBinaryBase):
    """是否在运动（detectStatus 1=运动 0=静止）。"""

    _attr_name = "是否在运动"
    _attr_device_class = BinarySensorDeviceClass.MOTION
    _suffix = "_motion"

    @property
    def is_on(self) -> bool | None:
        v = self.coordinator.data.get("detect_status") if self.coordinator.data else None
        return v == 1 if v is not None else None


class OkiiOnline(_OkiiBinaryBase):
    """是否在线（onlineStatus 1=在线 0=离线）。"""

    _attr_name = "在线"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _suffix = "_online"

    @property
    def is_on(self) -> bool | None:
        v = self.coordinator.data.get("online_status") if self.coordinator.data else None
        return v == 1 if v is not None else None


class OkiiLowBattery(_OkiiBinaryBase):
    """是否低电量（electricFlag: normalElectric=正常，其余=异常/低电）。"""

    _attr_name = "低电量"
    _attr_device_class = BinarySensorDeviceClass.BATTERY
    _suffix = "_low_battery"

    @property
    def is_on(self) -> bool | None:
        if not self.coordinator.data:
            return None
        ef = self.coordinator.data.get("electric_flag")
        if ef is not None:
            return ef != "normalElectric"
        v = self.coordinator.data.get("power_state")
        return v == 0 if v is not None else None
