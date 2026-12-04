# -*- coding: utf-8 -*-
"""
定时抢座守护 / 计划任务入口
============================
两种用法：

1) 计划任务模式（推荐）：Windows 计划任务每天 21:59 跑一次
       python autopilot.py --once

2) 常驻模式：挂在那里，每天自动抢
       python autopilot.py --daily

3) 只看计划不动手：
       python autopilot.py --once --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta

from hnu_seat import (Session, build_targets, clock_offset, load_config, log,
                      server_now, snipe, CONFIG_FILE, SESSION_FILE)


def wait_until(dt_target):
    """按本地墙钟睡到指定时刻（用短睡眠自旋，误差 <20ms）"""
    while True:
        remain = (dt_target - datetime.now()).total_seconds()
        if remain <= 0:
            return
        time.sleep(min(0.02, remain) if remain < 0.2 else min(1.0, remain - 0.1))


def one_shot(sess, cfg, dry_run=False):
    off = clock_offset(sess)
    fire = cfg.get("fire_at", "22:00:00")
    hh, mm, ss = [int(x) for x in fire.split(":")]
    now_srv = server_now(sess, off)
    target = now_srv.replace(hour=hh, minute=mm, second=ss, microsecond=0)
    if (target - now_srv).total_seconds() < -float(cfg.get("late_tolerance", 90)):
        target += timedelta(days=1)
    wait = (target - now_srv).total_seconds()
    log("服务器校时 %+.2fs｜开抢时刻 %s｜还有 %.1f 秒"
        % (off, target.strftime("%m-%d %H:%M:%S"), wait))

    date = cfg.get("date", "tomorrow")
    preheat = float(cfg.get("preheat_seconds", 5))
    targets = None
    if WAIT_DISABLED:
        log("预演模式：立刻预热，不等待开抢时刻")
        wait = 0
    elif wait > preheat:
        log("%.0f 秒后开始预热（拉座位列表 + 时段刻度）" % (wait - preheat))
        wait_until(datetime.now() + timedelta(seconds=wait - preheat))
    t0 = time.time()
    targets = build_targets(sess, cfg["targets"], date)
    for t in targets:
        log("预热 %-14s %d 座 [%d,%d]" % (t["addr"], len(t["seats"]), t["start"], t["end"]))
    log("预热耗时 %.0f ms" % ((time.time() - t0) * 1000))

    if dry_run or WAIT_DISABLED:
        log("只预热，不提交（dry-run / preheat-only）")
        return 0

    # 精确等到开抢时刻（每 50ms 重新校准一次，防系统时钟漂移）
    while True:
        remain = (target - server_now(sess, clock_offset(sess, 1))).total_seconds()
        if remain <= 0:
            break
        time.sleep(min(0.05, max(0.0, remain)))

    log("=== 开抢 ===")
    res = snipe(sess, targets, date,
                concurrency=int(cfg.get("concurrency", 8)),
                gap=float(cfg.get("gap", 0.25)),
                per_target_rounds=int(cfg.get("per_target_rounds", 6)),
                deadline=time.time() + float(cfg.get("retry_seconds", 120)))

    recs = sess.my_records()
    if res:
        log("结果：抢到 %s %s" % (res[0], res[1]))
        try:
            import winsound
            winsound.Beep(880, 400)
            winsound.Beep(1320, 600)
        except Exception:
            pass
    else:
        log("结果：没抢到（可能已满/已约）")
        try:
            import winsound
            winsound.Beep(300, 800)
        except Exception:
            pass
    for it in recs:
        log("现有预约：%s %s %s→%s" % (it["Address_Name"], it["SeatName"],
                                    it["StartTime"][5:16], it["EndTime"][11:16]))
    return 0 if res else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=CONFIG_FILE)
    ap.add_argument("--session", default=SESSION_FILE)
    ap.add_argument("--once", action="store_true", help="只跑下一次（配合计划任务）")
    ap.add_argument("--daily", action="store_true", help="常驻，每天自动")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--preheat-only", action="store_true", help="只预热校验，不抢")
    a = ap.parse_args()

    global WAIT_DISABLED
    WAIT_DISABLED = bool(a.preheat_only)
    cfg = load_config(a.config)
    sess = Session(a.session)

    if a.daily:
        while True:
            try:
                one_shot(sess, cfg, a.dry_run)
            except Exception as e:
                log("本轮异常：%r" % e)
            log("下一轮：明天同一时刻")
            # 睡到明天该时刻前 60 秒
            time.sleep(3600 * 12)
            sess = Session(a.session)
    else:
        return one_shot(sess, cfg, a.dry_run)


if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except SystemExit:
        raise
    except BaseException as e:                 # 计划任务下无人看屏幕，异常写日志
        log("FATAL %r" % e)
        try:
            import traceback
            log(traceback.format_exc().replace("\n", " | "))
        except Exception:
            pass
        sys.exit(2)
