#!/usr/bin/env python3
"""定时任务运行看板的数据层。

解析 Hermes 任务表 + logs/refresh.log，算出每个时间槽的状态：
  done  已完成（绿）
  run   运行中（黄）
  late  到点未执行（红）
  wait  未到时间（灰）
输出 JSON：{"generated": "...", "now": ..., "hours": [...], "jobs": [...]}
"""
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone

REPO = "/home/ubuntu/xhs_up_supervisor"
LOG = os.path.join(REPO, "logs", "refresh.log")
HERMES = "/home/ubuntu/.hermes/hermes-agent/venv/bin/python"
TZ = timezone(timedelta(hours=8))
GRACE_MIN = 10          # 到点后宽限，超过才算「到点未执行」
LATE_GIVE_UP = 180      # 超过这么久还没跑，视为漏跑（仍标红）


def _cron_hours(expr):
    """从 cron 表达式取所有触发小时。"""
    parts = expr.split()
    if len(parts) < 5:
        return []
    hours = parts[1]
    out = set()
    for chunk in hours.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "/" in chunk:
            base, step = chunk.split("/", 1)
            step = int(step)
            if "-" in base:
                a, b = base.split("-", 1)
                rng = range(int(a), int(b) + 1)
            elif base == "*":
                rng = range(0, 24)
            else:
                rng = range(int(base), 24)
            for h in rng:
                if (h - (int(base.split("-")[0]) if "-" in base else 0)) % step == 0:
                    out.add(h)
        elif "-" in chunk:
            a, b = chunk.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        elif chunk == "*":
            out.update(range(0, 24))
        else:
            out.add(int(chunk))
    return sorted(h for h in out if 0 <= h <= 23)


def _cron_minute(expr):
    parts = expr.split()
    if len(parts) < 5:
        return 0
    m = parts[0]
    try:
        return int(m.split(",")[0])
    except Exception:
        return 0


def list_jobs():
    """Hermes 任务表 → [{name, blogger, tier, schedule, minute, hours}]"""
    out = subprocess.run([HERMES, "-m", "hermes_cli.main", "cron", "list", "--all"],
                         capture_output=True, text=True).stdout
    jobs, cur = [], {}
    for line in out.splitlines():
        m = re.search(r"^\s{2}([0-9a-f]{12})(\s*\[paused\])?", line)
        if m:
            if cur.get("name"):
                jobs.append(cur)
            cur = {"id": m.group(1), "paused": bool(m.group(2))}
            continue
        m = re.search(r"Name:\s+(\S+)", line)
        if m:
            cur["name"] = m.group(1)
        m = re.search(r"Schedule:\s+(.+?)\s*$", line)
        if m:
            cur["schedule"] = m.group(1).strip()

    if cur.get("name"):
        jobs.append(cur)

    out2 = []
    for j in jobs:
        name = j.get("name", "")
        if "刷数" not in name:
            continue
        sched = j.get("schedule", "")
        tier = "近期" if "近期" in name else "中期" if "中期" in name else "?"
        blogger = name.split("·")[1] if "·" in name else name
        out2.append({
            "id": j.get("id"), "name": name, "blogger": blogger, "tier": tier,
            "schedule": sched, "minute": _cron_minute(sched),
            "hours": _cron_hours(sched), "paused": j.get("paused", False),
        })
    out2.sort(key=lambda x: (x["blogger"], 0 if x["tier"] == "近期" else 1))
    return out2


def parse_runs(day):
    """当天日志 → [{blogger, tier, trigger, start, end}]"""
    runs = []
    cur = None
    pat_trig = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] tier (\d) · (\S+) jitter")
    pat_start = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] ===== tier (\d) start")
    pat_done = re.compile(r"^\[(\d\d:\d\d:\d\d)\]\s+DONE tier")
    pat_ok = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] ===== tier (\d) (OK|FAIL)")

    if not os.path.isfile(LOG):
        return runs

    for line in open(LOG, encoding="utf-8", errors="replace"):
        m = pat_trig.search(line)
        if m:
            if cur and not cur.get("end"):
                cur["end"] = m.group(2)
            cur = {"date": m.group(1), "blogger": m.group(4), "tier": int(m.group(3)),
                   "trigger": m.group(2), "start": None, "end": None}
            runs.append(cur)
            continue
        m = pat_start.search(line)
        if m and cur and not cur.get("start"):
            cur["start"] = m.group(2)
            continue
        m = pat_done.match(line)
        if m and cur and not cur.get("end"):
            cur["end"] = m.group(1)
            continue
        m = pat_ok.search(line)
        if m and cur and not cur.get("end"):
            cur["end"] = m.group(2)

    return [r for r in runs if r["date"] == day]


def build(day=None):
    now = datetime.now(TZ)
    day = day or now.strftime("%Y-%m-%d")
    jobs = list_jobs()
    runs = parse_runs(day)

    # 运行中的判定：有触发但无结束，且最近 40 分钟内
    def find_run(blogger, tier, sched_dt):
        best = None
        for r in runs:
            # 任务名用的是简称（夯夯 / 高地蛋），日志里是全名（夯夯挖宝 / 男高地蛋）
            if not (blogger in r["blogger"] or r["blogger"] in blogger) or r["tier"] != tier:
                continue
            t = datetime.strptime("%s %s" % (r["date"], r["trigger"]), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            delta = (t - sched_dt).total_seconds() / 60.0
            if -15 <= delta <= 180:
                if best is None or abs(delta) < abs(best[0]):
                    best = (delta, r)
        return best[1] if best else None

    result = []
    for j in jobs:
        cells = []
        for h in j["hours"]:
            sched = datetime.strptime("%s %02d:%02d:00" % (day, h, j["minute"]),
                                      "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            r = find_run(j["blogger"], 1 if j["tier"] == "近期" else 2, sched)
            if r:
                st = "done" if r.get("end") else "run"
                if not r.get("end"):
                    age = (now - sched).total_seconds() / 60.0
                    st = "run" if age <= 60 else "done"
                cells.append({"h": h, "status": st, "trigger": r.get("trigger"),
                              "start": r.get("start"), "end": r.get("end")})
            else:
                if now < sched:
                    st = "wait"
                elif (now - sched).total_seconds() / 60.0 <= GRACE_MIN:
                    st = "wait"
                else:
                    st = "late"
                cells.append({"h": h, "status": st})
        result.append({k: j[k] for k in ("name", "blogger", "tier", "schedule", "paused")} | {"cells": cells})

    return {
        "generated": now.strftime("%Y-%m-%d %H:%M:%S"),
        "day": day,
        "hours": list(range(24)),
        "jobs": result,
        "running": [r["blogger"] for r in runs if not r.get("end")],
    }


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))
