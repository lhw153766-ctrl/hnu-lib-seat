# -*- coding: utf-8 -*-
"""
get_session.merge_jars 回归测试
================================
覆盖三类场景：
  1) 跨库：新库优先，旧库不得覆盖，旧库独有项保留
  2) 同库内：last_access_utc 大的胜出
  3) 老 schema（无 last_access_utc）兼容
  4) 方案 A/B 混合：live 里是旧库、more 里是最新库，合并后必须是新库赢

运行： python tests/selftest_merge.py
"""
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import get_session as gs

H = "chaxin.hnu.edu.cn"
SCHEMA = ("create table cookies (host_key text, name text, encrypted_value blob, "
          "value text, last_access_utc integer)")
failures = []


def make_db(path, rows, with_la=True):
    con = sqlite3.connect(path)
    if with_la:
        con.execute(SCHEMA)
        con.executemany("insert into cookies values (?,?,?,?,?)", rows)
    else:
        con.execute("create table cookies (host_key text, name text, "
                    "encrypted_value blob, value text)")
        con.executemany("insert into cookies values (?,?,?,?)",
                        [(h, n, e, v) for h, n, e, v, _ in rows])
    con.commit()
    con.close()


def check(name, cond, detail=""):
    if cond:
        print("[OK ] %s" % name)
    else:
        print("[FAIL] %s %s" % (name, detail))
        failures.append(name)


def fake_decrypt(key, enc, host):
    return enc.decode() if enc else None      # 直接把密文当明文，便于断言


def main():
    orig = gs.decrypt
    gs.decrypt = fake_decrypt
    tmp = tempfile.mkdtemp()
    try:
        new_db = os.path.join(tmp, "new.db")
        old_db = os.path.join(tmp, "old.db")

        make_db(new_db, [(H, "ASP.NET_SessionId", b"", "NEW", 100),
                         (H, "only_in_new", b"", "n1", 100)])
        make_db(old_db, [(H, "ASP.NET_SessionId", b"", "OLD", 50),
                         (H, "only_in_old", b"", "o1", 50)])

        # 1) 跨库优先级（dbs 新库在前）
        j = gs.merge_jars([(new_db, 2000), (old_db, 1000)], b"k")[H]
        check("跨库：新库优先", j["ASP.NET_SessionId"] == "NEW", j["ASP.NET_SessionId"])
        check("跨库：旧库独有项保留", j.get("only_in_old") == "o1", j)

        # 2) 同库内 last_access_utc 大的胜出
        same = os.path.join(tmp, "same.db")
        make_db(same, [(H, "k", b"", "early", 10), (H, "k", b"", "late", 99)])
        j2 = gs.merge_jars([(same, 1)], b"k")[H]
        check("同库内：last_access_utc 大的胜", j2["k"] == "late", j2["k"])

        # 3) 老 schema 兼容
        legacy = os.path.join(tmp, "legacy.db")
        make_db(legacy, [(H, "x", b"", "v1", 0)], with_la=False)
        j3 = gs.merge_jars([(legacy, 1)], b"k")[H]
        check("老 schema 兼容", j3.get("x") == "v1", j3)

        # 4) 方案A/B 混合：live=[旧库], more=[最新库]
        #    模拟 harvest() 里 sorted(live+more, key=活跃时间, reverse=True) 之后的结果
        live = [(old_db, 1000)]
        more = [(new_db, 2000)]
        merged = sorted(live + more, key=lambda x: x[1], reverse=True)
        j4 = gs.merge_jars(merged, b"k")[H]
        check("A/B 混合：释放后读到的最新库胜出",
              j4["ASP.NET_SessionId"] == "NEW", j4["ASP.NET_SessionId"])

        # 5) 带前导点的域合并到同一个桶
        dotted = os.path.join(tmp, "dotted.db")
        make_db(dotted, [(".chaxin.hnu.edu.cn", "ASP.NET_SessionId", b"", "DOT", 1)])
        jars5 = gs.merge_jars([(dotted, 1)], b"k")
        check("前导点域归并", jars5.get(H, {}).get("ASP.NET_SessionId") == "DOT", jars5)
    finally:
        gs.decrypt = orig
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("\n%d 项失败：%s" % (len(failures), failures))
        return 1
    print("\n=== merge_jars 全部通过 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
