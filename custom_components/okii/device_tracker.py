"""device_tracker 平台：以 WGS84 经纬度更新手表位置。"""
from __future__ import annotations

from homeassistant.components.device_tracker import TrackerEntity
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
    async_add_entities([OkiiTracker(coordinator, entry)])


class OkiiTracker(CoordinatorEntity, TrackerEntity):
    """小天才手表位置（实体名直接用设备名）。"""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        return f"{DOMAIN}_{self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)}"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)

    @property
    def source_type(self) -> str:
        return "gps"

    @property
    def latitude(self) -> float | None:
        if self.coordinator.data:
            return self.coordinator.data.get("latitude")
        return None

    @property
    def longitude(self) -> float | None:
        if self.coordinator.data:
            return self.coordinator.data.get("longitude")
        return None

    @property
    def location_accuracy(self) -> int:
        """定位精度（米），来自接口的 radius。"""
        if self.coordinator.data and self.coordinator.data.get("gps_accuracy"):
            return int(self.coordinator.data["gps_accuracy"])
        return 0

    @property
    def extra_state_attributes(self) -> dict:
        """位置采样时间 + 周边 WiFi 指纹（接口 macs 字段）。"""
        if not self.coordinator.data:
            return {}
        attrs: dict = {}
        position_time = self.coordinator.data.get("position_time")
        if position_time is not None:
            attrs["last_seen"] = position_time.isoformat()
        aps = self.coordinator.data.get("wifi_aps")
        if aps is not None:
            attrs["wifi_ap_count"] = self.coordinator.data.get("wifi_ap_count", len(aps))
            attrs["wifi_aps"] = aps
        return attrs
