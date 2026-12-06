"""小天才手表（OKII）集成：HA 直连 OKII 服务器拉取定位/电量/状态。

一个 config entry 对应一只手表；同一账户下多只手表 / 多个账户各建一个 entry。
实体通过 device_info 归到同一台设备下。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import slugify

from .const import (
    APP_CHECKSUM,
    BASE_STATE_HOST,
    BASE_STATE_PATH,
    CONF_ACCOUNT_ID,
    CONF_AUTH_ID,
    CONF_DEVICE_ID,
    CONF_DEVICE_NAME,
    CONF_LOCATION_REFRESH_INTERVAL,
    CONF_MAC,
    CONF_MACHINE_ID,
    CONF_APP_DEVICE_NAME,
    CONF_N_DEVICE_ID,
    CONF_REGIST_ID,
    CONF_SCAN_INTERVAL,
    CONF_TOKEN,
    CONF_WATCH_ID,
    ACCEPT_LANGUAGE,
    DATA_CENTER_CODE,
    DEFAULT_APP_DEVICE_NAME,
    DEFAULT_LOCATION_REFRESH_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    GLOBE_ZONE_TIME,
    HOST,
    LEFT_STATE_PATH,
    LOCATION_PATH,
    FIND_WATCH_HOST,
    FINDWATCHES_PATH,
    REQUEST_LOCATION_PATH,
    RSA_PATH,
    VERSION,
    WATCH_INFO_HOST,
    WATCH_INFO_PATH,
    aes_decrypt_response,
    aes_encrypt_ecb,
    aes_encrypt_gzip,
    bd09_to_wgs84,
    eebbk_header_sign,
    eebbk_post_sign,
    generate_nonce,
    rsa_encrypt_eebbk_key,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["device_tracker", "sensor", "binary_sensor", "button", "number"]
LOCATION_REPORT_TIMEOUT = 120
LOCATION_REPORT_POLL_DELAYS = (4, 6, 10, 20, 20, 30, 25)


class OkiiApiError(Exception):
    """业务接口返回非 000001 或下发失败。"""


class OkiiAuthError(Exception):
    """凭据无效 / 服务端拒绝。"""


class OkiiApi:
    """用一份账号+设备凭据访问 OKII 加密接口。"""

    def __init__(self, data: dict, rsa_key: str | None = None) -> None:
        self.data = data
        self.rsa_key = rsa_key  # /rsa 下发的公钥；None 表示用内置兜底

    def _build_body(self) -> str:
        d = self.data
        return json.dumps({
            "accountId": d.get(CONF_ACCOUNT_ID, ""),
            "appId": "0",
            "deviceId": d.get(CONF_DEVICE_ID, ""),
            "imFlag": "1",
            "mac": d.get(CONF_MAC, ""),
            "machineId": d.get(CONF_MACHINE_ID, ""),
            "nDeviceId": d.get(CONF_N_DEVICE_ID, ""),
            "program": "android",
            "registId": d.get(CONF_REGIST_ID, 0),
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "token": d.get(CONF_TOKEN, ""),
        }, separators=(",", ":"))

    def _base_headers(self, nonce: str, signed: str) -> dict:
        """与 App 抓包完全一致的请求头（含 UA / Device-Name / 数据中心等）。"""
        device_name = (self.data.get(CONF_APP_DEVICE_NAME) or "").strip() or DEFAULT_APP_DEVICE_NAME
        return {
            "program": "android",
            "Device-Name": device_name,
            "Version": VERSION,
            "Accept-Language": ACCEPT_LANGUAGE,
            "App-Brand": "xtc",
            "ApkType": "xtc",
            "dataCenterCode": DATA_CENTER_CODE,
            "APPGlobeZoneTime": GLOBE_ZONE_TIME,
            "Content-Encoding": "gzip",
            "App-Checksum": APP_CHECKSUM,
            "encrypted": "encrypted",
            "Eebbk-Key": rsa_encrypt_eebbk_key(nonce, self.rsa_key),
            "Eebbk-Sign": signed,
            "Grey": "0",
            "authId": self.data.get(CONF_AUTH_ID, ""),
            "Cache-Control": "max-stale=60",
            "Connection": "Keep-Alive",
            "Accept-Encoding": "gzip",
            "User-Agent": USER_AGENT,
        }

    async def _get(self, base_url: str) -> dict:
        url = base_url + f"?uuid={uuid.uuid4().hex}"
        nonce = generate_nonce()
        body = self._build_body()
        headers = self._base_headers(nonce, eebbk_header_sign(base_url, body, nonce))
        headers["Content-Type"] = "application/json;charset=utf-8"
        headers["Base-Request-Param"] = aes_encrypt_ecb(body.encode(), nonce)
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=20) as resp:
                raw = await resp.read()
        return self._decode(raw, nonce)

    async def _post(self, base_url: str, post_body: str) -> dict:
        url = base_url + f"?uuid={uuid.uuid4().hex}"
        nonce = generate_nonce()
        common = self._build_body()
        headers = self._base_headers(nonce, eebbk_post_sign(base_url, common, post_body, nonce))
        headers["Content-Type"] = "application/json; charset=UTF-8"
        headers["Base-Request-Param"] = aes_encrypt_ecb(common.encode(), nonce)
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url, headers=headers, data=aes_encrypt_gzip(post_body.encode(), nonce), timeout=20
            ) as resp:
                raw = await resp.read()
        return self._decode(raw, nonce)

    @staticmethod
    def _decode(raw: bytes, nonce: str) -> dict:
        try:
            b64 = json.loads(raw.decode())
            return json.loads(aes_decrypt_response(base64.b64decode(b64), nonce))
        except Exception as exc:  # noqa: BLE001
            raise UpdateFailed(f"响应解密/解析失败: {exc}") from exc

    # ---- 具体接口 ----
    async def async_get_location(self) -> dict:
        watch_id = self.data[CONF_WATCH_ID]
        return await self._get(HOST + LOCATION_PATH.format(watch_id=watch_id))

    async def async_send_location_request(
        self, bind_number: str, inner_model: str
    ) -> datetime:
        """下发 App「更新」使用的单次定位指令，返回指令时间。"""
        watch_id = self.data[CONF_WATCH_ID]
        requested_at = datetime.now(timezone.utc)
        request_time = int(requested_at.timestamp() * 1000)
        scene = "A_clickUpdate"
        extra = {
            "watchId": watch_id,
            "frequency": -1,
            "fixedPositionScene": 0,
            "uid": f"{scene}_{request_time}_{bind_number}",
            "requestScene": scene,
            "requestTime": request_time,
            "requestInnerModel": inner_model,
        }
        body = {
            "watchId": watch_id,
            "subscriberId": self.data[CONF_ACCOUNT_ID],
            "version": VERSION.removeprefix("A_"),
            "type": 1,
            "subWatchInfos": [
                {
                    "watchId": watch_id,
                    "subAppInfos": [
                        {
                            "subAppName": "location-manual",
                            "extra": json.dumps(extra, separators=(",", ":")),
                        }
                    ],
                }
            ],
        }
        payload = await self._post(
            BASE_STATE_HOST + REQUEST_LOCATION_PATH,
            json.dumps(body, separators=(",", ":")),
        )
        if payload.get("code") != "000001" or payload.get("pushError"):
            raise OkiiApiError(f"云端未接受手表定位请求（code={payload.get('code')}）")
        return requested_at

    async def async_play_sound(self) -> dict:
        """让手表响铃 60 秒（App「找手表」页的播放声音）。

        真正生效的接口是 POST /findwatches/inform，body {"isStart":1,"watchId":...}，
        成功时 data 是响铃秒数。/findWatch/playSound 会返回 success 但无效果。
        """
        return await self._find_watch_inform(1)

    async def async_stop_sound(self) -> dict:
        """停止响铃（isStart=0）。"""
        return await self._find_watch_inform(0)

    async def _find_watch_inform(self, is_start: int) -> dict:
        body = json.dumps(
            {"isStart": is_start, "watchId": self.data.get(CONF_WATCH_ID, "")},
            separators=(",", ":"),
        )
        payload = await self._post(FIND_WATCH_HOST + FINDWATCHES_PATH, body)
        if payload.get("code") != "000001":
            raise OkiiApiError(payload.get("desc") or f"code={payload.get('code')}")
        if payload.get("pushError"):
            raise OkiiApiError(f"下发失败: {payload['pushError']}")
        return payload

    async def async_get_rsa_key(self) -> str | None:
        """从 GET /rsa 取当前 RSA 公钥（data.publicKey）。"""
        payload = await self._get(WATCH_INFO_HOST + RSA_PATH)
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, dict):
            key = data.get("publicKey")
            if isinstance(key, str) and key.startswith("MF"):
                return key
        return None

    async def async_get_watch_info(self) -> dict:
        watch_id = self.data[CONF_WATCH_ID]
        return await self._get(WATCH_INFO_HOST + WATCH_INFO_PATH.format(watch_id=watch_id))

    async def async_get_base_state(self) -> dict:
        post_body = json.dumps({"watchId": self.data[CONF_WATCH_ID]}, separators=(",", ":"))
        return await self._post(BASE_STATE_HOST + BASE_STATE_PATH, post_body)

    async def async_get_left_state(self) -> dict:
        post_body = json.dumps({"watchId": self.data[CONF_WATCH_ID]}, separators=(",", ":"))
        return await self._post(BASE_STATE_HOST + LEFT_STATE_PATH, post_body)


def extract_watch_fields(payload: dict) -> dict:
    """从 /watchaccount/id/{id} 响应里提取设备资料。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    item = None
    if isinstance(data, list) and data:
        item = data[0]
    elif isinstance(data, dict):
        item = data
    item = item or {}

    def g(key):
        v = item.get(key)
        return v if v not in (None, "") else None

    return {
        "watch_name": g("name"),
        "model": g("model"),
        "inner_model": g("innerModel"),
        "bind_number": g("bindNumber"),
        "firmware": g("firmware"),
        "serial": g("serial"),
        "imei": g("imei"),
        "watch_number": g("number"),
        "wifi_mac": g("wifiAddr"),
        "bluetooth_mac": g("bluetoothAddr"),
        "sim_identify": g("smsIdentify"),
        "telco": g("telcos"),
        "gender": g("gender"),
        "birthday": g("birthday"),
        "height": g("height"),
        "weight": g("weight"),
        "grade": g("grade"),
        "machine_code": g("machinecode"),
        "release_date": g("releaseDate"),
        "light_time_ms": g("lightTime"),
        "school_wifi_config": g("schoolWifiConfig"),
    }


