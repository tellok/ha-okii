"""常量、坐标换算与 OKII 请求加密。"""
from __future__ import annotations

import base64
import gzip
import math

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives import serialization

DOMAIN = "okii"

# config flow 参数
CONF_WATCH_ID = "watch_id"
CONF_ACCOUNT_ID = "account_id"
CONF_AUTH_ID = "auth_id"
CONF_DEVICE_ID = "device_id"
CONF_MAC = "mac"
CONF_MACHINE_ID = "machine_id"
CONF_N_DEVICE_ID = "n_device_id"
CONF_REGIST_ID = "regist_id"
CONF_TOKEN = "token"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_LOCATION_REFRESH_INTERVAL = "location_refresh_interval"
CONF_DEVICE_NAME = "device_name"
CONF_APP_DEVICE_NAME = "app_device_name"

DEFAULT_SCAN_INTERVAL = 60
DEFAULT_LOCATION_REFRESH_INTERVAL = 1200

# OKII 服务端点
HOST = "https://location.watch.okii.com"
RSA_PATH = "/rsa"
LOCATION_PATH = "/location/{watch_id}"
REQUEST_LOCATION_PATH = "/sensor-data-fusion-service/realTimeData/subMultiWatchRealTimeData"

# 手表基础状态（运动/在线）：POST 到 api.watch.okii.com，请求体单独 AES(nonce,gzip({watchId}))
BASE_STATE_HOST = "https://api.watch.okii.com"
BASE_STATE_PATH = "/watch-base-state-service/baseState/baseStateGet"

# 左侧状态卡（真正的电量百分比来源）：同 host，POST 同一形式
LEFT_STATE_PATH = "/watch-base-state-service/baseState/leftState"

# 手表档案（型号/固件/序列号/昵称）：GET watch.okii.com
# 找手表响铃（对应 App 找手表页的「播放声音」）
# 注意：不是 /findWatch/playSound —— 那个路径也会返回 000001 success 但什么都不做
# （假成功）。真正生效的是下面这个，body {"isStart":1|0,"watchId":...}，
# 成功时 data 是响铃时长（秒，实测 60）。
FIND_WATCH_HOST = "https://location.watch.okii.com"
FINDWATCHES_PATH = "/findwatches/inform"

WATCH_INFO_HOST = "https://watch.okii.com"
WATCH_INFO_PATH = "/watchaccount/id/{watch_id}"

# 固定请求头（对齐 App 抓包，见 docs/crypto.md）
APP_CHECKSUM = "5BC0663605A0B96538FC952544BBB7EF"
VERSION = "A_9.48.01"
# App 实际发送的 UA：okhttp/3.12.2（全部业务接口一致）
USER_AGENT = "okhttp/3.12.2"
# App 实际发送的 Device-Name（手机型号）；用户换机时可覆盖
DEFAULT_APP_DEVICE_NAME = "google-Pixel+4a"
ACCEPT_LANGUAGE = "zh-CN"
DATA_CENTER_CODE = "CN_BJ"
GLOBE_ZONE_TIME = "Asia/Shanghai"

# 随机密钥 nonce：每请求生成 8 字节随机 → 16 位 hex 字符串（ASCII）。
# 该 nonce 同时用于：Eebbk-Sign 的 MD5 后缀、Eebbk-Key 的 RSA 明文、请求/响应 AES-128-ECB 的密钥。
# 实测：RSA_public_encrypt(flen=16, from="05b6ccdf46a744a2")；Base-Request-Param 用该 ASCII 16 字节作 key 解密得到明文 json。

# RSA 公钥兜底值（实测与 GET /rsa 返回的 data.publicKey 一致）。
# 运行时优先用 /rsa 下发的最新值，这里只是拿不到时的兜底。
RSA_PUBLIC_KEY_B64 = (
    "MFwwDQYJKoZIhvcNAQEBBQADSwAwSAJBAL9n5AXhw1raL2B6O52LRKOcqjHydrFD"
    "4m+lFJW3xv/viRutOim4twKFlamB/edfz1KqydsMTVqsDCRiz8UuKU0CAwEAAQ=="
)



def generate_nonce() -> str:
    """生成随机密钥 nonce：8 字节随机 → 16 位 hex 字符串。"""
    import os
    return os.urandom(8).hex()


def aes_encrypt_ecb(plaintext: bytes, nonce: str) -> str:
    """请求体加密：AES-128-ECB(nonce 的 ASCII 16 字节) + PKCS7，返回 base64。

    注意：密钥是 nonce 的 ASCII 字符（16 字节），不是 raw 8 字节。
    """
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(nonce.encode()), modes.ECB())
    enc = cipher.encryptor()
    return base64.b64encode(enc.update(padded) + enc.finalize()).decode()



