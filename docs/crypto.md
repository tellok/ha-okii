# OKII（小天才）加解密逆向记录

目标：让 HA 直连 OKII 服务器请求手表定位，复刻 App 的加解密。

> 本文已是**最终验证版**。早期记录里"AES 密钥固定为 `f92622856dad479e`、Eebbk-Key 加密响应密钥 `8508d0cbcd5541ec`"的说法**已被推翻**——实际密钥是每请求随机生成的 nonce。

## 核心：每请求随机 nonce

每个请求生成 **8 字节随机 → 16 位 hex 字符串（ASCII）**，例如 `05b6ccdf46a744a2`。

这一个 nonce 同时承担四个作用：

1. `Eebbk-Sign` 的 MD5 输入后缀
2. `Eebbk-Key` 里 RSA 加密的明文
3. 请求体 AES 的密钥
4. 响应 AES 的密钥

抓包能看到 `RSA_public_encrypt(flen=16, from="05b6ccdf46a744a2")`——即 RSA 的明文就是这 16 字节 ASCII nonce。

## 1. 请求头与请求体

### 完整请求头（对齐 App 抓包）

App 全部业务接口（定位 / baseStateGet / leftState / watchaccount…）用的是同一套头，`User-Agent` 统一为 **`okhttp/3.12.2`**：

```
program: android
Content-Type: application/json;charset=utf-8   （POST 为 application/json; charset=UTF-8）
Device-Name: google-Pixel+4a        ← 手机型号，换机时会变
Version: A_9.48.01
Accept-Language: zh-CN
App-Brand: xtc
ApkType: xtc
dataCenterCode: CN_BJ
APPGlobeZoneTime: Asia/Shanghai
Content-Encoding: gzip
App-Checksum: 5BC0663605A0B96538FC952544BBB7EF
Eebbk-Key: …                         ← RSA(nonce)
encrypted: encrypted
Base-Request-Param: …                ← AES(nonce, 公共body)
Eebbk-Sign: …                        ← MD5
Grey: 0
authId: <authId>
Cache-Control: max-stale=60
Connection: Keep-Alive
Accept-Encoding: gzip
User-Agent: okhttp/3.12.2
```

> 自建客户端（HA 集成 / 任何 MCP 直连）都应带上 **同一个 `User-Agent: okhttp/3.12.2`** 和上面这套头，避免与 App 的请求特征不一致被风控挑出来。`Device-Name` 可按实际情况填手机型号。

### Base-Request-Param（公共 body）

- 明文：公共 JSON body（accountId/appId/deviceId/imFlag/mac/machineId/nDeviceId/program/registId/timestamp/token）。
- 加密：**AES-128-ECB(nonce 的 ASCII 16 字节) + PKCS7** → base64。
- 注意密钥是 nonce 的 **ASCII 字符**（16 字节），不是 raw 8 字节。

### Eebbk-Key

- `RSA-512 + PKCS#1 v1.5` 加密 nonce 的 ASCII 16 字节 → base64。
- RSA 公钥（512 位，DER SubjectPublicKeyInfo，base64，App 内置）：
  ```
  MFwwDQYJKoZIhvcNAQEBBQADSwAwSAJBAL9n5AXhw1raL2B6O52LRKOcqjHydrFD4m+lFJW3xv/viRutOim4twKFlamB/edfz1KqydsMTVqsDCRiz8UuKU0CAwEAAQ==
  ```
- 因 PKCS#1 v1.5 随机填充，`Eebbk-Key` 每次不同。

### POST 接口的请求体（单独再加密一次）

GET 接口只需要 `Base-Request-Param` 头。POST 接口（`baseStateGet` / `leftState`）除此之外还有真正的 POST body：

```
POST body = AES-128-ECB(nonce) + PKCS7( gzip( 请求体 JSON ) )  → base64
```

例如 `baseStateGet` 的请求体是 `{"watchId":"..."}`，先 gzip 再用同一个 nonce 加密。

## 2. 签名 Eebbk-Sign（大写 MD5）

| 请求类型 | 公式 |
|---|---|
| GET | `MD5(不带 ?query 的 base_url + 公共body明文 + nonce)` |
| POST | `MD5(不带 ?query 的 base_url + 公共body明文 + 请求body明文 + nonce)` |

要点：
- 用 **base_url（不含 `?uuid=`）** 参与签名。
- 结果是 **大写** 32 位 hex。

实测验证：`baseStateGet` 的 sign = `MD5("https://api.watch.okii.com/.../baseStateGet" + 公共body + '{"watchId":"..."}' + nonce)` 与抓包完全一致。

## 3. 响应解密

响应是 JSON 字符串包裹的 base64 密文，解密链：

```
base64 → AES-128-ECB(nonce ASCII) + PKCS7 → gzip 解压 → JSON
```

## 4. 表单接口（登录相关，另一套）

`account.okii.com` 的 `/app/rsakey`、`loginV3` 用另一套表单签名：

```
sign = MD5(完整URL + 按 key 字典序的 "key=value" 用 "##" 连接 + secret)，小写
```

secret 按 appId 取 App 内置的 getter 值（appId=11 → `LKyF8jThHbZfUeTP`）。

## 5. 坐标系

接口返回 **BD-09**（与 `baiduLongitude`/`baiduLatitude` 一致），HA 需要 WGS84：

`bd09 → gcj02 → wgs84` 两步 + 迭代。注意 `gcj02→wgs84` 的 `dlat` 公式里经纬度变量极易写反（写反会偏几百米）。

参考点：BD-09 `113.900399,22.48916` → GCJ-02 `113.893934,22.482902` → WGS84 `113.889060,22.485953`。

## 6. 用到的端点

| 用途 | 方法与路径 | 关键字段 |
|---|---|---|
| 定位 | `GET location.watch.okii.com/location/{watchId}` | `latitude`/`longitude`/`radius`/`createTime` |
| 运动/在线 | `POST api.watch.okii.com/watch-base-state-service/baseState/baseStateGet` | `detectStatus`/`onlineStatus`/`powerState` |
| 电量百分比 | `POST api.watch.okii.com/watch-base-state-service/baseState/leftState` | `leftResidentList[stateType=electricState].extra.batteryLevel` |
| 手表档案 | `GET watch.okii.com/watchaccount/id/{watchId}` | `name`/`model`/`firmware`/`serial` |

> 注意：`baseStateGet` 里的 `batteryElectric`、定位里的 `electricity`、`getBatteryDetail` 的 `data` **实测全是 null**，电量百分比只在 `leftState` 里。
