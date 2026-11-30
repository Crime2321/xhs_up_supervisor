#!/usr/bin/env python3
"""把本轮各博主的变更推送到微信（Markdown），失败入队等下次补发。

读取 /tmp/refresh_result_<博主>.json（refresh.py 每个博主各写一份）。
加 --dry-run 只打印不发送。
"""
import glob
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta

OUTBOX = "/home/ubuntu/xhs_up_supervisor/logs/notify_outbox.json"
HERMES = "/home/ubuntu/.hermes/hermes-agent/venv/bin/python"
URL = "http://212.129.155.192/"
TZ = timezone(timedelta(hours=8))

dry = "--dry-run" in sys.argv


def render(data):
    details = data.get("details") or []
    blogger = data.get("博主") or ""
    lines = ["**【%s】%d 篇有更新**" % (blogger or "刷数", len(details)), ""]
    for i, x in enumerate(details, 1):
        title = (x.get("title") or "(无标题)").strip()
        url = x.get("url") or ""
        head = "[%s](%s)" % (title, url) if url else title
        changes = "、".join(x.get("changes") or [])
        lines.append("%d. %s" % (i, head))
        if changes:
            lines.append("   - 改动：%s" % changes)
        lines.append("")
    lines.append("[查看完整监控](%s)" % URL)
    return "\n".join(lines).strip()


def send(msg):
    """单次尝试；失败入队，等下一轮补发（网关内部已自带若干次重试）。"""
    try:
        r = subprocess.run([HERMES, "-m", "hermes_cli.main", "send",
                            "--to", "weixin", msg],
                           capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        return False, "send timeout"
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if r.returncode == 0 and "send failed" not in out.lower():
        return True, out
    return False, out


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
for item in pending[:3]:
    ok, _ = send(item.get("msg") or "")
    if not ok:
        still.append(item)
still.extend(pending[3:])


results = []
for path in sorted(glob.glob("/tmp/refresh_result_*.json")) + ["/tmp/refresh_result.json"]:
    if not os.path.exists(path):
        continue
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        continue
    if data.get("details"):
        results.append(data)

for data in results:
    msg = render(data)
    if dry:
        print(msg)
        print()
        continue
    ok, out = send(msg)
    if ok:
        print(msg)
    else:
        still.append({"msg": msg,
                      "at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                      "reason": out[:200]})
        print("NOTIFY FAILED, queued:", out[:200])

save_outbox(still)
if still and not dry:
    sys.exit(2)
