# -*- coding: utf-8 -*-
"""
sharedcopy 单元测试（不需要真实微信）
=====================================
覆盖：
  1) ReadFile 失败必须抛异常，不得静默产出 0 字节/半截文件
  2) copy_db 会清理旧的 dst/-wal/-shm，防止旧 WAL 重放进新库
  3) copy_db 连带复制 -wal / -journal，但不复制 -shm
  4) argtypes 已显式声明（64 位句柄不被截断）

运行： python tests/selftest_sharedcopy.py
"""
import os
import shutil
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import sharedcopy as sc

failures = []


def check(name, cond, detail=""):
    if cond:
        print("[OK ] %s" % name)
    else:
        print("[FAIL] %s %s" % (name, detail))
        failures.append(name)


def main():
    # 1) argtypes / restype 必须显式声明
    check("ReadFile 声明了 argtypes", bool(sc._k32.ReadFile.argtypes))
    check("CloseHandle 声明了 argtypes", bool(sc._k32.CloseHandle.argtypes))
    check("CreateFileW 声明了 restype", sc._k32.CreateFileW.restype is not None)

    tmp = tempfile.mkdtemp()
    try:
        src = os.path.join(tmp, "Cookies")
        with open(src, "wb") as f:
            f.write(b"X" * 5000)          # SQLite 头部无所谓，只测字节搬运
        # 造一对 sidecar
        with open(src + "-wal", "wb") as f:
            f.write(b"W" * 300)
        with open(src + "-journal", "wb") as f:
            f.write(b"J" * 100)

        # 2) 正常复制 + sidecar
        dst = os.path.join(tmp, "copy.db")
        n = sc.copy_db(src, dst)
        check("copy_db 返回字节数", n == 5000, n)
        check("主文件一致", open(dst, "rb").read() == b"X" * 5000)
        check("-wal 已复制", open(dst + "-wal", "rb").read() == b"W" * 300)
        check("-journal 已复制", open(dst + "-journal", "rb").read() == b"J" * 100)
        check("-shm 不应被复制", not os.path.exists(dst + "-shm"))

        # 3) 旧残留必须被清理（模拟上次留下的 -wal / -shm）
        stale = open(dst + "-shm", "wb")
        stale.write(b"STALE")
        stale.close()
        with open(dst + "-wal", "wb") as f:
            f.write(b"OLDWAL")
        sc.copy_db(src, dst)
        check("旧 -shm 已清理", not os.path.exists(dst + "-shm"))
        check("旧 -wal 被新的覆盖", open(dst + "-wal", "rb").read() == b"W" * 300)

        # 4) 源文件不存在 -> CreateFileW 失败 -> 抛 OSError
        try:
            sc.copy_db(os.path.join(tmp, "nope"), os.path.join(tmp, "x.db"))
            check("源不存在应抛异常", False, "没有抛异常")
        except OSError:
            check("源不存在抛 OSError", True)

        # 5) 空文件必须被视为失败（不得写出 0 字节库）
        empty = os.path.join(tmp, "empty")
        open(empty, "wb").close()
        try:
            sc.copy_db(empty, os.path.join(tmp, "e.db"))
            check("空文件应抛异常", False, "没有抛异常")
        except OSError:
            check("空文件抛 OSError", True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("\n%d 项失败：%s" % (len(failures), failures))
        return 1
    print("\n=== sharedcopy 全部通过 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
