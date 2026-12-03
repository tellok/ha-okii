"""sensor 平台：手表电量。"""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import EntityCategory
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
    async_add_entities([OkiiBattery(coordinator, entry), OkiiDeviceInfo(coordinator, entry)])


class OkiiBattery(CoordinatorEntity, SensorEntity):
    """小天才手表电量（百分比来自 leftState 的 extra.batteryLevel）。"""

    _attr_has_entity_name = True
    _attr_name = "电量"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = "measurement"

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        wid = self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)
        return f"{DOMAIN}_{wid}_battery"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data:
            return self.coordinator.data.get("battery_electric")
        return None

    @property
    def extra_state_attributes(self) -> dict:
        if not self.coordinator.data:
            return {}
        attrs: dict = {}
        ef = self.coordinator.data.get("electric_flag")
        if ef is not None:
            attrs["electric_flag"] = ef
        ps = self.coordinator.data.get("power_state")
        if ps is not None:
            attrs["power_state"] = "低电量" if ps == 0 else "正常"
        os_ = self.coordinator.data.get("online_status")
        if os_ is not None:
            attrs["online"] = "在线" if os_ == 1 else "离线"
        ds = self.coordinator.data.get("detect_status")
        if ds is not None:
            attrs["motion"] = "运动" if ds == 1 else "静止"
        return attrs


class OkiiDeviceInfo(CoordinatorEntity, SensorEntity):
    """手表档案：状态显示型号，其余信息放属性（设备注册表本身不支持自由属性）。"""

    _attr_has_entity_name = True
    _attr_name = "设备信息"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        wid = self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)
        return f"{DOMAIN}_{wid}_device_info"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)

    @property
    def native_value(self) -> str | None:
        info = self.coordinator.watch_info or {}
        return info.get("model") or info.get("firmware")

    @property
    def extra_state_attributes(self) -> dict:
        info = self.coordinator.watch_info or {}
        # 只暴露型号/固件/序列号/IMEI/手表号/MAC，跳过内部绑定令牌等敏感字段
        keys = (
            "watch_name",
            "model",
            "firmware",
            "serial",
            "imei",
            "watch_number",
            "wifi_mac",
            "bluetooth_mac",
            "sim_identify",
            "telco",
            "gender",
            "birthday",
            "height",
            "weight",
            "grade",
            "machine_code",
            "release_date",
            "light_time_ms",
            "school_wifi_config",
        )
        return {k: info[k] for k in keys if info.get(k) is not None}
