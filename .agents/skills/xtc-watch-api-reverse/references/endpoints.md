# 端点与字段字典

只列**本项目实际用到或验证过**的端点。每个都标了实测结果，包括"看起来能用但其实是空的"。

## 目录

- [1. 定位](#1-定位)
- [2. 手表基础状态（运动/在线）](#2-手表基础状态运动在线)
- [3. 左侧状态卡（电量百分比唯一来源）](#3-左侧状态卡电量百分比唯一来源)
- [4. 手表档案](#4-手表档案)
- [5. RSA 公钥](#5-rsa-公钥)
- [5.5 找手表响铃（让手表发声）](#55-找手表响铃让手表发声)
- [6. 死路清单](#6-死路清单)
- [7. 字段语义备忘](#7-字段语义备忘)

---

## 1. 定位

```
GET https://location.watch.okii.com/location/{watchId}
```

返回 `data` 关键字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `latitude` / `longitude` | double | **BD-09** 坐标（与 `baiduLatitude`/`baiduLongitude` 相同） |
| `baiduLatitude` / `baiduLongitude` | double | 同上，冗余字段 |
| `radius` | int | 定位精度（米），集成映射为 `gps_accuracy` |
| `createTime` | epoch ms | **手表采样时间**（不是抓包时间），集成转成 `last_seen` |
| `macs` | string | 周边 WiFi 指纹：`bssid,rssi,type\|bssid,rssi,type\|...` |
| `steps` | int | 步数（本项目未用） |
| `electricity` | — | **恒 null**，不要用来取电量 |
| `motionStateServer` | — | **恒 null**，不要用来取运动状态 |
| `wearStatus` | — | 恒 null |

集成映射：`latitude/longitude` → `bd09_to_wgs84()` → `device_tracker`；`radius` → `gps_accuracy`；`createTime` → `position_time`；`macs` → `wifi_aps` / `wifi_ap_count`。

## 2. 手表基础状态（运动/在线）

```
POST https://api.watch.okii.com/watch-base-state-service/baseState/baseStateGet
请求 body: {"watchId":"<watchId>"}
```

返回 `data`：

```json
{"powerState":1,"onlineStatus":1,"isWatchOff":null,"offTime":null,
 "arrearsStatus":null,"watchMode":"","detectStatus":0,"lowFlowStatus":false,
 "watchStatusShowValue":null,"airplaneModeTime":null,"watchNetworkTime":null,
 "flowQuotaTime":null,"arrearageTime":null,"bootUpTime":null,
 "batteryElectric":null,"lowBatteryTime":null,"offlineLocationMode":0}
```

| 字段 | 语义 | 本项目用法 |
| --- | --- | --- |
| `detectStatus` | `1`=运动 `0`=静止 | `binary_sensor.<serial>_shi_fou_zai_yun_dong` |
| `onlineStatus` | `1`=在线 `0`=离线 | `binary_sensor.<serial>_zai_xian` |
| `powerState` | `1`=正常 `0`=低电量 | 电量的状态属性（百分比另取） |
| `batteryElectric` | **恒为 null** | ❌ 不要用 |

> `desc` 是 `null` 而不是 `"success"`，判断成功只认 `code == "000001"`。

## 3. 左侧状态卡（电量百分比唯一来源）

```
POST https://api.watch.okii.com/watch-base-state-service/baseState/leftState
请求 body: {"watchId":"<watchId>"}
```

返回（实测）：

```json
{"code":"000001","desc":null,"data":{
  "leftResidentList":[{
    "title":"电量",
    "stateType":"electricState",
    "remindType":"normalElectric",
    "remindInfoMap":"{\"batteryElectric\":\"开启长续航后到家还有电\"}",
    "extra":{"electricFlag":"normalElectric","version":"old","batteryLevel":96},
    "value":null,
    "dataUpdateTime":<dataUpdateTime>,
    "priority":1
  }],
  "dataLatestUpdateTime":<dataLatestUpdateTime>,
  "watchId":null}}
```

**取法**：遍历 `data.leftResidentList`，找 `stateType == "electricState"` 的项，读 `extra.batteryLevel`（百分比）和 `extra.electricFlag`（状态）。

| 字段 | 语义 |
| --- | --- |
| `extra.batteryLevel` | 电量百分比（0-100 整数） |
| `extra.electricFlag` | `normalElectric` = 正常；其它值视为异常/低电 |
| `dataUpdateTime` | 该状态的服务端时间（epoch ms） |

> 这是**唯一**能拿到电量百分比的地方。校验方式：拿到的百分比应该和 App 定位页头像旁电池图标的绿色填充比例肉眼吻合。

## 4. 手表档案

```
GET https://watch.okii.com/watchaccount/id/{watchId}
```

`data` 实测是**对象**（不是数组）。关键字段：

| 字段 | 示例 | 说明 |
| --- | --- | --- |
| `id` | `<watchId前8>` | 等于 watchId |
| `serial` | `<serial>` | **出厂序列号（硬件唯一键）** |
| `imei` | `<imei>` | 蜂窝模块 IMEI |
| `model` | `N3` | 型号 |
| `firmware` | `5.5.2` | 固件版本 |
| `name` | `<手表昵称>` | 手表昵称（孩子名字） |
| `number` | `<watch-number>` | 手表手机号 |
| `wifiAddr` / `bluetoothAddr` | `<wifi-mac>` / `...246` | WiFi / BT MAC（BT = WiFi + 1） |
| `smsIdentify` | `<sim-id>` | SIM 卡相关（ICCID/IMSI 风格） |
| `telcos` | `46011` | MCC+MNC（46011 = 中国电信） |
| `machinecode` | `0` | 机器码 |
| `lightTime` | `10000` | 抬腕亮屏时长 ms |
| `schoolWifiConfig` | null | 学校 WiFi 配置（非空时是敏感数据） |
| `bindNumber` | `<bind-token>` | **内部绑定令牌，不要对外暴露** |
| `gender`/`birthday`/`height`/`weight`/`grade` | null | 本项目实测全为 null，代码里保留位 |

集成用法：
- `serial` → `DeviceInfo.identifiers = {(okii, serial)}` + `serial_number`（**设备唯一键**）
- `model`/`firmware`/`imei` → `DeviceInfo` 固定字段
- 其余非 null 字段 → `sensor.<serial>_she_bei_xin_xi` 的属性
- **`bindNumber` 必须排除**

## 5. RSA 公钥

```
GET https://watch.okii.com/rsa
```

返回：

```json
{"code":"000001","data":{
  "encSwitch":1,
  "publicKey":"MFwwDQYJKoZIhvcNAQEBBQADSwAwSAJBAL9n5AXhw1ra...",
  "modulus":"0xBF,0x67,0xE4,..."}}
```

集成启动时取一次 `data.publicKey`，失败回退 `const.py` 的内置兜底值。

## 5.5 找手表响铃（让手表发声）

类似苹果「查找」的播放声音。**接口是 `/findwatches/inform`，不是 `/findWatch/playSound`。**

```
POST https://location.watch.okii.com/findwatches/inform
请求 body: {"isStart":1,"watchId":"<watchId>"}     # 1=开始响铃，0=停止
```

实测返回：

```json
{"code":"000001","desc":"success","data":60,"pushError":null,"errorSN":null,"tips":null,"toast":null}
```

`data` = 响铃时长（秒），实测 60，与 App UI「让手表持续播放声音1分钟」一致。

| 项 | 说明 |
| --- | --- |
| 方法 | POST |
| 参数 | `isStart`（1 开 / 0 停）+ `watchId` |
| 成功判据 | `code=000001` 且 `pushError` 为 `null` 且 `data` 有秒数 |
| 生效前提 | 手表在线 |
| 停止 | 同一接口传 `isStart:0`；不主动停也会在 60 秒后自停 |

### ⚠️ 陷阱：`/findWatch/playSound` 是假成功

```
POST https://location.watch.okii.com/findWatch/playSound
请求 body: {"watchId":"..."}
→ {"code":"000001","desc":"success","data":null,"pushError":null,...}
```

这个路径**确实存在、也确实返回 success，但手表不会响**。区别在 `data` 字段：
真接口返回 `data: <秒数>`，假接口返回 `data: null`。

**凡是"返回成功但没效果"的接口，先看 `data` 是不是 null。**

### 怎么确认的

抓 App 自己点「播放声音」的请求：

```
POST /findwatches/inform?uuid=...
Content-Length: 128
```

body 解出来是 `{"isStart":1,"watchId":"..."}`。

### 睡眠模式

手表处于**睡眠模式**时，App 会弹二次确认：「睡眠模式运行中…播放声音可能会打扰孩子，确定要让手表播放声音吗？」。
**API 层不会因此拒绝**，所以脚本调用会直接响铃——夜里别随便调。

### 另一条路径（离线蓝牙）

App 里还有纯蓝牙的找手表流程（资源里有 `find_watch_bluetooth_connecting/success/fail.json` 动画）。
找手表页会显示「离线查找未开启」——该开关未开时，离线只能靠蓝牙直连，服务端接口做不到。


## 5.6 充电状态：查不到（已验证）

**结论：轮询类接口里没有"是否正在充电"的可用字段。** 下面 9 个地方都验证过：

| 位置 | 结果 |
| --- | --- |
| `baseStateGet` 全量 17 个字段 | 无任何充电字段 |
| `leftState` → `leftResidentList[].extra` | 只有 `electricFlag`（`normalElectric`）、`batteryLevel`、`version` |
| `/location` 的 `electricityState` / `electricity` | 字段存在，但**恒为 null** |
| `GET /watch-func/chargeAlertSwitch/get/{accountId}` | `{"chargeSwitch":0}` —— 是「充电提醒开关」，不是状态 |
| `POST /watch-func/watchChargingSwitch/getWatchChargesSwitch` | `flowSwitch`/`telephoneChargesSwitch` —— 话费流量代扣开关 |
| `GET /watch-func/electricityStatistics/getBatteryDetail/{watchId}` | `data: null` |
| `POST /watch-func/endurance/availableTime` | 返回结构在，但 `battery`/`expectDuration` 全 null |
| 本地 SQLCipher 库 | 无充电状态列；`db_baby_union_state` 空表；`ConsumePowerData` 表不在 `encrypted_watch_3.db` |
| 字符串/常量 | 只有推送类型 `CHARGING_BEGIN` / `CHARGING_END` 和 Flutter 的 `charging` 文案 |

**充电只走推送**：手表充上/拔掉时会推 `CHARGING_BEGIN`/`CHARGING_END`，App 收到后展示，
没有可供轮询查询的 REST 字段。

### 唯一可行的近似

电量百分比只能靠 `leftState` 的 `batteryLevel`，所以想推断充电只能看趋势：
两次上报之间电量上升 ⇒ 正在充电。但手表上报间隔约 10–20 分钟、精度 1%，
慢充时可能出现「一直不变」，推断结果不可靠。

**建议**：真需要知道充电状态，用带电量计的充电头/插座（HA 里读功率），比从手表 API 猜准得多。

## 6. 死路清单

这些是**实测确认拿不到数据**的，不要再花时间：

| 端点 / 字段 | 实测结果 |
| --- | --- |
| `GET watch.okii.com/electricityStatistics/getBatteryDetail/{watchId}` | `{"code":"000001","data":null}` |
| `baseStateGet.batteryElectric` | 恒 `null` |
| 定位 `data.electricity` | 恒 `null` |
| 定位 `data.motionStateServer` | 恒 `null` |
| 定位 `data.wearStatus` | 恒 `null` |
| `getSetting`（endurance）里的 `battery` | 恒 `null` |
| 标准 `MD5` / `MD5_Update` hook | **触发 0 次**（App 用自研哈希 `librubbish.so`） |

## 7. 字段语义备忘

- **watchId vs serial**（容易被问）：
  - `watchId`：服务端业务主键，40 位 hex，**不是**任何硬件字段的哈希（MD5/SHA1/SHA256 及拼接全部不命中）。所有 API 路径用它。换绑/重登**可能变**。
  - `serial`：出厂序列号，13 位字符。**绑物理硬件**，只有换机才变。
  - 结论：设备唯一性用 `serial`；调 API 用 `watchId`。
- **`powerState` 不是百分比**：它是状态（1 正常 / 0 低电），别和 `batteryLevel` 混。
- **`detectStatus` 是"运动检测"**，不是佩戴检测。
- **`createTime` 是手表采样时间**，可能比当前时间早几十分钟 —— 这不是 bug，是手表上报节奏（约 10~20 分钟一次）。
