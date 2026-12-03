#!/usr/bin/env python3
"""独立探测 OKII 接口，不经 HA。

复用项目里的 `custom_components/okii/const.py`（加密/签名/坐标），所以这里不重复实现协议。

用法:
    python probe.py --creds creds.json
    python probe.py --creds creds.json --only rsa
    python probe.py --creds creds.json --only location,leftstate

creds.json 就是 config entry 的 data，例如:
{
  "watch_id":     "<watchId>",
  "account_id":   "<mobileAccountId>",
  "auth_id":      "<authId>",
  "device_id":    "<手机deviceId>",
  "mac":          "<phoneMac>",
  "machine_id":   "<machineId>",
  "n_device_id":  "<nDeviceId>",
  "regist_id":    <registId>,
  "token":        "{\"accountId\":\"<authId>\",...}"
}
"""
from __future__ import annotations

import argparse
import base64
import gzip
import json
import sys
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

# ---- 定位项目里的 const.py（复用协议实现，不重复写）----
REPO = Path(__file__).resolve().parents[4]
CONST_DIR = REPO / "custom_components" / "okii"
if not (CONST_DIR / "const.py").exists():
    sys.exit(f"找不到 {CONST_DIR}/const.py —— 请在 ha-okii 仓库内运行本脚本")
sys.path.insert(0, str(CONST_DIR))

from const import (  # noqa: E402
    ACCEPT_LANGUAGE,
    APP_CHECKSUM,
    BASE_STATE_HOST,
    BASE_STATE_PATH,
    DATA_CENTER_CODE,
    DEFAULT_APP_DEVICE_NAME,
    GLOBE_ZONE_TIME,
    HOST,
    LEFT_STATE_PATH,
    LOCATION_PATH,
    RSA_PATH,
    USER_AGENT,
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
)

DEFAULT_RSA_KEY = None  # None → const.py 内置兜底


def build_common(c: dict) -> str:
    return json.dumps(
        {
            "accountId": c.get("account_id", ""),
            "appId": "0",
            "deviceId": c.get("device_id", ""),
            "imFlag": "1",
            "mac": c.get("mac", ""),
            "machineId": c.get("machine_id", ""),
            "nDeviceId": c.get("n_device_id", ""),
            "program": "android",
            "registId": c.get("regist_id", 0),
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "token": c.get("token", ""),
        },
        separators=(",", ":"),
    )


def base_headers(nonce: str, sign: str, common: str, c: dict, rsa_key: str | None,
                 content_type: str, host: str) -> dict:
    return {
        "program": "android",
        "Content-Type": content_type,
        "Device-Name": DEFAULT_APP_DEVICE_NAME,
        "Version": VERSION,
        "Accept-Language": ACCEPT_LANGUAGE,
        "App-Brand": "xtc",
        "ApkType": "xtc",
        "dataCenterCode": DATA_CENTER_CODE,
        "APPGlobeZoneTime": GLOBE_ZONE_TIME,
        "Content-Encoding": "gzip",
        "Host": host,
        "App-Checksum": APP_CHECKSUM,
        "Eebbk-Key": rsa_encrypt_eebbk_key(nonce, rsa_key),
        "encrypted": "encrypted",
        "Base-Request-Param": aes_encrypt_ecb(common.encode(), nonce),
        "Eebbk-Sign": sign,
        "Grey": "0",
        "authId": c.get("auth_id", ""),
        "Cache-Control": "max-stale=60",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "User-Agent": USER_AGENT,
    }


def decode(raw: bytes, nonce: str) -> dict:
    b64 = json.loads(raw.decode())
    return json.loads(aes_decrypt_response(base64.b64decode(b64), nonce))


def api_get(c: dict, base_url: str, rsa_key: str | None = None) -> dict:
    host = urllib.parse.urlparse(base_url).netloc
    nonce = generate_nonce()
    common = build_common(c)
    h = base_headers(nonce, eebbk_header_sign(base_url, common, nonce), common, c,
                     rsa_key, "application/json;charset=utf-8", host)
    url = base_url + f"?uuid={uuid.uuid4().hex}"
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=25) as r:
        return decode(r.read(), nonce)


