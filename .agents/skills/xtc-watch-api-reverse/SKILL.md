---
name: xtc-watch-api-reverse
description: ha-okii 项目内专用的「小天才（OKII / com.xtc.watch）接口逆向」操作手册。当需要复核、扩展或修复本项目对 OKII 服务器的直连（加解密、签名、取定位/电量/运动状态、取手表档案、解密本地库），或者在升级 App 后接口失效需要重新抓包定位差异时使用。包含完整协议公式、端点字段字典、已确认的死路、以及一次真实逆向的全部踩坑记录。只要任务涉及本项目与 watch.okii.com / api.watch.okii.com / location.watch.okii.com 的通信，就先读这份。
---

# 小天才（OKII）接口逆向手册（ha-okii 专用）

这份文档记录的是**本项目这套集成本身**是怎么逆出来的：确切公式、确切端点、确切字段、以及已经踩过的坑。目的是让后来者（人或 agent）**不需要重新逆向**就能复核、修 bug、跟进 App 升级。

> 本文件刻意**写死本项目的一切细节、不做泛化**，目标是照着就能复现。通用逆向方法论不在本仓库。

## 0. 什么时候读这份

- 集成报签名/解密错误、`code` 不是 `000001`
- App 升级后接口变了，需要重新定位差异
- 要新增字段（比如又发现某个状态在别的接口里）
- 要复核缓存/电量/运动状态为什么是某个值
- 需要在新机器上重新抓一次凭据

## 1. 现状速览（先看这张表，别从零开始）

| 项 | 结论 |
| --- | --- |
| 加固 | SecNeo/梆梆，`classes.dex` 只有 5 个 loader stub，真实 dex 运行时解密 |
| 业务架构 | Flutter/Dart 前端 + native 加密（`libdexjni.so` 的 `Hawaii` 类） |
| 传输加密 | 每请求随机 nonce 做 AES-128-ECB 密钥；nonce 用 RSA-512 加密后放 `Eebbk-Key` 头 |
| 签名 | `MD5` 大写，GET 与 POST 公式不同（见 §2.4） |
| 凭据来源 | 从 App 自己的请求里抓：`Hawaii.codea` 的明文入参 + `SSL_write` 明文头 |
| 电池百分比 | **只在 `leftState` 的 `extra.batteryLevel`**，其他接口全是 null（见 §4.3） |
| 本地库 | SQLCipher 3 格式，密钥硬编码可解；但**库里没有实时定位**（见 §6） |
| 坐标 | 接口返回 BD-09，集成内部转 WGS84 |

## 2. 完整协议（照这个实现即可，已逐字节验证）

### 2.1 nonce

```
每请求：8 字节随机 → 16 位 hex 字符串（ASCII）
例：05b6ccdf46a744a2
```

这 16 个 ASCII 字符**同时**是：AES key、RSA 明文、签名后缀、响应解密 key。
注意：**实际密钥强度只有 64 位**（8 字节随机），不是 128 位。

### 2.2 请求体加密

```python
Base-Request-Param = base64( AES-128-ECB(nonce.encode()) + PKCS7( 公共body ) )
```

密钥是 nonce 的 **ASCII 16 字节**，不是 raw 8 字节 —— 这一点错了会一直解不出来。

公共 body（顺序、字段名都照抄，服务端会验）：

```json
{"accountId":"<mobileAccountId>","appId":"0","deviceId":"<手机deviceId>",
 "imFlag":"1","mac":"<mac>","machineId":"<machineId>","nDeviceId":"<nDeviceId>",
 "program":"android","registId":<int>,"timestamp":"YYYY-MM-DD HH:MM:SS",
 "token":"<token JSON 字符串>"}
```

### 2.3 Eebbk-Key

```
Eebbk-Key = base64( RSA-512(PKCS#1 v1.5, nonce 的 ASCII 16 字节) )
```

公钥 512 位 DER（base64），**运行时可以从 `GET /rsa` 拿最新的**，内置值是兜底：

```
MFwwDQYJKoZIhvcNAQEBBQADSwAwSAJBAL9n5AXhw1raL2B6O52LRKOcqjHydrFD4m+lFJW3xv/viRutOim4twKFlamB/edfz1KqydsMTVqsDCRiz8UuKU0CAwEAAQ==
```

### 2.4 签名 Eebbk-Sign（大写 MD5，GET 与 POST 不同）

| 类型 | 公式 |
| --- | --- |
| GET | `upper(MD5( base_url + 公共body明文 + nonce ))` |
| POST | `upper(MD5( base_url + 公共body明文 + 请求body明文 + nonce ))` |

