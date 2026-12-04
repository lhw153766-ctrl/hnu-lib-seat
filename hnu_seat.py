# -*- coding: utf-8 -*-
"""
湖南大学图书馆 · 座位预约核心库 / 命令行
==========================================
接口来自微信小程序 H5（chaxin.hnu.edu.cn，超星移动端），会话取自微信内置浏览器 Cookie 库。

命令：
  python hnu_seat.py status
  python hnu_seat.py seats  --addr hnu_lib1_3F2 --date tomorrow
  python hnu_seat.py book   --addr hnu_lib1_3F1 --date tomorrow --start 480 --end 1350
  python hnu_seat.py cancel --id 123456 --name "1-3F1-119"
  python hnu_seat.py now                       # 立刻按 config.json 抢一次（不限时间窗）

（定时抢座用 autopilot.py）
"""
from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

try:
    import requests
except ImportError:
    sys.exit("缺少依赖：请先运行  pip install -r requirements.txt")

try:
    # 仅在输出被重定向（管道/文件）时强制 UTF-8；
    # 真实控制台交给 Windows 的 Unicode 控制台接口，避免 PowerShell 里中文乱码
    if sys.stdout is not None and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = "http://chaxin.hnu.edu.cn"
API = HOST + "/apim/seat/"
UA = ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/120 Mobile Safari/537.36 MicroMessenger/8.0.50 miniProgram")
SESSION_FILE = os.path.join(HERE, "session.json")
CONFIG_FILE = os.path.join(HERE, "config.json")
SIGNER = os.path.join(HERE, "signer_node.js")
LOG_DIR = os.path.join(HERE, "logs")