def api_post(c: dict, base_url: str, post_body: str, rsa_key: str | None = None) -> dict:
    host = urllib.parse.urlparse(base_url).netloc
    nonce = generate_nonce()
    common = build_common(c)
    h = base_headers(nonce, eebbk_post_sign(base_url, common, post_body, nonce), common, c,
                     rsa_key, "application/json; charset=UTF-8", host)
    url = base_url + f"?uuid={uuid.uuid4().hex}"
    body = aes_encrypt_gzip(post_body.encode(), nonce)
    req = urllib.request.Request(url, headers=h, method="POST", data=body.encode())
    with urllib.request.urlopen(req, timeout=25) as r:
        return decode(r.read(), nonce)


def show(name: str, payload: dict, keys: list[str]) -> None:
    code = payload.get("code")
    ok = code == "000001"
    print(f"\n=== {name} ===  code={code} {'OK' if ok else 'FAIL'}")
    data = payload.get("data")
    if not ok:
        print("  ", json.dumps(payload, ensure_ascii=False)[:300])
        return
    if isinstance(data, list):
        data = data[0] if data else {}
    if not isinstance(data, dict):
        print("  data:", data)
        return
    for k in keys:
        v = data.get(k)
        if v is not None:
            print(f"  {k}: {v}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--creds", required=True, help="config entry data 的 JSON 文件")
    ap.add_argument("--only", default="all",
                    help="逗号分隔: rsa,watchinfo,location,basestate,leftstate,all")
    args = ap.parse_args()

    c = json.loads(Path(args.creds).read_text())
    only = {s.strip().lower() for s in args.only.split(",")}
    want = lambda n: "all" in only or n in only  # noqa: E731

    rsa_key = None
    if want("rsa"):
        p = api_get(c, WATCH_INFO_HOST + RSA_PATH)
        show("GET /rsa", p, ["encSwitch", "publicKey"])
        if p.get("code") == "000001" and isinstance(p.get("data"), dict):
            rsa_key = p["data"].get("publicKey") or None

    wid = c.get("watch_id", "")
    if want("watchinfo"):
        p = api_get(c, WATCH_INFO_HOST + WATCH_INFO_PATH.format(watch_id=wid), rsa_key)
        show("GET /watchaccount", p,
             ["name", "serial", "model", "firmware", "imei", "number",
              "wifiAddr", "bluetoothAddr", "telcos"])

    if want("location"):
        p = api_get(c, HOST + LOCATION_PATH.format(watch_id=wid), rsa_key)
        show("GET /location", p, ["latitude", "longitude", "radius", "createTime",
                                  "baiduLatitude", "baiduLongitude"])
        d = p.get("data") if isinstance(p.get("data"), dict) else {}
        if d.get("latitude") is not None and d.get("longitude") is not None:
            w = bd09_to_wgs84(float(d["longitude"]), float(d["latitude"]))
            print(f"  → WGS84: {w[1]:.6f}, {w[0]:.6f}")

    body = json.dumps({"watchId": wid}, separators=(",", ":"))
    if want("basestate"):
        p = api_post(c, BASE_STATE_HOST + BASE_STATE_PATH, body, rsa_key)
        show("POST baseStateGet", p, ["powerState", "detectStatus", "onlineStatus",
                                      "batteryElectric"])

    if want("leftstate"):
        p = api_post(c, BASE_STATE_HOST + LEFT_STATE_PATH, body, rsa_key)
        show("POST leftState", p, [])
        lst = ((p.get("data") or {}).get("leftResidentList") or []) if p.get("code") == "000001" else []
        for item in lst:
            if item.get("stateType") == "electricState":
                extra = item.get("extra") or {}
                print(f"  batteryLevel: {extra.get('batteryLevel')}")
                print(f"  electricFlag: {extra.get('electricFlag')}")
                print(f"  dataUpdateTime: {item.get('dataUpdateTime')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
