# -*- coding: utf-8 -*-
"""
一键抓会话（给新用户用）
========================
原理：微信 PC 版的小程序其实是跑在微信内置 Chromium 里的 H5，
      它访问 chaxin.hnu.edu.cn 的 Cookie 会落在本地 Cookie 库里
      （DPAPI + AES-256-GCM 加密），本脚本在本机解密并导出 session.json。

用法：
  1. 在 PC 微信里打开「湖南大学图书馆」小程序 → 座位预约 → 随便点两下
  2. **完全退出微信**（托盘图标右键 → 退出微信）
  3. 运行：python get_session.py
  4. 看到「会话有效」就成功了

注意：Cookie 有效期有限（微信重登后可能失效），失效了重跑一遍即可。
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import glob
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = os.path.join(HERE, ".tmp-cookies")
OUT = os.path.join(HERE, "session.json")
HOST = "http://chaxin.hnu.edu.cn"

try:
    if sys.stdout is not None and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# --------------------------------------------------------------- DPAPI
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_unprotect(data: bytes) -> bytes:
    bi = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data),
                                          ctypes.POINTER(ctypes.c_char)))
    bo = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(bi), None, None, None, None, 0, ctypes.byref(bo)):
        raise OSError("CryptUnprotectData 失败（请用与微信同一个 Windows 账号运行）")
    out = ctypes.string_at(bo.pbData, bo.cbData)
    ctypes.windll.kernel32.LocalFree(bo.pbData)
    return out


def find_local_state():
    cands = [
        os.path.expandvars(r"%APPDATA%\Tencent\xwechat\radium\web\Local State"),
        os.path.expandvars(r"%APPDATA%\Tencent\WeChat\XPlugin\xweb\Local State"),
    ]
    for c in cands:
        if os.path.exists(c):
            return c
    hits = glob.glob(os.path.expandvars(r"%APPDATA%\Tencent\**\Local State"), recursive=True)
    return hits[0] if hits else None


def master_key():
    ls = find_local_state()
    if not ls:
        sys.exit("找不到微信的 Local State，确认 PC 微信已登录过并打开过小程序")
    st = json.load(open(ls, encoding="utf-8"))
    ek = st.get("os_crypt", {}).get("encrypted_key")
    if not ek:
        sys.exit("Local State 里没有 encrypted_key（微信版本过旧或过新）")
    raw = base64.b64decode(ek)
    if raw[:5] == b"DPAPI":
        raw = raw[5:]
    return dpapi_unprotect(raw), ls


def _aes_gcm_decrypt(key, nonce, ct, tag):
    """优先用 cryptography；装不上就用内置纯 Python 实现（结果一致）"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(key).decrypt(nonce, ct + tag, None)
    except ImportError:
        import aesgcm_pure
        return aesgcm_pure.aes_gcm_decrypt(key, nonce, ct, tag)


def decrypt(key, enc: bytes, host: str) -> str:
    if enc[:3] == b"v20":
        raise RuntimeError("v20(app-bound) 加密，暂不支持；请在微信里重新登录小程序后再试")
    pt = _aes_gcm_decrypt(key, enc[3:15], enc[15:-16], enc[-16:])
    h = hashlib.sha256(host.encode()).digest()
    if pt[:32] == h:          # Chrome 130+ 的 32 字节域名哈希前缀
        pt = pt[32:]
    return pt.decode("utf-8", "replace")


# --------------------------------------------------------------- 主流程
def cookie_dbs():
    pats = [
        os.path.expandvars(r"%APPDATA%\Tencent\xwechat\radium\web\profiles\*\Network\Cookies"),
        os.path.expandvars(r"%APPDATA%\Tencent\WeChat\*\Network\Cookies"),
    ]
    out = []
    for p in pats:
        out += glob.glob(p)
    # 按修改时间倒序，最近用过的排前面
    return sorted(set(out), key=lambda f: os.path.getmtime(f), reverse=True)


def copy_with_wait(srcs, wait_sec=900):
    os.makedirs(TMP, exist_ok=True)
    got, pending = [], list(srcs)
    if not pending:
        sys.exit("没找到微信的 Cookie 库，请先在 PC 微信里打开过一次图书馆小程序")
    print("找到 %d 个候选 Cookie 库，正在等微信释放文件……" % len(pending))
    print(">>> 如果卡住：请把微信**完全退出**（托盘图标右键 → 退出微信）")
    t_end = time.time() + wait_sec
    while pending and time.time() < t_end:
        for src in list(pending):
            dst = os.path.join(TMP, hashlib.md5(src.encode()).hexdigest() + ".db")
            try:
                shutil.copy2(src, dst)
                got.append(dst)
                pending.remove(src)
                print("  [+] 复制成功：%s" % src)
            except Exception:
                pass
        if pending:
            time.sleep(1)
    if not got:
        sys.exit("超时：文件一直被微信占用，请彻底退出微信后重试")
    return got


WAIT_SECONDS = 900


def harvest():
    key, ls = master_key()
    print("  主密钥来源：%s" % ls)
    jars = {}
    for db in copy_with_wait(cookie_dbs(), WAIT_SECONDS):
        con = sqlite3.connect(db)
        try:
            rows = con.execute("select host_key,name,encrypted_value,value from cookies").fetchall()
        except sqlite3.DatabaseError:
            continue
        for host, name, enc, val in rows:
            try:
                v = decrypt(key, enc, host) if enc else val
            except Exception:
                continue
            jars.setdefault(host, {})[name] = v
    return jars


def main():
    global WAIT_SECONDS
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=900, help="等待微信释放文件的秒数")
    a = ap.parse_args()
    WAIT_SECONDS = a.timeout
    print("=== 抓取微信里的图书馆会话 ===")
    jars = harvest()
    target = jars.get("chaxin.hnu.edu.cn") or {}
    if not target:
        print("\n没抓到 chaxin.hnu.edu.cn 的 Cookie。可能原因：")
        print("  · PC 微信里还没打开过图书馆小程序（请先打开一次座位预约页面）")
        print("  · 微信没完全退出，文件被锁")
        print("  · 微信版本过新，Cookie 用了 app-bound 加密")
        return 1
    json.dump({"chaxin.hnu.edu.cn": target, "saved_at": int(time.time())},
              open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n[+] 已写入 %s" % OUT)
    for k, v in target.items():
        print("    %-28s %s" % (k, v if len(str(v)) < 60 else str(v)[:57] + "..."))

    # 验证
    import requests
    s = requests.Session()
    s.trust_env = False
    for k, v in target.items():
        s.cookies.set(k, v, domain="chaxin.hnu.edu.cn", path="/")
    s.headers.update({"User-Agent": "Mozilla/5.0 MicroMessenger/8.0 miniProgram",
                      "X-Requested-With": "XMLHttpRequest"})
    try:
        r = s.post(HOST + "/apim/seat/SeatAreaHandler.ashx",
                   data={"data_type": "list"}, timeout=15).json()
    except Exception as e:
        print("\n[!] 验证请求失败：%s" % e)
        return 1
    if r.get("code") == 0:
        print("\n[√] 会话有效！分馆列表已拿到。可以运行： python hnu_seat.py status")
        return 0
    print("\n[×] 会话无效：%s" % r.get("msg"))
    print("    通常是因为小程序页面已过期。请在微信里重新打开一次「座位预约」，再退出微信重跑本脚本。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
