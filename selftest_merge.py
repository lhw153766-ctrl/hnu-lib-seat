# -*- coding: utf-8 -*-
"""自检 merge_jars：旧库不得覆盖新库（原 Bug）"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, ".")
import get_session as gs

SCHEMA = ("create table cookies (host_key text, name text, encrypted_value blob, "
          "value text, last_access_utc integer)")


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


def fake_decrypt(key, enc, host):
    return enc.decode()          # 直接把密文当明文用，便于断言


orig = gs.decrypt
gs.decrypt = fake_decrypt
tmp = tempfile.mkdtemp()
try:
    H = "chaxin.hnu.edu.cn"
    new_db = os.path.join(tmp, "new.db")
    old_db = os.path.join(tmp, "old.db")

    # 新库：SessionId = NEW（明文直存 value 字段）
    make_db(new_db, [(H, "ASP.NET_SessionId", b"", "NEW", 100),
                     (H, "only_in_new", b"", "n1", 100)])
    # 旧库：SessionId = OLD，另有 only_in_old
    make_db(old_db, [(H, "ASP.NET_SessionId", b"", "OLD", 50),
                     (H, "only_in_old", b"", "o1", 50)])

    # dbs 顺序 = 新库在前（与 cookie_dbs() 一致）
    jars = gs.merge_jars([(new_db, 2000), (old_db, 1000)], b"key")
    j = jars[H]
    assert j["ASP.NET_SessionId"] == "NEW", "旧库覆盖了新库！得到 %r" % j["ASP.NET_SessionId"]
    assert j["only_in_new"] == "n1"
    assert j["only_in_old"] == "o1", "旧库独有的键应该被保留"
    print("[OK ] 跨库：新库优先，旧库不覆盖，旧库独有项保留")

    # 同一个库里同名多行 -> last_access_utc 大的赢
    same = os.path.join(tmp, "same.db")
    make_db(same, [(H, "k", b"", "early", 10), (H, "k", b"", "late", 99)])
    jars2 = gs.merge_jars([(same, 1)], b"key")
    assert jars2[H]["k"] == "late", jars2[H]["k"]
    print("[OK ] 同库内：last_access_utc 大的值胜出")

    # 老 schema（无 last_access_utc）也要能跑
    legacy = os.path.join(tmp, "legacy.db")
    make_db(legacy, [(H, "x", b"", "v1", 0)], with_la=False)
    jars3 = gs.merge_jars([(legacy, 1)], b"key")
    assert jars3[H]["x"] == "v1"
    print("[OK ] 老 schema（无 last_access_utc）兼容")
finally:
    gs.decrypt = orig
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)

print("=== merge_jars 自检全部通过 ===")
