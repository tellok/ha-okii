# ha-okii

小天才（OKII / `com.xtc.watch`）儿童手表的 Home Assistant 集成。HA **直连 OKII 服务器**拉取定位与状态，全程不依赖手机 App。

## 安装

```sh
cd <ha配置目录>/custom_components
git clone https://github.com/tellok/ha-okii okii
# 或直接复制本仓库的 custom_components/okii 到 HA 的 custom_components/
```

重启 HA，在「设置 → 设备与服务 → 添加集成」搜「小天才手表 (OKII)」。

## 添加账户 / 手表

- 每只手表建一个配置条目；**同一账号下多只手表、或多个账号，分别添加一次即可**。
- 添加时弹框填写下表参数，提交时会真实请求一次定位做校验，凭据错误会直接提示。
- 以 `watchId` 作为唯一标识去重，重复添加同一只手表会被拦下。
- token 失效时集成会提示重新授权（reauth），不用删了重加。

| 参数 | 含义 |
|---|---|
| `watch_id` | 手表 watchId |
| `account_id` | 账号 accountId |
| `auth_id` | 鉴权 authId |
| `device_id` / `mac` / `machine_id` / `n_device_id` | 手机端设备指纹（请求体用） |
| `regist_id` | registId |
| `token` | 登录 token（JSON 字符串） |
| `device_name` | 可选，留空则用 App 里手表昵称 |
| `scan_interval` | 常规读取位置和状态的间隔（默认 60 秒，可在「配置」里改） |

加密/签名密钥为 App 内置固定值，已随代码内置，无需填写。

## 设备与实体

启动时会请求 `/watchaccount/id/{watchId}` 拉取手表档案，注册成一台 HA 设备（型号、固件版本、序列号来自 App 真实数据），所有实体都归到这台设备下。

**设备唯一性用出厂序列号 `serial`**（不是 `watchId`）：`identifiers = {(okii, serial)}`，config flow 的 `unique_id` 也是 serial。这样换绑手表/重新登录导致 `watchId` 变化时，HA 里仍是同一台设备，不会产生重复。

实体 id 前缀同样固定为 serial 的 slug（例如序列号 `ABC12DEF3GH` → `sensor.abc12def3gh_dian_liang`），跨换绑保持稳定。

| 实体 | 说明 |
|---|---|
| `device_tracker.<设备名>` | 位置（已从 BD-09 转 WGS84），属性 `last_seen` 为位置采样时间 |
| `sensor.<设备名>_dian_liang` | 电量百分比（来自 `leftState` 的 `extra.batteryLevel`） |
| `binary_sensor.<设备名>_shi_fou_zai_yun_dong` | 是否在运动 |
| `binary_sensor.<设备名>_zai_xian` | 是否在线 |
| `binary_sensor.<设备名>_di_dian_liang` | 是否低电量 |
| `button.<设备名>_shua_xin_ding_wei` | 请求手表采样并上报位置（对应 App 定位页的「更新」） |
| `number.<设备名>_zhu_dong_ding_wei_jian_ge` | 主动定位间隔，默认 1200 秒 |

调用 `okii.refresh` 会立即重新拉取云端的位置和状态。

每只手表按自己的「主动定位间隔」定时下发定位请求。修改数值后立即按新间隔重新计时，配置会随设备保存。按钮和定时请求都会跟进查询结果，收到新采样就写入定位实体。手表未及时上报时，实体保留最近一次的位置和 `last_seen`。

## 服务端接口与加密（已完整复刻）

- **nonce**：每请求 8 字节随机 → 16 位 hex 字符串（ASCII），同时用于签名后缀、`Eebbk-Key` 的 RSA 明文、请求/响应 AES 密钥。
- **请求体**：`Base-Request-Param` = `AES-128-ECB(nonce ASCII) + PKCS7` of 公共 body。
- **POST 接口**额外把请求体单独加密：`AES(nonce, gzip(请求body))`。
- **`Eebbk-Key`**：`RSA-512(PKCS#1v1.5, nonce ASCII)`，公钥为 App 内置 512 位 DER。
- **响应**：`AES-128-ECB(nonce ASCII) + PKCS7 + gzip`。
- **签名**：
  - GET：`MD5(base_url + 公共body + nonce)` 大写
  - POST：`MD5(base_url + 公共body + 请求body + nonce)` 大写
- **坐标**：接口返回 BD-09，`bd09 → gcj02 → wgs84` 两步 + 迭代。

用到的端点：

| 用途 | 方法与路径 |
|---|---|
| 读取最近一次定位 | `GET location.watch.okii.com/location/{watchId}` |
| 请求手表上报定位 | `POST api.watch.okii.com/sensor-data-fusion-service/realTimeData/subMultiWatchRealTimeData`，使用 `location-manual` |
| 运动/在线 | `POST api.watch.okii.com/watch-base-state-service/baseState/baseStateGet` |
| 电量百分比 | `POST api.watch.okii.com/watch-base-state-service/baseState/leftState` |
| 手表档案 | `GET watch.okii.com/watchaccount/id/{watchId}` |

## 文档

- [docs/crypto.md](docs/crypto.md) —— 加解密与签名的逆向记录