def log(msg, *, echo=True, file=True):
    line = "[%s] %s" % (datetime.now().strftime("%m-%d %H:%M:%S"), msg)
    if echo and sys.stdout is not None:      # pythonw 下 stdout 为 None
        try:
            print(line, flush=True)
        except Exception:
            pass
    if file:
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            with open(os.path.join(LOG_DIR, "seat.log"), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass


# ------------------------------------------------------------------ 会话
class Session:
    def __init__(self, session_file=SESSION_FILE):
        if not os.path.exists(session_file):
            log("找不到会话文件 %s，请先运行：python get_session.py" % session_file)
            raise SystemExit(2)
        with open(session_file, encoding="utf-8-sig") as f:
            raw = json.load(f)
        cookies = raw.get("chaxin.hnu.edu.cn") or raw
        self.s = requests.Session()
        self.s.trust_env = False
        for k, v in cookies.items():
            self.s.cookies.set(k, v, domain="chaxin.hnu.edu.cn", path="/")
        self.s.headers.update({
            "User-Agent": UA,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": HOST + "/mobile/html/seat/seatquickbook.html?v=20250306",
        })
        self._signer = None
        self._lock = threading.Lock()
        self.node_ok = bool(self._which_node())

    # -------------------------------------------------- 加密签名
    @staticmethod
    def _which_node():
        for c in ("node.exe", "node"):
            try:
                subprocess.run([c, "-v"], capture_output=True, timeout=5)
                return c
            except Exception:
                continue
        return None

    def _spawn_signer(self):
        self._signer = subprocess.Popen(
            [self._which_node() or "node", SIGNER],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1, cwd=HERE)
        self._signer.stdout.readline()
        return self._signer

    def sign(self, text):
        """站点自带 jsencrypt(DES + 大写Hex)；node 不可用时降级为明文码"""
        if not self.node_ok:
            return text
        with self._lock:
            p = self._signer or self._spawn_signer()
            try:
                p.stdin.write(text + "\n")
                p.stdin.flush()
                out = p.stdout.readline().strip()
                return out if out and not out.startswith("ERR") else text
            except Exception:
                self._signer = None
                return text

    # -------------------------------------------------- 请求
    def post(self, handler, data, timeout=20):
        try:
            r = self.s.post(API + handler, data=data, timeout=timeout)
        except Exception as e:
            return {"code": -98, "msg": "网络错误: %s" % e}
        try:
            return r.json()
        except Exception:
            return {"code": -99, "msg": r.text[:200]}

    # -------------------------------------------------- 查询
    def areas(self):
        r = self.post("SeatAreaHandler.ashx", {"data_type": "list"})
        return json.loads(r["data"]) if r.get("code") == 0 else []

    def addresses(self, area="hnu_lib1"):
        r = self.post("SeatAddressHandler.ashx", {"data_type": "show_list", "area_code": area})
        return json.loads(r["data"]) if r.get("code") == 0 else []

    def seats(self, address, area="hnu_lib1"):
        r = self.post("SeatInfoHandler.ashx", {"data_type": "getMapPointInitNoStatus",
                                               "areacode": area, "addresscode": address})
        if r.get("code") != 0:
            return []
        return [p["SeatNo"] for p in json.loads(r["data"])
                if p.get("SeatNo") not in ("0", "", None)]

    def seat_init(self, address, seat):
        r = self.post("SeatDateHandler.ashx", {"data_type": "getSeatInit",
                                               "addresscode": address, "seatcode": seat})
        if r.get("code") == 0:
            d = json.loads(r["data"])[0]
            return int(d["sTime"]), int(d["eTime"]), int(d["BookTimeScale"])
        return 390, 1350, 120

    def my_records(self):
        r = self.post("SeatRecordHandler.ashx", {"data_type": "current_seat_date_list"})
        if r.get("code") == 0 and r.get("data"):
            return json.loads(r["data"])
        return []

    def blacklist(self):
        return self.post("SeatCheckHandler.ashx", {"data_type": "checkBlackAndStopBook"})

    # -------------------------------------------------- 动作
    def book(self, seat, name, date, start, end):
        c = self.post("SeatDateHandler.ashx", {"data_type": "getCode"})
        if c.get("code") != 0:
            return {"code": -1, "msg": "getCode 失败: %s" % c.get("msg")}
        return self.post("SeatDateHandler.ashx", {
            "code": self.sign(c["data"]), "data_type": "seatDate",
            "seatno": seat, "seatname": name, "seatdate": date,
            "datetime": "%d,%d" % (start, end)}, timeout=25)

    def cancel(self, rec_id, seat_name):
        return self.post("SeatDateHandler.ashx", {"data_type": "cancel_seat_date",
                                                  "id": rec_id, "seat_name": seat_name})


def clock_offset(sess, samples=3):
    """用服务器 Date 头估算时钟偏差（秒），多次取样取中位"""
    offs = []
    for _ in range(samples):
        t0 = time.time()
        try:
            r = sess.s.get(HOST + "/mobile/html/seat/seatquickbook.html", timeout=10)
            srv = datetime.strptime(r.headers["Date"], "%a, %d %b %Y %H:%M:%S GMT") + timedelta(hours=8)
            # Date 头精度到秒，取整秒中点补偿
            offs.append((srv - datetime.now()).total_seconds())
        except Exception:
            pass
        time.sleep(0.2)
    offs.sort()
    return offs[len(offs) // 2] if offs else 0.0


def server_now(sess, off):
    return datetime.now() + timedelta(seconds=off)


# ------------------------------------------------------------------ 抢座引擎
def snipe(sess, targets, date, concurrency=8, gap=0.25, round_limit=40,
          per_target_rounds=5, deadline=None, verbose=True):
    """
    targets: [{"addr":..., "start":..., "end":..., "seats":[...], "ordered":bool}...] 按优先级排列
    ordered=True 时严格按 seats 顺序逐个尝试（75 → 77 → 76），成功即停
    返回 (addr, seat, resp) 或 None
    """
    for t_i, t in enumerate(targets):
        pool = list(t.get("seats") or [])
        if not pool:
            if verbose:
                log("  [%s] 无座位列表，跳过" % t["addr"])
            continue

        # ---- 模式 1：按座位号优先级逐个打 ----
        if t.get("ordered"):
            for rd in range(per_target_rounds):
                for seat in pool:
                    try:
                        r = sess.book(seat, seat, date, t["start"], t["end"])
                    except Exception as e:
                        r = {"code": -1, "msg": str(e)}
                    if r.get("code") == 0:
                        log("★ 预约成功 %s %s %s [%d,%d] %s"
                            % (t["addr"], seat, date, t["start"], t["end"], r.get("msg")))
                        return t["addr"], seat, r
                    if verbose:
                        log("  x %-12s %s" % (seat, r.get("msg")))
                    if deadline and time.time() > deadline:
                        log("到达截止时间")
                        return None
                time.sleep(gap)
            if verbose:
                log("  [%s] %d 轮未成功，切换下一个目标" % (t["addr"], per_target_rounds))
            continue

        # ---- 模式 2：房间内随机并发 ----
        for rd in range(per_target_rounds):
            random.shuffle(pool)
            batch = pool[:max(1, concurrency)]
            with ThreadPoolExecutor(max_workers=len(batch)) as ex:
                futs = {ex.submit(sess.book, s, s, date,
                                  t["start"], t["end"]): s for s in batch}
                for f in futs:
                    try:
                        r = f.result()
                    except Exception as e:
                        r = {"code": -1, "msg": str(e)}
                    if r.get("code") == 0:
                        log("★ 预约成功 %s %s %s [%d,%d] %s"
                            % (t["addr"], futs[f], date, t["start"], t["end"], r.get("msg")))
                        return t["addr"], futs[f], r
                    if verbose:
                        log("  x %-12s %s" % (futs[f], r.get("msg")))
            if deadline and time.time() > deadline:
                log("到达截止时间")
                return None
            time.sleep(gap)
        if verbose:
            log("  [%s] %d 轮未成功，切换下一个目标" % (t["addr"], per_target_rounds))
    return None


def normalize_seats(wanted, all_seats):
    """支持 ["075","76","HNU13F3077"] 三种写法，返回真实座位代码"""
    if not all_seats:
        return []
    prefix = all_seats[0][:-3]          # 例如 HNU13F3075 -> HNU13F3
    out = []
    for s in wanted:
        s = str(s).strip()
        if not s:
            continue
        if s.isdigit():
            code = "%s%03d" % (prefix, int(s))
        else:
            code = s.upper()
        if code in all_seats:
            if code not in out:
                out.append(code)
        else:
            log("  [警告] 座位 %s 不在该房间列表里，已忽略" % code)
    return out


def build_targets(sess, specs, date):
    out = []
    for sp in specs:
        addr = sp["addr"]
        seats = sp.get("seats_hint") or sess.seats(addr)
        wanted = sp.get("seats")
        if wanted:
            picked = normalize_seats(wanted, seats)
            if not picked:
                log("  [%s] 指定的座位都不存在，退化为全房间随机" % addr)
            else:
                log("  [%s] 只抢指定座位：%s" % (addr, " ".join(picked)))
                seats = picked
        s0, e0, _ = sess.seat_init(addr, seats[0]) if seats else (390, 1350, 120)
        out.append({"addr": addr,
                    "start": int(sp.get("start") or s0),
                    "end": int(sp.get("end") or e0),
                    "seats": seats,
                    # 指定了座位号 → 默认按填写顺序当优先级；ordered=false 可改回并发
                    "ordered": bool(sp.get("ordered", bool(sp.get("seats"))))})
    return out


def load_config(path=CONFIG_FILE):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


# ------------------------------------------------------------------ CLI
def cmd_status(sess, a):
    off = clock_offset(sess)
    log("本地 %s  服务器偏差 %+.2fs" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), off))
    r = sess.blacklist()
    log("黑名单检查：%s" % (r.get("msg") or "正常"))
    recs = sess.my_records()
    if not recs:
        log("当前没有预约")
    for it in recs:
        log("预约 id=%s %s %s %s→%s 签到窗口 %s~%s" % (
            it["Id"], it["Address_Name"], it["SeatName"], it["StartTime"][5:16],
            it["EndTime"][11:16],
            datetime.fromtimestamp(it["SignInStartTimeStamp"]).strftime("%m-%d %H:%M"),
            datetime.fromtimestamp(it["SignInEndTimeStamp"]).strftime("%m-%d %H:%M")))
    return 0


