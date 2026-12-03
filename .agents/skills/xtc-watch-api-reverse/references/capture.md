# 抓包环境搭建与凭据提取

本文件是"如果要从零重新抓一次"的完整步骤。**日常改代码不需要走这套**，只有当 App 升级导致接口失效、或者要在新设备上复现时才用。

> 环境原则：**逆向/分析在开了 root 的 arm64 模拟器里做；真机只做已验证成果的部署与验收。** 不要在真机上反复试 hook、改 lib 目录。

## 1. 设备与工具

| 项 | 要求 |
| --- | --- |
| 设备 | **arm64** 模拟器（这类壳只检测 x86）或已 root 的真机 |
| 系统版本 | 与目标机一致（用 `getprop ro.build.version.release/sdk` 现查，不要写死） |
| App 版本 | 与被复现的版本一致（当前 v9.48.01） |
| 工具 | `adb`、`ndk-build`（NDK）、`jadx`、`sqlcipher`、`patchelf`（自注入时用） |

## 2. 注入模块（抓明文的唯一可行路径）

App 走 Dart `HttpClient`，**默认 DIRECT 绕过系统代理**，所以系统代理 + 自签 CA 抓不到。必须在其进程内 hook `SSL_write`。

抓包用的 Zygisk 模块（模块 id `xtc_ssl_capture`，源码不在本仓库，放在自己的模块源码目录）：

```bash
cd <抓包模块源码目录>/zygisk
$NDK/ndk-build NDK_PROJECT_PATH=. \
  APP_BUILD_SCRIPT=./jni/Android.mk \
  NDK_APPLICATION_MK=./jni/Application.mk

adb push libs/arm64-v8a/libxtccap.so /data/local/tmp/
adb shell "su -c 'cp /data/local/tmp/libxtccap.so /data/adb/modules/xtc_ssl_capture/zygisk/arm64-v8a.so'"
adb reboot          # ← 必须重启设备，见 §5
```

模块行为：
- `onLoad` 在每个 app 进程里都会调（Zygisk 机制），但只有 `com.xtc.watch` 会真正装 hook。
- 目标进程里 hook：`SSL_read` / `SSL_write`、`MD5`/`MD5_Update`/`MD5_Final`、`EVP_DigestUpdate`/`Final_ex`、`RSA_encrypt`/`EVP_PKEY_encrypt`、`EVP_DecryptUpdate`/`Final_ex`，以及 `Hawaii` 的 `codea`/`codec`/`decodeb`/`d`。
- 日志写到 `/data/local/tmp/xtc_ssl.log`（会很大，几十分钟能到几十 MB，注意拉取时机）。

## 3. 触发一次完整请求

```bash
adb shell am start -n com.xtc.watch/.MainActivity
# 等界面出来，再点底部「定位」tab（本机 1080x2340 上是 (324,2238)）
adb shell input tap 324 2238
sleep 12
```

进定位页会触发：定位、`baseStateGet`、`leftState`、`bottomCard`、手表档案等一串请求。

## 4. 取凭据（三个来源，别只看一个）

```bash
adb shell "su -c 'grep -a -A2 \"CODEA_IN1\" /data/local/tmp/xtc_ssl.log | head -6'"
```

| 要找的值 | grep 什么 | 长什么样 |
| --- | --- | --- |
| `accountId`/`deviceId`/`mac`/`machineId`/`nDeviceId`/`registId`/`token` | `CODEA_IN1` | 一整行明文 JSON，含 `"token":"{\"accountId\":..."` |
| `authId` | `authId: ` | 纯数字 |
| `Version`/`App-Checksum`/`User-Agent`/`Device-Name` | 对应头名 | 字符串 |
| `watchId` | `/location/` | 路径里的 40 位 hex |

**注意**：`CODEA_IN1` 是 `Hawaii.codea(String,String)` 的第一个入参，也就是**加密前的明文公共 body**。这是唯一能拿到 `token` 的地方——`SSL_write` 里只看到加密后的 `Base-Request-Param`。

## 5. 那个必须记住的坑：模块 .so 要重启设备

替换 `/data/adb/modules/xtc_ssl_capture/zygisk/arm64-v8a.so` 之后：

- ❌ `am force-stop` + 重启 App **不生效**
- ✅ **必须 `adb reboot`**

原因：Zygisk 在 **zygote 启动时**就把模块读入并缓存，换磁盘上的文件不影响已缓存的副本。这个坑当时浪费了三轮排查——改完模块发现"行为没变"，先怀疑这条。

## 6. 独立验证（不经 HA）

```bash
python .agents/skills/xtc-watch-api-reverse/scripts/probe.py --creds creds.json
```

`creds.json` 就是 config entry 的 `data`：

```json
{
  "watch_id": "<watchId>",
  "account_id": "<mobileAccountId>",
  "auth_id": "<authId>",
  "device_id": "<手机deviceId>",
  "mac": "<phoneMac>",
  "machine_id": "<machineId>",
  "n_device_id": "<nDeviceId>",
  "regist_id": <registId>,
  "token": "{\"accountId\":\"<authId>\",...}"
}
```

脚本会依次打 `/rsa`、`/watchaccount`、`/location`、`baseStateGet`、`leftState`，把每个响应的关键字段打出来。任何一条 `code != 000001` 就直接暴露了是哪一环出问题。

## 7. 本地库（可选，一般不需要）

```bash
adb shell "su -c 'cp /data/data/com.xtc.watch/databases/encrypted_watch_3.db /data/local/tmp/ && chmod 644 /data/local/tmp/*.db'"
adb pull /data/local/tmp/encrypted_watch_3.db
sqlcipher encrypted_watch_3.db "PRAGMA key='2effa46b8ee34cb7bfd92a6a1020c8f6'; PRAGMA cipher_compatibility=3; SELECT name FROM sqlite_master;"
```

用途仅限排查（比如确认某个字段是不是本地缓存）。**库里没有实时定位和电量**，不要指望用它替代接口。
