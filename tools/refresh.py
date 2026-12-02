#!/usr/bin/env python3
"""增量刷新（内容指纹版）

用 标题 + 正文 + 图片列表 计算指纹，与清单里保存的指纹比对：
  变了 / 仓库里没有 → 重新抓取完整内容（含评论与数据）
  没变 → 跳过

不再依赖小红书网页的 lastUpdateTime（该接口已被反爬挡住）。
"""
import hashlib
import itertools
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backfill_history import fill_history   # noqa: E402

ROOT = "/home/ubuntu/xhs_up_supervisor"
DATA_ROOT = os.path.join(ROOT, "data")
CFG_PATH = os.path.join(DATA_ROOT, "博主清单.json")

DEFAULT_BLOG = {"name": "夯夯挖宝", "uid": "66df17dd000000001d031af8"}
try:
    BLOGGERS = json.load(open(CFG_PATH, encoding="utf-8"))
    if not isinstance(BLOGGERS, list) or not BLOGGERS:
        BLOGGERS = [DEFAULT_BLOG]
except Exception:
    BLOGGERS = [DEFAULT_BLOG]

BASE = os.path.join(DATA_ROOT, "夯夯挖宝")
MANIFEST = os.path.join(BASE, "笔记时间清单.json")
TRACKED = os.path.join(BASE, "追踪清单.json")
MCP = "http://127.0.0.1:18060/mcp"
UID = "66df17dd000000001d031af8"
CFG_TOKEN = ""


def _blog_name():
    """当前正在处理的博主名（BASE 的目录名），避免把 DEFAULT_BLOG 写死进清单。"""
    return os.path.basename(BASE)


def use_blogger(name):
    """切换当前处理的博主：重设目录、清单与 UID。"""
    global BASE, MANIFEST, TRACKED, UID
    cfg = next((b for b in BLOGGERS if b.get("name") == name), None)
    if not cfg:
        return None
    BASE = os.path.join(DATA_ROOT, cfg["name"])
    MANIFEST = os.path.join(BASE, "笔记时间清单.json")
    TRACKED = os.path.join(BASE, "追踪清单.json")
    UID = cfg["uid"]
    global CFG_TOKEN
    CFG_TOKEN = cfg.get("token", "")
    return cfg
TZ = timezone(timedelta(hours=8))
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


def safe(s, n=40):
    s = re.sub(r'[\u0000-\u001f\\/:*?"<>|]', "_", s or "")
    return re.sub(r"\s+", " ", s).strip().strip(".")[:n] or "untitled"


def num(v):
    """把 '1,234' / '1.2万' 之类的计数转成整数。"""
    s = str(v or "").strip().replace(",", "")
    if not s:
        return 0
    if s.endswith("万"):
        try:
            return int(float(s[:-1]) * 10000)
        except Exception:
            return 0
    try:
        return int(float(s))
    except Exception:
        return 0


def img_id(url):
    """从图片 URL 里取稳定标识：去掉查询串和 '!格式' 后缀，只留对象 id。

    CDN 地址里含时间签名段（如 202611291916），整串参与哈希会每轮都变。
    """
    u = (url or "").split("?")[0].split("!")[0]
    return u.rsplit("/", 1)[-1]


def fingerprint(note):
    """标题 + 正文 + 图片对象 id。"""
    h = hashlib.sha1()
    h.update((note.get("title") or "").encode())
    h.update(b"\x00")
    h.update((note.get("desc") or "").encode())
    h.update(b"\x00")
    for im in note.get("imageList") or []:
        h.update(img_id(im.get("urlDefault") or im.get("urlPre") or "").encode())
        h.update(b"|")
    return h.hexdigest()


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


def find_folder(nid):
    if not os.path.isdir(BASE):
        return ""
    for f in os.listdir(BASE):
        p = os.path.join(BASE, f, "数据", "数据.json")
        if os.path.isfile(p):
            try:
                if json.load(open(p, encoding="utf-8")).get("笔记ID") == nid:
                    return f
            except Exception:
                pass
    return ""


def next_index():
    nums = [int(m.group(1)) for f in (os.listdir(BASE) if os.path.isdir(BASE) else [])
            if (m := re.match(r"(\d+)_", f))]
    return (max(nums) + 1) if nums else 1


