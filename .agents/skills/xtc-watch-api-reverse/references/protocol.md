# 协议逐字节细节

本文件是 `SKILL.md` §2 的展开。所有内容都在 `com.xtc.watch` v9.48.01 上实测通过。

## 1. 一次完整请求的构造顺序

```
1) nonce = hex(urandom(8))                       → 16 字符 ASCII
2) common = json.dumps(公共body, separators=(",", ":"))    ← 不能有空格
3) headers["Base-Request-Param"] = b64(AES-ECB(nonce, common))
4) headers["Eebbk-Key"]          = b64(RSA-512-PKCS1(nonce))
5) headers["Eebbk-Sign"]         = sign(...)     ← 见 §2
6) url = base_url + "?uuid=" + hex(urandom(16))
7) 仅 POST：body = b64(AES-ECB(nonce, gzip(请求body)))
8) 发请求 → 响应是 JSON 字符串（带引号的 base64）
9) 解：json.loads → b64decode → AES-ECB 解密 → 去 PKCS7 → gunzip → json.loads
```

**关键顺序点**：`Eebbk-Sign` 里的 body 明文必须是**未压缩、未加密**的那份；`Base-Request-Param` 与签名用的是同一份 `common`。

## 2. 签名

```python
import hashlib

# GET
sign = hashlib.md5((base_url + common + nonce).encode()).hexdigest().upper()

# POST
sign = hashlib.md5((base_url + common + post_body + nonce).encode()).hexdigest().upper()
```

- `base_url` = 去掉 `?uuid=...` 的完整 URL，例如
  `https://api.watch.okii.com/watch-base-state-service/baseState/baseStateGet`
- 结果 **大写** 32 位 hex。
- 公开的验证方法：hook `SSL_write` 抓到 `Eebbk-Sign`，再用本地实现复算比对 —— 必须一致。

### 为什么 GET/POST 公式不同

POST 的 `Eebbk-Sign` 覆盖了"公共 body + 请求 body"，相当于把整个语义都签进去；GET 没有独立请求 body，所以只签公共 body。

## 3. 加密用到的坑

| 坑 | 说明 |
| --- | --- |
| 密钥是 nonce 的 ASCII | 16 个字符 = 16 字节 key。把 8 字节随机当 raw key 用会解不出来 |
| ECB 无 IV | 不要试图加 IV，App 就是 ECB |
| PKCS7 块大小 16 | `PKCS7(128)` |
| 响应一定 gzip | 解完 AES 还要 gunzip；少数情况没压缩时可尝试直接用明文兜底 |
| POST body 是 gzip 后再 AES | 顺序不能反：`AES(gzip(x))`，不是 `gzip(AES(x))` |

## 4. 服务端返回码语义（实测归纳）

| code | 含义 | 触发条件 |
| --- | --- | --- |
| `000001` | 成功 | — |
| `000003` | 参数不完整 | 公共 body 缺字段（最常缺 `token` / `accountId`） |
| `000004` | 签名不匹配 | 签名用了带 `?uuid=` 的 URL；或 body 与 `Base-Request-Param` 不一致 |
| `000007` | request parameter is invalid | POST 接口漏了加密后的 POST body；或该接口不接受这份 body |

排查顺序建议：先怀疑 URL（`000004`），再怀疑 body 完整性（`000003`/`000007`）。

## 5. 响应形态的二义性

- 业务接口：`data` 有时是**对象**、有时是**数组**。
  - `/location/{watchId}` → `data` 是**对象**（第一批定位数据）—— 实际是数组里取第一项时也要兼容对象形态。
  - `/watchaccount/id/{watchId}` → `data` 实测是**对象**（不是数组）。
  - `leftState` → `data.leftResidentList` 是数组。
  - 历史定位 `/location/multilocation` → `data` 是**数组**。

  解析时**两种形态都要兼容**，否则会静默拿到空数据（本项目就踩过：`parse_watch_info` 只处理数组 → `serial` 取空 → 设备唯一键退回 watchId）。

## 6. HTTP 细节

- 全部 HTTP/1.1 + `Connection: Keep-Alive`。
- `Content-Encoding: gzip` 是固定头，但 **GET 请求实际没有 body**，这个头是 App 的习惯性写法，照发即可。
- 响应 body 是 **JSON 字符串**（即一个带引号的字符串，内容是 base64），不是裸 base64。
- 部分接口的响应 `desc` 是 `null` 而不是 `"success"`（例如 `baseStateGet`、`leftState`），**不要用 desc 判断成功**，只认 `code`。

## 7. TLS 与传输

- 业务域名全部 HTTPS。
- App 走 Dart `HttpClient`，默认 **DIRECT 绕过系统代理**，所以「装系统 CA + 设全局代理」抓不到它的流量。
- 可行的抓法只有两种：
  1. 在 App 进程内 hook `SSL_write`/`SSL_read`（本项目用 Zygisk 模块）；
  2. 走路由层透明代理（需自签 CA 且 App 不 pinning，未验证）。

本项目采用方案 1。

## 8. 与登录流程的关系（本集成不需要）

- 账号登录走另一套：`account.okii.com` 的 `/app/rsakey` + `/app/loginV3`，表单签名是
  `MD5(完整URL + 按 key 字典序的 "k=v" 用 "##" 连接 + secret)` 小写。
