# -*- coding: utf-8 -*-
"""
在微信运行中直接读取被 Chromium 独占的 Cookie 库。

原理：用 CreateFileW 以 FILE_SHARE_READ|WRITE|DELETE 打开，
      共享模式足够宽，即使 Chromium 持有排它锁也能读到内容。

为什么重要：`ASP.NET_SessionId` 是会话级 Cookie（has_expires=0），
微信一正常退出就被清空，所以必须趁微信还开着读。
"""
import ctypes
import ctypes.wintypes as wt
import os

GENERIC_READ = 0x80000000
FILE_SHARE_ALL = 0x1 | 0x2 | 0x4          # READ | WRITE | DELETE
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# SQLite 的附属文件：-wal/-journal 需要一起拷；-shm 是共享内存索引，必须丢掉
SIDECARS = ("-wal", "-journal")
STALE = ("-wal", "-journal", "-shm")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

_k32.CreateFileW.restype = wt.HANDLE
_k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                             wt.DWORD, wt.DWORD, wt.HANDLE]

# 64 位 Python 下不声明 argtypes，句柄会被按 32 位 c_int 截断
_k32.ReadFile.restype = wt.BOOL
_k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD,
                          ctypes.POINTER(wt.DWORD), ctypes.c_void_p]

_k32.CloseHandle.restype = wt.BOOL
_k32.CloseHandle.argtypes = [wt.HANDLE]


def read_shared(path):
    """用共享读打开并读出全部字节（Chromium 独占时也能读）"""
    h = _k32.CreateFileW(path, GENERIC_READ, FILE_SHARE_ALL, None,
                         OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if h == INVALID_HANDLE_VALUE or not h:
        raise OSError(ctypes.get_last_error(), "CreateFileW 失败: %s" % path)
    buf = ctypes.create_string_buffer(1 << 20)
    n = wt.DWORD(0)
    chunks = []
    try:
        while True:
            ok = _k32.ReadFile(h, buf, len(buf), ctypes.byref(n), None)
            if not ok:
                # 共享读撞上 SQLite 字节区锁（ERROR_LOCK_VIOLATION）等真错误：
                # 必须抛出，否则会悄悄写出 0 字节 / 半截的库
                raise OSError(ctypes.get_last_error(), "ReadFile 失败: %s" % path)
            if n.value == 0:
                return b"".join(chunks)      # EOF：正常结束
            chunks.append(buf.raw[:n.value])
    finally:
        _k32.CloseHandle(h)


def _drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def clean_dst(dst):
    """删掉上一次遗留的 dst 及附属文件，避免旧 WAL 被重放进新库"""
    _drop(dst)
    for suf in STALE:
        _drop(dst + suf)


def copy_db(src, dst, sidecars=True):
    """
    把 src 复制到 dst：
      · 先清理 dst 及其 -wal/-shm/-journal（防旧 WAL 污染）
      · 共享读主文件，读到 0 字节视为失败
      · 连带复制 -wal/-journal（强杀微信后新会话常还留在 -wal 里）
      · 不复制 -shm（共享内存索引，陈旧会导致 malformed）
    返回写入字节数。
    """
    clean_dst(dst)
    data = read_shared(src)
    if not data:
        raise OSError("读到的 %s 为 0 字节" % src)
    with open(dst, "wb") as f:
        f.write(data)
    if sidecars:
        for suf in SIDECARS:
            p = src + suf
            if not os.path.exists(p):
                continue
            try:
                blob = read_shared(p)
            except OSError:
                continue
            if blob:
                with open(dst + suf, "wb") as f:
                    f.write(blob)
    return len(data)


if __name__ == "__main__":
    import glob
    import tempfile

    base = os.path.expandvars(r"%APPDATA%\Tencent\xwechat\radium\web\profiles")
    tmpdir = tempfile.mkdtemp()
    for p in glob.glob(os.path.join(base, "*", "Network", "Cookies")):
        dst = os.path.join(tmpdir, "c.db")
        try:
            print("OK", copy_db(p, dst), p)
        except Exception as e:
            print("FAIL", type(e).__name__, e, p)