**base_url 必须不带 `?uuid=`**（带了会 `code=000004`）。

### 2.5 POST 还要单独再加密一个 body

GET 只需要 `Base-Request-Param` 头。POST 除此之外还有一个真正的 POST body：

```
POST body = base64( AES-128-ECB(nonce) + PKCS7( gzip( 请求body ) ) )
```

请求 body 例：`{"watchId":"..."}`。
**漏掉这个 body 会得到 `code=000007`（request parameter is invalid）。**

### 2.6 响应解密

```
响应原文 = JSON 字符串（base64 密文，带引号）
解码 = base64 → AES-128-ECB(nonce) + PKCS7 → gunzip → JSON
```

### 2.7 完整请求头（与 App 抓包逐项对齐）

```
program: android
Content-Type: application/json;charset=utf-8     （POST 用 application/json; charset=UTF-8）
Device-Name: google-Pixel+4a                      ← 手机型号
Version: A_9.48.01
Accept-Language: zh-CN
App-Brand: xtc
ApkType: xtc
dataCenterCode: CN_BJ
APPGlobeZoneTime: Asia/Shanghai
Content-Encoding: gzip
App-Checksum: 5BC0663605A0B96538FC952544BBB7EF
Eebbk-Key: <见 2.3>
encrypted: encrypted
Base-Request-Param: <见 2.2>
Eebbk-Sign: <见 2.4>
Grey: 0
authId: <authId>
Cache-Control: max-stale=60
Connection: Keep-Alive
Accept-Encoding: gzip
User-Agent: okhttp/3.12.2
```

URL 还要拼 `?uuid=<32 位 hex 随机>`（不参与签名）。

## 3. 现成实现

不要在文档里重写一遍实现，直接看/改这些文件：

| 文件 | 内容 |
| --- | --- |
| `custom_components/okii/const.py` | 全部加密/签名/坐标函数 + 常量 |
| `custom_components/okii/__init__.py` | `OkiiApi`（请求层）、`OkiiCoordinator`（取数）、`parse_watch_info`、`extract_watch_fields` |
| `docs/crypto.md` | 协议摘要（面向读者，不含字段字典） |

要**独立验证**某条链路（不经 HA）时用本 skill 的脚本：

```bash
python .agents/skills/xtc-watch-api-reverse/scripts/probe.py --creds creds.json
python .agents/skills/xtc-watch-api-reverse/scripts/probe.py --creds creds.json --only rsa
```

`creds.json` 格式见脚本头部注释（就是 config entry 的 data）。

## 4. 端点与字段字典

完整版（含每个字段的含义、哪些是 null、哪些是坑）见 [`references/endpoints.md`](references/endpoints.md)。这里只列最关键的：

| 用途 | 端点 |
| --- | --- |
| 定位 | `GET location.watch.okii.com/location/{watchId}` |
| 运动/在线 | `POST api.watch.okii.com/watch-base-state-service/baseState/baseStateGet` |
| **电池百分比** | `POST api.watch.okii.com/watch-base-state-service/baseState/leftState` |
| 手表档案 | `GET watch.okii.com/watchaccount/id/{watchId}` |
| RSA 公钥 | `GET watch.okii.com/rsa` |
| **找手表响铃** | `POST location.watch.okii.com/findwatches/inform`（`isStart:1/0`） |

### 4.1 三个必须记住的死路

这三条都是"看起来对、实际永远拿不到"：

1. `GET /electricityStatistics/getBatteryDetail/{watchId}` → **`data: null`**，别再用。
2. `baseStateGet` 的 `batteryElectric` → **恒为 null**，别指望。
3. 定位响应里的 `electricity` / `motionStateServer` / `wearStatus` → **恒为 null**。

**电池百分比唯一来源是 `leftState` 的 `leftResidentList[stateType=electricState].extra.batteryLevel`。**

**充电状态查不到** —— 9 处接口/库都验证过没有「是否正在充电」字段，只有推送事件
`CHARGING_BEGIN`/`CHARGING_END`。详见 `references/endpoints.md` §5.6。
运动状态唯一来源是 `baseStateGet` 的 `detectStatus`。

## 4.2 假成功陷阱

有些接口**返回 `000001 success` 但什么都不做**：

| 接口 | 现象 |
| --- | --- |
| `POST /findWatch/playSound` | `success` 但手表不响（正确接口是 `/findwatches/inform`） |

判别方法：看 `data`。真接口会带业务数据（如响铃返回 `data: 60`），假接口 `data: null`。
**只校验 `code` 会误判成功**——集成和 MCP 工具都必须同时检查 `pushError` 和 `data`。

