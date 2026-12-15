#!/usr/bin/env python3
"""把本轮各博主的变更推送到微信（Markdown），失败入队等下次补发。

读取 /tmp/refresh_result_<博主>.json（refresh.py 每个博主各写一份）。
加 --dry-run 只打印不发送。
"""
import argparse
import fcntl
import glob
import json
import os
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta

OUTBOX = "/home/ubuntu/xhs_up_supervisor/logs/notify_outbox.json"
HERMES = "/home/ubuntu/.hermes/hermes-agent/venv/bin/python"
URL = "http://212.129.155.192/"
TZ = timezone(timedelta(hours=8))

SPOOL = Path(OUTBOX).parent / "notify_spool"
DRAIN_LOCK = SPOOL / "drain.lock"
MAX_ATTEMPTS = 3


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
        with open(OUTBOX, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return []


def atomic_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".pending-", delete=False) as fh:
        temporary = Path(fh.name)
        try:
            json.dump(value, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def result_messages():
    for path in sorted(glob.glob("/tmp/refresh_result_*.json")) + ["/tmp/refresh_result.json"]:
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            continue
        if data.get("details"):
            yield render(data)


def queue_results():
    SPOOL.mkdir(parents=True, exist_ok=True)
    for message in result_messages():
        # Use a unique ID so separate runs can queue updates independently.
        with tempfile.NamedTemporaryFile(dir=SPOOL, prefix=".id-") as reservation:
            path = Path(reservation.name).with_name(Path(reservation.name).name[1:] + ".json")
            atomic_json(path, {"msg": message,
                               "at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")})


def drain():
    SPOOL.mkdir(parents=True, exist_ok=True)
    with DRAIN_LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return

        # New notifications go first. Rotate a failed item and stop this batch
        # to avoid hammering a rate-limited gateway.
        queued = sorted(SPOOL.glob("id-*.json"), key=lambda path: path.stat().st_mtime)
        for path in queued[:MAX_ATTEMPTS]:
            with path.open(encoding="utf-8") as fh:
                item = json.load(fh)
            ok, error = send(item["msg"])
            if not ok:
                os.utime(path)
                print("Notification queued for retry:", error[:200], flush=True)
                return
            path.unlink()
            print("Notification sent", flush=True)

        pending = load_outbox()
        budget = MAX_ATTEMPTS - min(len(queued), MAX_ATTEMPTS)
        for _ in range(min(len(pending), budget)):
            item = pending.pop(0)
            ok, error = send(item["msg"])
            if not ok:
                pending.append(item)
                print("Outbox retry failed:", error[:200], flush=True)
            atomic_json(Path(OUTBOX), pending)
            if not ok:
                break


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--queue", action="store_true")
    mode.add_argument("--drain", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.dry_run:
        for message in result_messages():
            print(message, end="\n\n")
        return
    if not args.drain:
        queue_results()
    if not args.queue:
        drain()


if __name__ == "__main__":
    main()