def cmd_seats(sess, a):
    seats = sess.seats(a.addr, a.area)
    if not seats:
        log("取不到座位列表")
        return 1
    s0, e0, step = sess.seat_init(a.addr, seats[0])
    log("%s 共 %d 个座位；时段 %d~%d 分钟，步长 %d" % (a.addr, len(seats), s0, e0, step))
    log("  " + " ".join(seats[:24]) + (" ..." if len(seats) > 24 else ""))
    return 0


def cmd_book(sess, a):
    for addr in a.addr.split(","):
        seats = sess.seats(addr)
        if not seats:
            continue
        if getattr(a, "seats", None):
            seats = normalize_seats([x for x in a.seats.split(",") if x.strip()], seats) or seats
        s0, e0, _ = sess.seat_init(addr, seats[0])
        start, end = a.start or s0, a.end or e0
        log("目标 %s %s [%d,%d] 座位 %d 个 并发 %d" % (addr, a.date, start, end, len(seats), a.n))
        r = snipe(sess, [{"addr": addr, "start": start, "end": end, "seats": seats}],
                  a.date, concurrency=a.n, round_limit=a.rounds)
        if r:
            return 0
    return 1


def cmd_now(sess, a):
    cfg = load_config(a.config)
    targets = build_targets(sess, cfg["targets"], cfg.get("date", "tomorrow"))
    r = snipe(sess, targets, cfg.get("date", "tomorrow"),
              concurrency=cfg.get("concurrency", 8),
              round_limit=cfg.get("max_rounds", 40),
              per_target_rounds=cfg.get("per_target_rounds", 5))
    for it in sess.my_records():
        log("现有预约：%s %s %s→%s" % (it["Address_Name"], it["SeatName"],
                                    it["StartTime"][5:16], it["EndTime"][11:16]))
    return 0 if r else 1


