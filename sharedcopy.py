# -*- coding: utf-8 -*-
"""在微信运行中直接读取 Cookie 库（共享读，无需要求退出微信）
退出微信会清掉 ASP.NET_SessionId 这类会话级 Cookie，所以必须趁微信还开着读。
"""
import ctypes
import ctypes.wintypes as wt
import os
import shutil

GENERIC_READ = 0x80000000
FILE_SHARE_ALL = 0x1 | 0x2 | 0x4          # READ | WRITE | DELETE
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wt.HANDLE
_k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                             wt.DWORD, wt.DWORD, wt.HANDLE]


def read_shared(path):
    """用共享读打开并读出全部字节（Chromium 独占时也能读）"""
    h = _k32.CreateFileW(path, GENERIC_READ, FILE_SHARE_ALL, None,
                         OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if h == INVALID_HANDLE_VALUE or h is None:
        raise OSError(ctypes.get_last_error(), "CreateFileW 失败: %s" % path)
    try:
        chunks, buf, n = [], ctypes.create_string_buffer(1 << 20), wt.DWORD(0)
        while True:
            if not _k32.ReadFile(h, buf, len(buf), ctypes.byref(n), None):
                if n.value == 0:
                    break
                raise OSError(ctypes.get_last_error(), "ReadFile 失败")
            if n.value == 0:
                break
            chunks.append(buf.raw[:n.value])
        return b"".join(chunks)
    finally:
        _k32.CloseHandle(h)


def copy_db(src, dst):
    """优先共享读；失败再退回普通复制"""
    data = read_shared(src)
    with open(dst, "wb") as f:
        f.write(data)
    # 顺带把 -wal / -journal 也拿过来（存在的话）
    for suf in ("-wal", "-journal"):
        p = src + suf
        if os.path.exists(p):
            try:
                with open(dst + suf, "wb") as f:
                    f.write(read_shared(p))
            except Exception:
                pass
    return len(data)


if __name__ == "__main__":
    base = os.path.expandvars(r"%APPDATA%\Tencent\xwechat\radium\web\profiles")
    import glob
    for p in glob.glob(os.path.join(base, "*", "Network", "Cookies")):
        try:
            n = copy_db(p, os.path.join(os.path.dirname(__file__), ".tmp-t.db"))
            print("OK", n, p)
        except Exception as e:
            print("FAIL", type(e).__name__, e, p)