def parse_watch_info(api_data: dict, payload: dict) -> dict:
    """从 /watchaccount/id/{id} 响应里提取设备档案；拿不到时退回 watchId。"""
    watch_id = api_data.get(CONF_WATCH_ID, "")
    item = None
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, list) and data:
        item = data[0]
    elif isinstance(data, dict):
        item = data
    item = item or {}

    # 先取硬件标识，name 里要用到
    serial = (item.get("serial") or "").strip() or watch_id
    model = (item.get("model") or "").strip() or "OKII Watch"
    firmware = (item.get("firmware") or "").strip() or None
    imei = (item.get("imei") or "").strip() or None

    name = (api_data.get(CONF_DEVICE_NAME) or item.get("name") or "").strip()
    short_id = serial  # serial 本身 13 位，不再截断
    if name and short_id:
        name = f"{name} ({short_id})"

    return {
        # 用出厂序列号做设备唯一键：绑物理硬件，换绑/重登都不变
        "identifiers": {(DOMAIN, serial)},
        "name": name or f"小天才 {serial[:8]}",
        "manufacturer": "小天才",
        "model": model,
        "serial_number": serial,
        "sw_version": firmware,
        "hw_version": imei,
    }


class OkiiCoordinator(DataUpdateCoordinator):
    """HA 直连 OKII 拉取手表定位与状态。"""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(
                seconds=entry.options.get(
                    CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                )
            ),
        )
        self.entry = entry
        self.api = OkiiApi(entry.data)
        self.watch_info: dict = {}
        self._location_request: asyncio.Task[bool] | None = None
        self._cancel_location_timer: CALLBACK_TYPE | None = None
        # 先用 watchId 兜底；拉到手表档案后会被 parse_watch_info 覆盖成 serial
        wid = entry.data.get(CONF_WATCH_ID, entry.entry_id)
        self.device_info: dict = {
            "identifiers": {(DOMAIN, wid)},
            "name": f"小天才 {wid[:8]}",
            "manufacturer": "小天才",
            "model": "OKII Watch",
            "serial_number": wid,
        }

    async def async_load_rsa_key(self) -> None:
        """启动时向 /rsa 取最新公钥并重建 api；失败则用内置兜底。"""
        try:
            key = await self.api.async_get_rsa_key()
            if key:
                self.api = OkiiApi(self.entry.data, rsa_key=key)
                _LOGGER.debug("已从 /rsa 获取 RSA 公钥")
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("获取 /rsa 公钥失败，使用内置兜底: %s", exc)

    async def async_load_device_info(self) -> None:
        """启动时拉一次手表档案，用于设备注册（失败不影响主流程）。"""
        try:
            payload = await self.api.async_get_watch_info()
            self.device_info = parse_watch_info(self.entry.data, payload)
            self.watch_info = extract_watch_fields(payload)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("拉取手表档案失败，退回 watchId 作为设备标识: %s", exc)

    @property
    def location_refresh_interval(self) -> int:
        """本设备的主动定位间隔，以秒计。"""
        return self.entry.options.get(
            CONF_LOCATION_REFRESH_INTERVAL, DEFAULT_LOCATION_REFRESH_INTERVAL
        )

    @callback
    def async_schedule_location_refresh(self) -> None:
        """从当前时间按配置间隔重新计时。"""
        self.async_cancel_location_refresh()
        interval = self.location_refresh_interval
        self._cancel_location_timer = async_track_time_interval(
            self.hass, self._async_scheduled_location_refresh, timedelta(seconds=interval)
        )
        _LOGGER.debug("主动定位间隔已设为 %s 秒", interval)

    @callback
    def async_cancel_location_refresh(self) -> None:
        """取消本设备的定时定位。"""
        if self._cancel_location_timer is not None:
            self._cancel_location_timer()
            self._cancel_location_timer = None

    async def _async_scheduled_location_refresh(self, _now: datetime) -> None:
        """定时请求手表上报位置。"""
        if self._location_request is not None and not self._location_request.done():
            return
        _LOGGER.debug("定时请求手表定位，间隔 %s 秒", self.location_refresh_interval)
        try:
            if not await self.async_request_location_update():
                _LOGGER.debug("定时定位等待手表上报超时")
        except HomeAssistantError as exc:
            _LOGGER.warning("定时定位请求失败: %s", exc)

    async def async_request_location_update(self) -> bool:
        """请求手表上报位置，收到新采样就更新实体。"""
        if self._location_request is None or self._location_request.done():
            self._location_request = self.entry.async_create_background_task(
                self.hass, self._async_request_location_update(), f"{DOMAIN} 定位请求"
            )
        return await asyncio.shield(self._location_request)

    async def _async_request_location_update(self) -> bool:
        if not self.watch_info.get("bind_number") or not self.watch_info.get("inner_model"):
            await self.async_load_device_info()
        bind_number = self.watch_info.get("bind_number")
        inner_model = self.watch_info.get("inner_model")
        if not bind_number or not inner_model:
            raise HomeAssistantError("手表档案缺少主动定位所需的绑定信息")

        previous_time = (self.data or {}).get("position_time")
        try:
            requested_at = await self.api.async_send_location_request(bind_number, inner_model)
        except OkiiApiError as exc:
            raise HomeAssistantError(str(exc)) from exc
        except (aiohttp.ClientError, TimeoutError, UpdateFailed) as exc:
            raise HomeAssistantError("向小天才云端提交定位请求失败") from exc
        _LOGGER.debug("已向小天才云端提交单次定位请求")

        # 手表的 createTime 可能只有秒级精度。
        earliest_time = requested_at.replace(microsecond=0)
        try:
            async with asyncio.timeout(LOCATION_REPORT_TIMEOUT):
                for delay in LOCATION_REPORT_POLL_DELAYS:
                    await asyncio.sleep(delay)
                    if self._has_new_location(self.data or {}, previous_time, earliest_time):
                        return True
                    try:
                        location = await self._fetch_location()
                    except (aiohttp.ClientError, TimeoutError, UpdateFailed) as exc:
                        _LOGGER.debug("读取手表定位回报失败: %s", type(exc).__name__)
                        continue

                    current = self.data or {}
                    if self._has_new_location(current, previous_time, earliest_time):
                        return True
                    if self._has_new_location(location, previous_time, earliest_time):
                        self.async_set_updated_data({**current, **location})
                        return True
        except TimeoutError:
            pass
        return False

    @staticmethod
    def _has_new_location(
        location: dict, previous_time: datetime | None, earliest_time: datetime
    ) -> bool:
        position_time = location.get("position_time")
        return (
            position_time is not None
            and position_time >= earliest_time
            and (previous_time is None or position_time > previous_time)
            and location.get("latitude") is not None
            and location.get("longitude") is not None
        )

    async def _async_update_data(self) -> dict:
        try:
            location = await self._fetch_location()
            state = await self._fetch_base_state()
            left = await self._fetch_left_state()
            # 定位回报可能先于这次轮询写入，保留已经收到的较新位置。
            current = self.data or {}
            current_time = current.get("position_time")
            position_time = location["position_time"]
            if current_time and position_time and current_time > position_time:
                location = {key: current[key] for key in location if key in current}
            return {**location, **state, **left}
        except UpdateFailed:
            raise
        except Exception as exc:  # noqa: BLE001
            raise UpdateFailed(f"获取定位失败: {exc}") from exc

    async def _fetch_location(self) -> dict:
        payload = await self.api.async_get_location()
        data = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(data, list):
            data = data[0] if data else None
        if not isinstance(data, dict):
            data = {}
        lon = data.get("longitude") or data.get("lng")
        lat = data.get("latitude") or data.get("lat")
        w_lon, w_lat = (
            bd09_to_wgs84(float(lon), float(lat))
            if (lon is not None and lat is not None)
            else (None, None)
        )
        create_time = data.get("createTime")
        position_time = (
            datetime.fromtimestamp(create_time / 1000, tz=timezone.utc) if create_time else None
        )
        # 周边 WiFi 指纹：接口返回 "bssid,rssi,type|bssid,rssi,type|..."
        aps: list[dict] = []
        raw_macs = data.get("macs")
        if isinstance(raw_macs, str) and raw_macs:
            for item in raw_macs.split("|"):
                parts = item.split(",")
                if len(parts) < 2:
                    continue
                try:
                    aps.append({
                        "bssid": parts[0],
                        "rssi": int(parts[1]),
                        "type": int(parts[2]) if len(parts) > 2 and parts[2] else None,
                    })
                except ValueError:
                    continue

        return {
            "latitude": w_lat,
            "longitude": w_lon,
            "gps_accuracy": data.get("radius"),
            "position_time": position_time,
            "wifi_aps": aps,
            "wifi_ap_count": len(aps),
        }

    async def _fetch_base_state(self) -> dict:
        payload = await self.api.async_get_base_state()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        return {
            "power_state": data.get("powerState"),
            "detect_status": data.get("detectStatus"),
            "online_status": data.get("onlineStatus"),
        }

    async def _fetch_left_state(self) -> dict:
        payload = await self.api.async_get_left_state()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        for item in data.get("leftResidentList") or []:
            if item.get("stateType") != "electricState":
                continue
            extra = item.get("extra") or {}
            level = extra.get("batteryLevel")
            return {
                "battery_electric": int(level) if level is not None else None,
                "electric_flag": extra.get("electricFlag"),
                "battery_updated_ms": item.get("dataUpdateTime"),
            }
        return {}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    coordinator = OkiiCoordinator(hass, entry)
    await coordinator.async_load_rsa_key()
    await coordinator.async_load_device_info()
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _refresh(_call: ServiceCall) -> None:
        """立即重新拉取云端的位置和状态。"""
        await coordinator.async_request_refresh()

    hass.services.async_register(DOMAIN, "refresh", _refresh)
    _async_prefix_entity_ids(hass, entry)
    entry.async_on_unload(coordinator.async_cancel_location_refresh)
    coordinator.async_schedule_location_refresh()
    return True


