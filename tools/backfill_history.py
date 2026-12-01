"""历史数据补全：给缺失的时间格补点。

规则（与站点渲染约定一致）：
  1. 发现相邻两点间隔超过一个采样周期 → 中间缺的格全部补点
  2. 补点值 = 前后两个真实点的线性插值；后一个真实点还没到时，先用前一个真实点的值占位
  3. 补点带 "补": true 标记，渲染时左右相邻线段画虚线
  4. 后一个真实点出现后，本轮重算会把占位值改写成插值，标记保留，仍是虚线

重要：补点本身不是观测值。每次运行都先把入参里的补点全部剔除，只用真实点重建，
否则补点会被当成真实点，插值链条越走越偏。
"""

import json
from datetime import datetime, timedelta

KEYS = ("赞", "藏", "评")


def bucket_hours_for(publish_time_str, now=None, tz=None):
    """按发布天数决定粒度：≤5d → 2h, ≤10d → 12h, >10d → 24h。

    与 build_site.py 的 chartBucketHours 保持一致。
    """
    now = now or datetime.now(tz)
    try:
        t = datetime.strptime(publish_time_str, "%Y-%m-%d %H:%M:%S")
        if tz is not None:
            t = t.replace(tzinfo=tz)
    except Exception:
        return 24
    days = (now - t).total_seconds() / 86400.0
    return 2 if days <= 5 else 12 if days <= 10 else 24


def align(dt, bh):
    """把时刻对齐到粒度格起点。"""
    if bh >= 24:
        return dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if bh >= 12:
        return dt.replace(hour=0 if dt.hour < 12 else 12, minute=0, second=0, microsecond=0)
    if bh >= 2:
        return dt.replace(hour=dt.hour - dt.hour % bh, minute=0, second=0, microsecond=0)
    return dt.replace(minute=0, second=0, microsecond=0)


def _num(v):
    try:
        return int(v)
    except Exception:
        return 0


def fill_history(hist, bh, now=None, tz=None, fill_tail=True):
    """给历史点补全缺失格。

    返回 (新列表, 本次新增补点数, 补点总数)。
    不修改入参。
    """
    if not hist:
        return hist, 0, 0

    # ---- 剔除旧补点，只留真实观测 ----
    real = {}
    for h in hist:
        if not h or not h.get("t"):
            continue
        if h.get("补") is True:
            continue                       # 补点不是观测值，丢弃后重建
        try:
            dt = datetime.strptime(str(h["t"]), "%Y-%m-%d %H:%M:%S")
        except Exception:
            continue
        if tz is not None:
            dt = dt.replace(tzinfo=tz)
        key = align(dt, bh)
        real[key] = {"赞": _num(h.get("赞")), "藏": _num(h.get("藏")), "评": _num(h.get("评"))}

    if not real:
        # 全是补点（异常情况），原样返回
        return hist, 0, 0

    order = sorted(real.keys())
    step = timedelta(hours=bh)
    out = {}

    def put(dt, row):
        out[dt.strftime("%Y-%m-%d %H:%M:%S")] = row

    # ---- 真实点之间补格 ----
    for i, key in enumerate(order):
        tstr = key.strftime("%Y-%m-%d %H:%M:%S")
        put(key, {"t": tstr, **real[key]})
        if i + 1 >= len(order):
            continue
        nxt = order[i + 1]
        gap = int(round((nxt - key).total_seconds() / (bh * 3600)))
        if gap <= 1:
            continue
        for g in range(1, gap):
            mid = key + step * g
            row = {"t": mid.strftime("%Y-%m-%d %H:%M:%S"), "补": True}
            for k in KEYS:
                a, b = real[key][k], real[nxt][k]
                row[k] = int(round(a + (b - a) * g / gap))
            put(mid, row)

    # ---- 尾部断档：后点还没到，先用最后一个真实值占位 ----
    if fill_tail and now is not None:
        last = order[-1]
        cur = align(now, bh)
        gap = int(round((cur - last).total_seconds() / (bh * 3600)))
        if gap >= 1:
            for g in range(1, gap + 1):
                mid = last + step * g
                put(mid, {"t": mid.strftime("%Y-%m-%d %H:%M:%S"), "补": True, **real[last]})

    res = [out[k] for k in sorted(out.keys())]
    return res, sum(1 for r in res if r.get("补")), sum(1 for r in res if r.get("补"))


def fill_file(path, bh=None, now=None, tz=None, publish_time=None):
    """补全一个 历史.json 文件。返回 (变化?, 补点总数)。"""
    try:
        hist = json.load(open(path, encoding="utf-8"))
    except Exception:
        return False, 0
    if not isinstance(hist, list) or not hist:
        return False, 0

    if bh is None:
        bh = bucket_hours_for(publish_time or "", now=now, tz=tz)

    new, _added, interp = fill_history(hist, bh, now=now, tz=tz)
    if new == hist:
        return False, interp
    json.dump(new[-800:], open(path, "w", encoding="utf-8"), ensure_ascii=False)
    return True, interp
