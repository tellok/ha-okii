"""配置流：每个 entry 对应一只手表；同一账户多只手 / 多个账户各建一个 entry。"""
from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback

from . import OkiiApi, parse_watch_info
from .const import (
    CONF_ACCOUNT_ID,
    CONF_APP_DEVICE_NAME,
    CONF_AUTH_ID,
    CONF_DEVICE_ID,
    CONF_DEVICE_NAME,
    CONF_MAC,
    CONF_MACHINE_ID,
    CONF_N_DEVICE_ID,
    CONF_REGIST_ID,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_WATCH_ID,
    DEFAULT_APP_DEVICE_NAME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_WATCH_ID): str,
        vol.Required(CONF_ACCOUNT_ID): str,
        vol.Required(CONF_AUTH_ID): str,
        vol.Required(CONF_DEVICE_ID): str,
        vol.Required(CONF_MAC): str,
        vol.Required(CONF_MACHINE_ID): str,
        vol.Required(CONF_N_DEVICE_ID): str,
        vol.Required(CONF_REGIST_ID, default=0): vol.Coerce(int),
        vol.Required(CONF_TOKEN): str,
        vol.Optional(CONF_DEVICE_NAME, default=""): str,
        vol.Optional(CONF_APP_DEVICE_NAME, default=DEFAULT_APP_DEVICE_NAME): str,
        vol.Optional(CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL): vol.All(
            vol.Coerce(int), vol.Range(min=10, max=86400)
        ),
    }
)


class OkiiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """添加 / 重授权一只小天才手表。"""

    VERSION = 1

    def __init__(self) -> None:
        self._reauth_entry: config_entries.ConfigEntry | None = None

    async def async_step_user(self, user_input=None):
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._validate(user_input)
            if not errors:
                payload = await self._safe_watch_info(user_input)
                info = parse_watch_info(user_input, payload or {})
                # 用出厂序列号去重：换绑/重登 watchId 可能变，serial 绑物理硬件
                await self.async_set_unique_id(info.get("serial_number") or user_input[CONF_WATCH_ID])
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=info["name"],
                    data=user_input,
                    options={CONF_SCAN_INTERVAL: user_input.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)},
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(STEP_USER_DATA_SCHEMA, user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data=None):
        self._reauth_entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        errors: dict[str, str] = {}
        entry = self._reauth_entry
        assert entry is not None
        if user_input is not None:
            merged = {**entry.data, **user_input}
            errors = await self._validate(merged)
            if not errors:
                self.hass.config_entries.async_update_entry(entry, data=merged)
                await self.hass.config_entries.async_reload(entry.entry_id)
                return self.async_abort(reason="reauth_successful")
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, {**entry.data, **(user_input or {})}
            ),
            errors=errors,
        )

    @staticmethod
    async def _validate(data: dict) -> dict[str, str]:
        """用给定凭据真实请求一次定位，确认可用。"""
        try:
            payload = await OkiiApi(data).async_get_location()
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("校验小天才凭据失败: %s", exc)
            return {"base": "cannot_connect"}
        if not isinstance(payload, dict) or payload.get("code") != "000001":
            code = payload.get("code") if isinstance(payload, dict) else None
            _LOGGER.warning("校验小天才凭据被拒: code=%s desc=%s", code, payload)
            return {"base": "invalid_auth"}
        return {}

    @staticmethod
    async def _safe_watch_info(data: dict) -> dict | None:
        try:
            return await OkiiApi(data).async_get_watch_info()
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: config_entries.ConfigEntry):
        return OkiiOptionsFlow(config_entry)


class OkiiOptionsFlow(config_entries.OptionsFlowWithReload):
    """只开放轮询间隔，避免误改凭据。"""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self._entry = config_entry

    async def async_step_init(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(
                title="", data={**self._entry.options, **user_input}
            )
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=self._entry.options.get(
                        CONF_SCAN_INTERVAL,
                        self._entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=10, max=86400)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
