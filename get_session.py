# -*- coding: utf-8 -*-
"""
一键抓会话（给新用户用）
========================
原理：微信 PC 版的小程序其实是跑在微信内置 Chromium 里的 H5，
      它访问 chaxin.hnu.edu.cn 的 Cookie 会落在本地 Cookie 库里
      （DPAPI 主密钥 + AES-256-GCM 加密），本脚本在本机解密并导出 session.json。

⚠️ 关键：`ASP.NET_SessionId` 是会话级 Cookie（has_expires=0），
   微信一退出就被清空。所以**不要退出微信**，按下面顺序做：

  1. 在 PC 微信里打开「湖南大学图书馆」小程序 → 进「座位预约」页
  2. 不要关微信，直接运行：python get_session.py
  3. 看到「[√] 会话有效」就成功了

脚本会优先用共享读（sharedcopy）在微信运行中直接读取 Cookie 库；
只有全部库都被独占锁时才回退到「等微信释放文件」，那时才需要结束微信进程。

若共享读也失败，最可靠的兜底是**强杀**而不是正常退出：
  PowerShell:  Stop-Process -Name Weixin,WeChat -Force
  然后立刻重跑本脚本（趁会话 Cookie 还没被清理）。

注意：Cookie 有效期有限（约 60 分钟无请求即失效），失效了重跑一遍即可。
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
OUT_BAD = os.path.join(HERE, "session.invalid.json")
HOST = "http://chaxin.hnu.edu.cn"
TARGET_HOST = "chaxin.hnu.edu.cn"
SESSION_COOKIE = "ASP.NET_SessionId"

try:
    if sys.stdout is not None and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# --------------------------------------------------------------- DPAPI
class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_unprotect(data):
    # type: (bytes) -> bytes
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
    try:
        with open(ls, encoding="utf-8-sig") as f:
            st = json.load(f)
    except Exception as e:
        sys.exit("读取 Local State 失败：%r" % (e,))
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


def decrypt(key, enc, host):
    # type: (bytes, bytes, str) -> str
    if enc[:3] == b"v20":
        raise RuntimeError("v20(app-bound) 加密，暂不支持；请在微信里重新登录小程序后再试")
    pt = _aes_gcm_decrypt(key, enc[3:15], enc[15:-16], enc[-16:])
    h = hashlib.sha256(host.encode()).digest()
    if pt[:32] == h:          # Chrome 130+ 的 32 字节域名哈希前缀
        pt = pt[32:]
    return pt.decode("utf-8", "replace")


# --------------------------------------------------------------- Cookie 库
SIDECARS = ("-wal", "-journal")


def _db_mtime(path):
    """库的"活跃时间"：取主文件与 -wal 的最大值。
    SQLite 开 WAL 后新写入落在 Cookies-wal 里，主文件 mtime 可能几天不变。"""
    best = 0.0
    for p in [path] + [path + suf for suf in SIDECARS]:
        try:
            best = max(best, os.path.getmtime(p))
        except OSError:
            continue
    return best


def cookie_dbs():
    """返回 [(路径, 活跃时间), ...]，**最新库在前**（顺序即优先级）"""
    pats = [
        os.path.expandvars(r"%APPDATA%\Tencent\xwechat\radium\web\profiles\*\Network\Cookies"),
        os.path.expandvars(r"%APPDATA%\Tencent\WeChat\*\Network\Cookies"),
    ]
    out = []
    for p in pats:
        out += glob.glob(p)
    uniq = []
    for f in sorted(set(out)):
        if not os.path.exists(f):
            continue
        uniq.append((f, _db_mtime(f)))
    return sorted(uniq, key=lambda x: x[1], reverse=True)


def _shared_copy(src, dst):
    """共享读（微信运行中也能读）；内部会清理旧 dst/-wal/-shm"""
    import sharedcopy
    return sharedcopy.copy_db(src, dst)


def copy_live(dbs):
    """
    方案 A：趁微信运行中共享读。返回 (got, failed)
    got    = [(dst, 活跃时间)]，只含成功读到的
    failed = [src]，共享读失败（被锁/出错）的
    """
    os.makedirs(TMP, exist_ok=True)
    got, failed = [], []
    for src, mt in dbs:
        dst = os.path.join(TMP, hashlib.md5(src.encode("utf-8")).hexdigest() + ".db")
        try:
            _shared_copy(src, dst)
            got.append((dst, mt))
        except Exception:
            failed.append(src)
    return got, failed


def _copy_sidecars(src, dst):
    """顺带拷 -wal / -journal：强杀微信后最新写入常还留在 WAL 里"""
    for suf in SIDECARS:
        p = src + suf
        if not os.path.exists(p):
            continue
        try:
            shutil.copy2(p, dst + suf)
        except Exception:
            pass


def copy_with_wait(dbs, wait_sec=900):
    """方案 B：等微信释放文件（正常复制）"""
    os.makedirs(TMP, exist_ok=True)
    got, pending = [], list(dbs)
    if not pending:
        return got
    print("  等待微信释放文件（最多 %d 秒）……" % wait_sec)
    print("  >>> 别用托盘「退出微信」（会清掉会话级 Cookie）")
    print("  >>> 请在 PowerShell 里执行： Stop-Process -Name Weixin,WeChat -Force")
    t_end = time.time() + wait_sec
    while pending and time.time() < t_end:
        for src, mt in list(pending):
            dst = os.path.join(TMP, hashlib.md5(src.encode("utf-8")).hexdigest() + ".db")
            try:
                # 先清理旧文件，避免陈旧的 -wal 被重放进新库
                for stale in [dst] + [dst + s for s in ("-wal", "-journal", "-shm")]:
                    try:
                        os.remove(stale)
                    except OSError:
                        pass
                shutil.copy2(src, dst)
                _copy_sidecars(src, dst)
                got.append((dst, mt))
                pending.remove((src, mt))
                print("  [+] 已复制：%s" % src)
            except Exception:
                pass
        if pending:
            time.sleep(1)
    return got


def _rows_of(db):
    """读出一个库里的 cookie 行；按最近访问时间升序返回（最后写入的覆盖前面的）"""
    con = sqlite3.connect(db)
    try:
        try:
            rows = con.execute(
                "select host_key,name,encrypted_value,value,"
                "coalesce(last_access_utc,0) as la from cookies order by la asc").fetchall()
        except sqlite3.DatabaseError:
            # 老版本 schema 没有 last_access_utc
            rows = con.execute(
                "select host_key,name,encrypted_value,value,0 from cookies").fetchall()
        return rows
    finally:
        con.close()


def merge_jars(dbs, key):
    """
    两层合并规则：
      1) 同一个库内：`last_access_utc` 大的（后访问的）胜出；
      2) 跨库之间：**最新库优先**，旧库不得覆盖新库（原 Bug 修复点）。
    dbs 必须是 [(路径, 活跃时间), ...] 且已按活跃时间倒序。

    注意：解密时用原始 host（Chrome 130+ 的域名哈希校验依赖它），
          存桶时去掉前导点，让 `.chaxin.hnu.edu.cn` 与 `chaxin.hnu.edu.cn` 合并。
    """
    jars = {}
    for db, _mt in dbs:                    # 新库在前
        local = {}                         # 本库内先做「后写覆盖」
        try:
            rows = _rows_of(db)            # 已按 last_access_utc 升序
        except sqlite3.DatabaseError:
            continue
        for host, name, enc, val, _la in rows:
            try:
                v = decrypt(key, enc, host) if enc else val
            except Exception:
                continue
            if v is None:
                continue
            bucket = host[1:] if host.startswith(".") else host
            local.setdefault(bucket, {})[name] = v   # 同库：后面的覆盖前面的
        for host, kv in local.items():
            bucket = jars.setdefault(host, {})
            for name, v in kv.items():
                bucket.setdefault(name, v)           # 跨库：新库已有的不覆盖
    return jars


WAIT_SECONDS = 900


def harvest():
    """返回 (jars, mode, locked, nread)
    mode: 'live' = 微信运行中共享读成功且拿到会话级 Cookie
          'wait' = 回退到等释放后读取
          'partial' = 只读到部分库（有库仍被锁）
    nread: 实际成功读取的库数量
    """
    key, ls = master_key()
    print("  主密钥来源：%s" % ls)
    dbs = cookie_dbs()
    if not dbs:
        sys.exit("没找到微信的 Cookie 库，请先在 PC 微信里打开过一次图书馆小程序")

    # 每次开始前清空临时目录，避免上一次残留的 -wal / -shm 污染这次的库
    if os.path.isdir(TMP):
        shutil.rmtree(TMP, ignore_errors=True)

    # ---- 方案 A：共享读（微信不用退）----
    live, failed = copy_live(dbs)
    jars = merge_jars(live, key) if live else {}
    if SESSION_COOKIE in (jars.get(TARGET_HOST) or {}):
        print("  [A] 共享读成功（微信无需退出）：%d 个库" % len(live))
        return jars, "live", failed, len(live)

    print("  [A] 共享读拿到 %d 个库%s"
          % (len(live), "，但缺 %s" % SESSION_COOKIE if live else ""))

    # ---- 方案 B：等释放 ----
    if not failed:
        return jars, "live", [], len(live)
    if WAIT_SECONDS <= 0:
        print("  [B] --no-wait：跳过等待，%d 个库读不到" % len(failed))
        return jars, "partial", failed, len(live)

    print("  [B] 有 %d 个库被独占锁定，尝试等它释放" % len(failed))
    more = copy_with_wait([(s, m) for s, m in dbs if s in failed], WAIT_SECONDS)
    # 关键：必须重新按活跃时间倒序，否则"运行中被锁、释放后读到的新库"
    # 会被前面 live 里的旧库用 setdefault 挡掉
    merged = sorted(live + more, key=lambda x: x[1], reverse=True)
    jars = merge_jars(merged, key) if merged else jars
    got_names = set(os.path.basename(d) for d, _ in more)
    still = [s for s, _ in dbs if s in failed and
             hashlib.md5(s.encode("utf-8")).hexdigest() + ".db" not in got_names]
    if SESSION_COOKIE in (jars.get(TARGET_HOST) or {}):
        return jars, "wait", still, len(merged)
    return jars, "partial" if still else "wait", still, len(merged)


# --------------------------------------------------------------- 验证
def verify(target):
    """
    返回 (ok, info)。ok: True/False/None(无法判定)
    打印 HTTP 诊断信息，便于排查空响应 / 302 / HTML 报错页 / 代理拦截。
    """
    try:
        import requests
    except ImportError:
        print("\n[!] 缺少 requests，无法验证会话。请先： python -m pip install requests")
        return None, "no-requests"

    s = requests.Session()
    s.trust_env = False                   # 不吃系统代理，避免 VPN/代理干扰
    for k, v in target.items():
        s.cookies.set(k, v, domain=TARGET_HOST, path="/")
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) "
                      "Chrome/120 Mobile Safari/537.36 MicroMessenger/8.0.50 miniProgram",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": HOST + "/mobile/html/seat/seatquickbook.html?v=20250306",
    })

    url = HOST + "/apim/seat/SeatAreaHandler.ashx"
    try:
        resp = s.post(url, data={"data_type": "list"}, timeout=20, allow_redirects=False)
    except Exception as e:
        print("\n[!] 验证请求发不出去：%r" % (e,))
        print("    排查：是否开了 VPN / 代理 / 校园网未认证？先在浏览器打开 http://chaxin.hnu.edu.cn 试试。")
        return None, "network"

    # 302 / 301：通常是会话失效被踢到错误页或登录页
    if resp.status_code in (301, 302, 303, 307, 308):
        loc = resp.headers.get("Location", "")
        print("\n[!] 服务器要求跳转（HTTP %d）" % resp.status_code)
        print("    Location: %s" % (loc or "(无)"))
        print("    多半是会话失效被重定向；请在微信里重新进入「座位预约」页后重试。")
        return False, "redirect"

    if resp.status_code != 200:
        body = (resp.text or "")[:200].replace("\n", " ").replace("\r", " ")
        print("\n[!] 验证失败：HTTP %d" % resp.status_code)
        print("    URL: %s" % resp.url)
        print("    Content-Type: %s  长度: %d" % (resp.headers.get("Content-Type", "-"),
                                                len(resp.content or b"")))
        print("    响应前 200 字符：%s" % (body or "(空)"))
        print("    排查：VPN/代理是否开启、校园网是否已认证、URL 是否被拦截。")
        return None, "http-%d" % resp.status_code

    raw = resp.text or ""
    ctype = resp.headers.get("Content-Type", "")
    try:
        data = resp.json()
    except ValueError:
        body = raw[:200].replace("\n", " ").replace("\r", " ")
        print("\n[!] 验证返回的不是 JSON，无法判定会话")
        print("    URL: %s" % resp.url)
        print("    HTTP %d  Content-Type: %s  长度: %d"
              % (resp.status_code, ctype or "-", len(raw)))
        print("    响应前 200 字符：%s" % (body or "(空)"))
        if not raw.strip():
            print("    响应为空 → 多为网络被代理/VPN 拦截，或校园网未认证。")
        elif raw.lstrip().lower().startswith(("<!doctype", "<html")):
            print("    返回的是 HTML 页面 → 可能被网关/登录页拦截，或接口地址变了。")
        print("    排查顺序：关掉 VPN/代理 → 浏览器确认能打开 chaxin.hnu.edu.cn → 重抓会话。")
        return None, "not-json"

    if isinstance(data, dict) and data.get("code") == 0:
        return True, data.get("msg") or "ok"
    msg = (data.get("msg") if isinstance(data, dict) else str(data)) or "(无 msg)"
    return False, msg


# --------------------------------------------------------------- 主流程
def main():
    global WAIT_SECONDS
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=900, help="方案B 等待微信释放文件的秒数")
    ap.add_argument("--no-wait", action="store_true", help="只用共享读，不等文件释放")
    a = ap.parse_args()
    WAIT_SECONDS = 0 if a.no_wait else a.timeout

    print("=== 抓取微信里的图书馆会话 ===")
    jars, mode, locked, nread = harvest()
    target = jars.get(TARGET_HOST) or {}

    if locked and not target:
        print("\n[!] 有 %d 个 Cookie 库被微信独占（共享读也失败）。" % len(locked))
        print("    这是 Chromium 对该库持有排它锁时的正常现象。")
        print("    请在 PowerShell 里执行下面这条，然后立刻重跑本脚本：")
        print("\n        Stop-Process -Name Weixin,WeChat -Force")
        print("        python get_session.py")
        print("\n    注意：别用托盘「退出微信」——那会清空会话级 Cookie。")
        return 1

    if not target:
        print("\n没抓到 %s 的 Cookie。可能原因：" % TARGET_HOST)
        print("  · PC 微信里还没打开过图书馆小程序（请先打开一次「座位预约」页面）")
        print("  · 微信版本过新，Cookie 用了 app-bound(v20) 加密")
        print("  · 微信数据目录被迁移到了非默认位置")
        return 1

    print("\n[+] 抓到 %d 个 Cookie（模式：%s）" % (len(target), mode))
    for k, v in target.items():
        print("    %-28s %s" % (k, v if len(str(v)) < 60 else str(v)[:57] + "..."))

    # ---- 缺失会话级 Cookie 的显式校验 ----
    if SESSION_COOKIE not in target:
        print("\n[×] 缺少会话级 Cookie `%s`" % SESSION_COOKIE)
        print("    它没有过期时间（has_expires=0），微信退出时会被清空。")
        print("    常见原因：")
        print("      1) 用托盘「退出微信」或正常关闭了微信 → 会话 Cookie 已丢失")
        print("      2) 小程序没停在实际的「座位预约」页面（没真正建立会话）")
        print("\n    请按下面重来一次（不需要退出微信）：")
        print("      a. 微信打开「湖南大学图书馆」小程序 → 进入「座位预约」页，停在那")
        print("      b. 保持微信开着，直接运行： python get_session.py")
        print("      c. 若仍报被占用，改为强杀后立刻跑：")
        print("         PowerShell:  Stop-Process -Name Weixin,WeChat -Force")
        print("         紧接着:      python get_session.py")
        with open(OUT_BAD, "w", encoding="utf-8") as f:
            json.dump({"chaxin.hnu.edu.cn": target,
                       "saved_at": int(time.time())},
                      f, ensure_ascii=False, indent=2)
        print("\n    （已把这批不完整的 Cookie 存到 session.invalid.json 供排查）")
        return 1

    # ---- 验证 ----
    print("\n正在验证会话 …")
    ok, info = verify(target)

    if ok is True:
        with open(OUT, "w", encoding="utf-8") as f:
            json.dump({"chaxin.hnu.edu.cn": target,
                       "saved_at": int(time.time())},
                      f, ensure_ascii=False, indent=2)
        print("\n[√] 会话有效！分馆列表已拿到，已写入 %s" % OUT)
        print("    下一步： python hnu_seat.py status")
        return 0

    if ok is False:
        with open(OUT_BAD, "w", encoding="utf-8") as f:
            json.dump({"chaxin.hnu.edu.cn": target,
                       "saved_at": int(time.time())},
                      f, ensure_ascii=False, indent=2)
        print("\n[×] 会话无效：%s" % info)
        print("    多为小程序页面已过期（约 60 分钟无请求就失效）。")
        print("    请在微信里重新进入一次「座位预约」页，然后重跑本脚本。")
        print("    （不完整的 Cookie 存到 session.invalid.json）")
        return 1

    print("\n[!] 无法判定会话有效（%s），详见上面诊断。" % info)
    print("    session.json 未更新，避免后续脚本拿着坏会话空转。")
    return 1


if __name__ == "__main__":
    sys.exit(main() or 0)