## 5. 凭据从哪来（不要手工抄）

集成运行时会自己学着填，但重新抓包时要走下面三条：

| 值 | 从哪抓 | 为什么能拿到 |
| --- | --- | --- |
| `accountId` / `deviceId` / `mac` / `machineId` / `nDeviceId` / `registId` / `token` | App 的 `Hawaii.codea(String,String)` **第一个入参** | 那是加密前的明文公共 body |
| `authId` / `Version` / `App-Checksum` / `User-Agent` / `Device-Name` | `SSL_write` 的明文请求头 | 头不加密 |
| `watchId` | 请求路径 `/location/{watchId}` | 路径里直接有 |

具体抓法与设备准备见 [`references/capture.md`](references/capture.md)。

> ⚠️ 标准 `MD5` / `MD5_Update` hook 在这只 App 上**触发 0 次**（它用 `librubbish.so` 的自研哈希），不要指望从签名原文抓。

## 6. 本地数据库（排查用，不是数据源）

```bash
sqlcipher <db> "PRAGMA key='2effa46b8ee34cb7bfd92a6a1020c8f6'; PRAGMA cipher_compatibility=3; SELECT name FROM sqlite_master;"
```

- **必须加 `cipher_compatibility=3`**（App 用 SQLCipher 3：kdf_iter=4000 + HMAC-SHA1 + page 1024）。不加会一直 `file is not a database`，容易误判成密钥错。
- 能开出 `encrypted_watch_3.db`（242 表）、`weichat.db`（39 表）。
- `app_database_v5.db` **是另一把密钥**，同 key 各种形式都打不开。
- `xtc_im.db` / `msre.db` 是**明文 SQLite**，直接读。
- **库里没有实时定位/电量**（`position_info`、`location_track_v2` 等全是 0 行）；有数据的是配置、`contact`（真实手机号）、`mobile_watch`（家庭绑定）、聊天记录。

## 7. 坐标系

接口返回 **BD-09**（和 `baiduLongitude`/`baiduLatitude` 一致）。转 WGS84 走 `bd09 → gcj02 → wgs84` 两步 + 迭代，实现见 `const.py: bd09_to_wgs84`。

**验证参考点**（必须精确到这个量级，偏几百米就是公式写错了）：

| 坐标 | 值 |
| --- | --- |
| BD-09 | `121.484782, 31.234327` |
| GCJ-02 | `121.478224, 31.228474` |
| WGS84 | `121.473701, 31.230416` |

**历史坑**：`gcj02→wgs84` 里 `_transform_lat` 的经纬度变量写反过，导致纬度差约 500 米，且回环验证能过、单点对比才露馅。改完必须用上面的参考点对齐。

## 8. 常见故障速查

完整排查表见 [`references/pitfalls.md`](references/pitfalls.md)。最常见的几个：

| 现象 | 原因 |
| --- | --- |
| `code=000004` | 签名用了带 `?uuid=` 的完整 URL |
| `code=000003` | 公共 body 缺字段（尤其 `token`） |
| `code=000007` | POST 漏了加密后的 POST body |
| 解密乱码 / 解压失败 | AES 密钥用了 raw 8 字节而不是 nonce 的 ASCII 16 字节 |
| 电量一直 unknown | 用了 `baseStateGet.batteryElectric`（恒 null） |
| 抓包日志里看不到明文 body | 该看 `CODEA_IN1`（`Hawaii.codea` 入参），不是 `SSL_WRITE` |

## 9. 验证清单（改完必须全过）

1. `probe.py --only rsa` → 返回 `publicKey`，且与内置兜底一致（若不一致说明服务端轮换了公钥，实现应能自适应）
2. `probe.py` 全量 → 定位有经纬度、`baseStateGet` 有 `detectStatus`、`leftState` 有 `batteryLevel`
3. 定位经纬度落在参考点 ±50 米内，且 BD-09 与 `baidu*` 字段一致
4. 电量百分比与 App 定位页电池图标的绿色填充比例吻合
5. HA 侧：`sensor.<serial>_dian_liang` 有数值、`device_tracker.<serial>` 在 `home`、设备注册表 `identifiers` 是 `(okii, serial)`

## 10. 参考文件

- [`references/protocol.md`](references/protocol.md) —— 协议逐字节细节 + 变体排查（含 `code` 码语义）
- [`references/endpoints.md`](references/endpoints.md) —— 全部端点与字段字典、死路清单
- [`references/capture.md`](references/capture.md) —— 抓包环境搭建、模块部署、如何取凭据
- [`references/pitfalls.md`](references/pitfalls.md) —— 踩坑记录与排查决策树
