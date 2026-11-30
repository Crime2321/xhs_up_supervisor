#!/usr/bin/env python3
"""把本轮的变更详情推到微信（Markdown），失败重试并进入待发队列。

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
    """单次尝试，不在此处退避。失败直接入队，等下一轮任务补发。

    网关内部已有若干次重试（一次失败调用约 18 秒），这里再叠加
    30s/120s 的等待会让一条消息卡三分钟，得不偿失。
    """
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
# 每轮最多补发 3 条，避免积压多时把任务拖住
for item in pending[:3]:
    ok, _ = send(item.get("msg") or "")
    if not ok:
        still.append(item)
still.extend(pending[3:])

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
