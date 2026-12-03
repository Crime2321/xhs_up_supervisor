#!/usr/bin/env python3
"""定时任务运行看板的数据层。

按「时间范围」（小时粒度）输出每个任务在每个小时的运行状态：
  done 已完成 / run 运行中 / late 到点未执行 / wait 未到时间 / none 该时段无此任务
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
            "name": name, "blogger": blogger, "tier": tier,
            "schedule": sched, "minute": _cron_minute(sched),
            "hours": _cron_hours(sched), "paused": j.get("paused", False),
        })
    out2.sort(key=lambda x: (x["blogger"], 0 if x["tier"] == "近期" else 1))
    return out2


def _run_id(date, trigger, blogger, tier):
    """每次运行的唯一 ID：时间 + 博主 + tier，稳定可复现，方便对着日志查。

    形如 20261203-115009-sy-1：
      20261203  日期
      115009    触发时刻（jitter 记录的那个时刻）
      sy-1      博主代号 + tier

    之所以不用自增序号，是因为序号会随查询区间变化——同一批日志换个
    起始时间，序号就全变了，用户拿序号根本没法回头查。
    """
    import hashlib
    compact_date = date.replace("-", "")
    compact_time = trigger.replace(":", "")
    code = _blogger_code(blogger)
    return "%s-%s-%s-%d" % (compact_date, compact_time, code, tier)


_BLOG_CODES = {
    "夯夯挖宝": "hh", "cancan": "cc", "sadsay": "sd",
    "小查饿了": "xc", "旺仔小哈哈": "wz", "男高地蛋": "ng",
    "芳龄富婆Cattyllo": "fl", "詠詠詠兒": "yy", "鲨鱼小酥": "sy",
}


def _blogger_code(name):
    """博主名 → 两字母代号。未知博主用名字哈希兜底，保证不重复。"""
    if name in _BLOG_CODES:
        return _BLOG_CODES[name]
    import hashlib
    return "x" + hashlib.md5(name.encode("utf-8")).hexdigest()[:3]


def _parse_log():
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
                       "trigger": m.group(2), "start": None, "end": None, "fails": 0,
                       "planned": 0, "failed_notes": 0, "ok": False,
                       "finished": False,
                       "id": _run_id(m.group(1), m.group(2), m.group(4), int(m.group(3))),
                       "attempts": 0, "failed_titles": []}
                runs.append(cur)
                continue
            if cur is not None and "light fail" in line:
                cur["fails"] = (cur.get("fails") or 0) + 1
            if cur is not None and "&nbsp;" not in line and "连续 3 次抓取失败" in line:
                cur["failed_notes"] = (cur.get("failed_notes") or 0) + 1
                m_t = re.search(r"连续 3 次抓取失败\s*$", line)
                if m_t:
                    # 行形如 "  skip <标题>: 连续 3 次抓取失败"
                    m_ti = re.search(r"\]\s+skip (\S[^:]*):\s*连续 3 次抓取失败", line)
                    if m_ti:
                        cur["failed_titles"].append(m_ti.group(1).strip())
            m_at = re.search(r"--- tier \d+ attempt (\d+)/(\d+) ---", line)
            if m_at and cur is not None:
                cur["attempts"] = max(cur.get("attempts") or 0, int(m_at.group(1)))
            m_cu = re.search(r"catch-up: (\d+) registered", line)
            if m_cu and cur is not None:
                cur["catchup"] = int(m_cu.group(1))
            m_chk = re.search(r"checking (\d+) / (\d+) notes", line)
            if m_chk and cur is not None:
                # checking 里混了补抓队列，应读数要减掉
                cur["planned"] = max(0, int(m_chk.group(1)) - (cur.get("catchup") or 0))
            m = pat_start.search(line)
            if m and cur and not cur.get("start"):
                cur["start"] = m.group(2)
                continue
            m = pat_done.match(line)
            if m and cur and not cur.get("end"):
                cur["end"] = m.group(1)
                continue
            m = pat_ok.search(line)
            if m and cur:
                cur["ok"] = (m.group(4) == "OK")
                cur["finished"] = True
                if not cur.get("end"):
                    cur["end"] = m.group(2)
    return runs


def _dt(day, hms):
    return datetime.strptime("%s %s" % (day, hms), "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)


def build(start=None, end=None):
    now = datetime.now(TZ)
    if not start:
        start = now.replace(minute=0, second=0, microsecond=0) - timedelta(hours=23)
    if not end:
        end = now.replace(minute=0, second=0, microsecond=0)

    slots = []
    t = start
    while t <= end and len(slots) < MAX_SLOTS:
        slots.append({"d": t.strftime("%Y-%m-%d"), "h": t.hour,
                      "label": t.strftime("%m-%d %H:00")})
        t += timedelta(hours=1)

    days = sorted({s["d"] for s in slots})
    runs = [r for r in _parse_log() if r["date"] in days]
    jobs = list_jobs()

    # 1) 收集所有「任务格 × 运行」候选，按时间差绝对值排序
    cands = []
    for ji, j in enumerate(jobs):
        tier_no = 1 if j["tier"] == "近期" else 2
        for si, s in enumerate(slots):
            if s["h"] not in j["hours"]:
                continue
            sched = datetime.strptime("%s %02d:%02d:00" % (s["d"], s["h"], j["minute"]),
                                      "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            for rid, r in enumerate(runs):
                if r["tier"] != tier_no:
                    continue
                if not (j["blogger"] in r["blogger"] or r["blogger"] in j["blogger"]):
                    continue
                delta = (_dt(r["date"], r["trigger"]) - sched).total_seconds() / 60.0
                if -15 <= delta <= 180:
                    cands.append((abs(delta), ji, si, rid))
    cands.sort()

    # 2) 贪心分配：一次运行只能填一个格子，优先填时间差最小的
    assigned = {}
    used_runs = set()
    for _, ji, si, rid in cands:
        if (ji, si) in assigned or rid in used_runs:
            continue
        assigned[(ji, si)] = rid
        used_runs.add(rid)

    jobs_out = []
    for ji, j in enumerate(jobs):
        cells = []
        for si, s in enumerate(slots):
            if s["h"] not in j["hours"]:
                cells.append({"status": "none"})
                continue
            sched = datetime.strptime("%s %02d:%02d:00" % (s["d"], s["h"], j["minute"]),
                                      "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            rid = assigned.get((ji, si))
            if rid is not None:
                r = runs[rid]
                fails = r.get("fails") or 0
                total = r.get("planned") or 0
                bad = r.get("failed_notes") or 0
                age = (now - sched).total_seconds() / 60.0
                # 判定顺序很重要：
                # 1) 没跑完（没有 OK/FAIL 收尾）且还在 2 小时内 → 运行中
                # 2) 流水线 OK 且没有「该抓却一篇没抓到」→ done
                #    重试过、中间失败过都能算成功；但一篇都没抓到且确实有抓取失败，
                #    说明这次运行实际是失败的（脚本正常退出不代表抓取成功）
                # 3) 其余（FAIL 收尾 / 超时未收尾 / 该抓的全没抓到）→ failed
                total = r.get("planned") or 0
                bad = r.get("failed_notes") or 0
                got = max(0, total - bad)
                # 真的一篇没抓到：有待抓笔记却全部失败，或压根没有待抓笔记但抓取报错
                nothing = (got == 0) and (bad > 0 or fails > 0 or total > 0)
                if age <= 120 and not r.get("finished"):
                    st = "run"
                elif r.get("ok") and not nothing:
                    st = "done"
                else:
                    st = "failed"
                cells.append({"status": st, "trigger": r.get("trigger"),
                              "end": r.get("end"), "fails": fails,
                              "ok": got, "total": total,
                              "sched": sched.strftime("%H:%M"),
                              "id": r.get("id"), "attempts": r.get("attempts") or 0,
                              "failedTitles": r.get("failed_titles") or []})
            else:
                if now < sched or (now - sched).total_seconds() / 60.0 <= GRACE_MIN:
                    st = "wait"
                else:
                    st = "late"
                # 未触发：sched 保留（格子显示格内时间），另加 untriggered 标记，
                # 让悬停框不把计划时间当成已执行信息
                cells.append({"status": st, "sched": sched.strftime("%H:%M"),
                              "untriggered": True})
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
        "running": [r["blogger"] for r in runs if not r.get("end")],
    }


if __name__ == "__main__":
    import sys
    a = sys.argv[1] if len(sys.argv) > 1 else None
    b = sys.argv[2] if len(sys.argv) > 2 else None
    s = datetime.strptime(a, "%Y-%m-%d %H").replace(tzinfo=TZ) if a else None
    e = datetime.strptime(b, "%Y-%m-%d %H").replace(tzinfo=TZ) if b else None
    print(json.dumps(build(s, e), ensure_ascii=False))
