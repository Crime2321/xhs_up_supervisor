#!/usr/bin/env python3
"""UX 行为日志收集器。

接收前端 POST /api/log 的批量事件，按天追加到 logs/ux-YYYYMMDD.jsonl。
每行一条：{"ts", "ip", "ua", "sid", "blogger", "note", "events":[...]}
"""
import json
import os
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = "/home/ubuntu/xhs_up_supervisor"
LOGDIR = os.path.join(ROOT, "logs")
TZ = timezone(timedelta(hours=8))
MAX_BODY = 256 * 1024

os.makedirs(LOGDIR, exist_ok=True)


class Handler(BaseHTTPRequestHandler):
    server_version = "xhs-ux/1.0"

    def log_message(self, fmt, *args):
        pass

    def _path(self):
        return os.path.join(LOGDIR, "ux-%s.jsonl" % datetime.now(TZ).strftime("%Y%m%d"))

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_GET(self):
        if not self.path.startswith("/jobs.json"):
            self.send_response(404)
            self.end_headers()
            return
        import time as _t
        cache = (getattr(self.server, "_jobs_cache", None) or {}).get(self.path)
        now = _t.time()
        if not cache or now - cache[0] > 15:
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location(
                    "jobs_status", "/home/ubuntu/xhs_up_supervisor/tools/jobs_status.py")
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                from urllib.parse import urlparse, parse_qs
                q = parse_qs(urlparse(self.path).query)
                from datetime import datetime, timezone, timedelta
                tz = timezone(timedelta(hours=8))
                st = en = None
                if q.get("from"):
                    st = datetime.strptime(q["from"][0], "%Y-%m-%dT%H")
                    st = st.replace(tzinfo=tz)
                if q.get("to"):
                    en = datetime.strptime(q["to"][0], "%Y-%m-%dT%H")
                    en = en.replace(tzinfo=tz)
                body = json.dumps(mod.build(st, en), ensure_ascii=False).encode("utf-8")
            except Exception as e:
                body = json.dumps({"error": str(e)}, ensure_ascii=False).encode("utf-8")
            cache = (now, body)
            store = getattr(self.server, "_jobs_cache", None) or {}
            store[self.path] = cache
            self.server._jobs_cache = store
        body = cache[1]
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.path.startswith("/api/log"):
            self.send_response(404)
            self.end_headers()
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            self.send_response(413)
            self.end_headers()
            return
        raw = self.rfile.read(n)
        try:
            payload = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            self.send_response(400)
            self.end_headers()
            return

        ip = (self.headers.get("X-Real-IP")
              or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
              or self.client_address[0])
        rec = {
            "ts": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
            "ip": ip,
            "ua": (self.headers.get("User-Agent") or "")[:300],
            "sid": str(payload.get("sid") or "")[:40],
            "blogger": str(payload.get("blogger") or "")[:40],
            "note": str(payload.get("note") or "")[:40],
            "vp": str(payload.get("vp") or "")[:20],
            "lang": str(payload.get("lang") or "")[:10],
            "events": payload.get("events") or [],
        }
        try:
            with open(self._path(), "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            self.send_response(500)
            self.end_headers()
            return
        self.send_response(204)
        self._cors()
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18080), Handler).serve_forever()
