# -*- coding: utf-8 -*-
"""自检 get_session.verify() 的三条分支：正常 JSON / 非 JSON / 网络异常"""
import sys

sys.path.insert(0, ".")
import get_session as gs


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
        import json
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
    import requests
    orig = requests.Session
    requests.Session = lambda: FakeSession(resp)
    try:
        ok, info = gs.verify({"ASP.NET_SessionId": "x"})
    finally:
        requests.Session = orig
    flag = "OK " if ok is expect else "FAIL"
    print("[%s] %-18s -> ok=%r info=%r" % (flag, name, ok, info))


print("=== verify() 分支自检 ===")
run("正常JSON", FakeResp(text='{"code":0,"msg":"获取分馆信息成功"}'), True)
run("业务拒绝", FakeResp(text='{"code":1,"msg":"页面停留时间过长，请重新进入"}'), False)
run("空响应", FakeResp(text="", ctype="text/html"), None)
run("HTML页", FakeResp(text="<!DOCTYPE html><html><body>login</body></html>",
                     ctype="text/html"), None)
run("302跳转", FakeResp(status=302, text="", loc="/mobile/html/error.html"), False)
run("500错误", FakeResp(status=500, text="Internal Server Error", ctype="text/plain"), None)
run("网络异常", __import__("requests").exceptions.ConnectionError("timed out"), None)
print("=== done ===")
