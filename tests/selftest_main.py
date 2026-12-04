# -*- coding: utf-8 -*-
"""
get_session.main() 主流程测试
=============================
用 tempfile 把 OUT / OUT_BAD 指到临时目录，绝不碰用户真实的 session.json。

运行： python tests/selftest_main.py
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import get_session as gs

failures = []


def check(name, cond, detail=""):
    if cond:
        print("[OK ] %s" % name)
    else:
        print("[FAIL] %s %s" % (name, detail))
        failures.append(name)


def main():
    tmp = tempfile.mkdtemp()
    old_out, old_bad = gs.OUT, gs.OUT_BAD
    # 指向临时文件，绝不触碰真实 session.json
    gs.OUT = os.path.join(tmp, "session.json")
    gs.OUT_BAD = os.path.join(tmp, "session.invalid.json")
    real_harvest, real_verify = gs.harvest, gs.verify
    real_argv = sys.argv
    try:
        jar = {"ASP.NET_SessionId": "FAKE-SESSION-ID-FOR-TEST-ONLY",
               "cookie_come_app": "FAKE-APP-ID"}

        # 1) 正常路径：应写出 session.json 并返回 0
        gs.harvest = lambda: ({gs.TARGET_HOST: jar}, "live", [], 2)
        gs.verify = lambda target: (True, "获取分馆信息成功")
        sys.argv = ["get_session.py"]
        rc = gs.main()
        check("正常路径返回 0", rc == 0, "rc=%r" % rc)
        check("正常路径写出 session.json", os.path.exists(gs.OUT))
        if os.path.exists(gs.OUT):
            with open(gs.OUT, encoding="utf-8") as f:
                data = json.load(f)
            check("session.json 内容正确",
                  data["chaxin.hnu.edu.cn"]["ASP.NET_SessionId"] == jar["ASP.NET_SessionId"])

        # 2) 缺 SessionId：不写 session.json，写 invalid，返回 1
        for p in (gs.OUT, gs.OUT_BAD):
            if os.path.exists(p):
                os.remove(p)
        gs.harvest = lambda: ({gs.TARGET_HOST: {"cookie_come_app": "x"}}, "live", [], 1)
        rc2 = gs.main()
        check("缺 SessionId 返回 1", rc2 == 1, "rc=%r" % rc2)
        check("缺 SessionId 不写 session.json", not os.path.exists(gs.OUT))
        check("缺 SessionId 写 session.invalid.json", os.path.exists(gs.OUT_BAD))

        # 3) 验证无效：写 invalid，返回 1
        for p in (gs.OUT, gs.OUT_BAD):
            if os.path.exists(p):
                os.remove(p)
        gs.harvest = lambda: ({gs.TARGET_HOST: jar}, "live", [], 2)
        gs.verify = lambda target: (False, "页面停留时间过长，请重新进入")
        rc3 = gs.main()
        check("会话无效返回 1", rc3 == 1, "rc=%r" % rc3)
        check("会话无效不写 session.json", not os.path.exists(gs.OUT))
        check("会话无效写 session.invalid.json", os.path.exists(gs.OUT_BAD))

        # 4) 无法判定（None）：同样不写 session.json
        for p in (gs.OUT,):
            if os.path.exists(p):
                os.remove(p)
        gs.verify = lambda target: (None, "network")
        rc4 = gs.main()
        check("无法判定返回 1", rc4 == 1, "rc=%r" % rc4)
        check("无法判定不写 session.json", not os.path.exists(gs.OUT))

        # 5) 所有库被锁：应返回 1 并给出强杀指引
        gs.harvest = lambda: ({}, "partial", ["locked.db"], 0)
        rc5 = gs.main()
        check("全库被锁返回 1", rc5 == 1, "rc=%r" % rc5)
    finally:
        gs.OUT, gs.OUT_BAD = old_out, old_bad
        gs.harvest, gs.verify = real_harvest, real_verify
        sys.argv = real_argv
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("\n%d 项失败：%s" % (len(failures), failures))
        return 1
    print("\n=== main() 全部通过 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