def _async_prefix_entity_ids(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """把实体 id 前缀统一成手表的出厂序列号（serial）。

    用 serial 而不是 watchId，是因为 serial 绑的是物理硬件：换绑/重登都不会变。
    HA 默认用「设备名 + 实体名」生成 entity_id，这里在注册后去掉昵称/旧前缀，
    只保留 serial 作为前缀。
    只处理仍是自动生成形态的实体，用户手动改过的不动。
    """
    watch_id = entry.data.get(CONF_WATCH_ID, "")
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if coordinator is None:
        return

    # 目标前缀：优先 serial（硬件唯一），拿不到才退回 watchId 前 8 位
    serial = (coordinator.watch_info or {}).get("serial") or ""
    target = slugify(serial) or slugify((coordinator.device_info or {}).get("serial_number") or "")
    if not target:
        target = watch_id[:8]
    if not target:
        return

    # 需要认得出的历史前缀：旧 watchId 前 8 位、设备名（含/不含括号后缀）
    full_name = coordinator.device_info.get("name") or ""
    old = {watch_id[:8], slugify(full_name), slugify(full_name.split(" (")[0])}
    old.discard("")
    old.discard(target)
    # 必须按长度降序：否则 "wang_xin_chen" 会先于 "wang_xin_chen_1c6bf51d" 命中，
    # 把 1c6bf51d 当成后缀留下来
    old = sorted(old, key=len, reverse=True)

    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    for ent in list(er.async_entries_for_config_entry(registry, entry.entry_id)):
        obj = ent.entity_id.split(".", 1)[1]
        if obj == target or obj.startswith(f"{target}_"):
            continue  # 已经是目标前缀
        suffix = None
        for pref in old:
            if obj == pref:
                suffix = ""
                break
            if obj.startswith(f"{pref}_"):
                suffix = obj[len(pref) + 1 :]
                break
        if suffix is None:
            continue  # 用户自定义过，不动
        new_obj = f"{target}_{suffix}" if suffix else target
        if new_obj == obj:
            continue
        try:
            registry.async_update_entity(ent.entity_id, new_entity_id=f"{ent.domain}.{new_obj}")
            _LOGGER.info("实体 id 统一前缀: %s -> %s.%s", ent.entity_id, ent.domain, new_obj)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.debug("重命名实体失败 %s: %s", ent.entity_id, exc)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        if not hass.data[DOMAIN]:
            hass.services.async_remove(DOMAIN, "refresh")
    return unloaded
