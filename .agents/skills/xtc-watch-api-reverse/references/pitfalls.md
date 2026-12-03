# 踩坑记录与排查决策树

本文件按"现象 → 原因 → 怎么确认 → 怎么修"组织。都是本项目真实踩过的。

## 目录

- [1. 按错误码排查](#1-按错误码排查)
- [2. 数据不对（能连通但值错/为空）](#2-数据不对能连通但值错为空)
- [3. 抓包侧问题](#3-抓包侧问题)
- [4. HA 侧问题](#4-ha-侧问题)
- [5. 一次真实事故的时间线](#5-一次真实事故的时间线)

---

## 1. 按错误码排查

### `code = 000004`

**原因**：签名不匹配。最常见是 `base_url` 带了 `?uuid=`。

**确认**：把签名输入的 `base_url` 打印出来，确认不含 `?`。

**修**：签名永远用"去掉 query 的完整 URL"，请求 URL 才拼 `?uuid=`。

### `code = 000003`

**原因**：公共 body 字段不完整。最常见是缺 `token`，其次 `accountId`/`registId`。

**确认**：解密自己发出的 `Base-Request-Param`，和 App 抓到的 `CODEA_IN1` 逐字段 diff。

### `code = 000007`

**原因**：POST 接口漏了"加密后的 POST body"。

**确认**：GET 只需要头；POST 必须**额外**发一个 body：`b64(AES(nonce, gzip({"watchId":...})))`。

**修**：见 `SKILL.md` §2.5。这一条最容易漏，因为 GET 接口没有 body 习惯。

### `code = 000001` 但 `data` 是 null

**原因**：接口本身对这只手表不返回数据（见 `references/endpoints.md` §6 死路清单）。

**修**：换接口。电量必须走 `leftState`。

---

## 2. 数据不对（能连通但值错/为空）

### 电量一直 `unknown`

**原因**：用了 `baseStateGet.batteryElectric` 或 `getBatteryDetail` —— 两者都是 null。

**修**：用 `leftState` → `leftResidentList[stateType=="electricState"].extra.batteryLevel`。

**校验**：拿到的百分比应和 App 定位页电池图标绿色填充比例肉眼吻合。

### 定位偏几百米

**原因**：`gcj02→wgs84` 里 `_transform_lat(lng, lat)` 的经纬度变量写反。

**陷阱**：回环验证（WGS84→GCJ02→BD09 还原）**能过**，只有和参考点单点对比才露馅。

**校验**：

| 坐标 | 值 |
| --- | --- |
| BD-09 | `121.484782, 31.234327` |
| GCJ-02 | `121.478224, 31.228474` |
| WGS84 | `121.473701, 31.230416` |

### `serial` 取不到 → 设备唯一键退回 watchId

**原因**：`parse_watch_info` 只处理了 `data` 是数组的情况，但 `/watchaccount` 实际返回**对象**。

**修**：两种形态都兼容（`isinstance(data, list)` 取 `data[0]`，`isinstance(data, dict)` 直接用）。

### 设备名变成 `小天才 <旧watchId前8>`

**原因**：同上（`item` 为空 → `serial` 回退成 watchId）。

**另一个可能**：`UnboundLocalError` —— 在 `serial` 赋值前就在 `name` 里用了它，异常被 `async_load_device_info` 的 try/except 吃掉，表现为"静默退回 watchId"。

**排查**：开 `custom_components.okii: debug`，看有没有 `拉取手表档案失败，退回 watchId`。

### 实体 ID 出现双重前缀（如 `<serial-slug>_<旧watchId前8>_dian_liang`）

**原因**：旧前缀匹配顺序错。匹配集合里有 `<昵称slug>` 和 `<昵称slug>_<旧watchId前8>`，若短的先命中，就会把 `<旧watchId前8>` 当成后缀保留。

**修**：匹配前缀时**按长度降序**排序后再匹配。

---

## 3. 抓包侧问题

### 日志里看不到明文 body

**原因**：`SSL_write` 抓到的请求 body 是加密的（`Base-Request-Param`）。

**修**：看 `CODEA_IN1`（`Hawaii.codea` 的入参）——那才是明文。

### `MD5` / `MD5_Update` hook 从来不触发

**原因**：这只 App 的签名不用标准 MD5，而是 `librubbish.so` 里的自研哈希（`xtc_sha1`）。

**结论**：别指望从签名原文抓 token。走 `codea` / `SSL_write`。

### 改了模块 .so 但行为没变

**原因**：Zygisk 在 zygote 启动时缓存模块。

**修**：`adb reboot`。只重启 App 无效。

### 日志文件越来越大（几十 MB）

**原因**：模块把每个 `SSL_write`/`SSL_read`、每个 `NewStringUTF` 都写日志。

**对策**：抓够就 `adb pull` 下来本地 grep；不要长时间挂着。

### 抓不到 App 的流量（系统代理无效）

**原因**：Dart `HttpClient` 默认 DIRECT。

**修**：只能进程内 hook（本项目的 Zygisk 模块），或路由层透明代理（未验证）。

---

## 4. HA 侧问题

### 集成能加载但实体 `unknown`

**排查顺序**：

1. 看 `custom_components.okii: debug` 日志里有没有 `Finished fetching ... success: True`
2. 没有 → 请求失败了；开 debug 看异常
3. 有但实体 unknown → 检查该字段是不是死路（见 `endpoints.md` §6）
4. 实体 ID 变了 → 查 `实体 id 统一前缀: ...` 日志

### 加集成后多出两套设备/实体

**原因**：`identifiers` 从 `(okii, watchId)` 改成 `(okii, serial)` 时，若没有迁移设备注册表，HA 会认为新设备。

**修**：停 HA → 直接改 `.storage/core.device_registry` 里该设备的 `identifiers` → 启 HA。这样不产生孤儿设备。

### 设备名/实体 ID 不符合预期

- 设备名 = `<手表昵称> (<serial>)`
- 实体 ID 前缀 = `slugify(serial)`（如 `<serial-slug>`）
- 用户手动改过名的实体**不会被重命名**（代码只处理"看起来是自动生成"的 ID）

---

## 5. 一次真实事故的时间线

记录一次"为什么改了模块却不生效"的排查，作为反面教材：

1. 改了 `xtc_api.cpp`，`ndk-build` 成功
2. push + `cp` 到 `/data/adb/modules/xtc_ssl_capture/zygisk/arm64-v8a.so`
3. `am force-stop com.xtc.watch` + 重新拉起 → **行为没变**
4. 校验 md5：本地与设备上的一致 → 排除推送失败
5. 检查 `logcat`：新加的 `LOGI` 一行都没出现 → 说明跑的还是旧代码
6. `strings` 确认新符号在 .so 里 → 文件是对的
7. 结论：**Zygisk 在 zygote 启动时就把模块载入了**，换文件不影响已加载的副本
8. `adb reboot` → 一次成功

**教训**：改 Zygisk 模块后，"行为没变"的第一嫌疑永远是"没重启设备"，别去怀疑代码。