- secret 是 App 内置 getter（`geta` 等），只在登录时需要。
- **本集成不登录**：token 由用户在配置里填，或由注入模块从 App 运行时学到。
- 因此 `GETTER_VALUES`（7 个 getter）在集成里已删除，不要重新加回来。

## 9. 账号域 API（account.okii.com）—— 登录用

与业务 API 完全不同的一套：**表单编码 + 另一套签名**。

### 9.1 账号域表单签名（已破解，实测可复现）

```
sign = lower( MD5( url + "k1=v1##k2=v2##..." + secret ) )
```

- `url`：完整地址，如 `https://account.okii.com/app/rsakey`（**不带 query**）
- `k1=v1##k2=v2`：参与签名的参数**按 key 字典序**，用 `##` 连接，**不含 `sign` 本身**
- `secret` = App 内置 getter `geta` = `LKyF8jThHbZfUeTP`
- url 与 kv 串之间**没有分隔符**，直接拼接
- 结果 **小写** 32 位 hex

实测校验：用参数 `appId=11`、`mac=<deviceId>`、`timestamp=2026-12-02 24:18:46`
复算出 `90f3a533a2f1fe8bb2550c49a071283a`，与抓包中 App 发出的 `sign` 完全一致。

### 9.2 请求头

```
Content-Type: application/x-www-form-urlencoded
User-Agent: Dalvik/2.1.0 (Linux; U; Android <版本>; <机型> Build/<build>)
Accept-Encoding: gzip
```

注意 UA 是 **Dalvik**，不是业务 API 的 `okhttp/3.12.2`。

### 9.3 已打通的接口

| 接口 | 说明 |
| --- | --- |
| `POST /app/rsakey` | 参数 `appId=11&mac=<deviceId>&timestamp=...`，返回 1024 位 RSA 公钥（base64 DER） |
| `POST /app/loginV3` | 登录（见下） |
| `POST /app/accountLoginInfo` | 登录后拉账号信息，用 `EncryptType`/`EncryptKey` 头 |
| `POST /app/sendRandCodeV2` | 发短信验证码 |
| `POST /app/login/modes` | 登录方式（参数未知，返回 `000005 参数错误`） |

### 9.4 loginV3 的参数框架（已确认）

服务端会按顺序报缺：

| 缺什么 | 返回 |
| --- | --- |
| `days` | `000002` + `Optional int parameter 'days' is present but cannot be translated into a null value` |
| `deviceId` | `010307 设备ID为空` |
| 密码不对 | `010402 账号名或密码错误` |

即参数框架是：`appId` / `loginName` / `password` / `encryptType` / `mac` /
`deviceId` / `nDeviceId` / `days` / `timestamp` / `sign`。

### 9.5 ❌ 未解决：密码编码

**试过 14 种组合全部返回 `010402 账号名或密码错误`**：

- 明文 / `RSA-512(b64|hex)` / `RSA-1024(b64|hex)` / `RSA(md5)` / `md5 明文`
- `EncryptType=0/1`、加 `EncryptKey` 头 + AES 加密密码
- `loginName` 用手机号 / `userName` / `accountId`
- `days=30/-1/365`

`/app/accountLoginInfo` 的抓包显示账号域用的是
`EncryptType: 1` + `EncryptKey`（RSA 加密的 AES 密钥，base64 129 字节）+ 整体加密 body，
但把同样方案套到 `loginV3` 会 HTTP 500。**登录页是原生 `com.xtc.account.activity.LoginActivity`，
相关类是 `com.xtc.account.http.RsaHttpService`，需要从这里继续逆。**

**下一步只有两条路**：抓一次 App 真实登录请求，或用第二个 Android 用户/模拟器装一份 App 登录抓包。

### 9.6 模拟器抓包环境（已搭好，可直接复用）

AVD `xtc`：Android 14 / API 34 / arm64。

```bash
emulator -avd xtc -writable-system -no-snapshot -no-boot-anim &
adb -s emulator-5554 root                    # userdebug，可以直接 root
adb -s emulator-5554 remount                 # -writable-system 启动后 /system 是 overlay 可写
curl -s http://127.0.0.1:8000/cgi-bin/rootca -o /tmp/whistle_ca.pem   # whistle 已在 8000 跑
HASH=$(openssl x509 -inform PEM -subject_hash_old -in /tmp/whistle_ca.pem | head -1)
adb -s emulator-5554 push /tmp/whistle_ca.pem /system/etc/security/cacerts/$HASH.0
adb -s emulator-5554 shell 'chmod 644 /system/etc/security/cacerts/*.0; stop; start'
adb -s emulator-5554 shell 'settings put global http_proxy 10.0.2.2:8000'
```

登录页路径：启动 App → 同意隐私协议 → `Register/Login` → 登录页底部
**「Login with accout and password」** → 填手机号 + 密码 → 勾协议 → Login。

⚠️ 实测：点了「Login」只弹 toast、**whistle 一条请求都没抓到**，说明这条路径没真正发出网络请求
（可能是协议勾选状态没被 App 认可，或该页面走了不走系统代理的通道）。
下一步建议改用 **patchelf 自注入**（`patchelf --add-needed libhook.so libc++_shared.so`，让 App 进程启动时加载自己的 hook 库）在模拟器进程内 hook SSL，
不走代理、也不依赖 UI 自动化。
