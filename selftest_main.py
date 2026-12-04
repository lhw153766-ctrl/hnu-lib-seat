# -*- coding: utf-8 -*-
"""自检主流程：会话 Cookie 齐全且验证通过时，应写出 session.json 并返回 0"""
import json
import os
import sys

sys.path.insert(0, ".")
import get_session as gs

JAR = {"ASP.NET_SessionId": "FAKE-SESSION-ID-FOR-TEST-ONLY",
       "cookie_come_app": "FAKE-APP-ID"}

out_backup = None
if os.path.exists(gs.OUT):
    out_backup = open(gs.OUT, "rb").read()

# 用假的 harvest / verify 驱动主流程
gs.harvest = lambda: ({gs.TARGET_HOST: JAR}, "live", [], 2)
gs.verify = lambda target: (True, "获取分馆信息成功")
sys.argv = ["get_session.py"]
rc = gs.main()
print("返回码:", rc)
ok = (rc == 0 and os.path.exists(gs.OUT))
if ok:
    data = json.load(open(gs.OUT, encoding="utf-8"))
    ok = data["chaxin.hnu.edu.cn"]["ASP.NET_SessionId"] == JAR["ASP.NET_SessionId"]
print("[OK ] 正常路径写出 session.json" if ok else "[FAIL] 正常路径异常")

# 恢复
if out_backup is not None:
    open(gs.OUT, "wb").write(out_backup)
    print("（已还原原 session.json）")

# 再测：缺 SessionId 时不得写 session.json
os.path.exists(gs.OUT) and os.remove(gs.OUT)
gs.harvest = lambda: ({gs.TARGET_HOST: {"cookie_come_app": "x"}}, "live", [], 1)
rc2 = gs.main()
good = (rc2 == 1 and not os.path.exists(gs.OUT) and os.path.exists(gs.OUT_BAD))
print("[OK ] 缺 SessionId 时不写 session.json，改存 invalid" if good else "[FAIL] 缺 SessionId 处理异常")
if out_backup is not None:
    open(gs.OUT, "wb").write(out_backup)
