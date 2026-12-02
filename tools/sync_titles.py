#!/usr/bin/env python3
"""Refresh note titles from the live profile so the sidebar always shows the latest title."""
import itertools
import json
import os
import urllib.request
from datetime import datetime, timezone, timedelta

BASE = "/home/ubuntu/xhs_up_supervisor/data/夯夯挖宝"
MCP = "http://127.0.0.1:18060/mcp"
UID = "66df17dd000000001d031af8"
TZ = timezone(timedelta(hours=8))
sid = None
ids = itertools.count(1)


def call(method, params=None, notify=False):
    global sid
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if not notify:
        body["id"] = next(ids)
    req = urllib.request.Request(MCP, data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json, text/event-stream")
    if sid:
        req.add_header("Mcp-Session-Id", sid)
    with urllib.request.urlopen(req, timeout=120) as r:
        n = r.headers.get("Mcp-Session-Id")
        if n:
            sid = n
        return r.read().decode("utf-8", "replace")


def parse(raw):
    t = (raw or "").strip()
    if "data:" in t:
        d = [l[5:].strip() for l in t.splitlines() if l.startswith("data:")]
        t = d[-1] if d else ""
    return json.loads(t) if t else {}


manifest_path = os.path.join(BASE, "笔记时间清单.json")
manifest = json.load(open(manifest_path, encoding="utf-8"))["笔记"]

tok = next((v.get("token") for v in manifest.values() if v.get("token")), "")
call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "dsh", "version": "1.0"}})
call("notifications/initialized", None, notify=True)
r = parse(call("tools/call", {"name": "user_profile",
                              "arguments": {"user_id": UID, "xsec_token": tok}}))
try:
    feeds = json.loads(r["result"]["content"][0]["text"]).get("feeds", [])
except Exception as e:
    print("profile fetch failed:", e)
    raise SystemExit(1)

print("profile notes:", len(feeds))
updated = 0
for f in feeds:
    nid = f["id"]
    title = (f.get("noteCard") or {}).get("displayTitle") or ""
    rec = manifest.get(nid)
    if not rec or not title or title == rec.get("title"):
        continue
    print("  %s -> %s" % (rec.get("title", "")[:22], title[:22]))
    rec["title"] = title
    folder = rec.get("folder")
    if not folder:
        continue
    p = os.path.join(BASE, folder, "数据", "数据.json")
    if os.path.isfile(p):
        d = json.load(open(p, encoding="utf-8"))
        d["标题"] = title
        json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    tp = os.path.join(BASE, folder, "文字", "标题.txt")
    if os.path.isdir(os.path.dirname(tp)):
        open(tp, "w", encoding="utf-8").write(title)
    updated += 1

json.dump({"博主": os.path.basename(BASE), "生成时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
           "说明": "以 max(发布时间, 编辑时间) 作为最近更新时间", "笔记": manifest},
          open(manifest_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

tp = os.path.join(BASE, "追踪清单.json")
if os.path.isfile(tp):
    t = json.load(open(tp, encoding="utf-8"))
    for rec in t["笔记"]:
        m = manifest.get(rec["id"])
        if m:
            rec["title"] = m["title"]
    json.dump(t, open(tp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

print("titles updated:", updated)