def old_snapshot(ndir):
    """读出上一版内容，用于生成变更说明。"""
    out = {"title": "", "desc": "", "tags": [], "imgs": [], "change": ""}
    if not os.path.isdir(ndir):
        return out
    p = os.path.join(ndir, "数据", "数据.json")
    if os.path.isfile(p):
        try:
            m = json.load(open(p, encoding="utf-8"))
            out["title"] = m.get("标题", "")
            out["change"] = m.get("变更时间", "")
        except Exception:
            pass
    p = os.path.join(ndir, "文字", "正文.txt")
    if os.path.isfile(p):
        out["desc"] = open(p, encoding="utf-8").read()
    p = os.path.join(ndir, "文字", "标签.txt")
    if os.path.isfile(p):
        out["tags"] = [t.strip() for t in open(p, encoding="utf-8") if t.strip()]
    p = os.path.join(ndir, "数据", "原始JSON.json")
    if os.path.isfile(p):
        try:
            note = json.load(open(p, encoding="utf-8"))["data"]["note"]
            out["imgs"] = [img_id(im.get("urlDefault") or im.get("urlPre") or "")
                           for im in note.get("imageList") or []]
        except Exception:
            pass
    return out


def bucket_hours_for(note):
    """按发布天数决定粒度：≤5 天 2 小时，5-10 天 12 小时，>10 天按天。

    time 字段缺失时不能当成 0（会算成 20500 天前 → 判成天级，一整天只写一个点），
    要回退到发布时间字符串，再不行按最细粒度处理。
    """
    age = None
    t = note.get("time")
    if t is not None and str(t).strip().isdigit() and int(t) > 0:
        age = max(0.0, (time.time() - int(t) / 1000.0) / 86400.0)
    if age is None:
        try:
            s = str(note.get("publishTime") or note.get("发布时间") or "")[:19]
            dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
            age = max(0.0, (datetime.now(TZ) - dt).total_seconds() / 86400.0)
        except Exception:
            age = 0.0
    if age <= 5:
        return 2          # 5 天内每 2 小时检查一次
    if age <= 10:
        return 12         # 5-10 天每 12 小时
    return 24             # 10 天以上不再监控，保留天级用于历史展示


def append_history(ndir, note, bucket_hours=1):
    """把当前赞藏评按粒度对齐后追加；同一格内不重复记录。"""
    if not ndir or not os.path.isdir(ndir):
        return False
    hp = os.path.join(ndir, "数据", "历史.json")
    try:
        hist = json.load(open(hp, encoding="utf-8"))
        if not isinstance(hist, list):
            hist = []
    except Exception:
        hist = []

    now = datetime.now(TZ)
    if bucket_hours >= 24:
        stamp = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif bucket_hours >= 12:
        stamp = now.replace(hour=0 if now.hour < 12 else 12, minute=0, second=0, microsecond=0)
    elif bucket_hours >= 2:
        stamp = now.replace(hour=now.hour - now.hour % 2, minute=0, second=0, microsecond=0)
    else:
        stamp = now.replace(minute=0, second=0, microsecond=0)
    key = stamp.strftime("%Y-%m-%d %H:%M:%S")

    ii = note.get("interactInfo", {})
    obs = {"t": key,
           "赞": num(ii.get("likedCount")),
           "藏": num(ii.get("collectedCount")),
           "评": num(ii.get("commentCount"))}

    if hist:
        last = hist[-1]
        last_t = str(last.get("t", ""))
        if last_t == key:
            if last.get("补"):
                # 这一格之前只是插值占位，现在拿到真实观测 → 覆盖占位
                hist[-1] = obs
            else:
                return False          # 已经有真实观测，不重复写
        elif last_t > key:
            return False              # 时间倒退，忽略
        else:
            hist.append(obs)
    else:
        hist.append(obs)
    # 补全之前的断档：中间格做线性插值，尾部断档等处用最后一个真实值先占位
    try:
        hist, _add, _itp = fill_history(hist, max(1, bucket_hours), now=now, tz=TZ)
    except Exception as e:
        log("  backfill skip: %s" % e)
    json.dump(hist[-800:], open(hp, "w", encoding="utf-8"), ensure_ascii=False)
    return True


