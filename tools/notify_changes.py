#!/usr/bin/env python3
"""把本轮的变更详情推送到微信。

读取 /tmp/refresh_result.json（refresh.py 写入），有变化时才发。
加 --dry-run 只打印不发送，用于调试。
"""
import json
import subprocess
import sys

RESULT = "/tmp/refresh_result.json"
HERMES = "/home/ubuntu/.hermes/hermes-agent/venv/bin/python"
URL = "http://212.129.155.192/"

dry = "--dry-run" in sys.argv

try:
    data = json.load(open(RESULT, encoding="utf-8"))
except Exception:
    sys.exit(0)

details = data.get("details") or []
if not details:
    sys.exit(0)

blogger = data.get("博主") or ""
head = "【小红书%s】%d 篇有更新" % (" · " + blogger if blogger else "", len(details))
lines = [head, ""]
for i, x in enumerate(details, 1):
    title = x.get("title") or "(无标题)"
    changes = x.get("changes") or []
    pub = (x.get("publishTime") or "")[:10]
    at = (x.get("at") or "")[:16]
    lines.append("%d) %s" % (i, title))
    lines.append("   改动：" + "、".join(changes))
    lines.append("   发布 %s · 检测于 %s" % (pub or "—", at))
    lines.append("")
lines.append(URL)

msg = "\n".join(lines).strip()

if dry:
    print(msg)
    sys.exit(0)

subprocess.run([HERMES, "-m", "hermes_cli.main", "send",
                "--to", "weixin", "--subject", "小红书更新", msg], check=False)
print(msg)
