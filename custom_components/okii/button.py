"""button 平台：主动刷新定位（对应 App 定位页的“更新”按钮）。"""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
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
        OkiiRefreshButton(coordinator, entry),
        OkiiRingButton(coordinator, entry),
        OkiiStopRingButton(coordinator, entry),
    ])


class OkiiRefreshButton(CoordinatorEntity, ButtonEntity):
    """立即请求手表采样并上报位置。"""

    _attr_has_entity_name = True
    _attr_name = "刷新定位"

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        wid = self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)
        return f"{DOMAIN}_{wid}_refresh"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)

    async def async_press(self) -> None:
        if not await self.coordinator.async_request_location_update():
            raise HomeAssistantError("定位请求已提交，等待手表上报超时")


class OkiiRingButton(CoordinatorEntity, ButtonEntity):
    """让手表响铃（对应 App「找手表」页的播放声音）。"""

    _attr_has_entity_name = True
    _attr_name = "响铃找手表"
    _attr_icon = "mdi:bullhorn"

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        wid = self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)
        return f"{DOMAIN}_{wid}_ring"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)

    async def async_press(self) -> None:
        await self.coordinator.api.async_play_sound()


class OkiiStopRingButton(CoordinatorEntity, ButtonEntity):
    """停止手表响铃。"""

    _attr_has_entity_name = True
    _attr_name = "停止响铃"
    _attr_icon = "mdi:bell-off"

    def __init__(self, coordinator: OkiiCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._entry = entry

    @property
    def unique_id(self) -> str:
        wid = self._entry.data.get(CONF_WATCH_ID, self._entry.entry_id)
        return f"{DOMAIN}_{wid}_ring_stop"

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(**self.coordinator.device_info)

    async def async_press(self) -> None:
        await self.coordinator.api.async_stop_sound()