def export_note(nid, tok, title, pinned, idx, folder_hint=""):
    """抓完整内容并落盘，返回 (folder, ok, changes)。"""
    txt, err = None, True
    for attempt in range(3):
        txt, err = tool("get_feed_detail", {"feed_id": nid, "xsec_token": tok,
                                            "load_all_comments": False})
        if not err:
            break
        log("  detail error(%d/3): %s" % (attempt + 1, (txt or "")[:100]))
        time.sleep(3 + attempt * 4)
    if err:
        return folder_hint, False, []
    obj = json.loads(txt)
    note = obj["data"]["note"]
    com = obj["data"]["comments"]
    desc = note.get("desc") or ""
    tags = extract_tags(desc)
    ii = note.get("interactInfo", {})
    imgs = note.get("imageList") or []

    folder = folder_hint or find_folder(nid)
    action = "update"
    if not folder:
        folder = "%02d_%s" % (idx, safe(title))
        action = "new"
    ndir = os.path.join(BASE, folder)
    prev = old_snapshot(ndir)
    for sub in ("图片", "文字", "评论", "数据"):
        os.makedirs(os.path.join(ndir, sub), exist_ok=True)

    new_ids = [img_id(im.get("urlDefault") or im.get("urlPre") or "") for im in imgs]
    if action == "new" or not prev["title"]:
        changes = ["新增笔记"]
        change_time = ""
    else:
        changes = []
        if prev["title"] != title:
            changes.append("标题")
        if prev["desc"] != desc:
            changes.append("正文")
        if prev["tags"] != tags:
            changes.append("标签")
        if prev["imgs"] != new_ids:
            changes.append("图片")
        change_time = (datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
                       if changes else (prev.get("change") or ""))

    url = "https://www.xiaohongshu.com/explore/%s?xsec_token=%s" % (nid, tok)
    data = {
        "笔记ID": nid, "标题": title, "链接": url, "类型": note.get("type"),
        "发布时间": fmt(note.get("time")), "最近编辑": "", "内容保存时间": "",
        "变更时间": change_time,
        "置顶": bool(pinned),
        "IP属地": note.get("ipLocation"),
        "点赞数": ii.get("likedCount"), "收藏数": ii.get("collectedCount"),
        "评论总数": ii.get("commentCount"),
        "图片数": len(imgs), "标签": tags,
        "作者": (note.get("user") or {}).get("nickname"),
        "内容指纹": fingerprint(note),
        "抓取时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
    }
    json.dump(data, open(os.path.join(ndir, "数据", "数据.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=2)

    # 赞藏评历史，供页面画趋势曲线（按该笔记当前的粒度对齐）
    append_history(ndir, note, bucket_hours_for(note))
    open(os.path.join(ndir, "数据", "原始JSON.json"), "w", encoding="utf-8").write(txt)
    open(os.path.join(ndir, "文字", "标题.txt"), "w", encoding="utf-8").write(title)
    open(os.path.join(ndir, "文字", "正文.txt"), "w", encoding="utf-8").write(desc)
    open(os.path.join(ndir, "文字", "标签.txt"), "w", encoding="utf-8").write("\n".join(tags))
    md = ("# %s\n\n- 链接：%s\n- 发布：%s\n- 点赞 %s / 收藏 %s / 评论 %s / 分享 %s\n\n## 正文\n\n%s\n\n## 标签\n\n%s\n"
          % (title, url, data["发布时间"], ii.get("likedCount"), ii.get("collectedCount"),
             ii.get("commentCount"), ii.get("sharedCount"), desc,
             " ".join("#" + x for x in tags)))
    open(os.path.join(ndir, "文字", "笔记全文.md"), "w", encoding="utf-8").write(md)

    imgdir = os.path.join(ndir, "图片")
    for old in os.listdir(imgdir):
        os.remove(os.path.join(imgdir, old))
    okimg = 0
    for n, im in enumerate(imgs, 1):
        u = im.get("urlDefault") or im.get("urlPre")
        if not u:
            continue
        try:
            blob, ext = fetch_img(u, url)
            open(os.path.join(imgdir, "%02d%s" % (n, ext)), "wb").write(blob)
            okimg += 1
        except Exception as e:
            log("  img %d fail: %s" % (n, str(e)[:50]))

    # 评论不再抓取与落盘（调用时 load_all_comments=False）

    new_ids = [img_id(im.get("urlDefault") or im.get("urlPre") or "") for im in imgs]
    log("  %s %s imgs=%d changes=%s" % (action, folder[:26], okimg, ",".join(changes)))
    return folder, True, changes


def run_current():
    os.makedirs(BASE, exist_ok=True)
    for f in list(os.listdir(BASE)):
        p = os.path.join(BASE, f)
        if os.path.isdir(p) and not os.listdir(p):
            try:
                os.rmdir(p)
                log("removed empty dir: %s" % f)
            except OSError:
                pass

    manifest = {}
    if os.path.isfile(MANIFEST):
        try:
            manifest = json.load(open(MANIFEST, encoding="utf-8")).get("笔记", {})
        except Exception:
            manifest = {}

    call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                        "clientInfo": {"name": "dsh", "version": "1.0"}})
    call("notifications/initialized", None, notify=True)

    # 笔记列表（标题 + token）
    notes = []
    tok_any = next((v.get("token") for v in manifest.values() if v.get("token")), "") or CFG_TOKEN
    txt, err = tool("user_profile", {"user_id": UID, "xsec_token": tok_any})
    if not err:
        try:
            prof = json.loads(txt)
            for i, f in enumerate(prof.get("feeds", [])):
                notes.append({"id": f["id"], "token": f.get("xsecToken", ""),
                              "title": (f.get("noteCard") or {}).get("displayTitle", ""),
                              "pinned": False})   # 接口不返回置顶标记，不能靠位置推断
        except Exception as e:
            log("profile parse fail: %s" % e)
    if not notes:
        notes = [{"id": k, "token": v.get("token", ""), "title": v.get("title", ""),
                  "pinned": v.get("pinned", False)} for k, v in manifest.items()]
    log("notes listed: %d" % len(notes))

    idx = next_index()
    changed = []       # 内容变化（标题/正文/标签/图片）
    data_only = []     # 只有赞藏评变化
    hist_added = 0     # 数据没变但补了历史点
    old_skipped = 0    # 超过 10 天、未落盘的笔记
    old_streak = 0
    first_sync = not any(v.get("folder") for v in manifest.values())

    # ---- 按发布天数分片：≤5 天每 2 小时；5-10 天每 12 小时；>10 天不再监控 ----
    tier = 1
    if "--tier" in sys.argv:
        try:
            tier = int(sys.argv[sys.argv.index("--tier") + 1])
        except Exception:
            tier = 1

    now_ts = time.time()

    def age_days(rec):
        try:
            t = datetime.strptime(rec.get("publishTime", ""), "%Y-%m-%d %H:%M:%S") \
                .replace(tzinfo=TZ).timestamp()
            return max(0.0, (now_ts - t) / 86400.0)
        except Exception:
            return 0.0      # 发布时间未知（新笔记）→ 当作最新的

    if tier == 1:
        selected = [n for n in notes if age_days(manifest.get(n["id"], {})) <= 5]
    elif tier == 2:
        selected = [n for n in notes if 5 < age_days(manifest.get(n["id"], {})) <= 10]
    else:
        selected = []          # 10 天以上的笔记不再监控

    # 已登记「超期不落盘」但又出现在列表里的笔记：它一定没被真正抓过正文，
    # 光靠 tier 分片永远轮不到它（tier 判定只看发布天数）。必须无条件补抓一次，
    # 抓完按真实发布时间重新判超期。
    # 只补「连发布时间都还没有」的条目：这类笔记判断不了属于哪一档，必须抓一次定档。
    # 已经有发布时间且超期的条目不要再排进来——它们本来就不监控，
    # 每轮都排队会导致单个博主跑十几分钟，进而把后面的博主挤掉。
    catchup = [n for n in notes
               if not (manifest.get(n["id"], {}).get("folder"))
               and not (manifest.get(n["id"], {}).get("publishTime"))]
    seen_ids = set(n["id"] for n in selected)
    for n in catchup:
        if n["id"] not in seen_ids:
            selected.insert(0, n)      # 优先补抓，别被连续超期 break 截断
            seen_ids.add(n["id"])
    if catchup:
        log("catch-up: %d registered-but-not-exported notes queued" % len(catchup))
    log("tier %d: checking %d / %d notes" % (tier, len(selected), len(notes)))

    # ---- 清单里有、这轮列表没返回的笔记 ----
    # 常见原因：作者把笔记设为仅自己可见 / 删除 / 被限流不出现在主页列表。
    # 这类笔记会静默地停止采集，历史曲线出现断档，必须显式记录。
    live_ids = set(n["id"] for n in notes)
    missing = []
    for nid, rec in manifest.items():
        if nid in live_ids:
            continue
        if not rec.get("folder"):
            continue                      # 从未落盘过，不算丢
        a = age_days(rec)
        if a > 10:
            continue                      # 已超监控期，本来就不查
        missing.append((a, nid, rec.get("folder", ""), rec.get("title", "")))
    if missing:
        log("MISSING %d notes (in manifest, absent from list):" % len(missing))
        for a, nid, folder, title in sorted(missing):
            log("  MISSING %s age=%.2fd %s" % (nid, a, (title or folder)[:28]))
        try:
            json.dump([{"id": i, "ageDays": round(a, 2), "folder": f, "title": t}
                       for a, i, f, t in sorted(missing)],
                      open("/tmp/refresh_missing_%s.json" % os.path.basename(BASE), "w",
                           encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass

    for n in selected:
        light, err = None, True
        for attempt in range(3):
            light, err = tool("get_feed_detail", {"feed_id": n["id"], "xsec_token": n["token"],
                                                  "load_all_comments": False})
            if not err:
                break
            log("  light fail(%d/3) %s: %s" % (attempt + 1, n["title"][:14], (light or "")[:60]))
            time.sleep(2 + attempt * 3)
        if err:
            log("  skip %s: 连续 3 次抓取失败" % n["title"][:14])
            continue
        try:
            note = json.loads(light)["data"]["note"]
        except Exception:
            log("  parse fail %s" % (n["title"][:14]))
            continue
        fp = fingerprint(note)
        ii = note.get("interactInfo", {})
        dat = (str(ii.get("likedCount") or ""), str(ii.get("collectedCount") or ""),
               str(ii.get("commentCount") or ""))
        rec = manifest.setdefault(n["id"], {})
        folder_was_empty = not rec.get("folder")
        rec.update({"title": n["title"], "token": n["token"], "pinned": n["pinned"],
                    "publishTime": fmt(note.get("time")) or rec.get("publishTime", ""),
                    "lastChecked": time.time()})
        folder = rec.get("folder") or find_folder(n["id"])
        # 上次已判过「>10 天不落盘」但当时可能只是元数据没填全（publishTime 缺失导致 age 算错）。
        # 现在按这次抓到的真实发布时间重算一次，仍超期才真的跳过。
        if not folder and rec.get("内容指纹") and fp == rec.get("内容指纹"):
            rec["publishTime"] = fmt(note.get("time")) or rec.get("publishTime", "")
            if age_days(rec) > 10:
                # 按真实发布时间确认已超期：不是漏抓，是真的不监控
                old_skipped += 1
                log("  skip(>10d) %s" % n["title"][:16])
                continue
        if folder:
            rec["folder"] = folder
        if not folder and age_days(rec) > 10:
            # 首次抓取遇到 10 天以上的笔记：只登记，不落盘（不在监控范围）
            rec["内容指纹"] = fp
            rec["folder"] = ""
            old_skipped += 1
            old_streak += 1
            log("  skip(>10d) %s" % n["title"][:16])
            time.sleep(0.8)
            # 仅在首次同步（无任何历史目录）时启用提前结束：
            # 稳定运行后不再提前退出，避免置顶/乱序的旧笔记把后面的新笔记挡掉
            if old_streak >= 3 and first_sync:
                log("  stop scanning: %d consecutive notes older than 10 days" % old_streak)
                break
            continue
        old_streak = 0
        if fp != rec.get("内容指纹") or not folder:
            # 内容指纹没变但还没目录 = 之前只登记没落盘，这次必须导出；
            # 但不能走 changed（那会推微信），用 data_only 通道静默导出。
            if folder_was_empty and fp == rec.get("内容指纹"):
                data_only.append((n, fp, folder))
                log("  catch-up %s" % n["title"][:18])
            else:
                changed.append((n, fp, folder))
                log("  CHANGED %s" % n["title"][:20])
        elif folder and dat != tuple(rec.get("数据指纹") or ("", "", "")):
            if age_days(rec) <= 10:
                data_only.append((n, fp, folder))
                log("  data-only %s %s->%s" % (n["title"][:14], rec.get("数据指纹"), dat))
        elif folder:
            # 数据没变也补一个点；粒度随发布天数变化（小时 / 6 小时 / 天）
            if append_history(os.path.join(BASE, folder), note, bucket_hours_for(note)):
                hist_added += 1
        rec["待写数据指纹"] = list(dat)
        time.sleep(0.8)

    log("CHANGED: %d / %d, data-only: %d (tier %d)"
        % (len(changed), len(selected), len(data_only), tier))

    details = []
    for n, fp, folder in changed:
        new_folder, ok, changes = export_note(n["id"], n["token"], n["title"], n["pinned"], idx, folder)
        if not ok:
            continue
        try:
            idx = max(idx, int(new_folder.split("_", 1)[0]) + 1)
        except Exception:
            pass
        meta = json.load(open(os.path.join(BASE, new_folder, "数据", "数据.json"), encoding="utf-8"))
        manifest[n["id"]] = {
            "title": n["title"], "token": n["token"], "pinned": n["pinned"],
            "folder": new_folder, "内容指纹": fp,
            "publishTime": meta.get("发布时间", ""),
            "lastUpdateTime": "", "maxTime": 0,
        }
        details.append({"title": meta.get("标题") or n["title"],
                        "folder": new_folder,
                        "url": meta.get("链接", ""),
                        "changes": changes,
                        "publishTime": meta.get("发布时间", ""),
                        "at": meta.get("抓取时间", "")})
        if manifest[n["id"]].get("待写数据指纹"):
            manifest[n["id"]]["数据指纹"] = manifest[n["id"]].pop("待写数据指纹")

    # 只有数据变化的笔记：更新数据并提交，但不计入 details（不推微信）
    for n, fp, folder in data_only:
        new_folder, ok, _changes = export_note(n["id"], n["token"], n["title"], n["pinned"], idx, folder)
        if not ok:
            continue
        rec = manifest.setdefault(n["id"], {})
        rec.pop("待写数据指纹", None)
        meta = {}
        try:
            meta = json.load(open(os.path.join(BASE, new_folder, "数据", "数据.json"), encoding="utf-8"))
        except Exception:
            pass
        rec["数据指纹"] = [str(meta.get("点赞数") or ""), str(meta.get("收藏数") or ""),
                          str(meta.get("评论总数") or "")]

    # 统一重排索引：按内容指纹更新时间（抓取时间）倒序
    rows = []
    for nid, rec in manifest.items():
        folder = rec.get("folder") or ""
        if not folder:
            continue
        p = os.path.join(BASE, folder, "数据", "数据.json")
        if not os.path.isfile(p):
            continue
        meta = json.load(open(p, encoding="utf-8"))
        rec["title"] = meta.get("标题", rec.get("title", ""))
        rec["publishTime"] = meta.get("发布时间", "")
        rec["爬取时间"] = meta.get("抓取时间", "")
        rows.append((rec.get("爬取时间", ""), nid, rec))
    rows.sort(reverse=True)

    tracked = [{"folder": rec["folder"], "rank": i, "id": nid, "title": rec.get("title", ""),
                "pinned": rec.get("pinned", False),
                "publishTime": rec.get("publishTime", ""),
                "lastUpdateTime": ""}
               for i, (_, nid, rec) in enumerate(rows, 1)]

    json.dump({"博主": _blog_name(), "生成时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
               "说明": "内容指纹 = 标题 + 正文 + 图片列表；指纹变化即重新抓取",
               "笔记": manifest},
              open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"博主": _blog_name(), "生成时间": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
               "排序": "最近抓取", "笔记": tracked},
              open(TRACKED, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"博主": os.path.basename(BASE), "tier": tier, "checked": len(selected),
               "changed": len(changed), "dataOnly": len(data_only),
               "details": details,
               "at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")},
              open("/tmp/refresh_result_%s.json" % os.path.basename(BASE), "w", encoding="utf-8"), ensure_ascii=False)
    log("DONE tier=%d notes=%d folders=%d changed=%d dataOnly=%d histAdded=%d skippedOld=%d"
        % (tier, len(notes), len(tracked), len(changed), len(data_only), hist_added, old_skipped))
    if changed or data_only or hist_added:
        sys.exit(10)      # 10 = 有变化（含仅数据/补历史点），供流水线判断是否需要重建发布


def main():
    if "--blogger" in sys.argv:
        name = sys.argv[sys.argv.index("--blogger") + 1]
        if not use_blogger(name):
            log("unknown blogger: %s" % name)
            sys.exit(2)
        run_current()
        return
    code = 0
    for b in BLOGGERS:
        use_blogger(b["name"])
        try:
            run_current()
        except SystemExit as e:
            code = max(code, int(e.code or 0))
    sys.exit(code)


if __name__ == "__main__":
    main()
