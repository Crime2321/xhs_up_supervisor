#!/usr/bin/env python3
"""定时任务运行看板的数据层。

按「时间范围」（小时粒度）输出每个任务在每个小时的运行状态：
  done 已完成 / run 运行中 / late 到点未执行 / wait 未到时间 / none 该时段没有这个任务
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
GRACE_MIN = 10
MAX_SLOTS = 96


def _cron_hours(expr):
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
            start = 0
            if "-" in base:
                a, b = base.split("-", 1)
                start, end = int(a), int(b)
            elif base == "*":
                start, end = 0, 23
            else:
                start, end = int(base), 23
            out.update(range(start, end + 1, step))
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
    try:
        return int(parts[0].split(",")[0])
    except Exception:
        return 0


def list_jobs():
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


def _parse_log():
    """整份日志 → 每次运行的 {date, blogger, tier, trigger, start, end}"""
    runs = []
    cur = None
    pat_trig = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] tier (\d) · (\S+) jitter")
    pat_start = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] ===== tier (\d) start")
    pat_done = re.compile(r"^\[(\d\d:\d\d:\d\d)\]\s+DONE tier")
    pat_ok = re.compile(r"\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] ===== tier (\d) (OK|FAIL)")

    if not os.path.isfile(LOG):
        return runs

    with open(LOG, encoding="utf-8", errors="replace") as fh:
        for line in fh:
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
    return runs


def _dt(day, hms):
    return datetime.strptime("%s %s" % (day, hms), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def build(start=None, end=None):
    now = datetime.now(TZ)
    if not start:
        start = (now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23))
    if not end:
        end = now.replace(minute=0, second=0, microsecond=0)

    slots = []
    t = start
    while t <= end and len(slots) < MAX_SLOTS:
        slots.append({"d": t.strftime("%Y-%m-%d"), "h": t.hour,
                      "label": t.strftime("%m-%d %H:00"), "ts": t.isoformat()})
        t += timedelta(hours=1)

    days = sorted({s["d"] for s in slots})
    all_runs = [r for r in _parse_log() if r["date"] in days]

    def find_run(blogger, tier, sched, used):
        best = None
        for r in all_runs:
            if id(r) in used:
                continue
            if not (blogger in r["blogger"] or r["blogger"] in blogger) or r["tier"] != tier:
                continue
            rt = _dt(r["date"], r["trigger"])
            delta = (rt - sched).total_seconds() / 60.0
            if -15 <= delta <= 180:
                if best is None or abs(delta) < abs(best[0]):
                    best = (delta, r)
        return best[1] if best else None

    jobs_out = []
    for j in list_jobs():
        cells = []
        used = set()
        tier_no = 1 if j["tier"] == "近期" else 2
        for s in slots:
            slot_dt = datetime.strptime("%s %02d:00:00" % (s["d"], s["h"]),
                                        "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            if s["h"] not in j["hours"]:
                cells.append({"status": "none"})
                continue
            sched = slot_dt.replace(minute=j["minute"])
            r = find_run(j["blogger"], tier_no, sched, used)
            if r:
                used.add(id(r))
            if r:
                if r.get("end"):
                    st = "done"
                else:
                    age = (now - sched).total_seconds() / 60.0
                    st = "run" if age <= 90 else "done"
                cells.append({"status": st, "trigger": r.get("trigger"),
                              "end": r.get("end"), "sched": sched.strftime("%H:%M")})
            else:
                if now < sched or (now - sched).total_seconds() / 60.0 <= GRACE_MIN:
                    st = "wait"
                else:
                    st = "late"
                cells.append({"status": st, "sched": sched.strftime("%H:%M")})
        jobs_out.append({
            "name": j["name"], "blogger": j["blogger"], "tier": j["tier"],
            "schedule": j["schedule"], "minute": j["minute"], "cells": cells,
        })

    return {
        "generated": now.strftime("%Y-%m-%d %H:%M:%S"),
        "from": start.strftime("%Y-%m-%d %H:00"),
        "to": end.strftime("%Y-%m-%d %H:00"),
        "slots": slots,
        "jobs": jobs_out,
        "running": [r["blogger"] for r in all_runs if not r.get("end")],
    }


if __name__ == "__main__":
    import sys
    a = sys.argv[1] if len(sys.argv) > 1 else None
    b = sys.argv[2] if len(sys.argv) > 2 else None
    s = datetime.strptime(a, "%Y-%m-%d %H") if a else None
    e = datetime.strptime(b, "%Y-%m-%d %H") if b else None
    if s:
        s = s.replace(tzinfo=TZ)
    if e:
        e = e.replace(tzinfo=TZ)
    print(json.dumps(build(s, e), ensure_ascii=False))