def rsa_encrypt_eebbk_key(nonce: str, pubkey_b64: str | None = None) -> str:
    """生成 Eebbk-Key 头：RSA-512 + PKCS#1 v1.5 加密 nonce 的 ASCII 16 字节 → base64。

    实测：RSA_public_encrypt(flen=16, from="05b6ccdf46a744a2")，即明文是 nonce 的 ASCII 字符串。
    pubkey_b64 为 /rsa 接口下发的公钥；不传则用内置兜底值。
    """
    pub = serialization.load_der_public_key(base64.b64decode(pubkey_b64 or RSA_PUBLIC_KEY_B64))
    ct = pub.encrypt(nonce.encode(), asym_padding.PKCS1v15())
    return base64.b64encode(ct).decode()


def aes_decrypt_response(data: bytes, nonce: str) -> bytes:
    """解密响应 body：AES-128-ECB(nonce 的 ASCII 16 字节) + PKCS7 + gzip。"""
    cipher = Cipher(algorithms.AES(nonce.encode()), modes.ECB())
    dec = cipher.decryptor()
    raw = dec.update(data) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    raw = unpadder.update(raw) + unpadder.finalize()
    return gzip.decompress(raw)



def eebbk_header_sign(url: str, json_body: str, nonce: str) -> str:
    """计算加密接口的 Eebbk-Sign 头：MD5(url + json明文body + nonce) 大写。

    实测验证：MD5("https://watch.okii.com/rsa" + '{"appId":"0",...}' + "05b6ccdf46a744a2") 大写。
    """
    import hashlib

    return hashlib.md5((url + json_body + nonce).encode()).hexdigest().upper()


def eebbk_post_sign(url: str, common_body: str, post_body: str, nonce: str) -> str:
    """POST 接口的 Eebbk-Sign：MD5(url + 公共body + 请求body + nonce) 大写。

    实测验证：baseStateGet 的 sign = MD5(base_url + 公共body + '{"watchId":"..."}' + nonce)。
    """
    import hashlib

    return hashlib.md5((url + common_body + post_body + nonce).encode()).hexdigest().upper()


def aes_encrypt_gzip(plaintext: bytes, nonce: str) -> str:
    """POST 请求体：gzip 压缩后再 AES-128-ECB(nonce ASCII) + PKCS7，返回 base64。"""
    return aes_encrypt_ecb(gzip.compress(plaintext), nonce)


def bd09_to_wgs84(lon: float, lat: float) -> tuple[float, float]:
    """百度 bd09ll 坐标转 WGS84（bd09 → gcj02 → wgs84，两步 + 迭代）。

    注意：接口返回的 longitude/latitude 实际是百度坐标系（bd09），
    与返回里的 baiduLongitude/baiduLatitude 一致；HA 需要 WGS84。
    """
    a = 6378245.0
    ee = 0.00669342162296594323

    def _transform_lat(lng, lat):
        ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat \
            + 0.1 * lng * lat + 0.2 * math.sqrt(abs(lng))
        ret += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
        ret += (20.0 * math.sin(lat * math.pi) + 40.0 * math.sin(lat / 3.0 * math.pi)) * 2.0 / 3.0
        ret += (160.0 * math.sin(lat / 12.0 * math.pi) + 320.0 * math.sin(lat * math.pi / 30.0)) * 2.0 / 3.0
        return ret

    def _transform_lng(lng, lat):
        ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng \
            + 0.1 * lng * lat + 0.1 * math.sqrt(abs(lng))
        ret += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
        ret += (20.0 * math.sin(lng * math.pi) + 40.0 * math.sin(lng / 3.0 * math.pi)) * 2.0 / 3.0
        ret += (150.0 * math.sin(lng / 12.0 * math.pi) + 300.0 * math.sin(lng / 30.0 * math.pi)) * 2.0 / 3.0
        return ret

    def _gcj02_to_wgs84(g_lon, g_lat):
        w_lon, w_lat = g_lon, g_lat
        for _ in range(2):
            dlat = _transform_lat(w_lon - 105.0, w_lat - 35.0)
            dlon = _transform_lng(w_lon - 105.0, w_lat - 35.0)
            rad_lat = w_lat / 180.0 * math.pi
            magic = math.sin(rad_lat)
            magic = 1 - ee * magic * magic
            sm = math.sqrt(magic)
            dlat = dlat * 180.0 / ((a * (1 - ee)) / (magic * sm) * math.pi)
            dlon = dlon * 180.0 / (a / sm * math.cos(rad_lat) * math.pi)
            w_lon = g_lon - dlon
            w_lat = g_lat - dlat
        return w_lon, w_lat

    # bd09 → gcj02
    x = lon - 0.0065
    y = lat - 0.006
    z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * math.pi * 3000.0 / 180.0)
    theta = math.atan2(y, x) - 0.000003 * math.cos(x * math.pi * 3000.0 / 180.0)
    g_lon = z * math.cos(theta)
    g_lat = z * math.sin(theta)
    return _gcj02_to_wgs84(g_lon, g_lat)
