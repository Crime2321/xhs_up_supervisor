#!/usr/bin/env python3
"""Incremental refresh: track max(publish, edit) per note and re-export only what changed."""
import itertools
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

ROOT = "/home/ubuntu/xhs_up_supervisor"
BASE = os.path.join(ROOT, "data", "夯夯挖宝")
MANIFEST = os.path.join(BASE, "笔记时间清单.json")
TRACKED = os.path.join(BASE, "追踪清单.json")
MCP = "http://127.0.0.1:18060/mcp"
UID = "66df17dd000000001d031af8"
TZ = timezone(timedelta(hours=8))
TOP_N = 10
UA_M = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/148.0.0.0 Safari/537.36")

sid = None
ids = itertools.count(1)


def log(m):
    print("[%s] %s" % (datetime.now(TZ).strftime("%H:%M:%S"), m), flush=True)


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
    with urllib.request.urlopen(req, timeout=300) as r:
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


def tool(name, args):
    r = parse(call("tools/call", {"name": name, "arguments": args}))
    res = r.get("result", {})
    for item in res.get("content", []):
        if item.get("type") == "text":
            return item.get("text", ""), res.get("isError", False)
    return "", True


def fmt(ms):
    try:
        return datetime.fromtimestamp(int(ms) / 1000, TZ).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def ssr_times(nid, tok):
    url = ("https://www.xiaohongshu.com/discovery/item/%s?xsec_token=%s&xsec_source=app_share"
           % (nid, urllib.parse.quote(tok or "", safe="")))
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA_M, "Accept": "text/html"})
            with urllib.request.urlopen(req, timeout=25) as r:
                body = r.read().decode("utf-8", "replace")
            upd = re.findall(r'"lastUpdateTime"\s*:\s*(\d+)', body)
            tm = re.findall(r'"time"\s*:\s*(\d{13})', body)
            if upd or tm:
                pub = int(tm[0]) if tm else 0
                edit = int(upd[0]) if upd else 0
                return pub, edit
        except Exception:
            pass
        time.sleep(1.5 + attempt * 1.5)
    return None, None


def safe(s, n=40):
    s = re.sub(r'[\u0000-\u001f\\/:*?"<>|]', "_", s or "")
    return re.sub(r"\s+", " ", s).strip().strip(".")[:n] or "untitled"


def fetch_img(url, referer):
    req = urllib.request.Request(url)
    req.add_header("User-Agent", UA)
    req.add_header("Referer", referer)
    with urllib.request.urlopen(req, timeout=90) as r:
        blob = r.read()
        ct = (r.headers.get("Content-Type") or "").lower()
    return blob, (".webp" if "webp" in ct else ".png" if "png" in ct else ".jpg")


def extract_tags(desc):
    out = []
    for t in re.findall(r"#([^#\[\]\n]{1,30})(?:\[话题\])?#", desc or ""):
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out


def folder_index():
    nums = [int(m.group(1)) for f in (os.listdir(BASE) if os.path.isdir(BASE) else [])
            if (m := re.match(r"(\d+)_", f))]
    return (max(nums) + 1) if nums else 1