def cmd_cancel(sess, a):
    r = sess.cancel(a.id, a.name)
    log("取消结果：%s" % json.dumps(r, ensure_ascii=False))
    return 0 if r.get("code") == 0 else 1


def main():
    ap = argparse.ArgumentParser(description="湖大图书馆抢座工具")
    ap.add_argument("--session", default=SESSION_FILE, help="会话文件路径")
    ap.add_argument("--config", default=CONFIG_FILE, help="配置文件路径")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status")

    p = sub.add_parser("seats")
    p.add_argument("--addr", default="hnu_lib1_3F2")
    p.add_argument("--area", default="hnu_lib1")

    for nm in ("book", "now"):
        q = sub.add_parser(nm)
        if nm == "book":
            q.add_argument("--addr", default="hnu_lib1_3F2")
            q.add_argument("--date", default="tomorrow")
            q.add_argument("--start", type=int, default=0)
            q.add_argument("--end", type=int, default=0)
            q.add_argument("--n", type=int, default=8)
            q.add_argument("--rounds", type=int, default=40)
            q.add_argument("--seats", default="", help="指定座位，逗号分隔，如 075,076,077")

    c = sub.add_parser("cancel")
    c.add_argument("--id", type=int, required=True)
    c.add_argument("--name", required=True)

    a = ap.parse_args()
    sess = Session(a.session)
    return {"status": cmd_status, "seats": cmd_seats, "book": cmd_book,
            "now": cmd_now, "cancel": cmd_cancel}[a.cmd](sess, a) or 0


if __name__ == "__main__":
    sys.exit(main())
