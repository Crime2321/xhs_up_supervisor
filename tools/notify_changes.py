#!/usr/bin/env python3
"""把本轮的变更详情推送到微信，失败重试并进入待发队列。

读取 /tmp/refresh_result.json（refresh.py 写入），有变化时才发。
每次运行先尝试把待发队列里的消息补发出去。
加 --dry-run 只打印不发送，用于调试。
"""
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta

RESULT = "/tmp/refresh_result.json"
OUTBOX = "/home/ubuntu/xhs_up_supervisor/logs/notify_outbox.json"
HERMES = "/home/ubuntu/.hermes/hermes-agent/venv/bin/python"
URL = "http://212.129.155.192/"
TZ = timezone(timedelta(hours=8))

dry = "--dry-run" in sys.argv


def render(data):
    details = data.get("details") or []
    blogger = data.get("博主") or ""
    lines = ["【%s】%d 篇有更新" % (blogger or "刷数", len(details)), ""]
    for i, x in enumerate(details, 1):
        title = x.get("title") or "(无标题)"
        pub = (x.get("publishTime") or "")[:10]
        at = (x.get("at") or "")[:16]
        lines.append("%d) %s" % (i, title))
        lines.append("   改动：" + "、".join(x.get("changes") or []))
        lines.append("   发布 %s · 检测于 %s" % (pub or "—", at))
        lines.append("")
    lines.append(URL)
    return "\n".join(lines).strip()


def send(msg):
    """返回 (是否成功, 最后输出)。iLink 偶发限流，退避重试。"""
    last = ""
    for delay in (0, 30, 120):
        if delay:
            time.sleep(delay)
        r = subprocess.run([HERMES, "-m", "hermes_cli.main", "send",
                            "--to", "weixin", "--subject", "小红书更新", msg],
                           capture_output=True, text=True)
        last = ((r.stdout or "") + (r.stderr or "")).strip()
        if r.returncode == 0 and "send failed" not in last.lower():
            return True, last
    return False, last


def load_outbox():
    try:
        return json.load(open(OUTBOX, encoding="utf-8"))
    except Exception:
        return []


def save_outbox(items):
    try:
        os.makedirs(os.path.dirname(OUTBOX), exist_ok=True)
        json.dump(items, open(OUTBOX, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    except Exception:
        pass


pending = load_outbox()
still = []
for item in pending:
    ok, _ = send(item.get("msg") or "")
    if not ok:
        still.append(item)

try:
    data = json.load(open(RESULT, encoding="utf-8"))
except Exception:
    data = {}

details = data.get("details") or []
msg = ""
if details:
    msg = render(data)
    if dry:
        print(msg)
        save_outbox(still)
        sys.exit(0)
    ok, out = send(msg)
    if not ok:
        still.append({"msg": msg,
                      "at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                      "reason": out[:200]})
        print("NOTIFY FAILED, queued:", out[:200])
    else:
        print(msg)

save_outbox(still)
if still:
    sys.exit(2)