def export_note(nid, tok, title, pub, edit, pinned, idx, folder_hint=""):
    folder = folder_hint or None
    if not folder:
        for f in os.listdir(BASE):
            p = os.path.join(BASE, f, "数据", "数据.json")
            if os.path.isfile(p):
                try:
                    if json.load(open(p, encoding="utf-8")).get("笔记ID") == nid:
                        folder = f
                        break
                except Exception:
                    pass
    # 先取详情，成功后才落盘，避免失败时留下空目录
    txt, err = tool("get_feed_detail", {"feed_id": nid, "xsec_token": tok,
                                        "load_all_comments": True, "limit": 100})
    if err:
        log("  detail error %s" % txt[:120])
        return folder or "", False

    action = "update"
    if not folder:
        folder = "%02d_%s" % (idx, safe(title))
        action = "new"
    ndir = os.path.join(BASE, folder)
    for sub in ("图片", "文字", "评论", "数据"):
        os.makedirs(os.path.join(ndir, sub), exist_ok=True)
    obj = json.loads(txt)
    note = obj["data"]["note"]
    com = obj["data"]["comments"]
    desc = note.get("desc") or ""
    tags = extract_tags(desc)
    ii = note.get("interactInfo", {})
    imgs = note.get("imageList") or []
    url = "https://www.xiaohongshu.com/explore/%s?xsec_token=%s" % (nid, tok)
    edited = edit if (pub and edit and edit > pub) else 0
    data = {
        "笔记ID": nid, "标题": title, "链接": url, "类型": note.get("type"),
        "发布时间": fmt(pub), "最近编辑": fmt(edited), "内容保存时间": fmt(edit),
        "置顶": bool(pinned),
        "IP属地": note.get("ipLocation"),
        "点赞数": ii.get("likedCount"), "收藏数": ii.get("collectedCount"),
        "评论总数": ii.get("commentCount"), "分享数": ii.get("sharedCount"),
        "图片数": len(imgs), "标签": tags,
        "作者": (note.get("user") or {}).get("nickname"),
        "抓取时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "最近更新时间": max(pub or 0, edit or 0),
    }
    json.dump(data, open(os.path.join(ndir, "数据", "数据.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    open(os.path.join(ndir, "数据", "原始JSON.json"), "w", encoding="utf-8").write(txt)
    open(os.path.join(ndir, "文字", "标题.txt"), "w", encoding="utf-8").write(title)
    open(os.path.join(ndir, "文字", "正文.txt"), "w", encoding="utf-8").write(desc)
    open(os.path.join(ndir, "文字", "标签.txt"), "w", encoding="utf-8").write("\n".join(tags))
    md = ("# %s\n\n- 链接：%s\n- 发布：%s\n- 最近编辑：%s\n- 点赞 %s / 收藏 %s / 评论 %s / 分享 %s\n\n## 正文\n\n%s\n\n## 标签\n\n%s\n"
          % (title, url, data["发布时间"], data["最近编辑"], ii.get("likedCount"),
             ii.get("collectedCount"), ii.get("commentCount"), ii.get("sharedCount"),
             desc, " ".join("#" + x for x in tags)))
    open(os.path.join(ndir, "文字", "笔记全文.md"), "w", encoding="utf-8").write(md)

    imgdir = os.path.join(ndir, "图片")
    for old in os.listdir(imgdir):
        os.remove(os.path.join(imgdir, old))
    for n, im in enumerate(imgs, 1):
        u = im.get("urlDefault") or im.get("urlPre")
        if not u:
            continue
        try:
            blob, ext = fetch_img(u, url)
            open(os.path.join(imgdir, "%02d%s" % (n, ext)), "wb").write(blob)
        except Exception as e:
            log("  img %d fail %s" % (n, str(e)[:50]))

    clist = (com or {}).get("list") or []
    clist.sort(key=lambda c: int(c.get("likeCount") or 0), reverse=True)
    slim = [{
        "评论ID": c.get("id"), "用户": (c.get("userInfo") or {}).get("nickname"),
        "用户ID": (c.get("userInfo") or {}).get("userId"),
        "内容": c.get("content"), "点赞数": c.get("likeCount"),
        "时间": fmt(c.get("createTime")), "IP属地": c.get("ipLocation"),
        "子评论数": c.get("subCommentCount"),
        "子评论": [{"用户": (s.get("userInfo") or {}).get("nickname"),
                    "内容": s.get("content"), "点赞数": s.get("likeCount")}
                   for s in (c.get("subComments") or [])[:5]],
    } for c in clist[:50]]
    json.dump(slim, open(os.path.join(ndir, "评论", "评论_top50.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)
    lines = ["# 评论（按点赞排序，共 %d 条，原始 %d 条）\n" % (len(slim), len(clist))]
    for i2, c in enumerate(slim, 1):
        lines.append("%d. **%s**（赞 %s，%s）: %s" % (i2, c["用户"], c["点赞数"], c["时间"], c["内容"]))
        for s in c["子评论"]:
            lines.append("   - %s: %s" % (s["用户"], s["内容"]))
    open(os.path.join(ndir, "评论", "评论_top50.md"), "w", encoding="utf-8").write("\n".join(lines))
    log("  %s %s imgs=%d comments=%d likes=%s" % (action, folder[:24], len(imgs), len(slim), ii.get("likedCount")))
    return folder, True


def main():
    os.makedirs(BASE, exist_ok=True)
    # 清理历史失败留下的空目录
    for f in list(os.listdir(BASE)):
        p = os.path.join(BASE, f)
        if os.path.isdir(p) and not os.listdir(p):
            try:
                os.rmdir(p)
                log("removed empty dir: %s" % f)
            except OSError:
                pass
    call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "dsh", "version": "1.0"}})
    call("notifications/initialized", None, notify=True)

    manifest = {}
    if os.path.isfile(MANIFEST):
        manifest = json.load(open(MANIFEST, encoding="utf-8")).get("笔记", {})

    # note list + tokens
    notes = []
    if os.path.isfile("/tmp/note_times.json") and not manifest:
        seed = json.load(open("/tmp/note_times.json", encoding="utf-8"))
        for r in seed:
            notes.append({"id": r["id"], "token": r.get("token", ""), "title": r.get("title", ""),
                          "pinned": r.get("pinned", False)})
        log("seeded from note_times.json: %d" % len(notes))
    else:
        tok = None
        for v in manifest.values():
            tok = v.get("token")
            if tok:
                break
        txt, err = tool("user_profile", {"user_id": UID, "xsec_token": tok})
        if not err:
            try:
                prof = json.loads(txt)
                for i, f in enumerate(prof.get("feeds", [])):
                    notes.append({"id": f["id"], "token": f.get("xsecToken", ""),
                                  "title": f.get("noteCard", {}).get("displayTitle", ""),
                                  "pinned": i == 0})
                log("profile listed: %d" % len(notes))
            except Exception as e:
                log("profile parse fail: %s" % e)
    if not notes:
        notes = [{"id": k, "token": v.get("token", ""), "title": v.get("title", ""),
                  "pinned": v.get("pinned", False)} for k, v in manifest.items()]
        log("fallback to manifest list: %d" % len(notes))

    idx = folder_index()
    changed = []
    for i, n in enumerate(notes, 1):
        pub, edit = ssr_times(n["id"], n["token"])
        key = max(pub or 0, edit or 0)
        old = manifest.get(n["id"], {})
        prev = old.get("maxTime") or 0
        is_new = not old
        rec = {"title": n["title"], "token": n["token"], "pinned": n["pinned"],
               "publishTime": fmt(pub) if pub else old.get("publishTime", ""),
               "lastUpdateTime": fmt(edit) if (pub and edit and edit > pub)
                                 else (fmt(edit) if (not pub and edit) else ""),
               "maxTime": key or prev,
               "folder": old.get("folder", "")}
        manifest[n["id"]] = rec
        if is_new or (key and key != prev):
            changed.append((n, rec, is_new, key, prev))
        time.sleep(1.2)

    log("CHANGED: %d / %d" % (len(changed), len(notes)))
    for n, rec, is_new, key, prev in changed:
        log("  %s %s  %s -> %s" % ("NEW" if is_new else "UPD", n["title"][:24],
                                   fmt(prev) if prev else "-", fmt(key)))
        folder, ok = export_note(n["id"], n["token"], n["title"], key if key else 0, key if key else 0,
                                 n["pinned"], idx, rec.get("folder", ""))
        if ok:
            rec["folder"] = folder
            try:
                idx = max(idx, int(folder.split("_", 1)[0]) + 1)
            except Exception:
                pass

    # rank by maxTime, keep top N for the site
    ranked = sorted(manifest.items(), key=lambda kv: kv[1].get("maxTime") or 0, reverse=True)
    tracked = []
    for rank, (nid, rec) in enumerate(ranked[:TOP_N], 1):
        if not rec.get("folder"):
            log("top%d missing folder, exporting %s" % (rank, rec["title"][:20]))
            folder, ok = export_note(nid, rec["token"], rec["title"],
                                     int(datetime.strptime(rec["publishTime"], "%Y-%m-%d %H:%M:%S")
                                         .replace(tzinfo=TZ).timestamp() * 1000) if rec.get("publishTime") else 0,
                                     int(datetime.strptime(rec["lastUpdateTime"], "%Y-%m-%d %H:%M:%S")
                                         .replace(tzinfo=TZ).timestamp() * 1000) if rec.get("lastUpdateTime") else 0,
                                     rec.get("pinned", False), idx, rec.get("folder", ""))
            if ok:
                rec["folder"] = folder
                try:
                    idx = max(idx, int(folder.split("_", 1)[0]) + 1)
                except Exception:
                    pass
        if rec.get("folder"):
            tracked.append({"folder": rec["folder"], "rank": rank, "id": nid, "title": rec["title"],
                            "pinned": rec.get("pinned", False),
                            "publishTime": rec.get("publishTime", ""),
                            "lastUpdateTime": rec.get("lastUpdateTime", "")})

    json.dump({"博主": "夯夯挖宝", "生成时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
               "说明": "以 max(发布时间, 编辑时间) 作为最近更新时间，仅更新时间变化的笔记内容",
               "笔记": manifest},
              open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"博主": "夯夯挖宝", "生成时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
               "排序": "最近更新", "笔记": tracked},
              open(TRACKED, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("DONE tracked=%d total=%d changed=%d" % (len(tracked), len(manifest), len(changed)))


if __name__ == "__main__":
    main()
