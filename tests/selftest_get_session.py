# -*- coding: utf-8 -*-
"""
get_session.verify() 分支测试
=============================
覆盖：正常 JSON / 业务拒绝 / 空响应 / HTML 页 / 302 / 500 / 网络异常

运行： python tests/selftest_get_session.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import requests

import get_session as gs

failures = []


class FakeResp(object):
    def __init__(self, status=200, text="", ctype="application/json", loc=None):
        self.status_code = status
        self.text = text
        self.content = text.encode("utf-8")
        self.headers = {"Content-Type": ctype}
        if loc:
            self.headers["Location"] = loc
        self.url = gs.HOST + "/apim/seat/SeatAreaHandler.ashx"

    def json(self):
        return json.loads(self.text)


class FakeSession(object):
    def __init__(self, resp):
        self.cookies = type("C", (), {"set": staticmethod(lambda *a, **k: None)})()
        self.headers = {}
        self._resp = resp

    def post(self, *a, **k):
        if isinstance(self._resp, Exception):
            raise self._resp
        return self._resp


def run(name, resp, expect):
    orig = requests.Session
    requests.Session = lambda: FakeSession(resp)
    try:
        ok, info = gs.verify({"ASP.NET_SessionId": "FAKE-FOR-TEST"})
    finally:
        requests.Session = orig
    if ok is expect:
        print("[OK ] %-12s -> ok=%r info=%r" % (name, ok, info))
    else:
        print("[FAIL] %-12s 期望 ok=%r 实际 ok=%r info=%r" % (name, expect, ok, info))
        failures.append(name)


def main():
    print("=== verify() 分支测试 ===")
    run("正常JSON", FakeResp(text='{"code":0,"msg":"获取分馆信息成功"}'), True)
    run("业务拒绝", FakeResp(text='{"code":1,"msg":"页面停留时间过长，请重新进入"}'), False)
    run("空响应", FakeResp(text="", ctype="text/html"), None)
    run("HTML页", FakeResp(text="<!DOCTYPE html><html><body>login</body></html>",
                         ctype="text/html"), None)
    run("302跳转", FakeResp(status=302, text="", loc="/mobile/html/error.html"), False)
    run("500错误", FakeResp(status=500, text="Internal Server Error", ctype="text/plain"), None)
    run("网络异常", requests.exceptions.ConnectionError("timed out"), None)

    # 缺 requests 分支不应崩
    real_import = __builtins__["__import__"] if isinstance(__builtins__, dict) else __builtins__.__import__

    def fake_import(name, *a, **k):
        if name == "requests":
            raise ImportError("simulated")
        return real_import(name, *a, **k)

    if isinstance(__builtins__, dict):
        __builtins__["__import__"] = fake_import
    else:
        __builtins__.__import__ = fake_import
    try:
        ok, info = gs.verify({"ASP.NET_SessionId": "x"})
        if ok is None and info == "no-requests":
            print("[OK ] 缺 requests   -> ok=None info='no-requests'")
        else:
            print("[FAIL] 缺 requests 分支异常：%r %r" % (ok, info))
            failures.append("no-requests")
    finally:
        if isinstance(__builtins__, dict):
            __builtins__["__import__"] = real_import
        else:
            __builtins__.__import__ = real_import

    if failures:
        print("\n%d 项失败：%s" % (len(failures), failures))
        return 1
    print("\n=== verify() 全部通过 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
