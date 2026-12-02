#!/usr/bin/env python3
"""Build the site: side-by-side commit comparison with GitHub-style diff highlighting."""
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backfill_history import fill_history, bucket_hours_for   # noqa: E402

ROOT = "/home/ubuntu/xhs_up_supervisor"
DATA_ROOT = os.path.join(ROOT, "data")
OUT = os.path.join(ROOT, "site", "index.html")
POOL = {}
TZ = timezone(timedelta(hours=8))


def log(msg):
    print(msg, flush=True)


def read(path, default=""):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except Exception:
        return default


TAG_TOKEN_RE = re.compile(r"#[^#\s]+\[话题\]#")


def clean_body(s):
    """去掉正文里的 #标签[话题]# 片段：标签已经有单独的胶囊展示，正文再出现就重复了。"""
    s = TAG_TOKEN_RE.sub("", s or "")
    s = re.sub(r"[ \t]+\n", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def mime_of(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    return {"webp": "image/webp", "png": "image/png",
            "jpg": "image/jpeg", "jpeg": "image/jpeg"}.get(ext, "image/jpeg")


IMG_DIR = os.path.join(ROOT, "site", "images")


def pool_bytes(blob, path):
    """把图片写到 site/images/，返回内容哈希；同一内容只存一份。"""
    key = hashlib.sha1(blob).hexdigest()[:16]
    ext = os.path.splitext(path)[1].lower() or ".jpg"
    name = key + ext
    if key not in POOL:
        os.makedirs(IMG_DIR, exist_ok=True)
        fp = os.path.join(IMG_DIR, name)
        if not os.path.isfile(fp):
            with open(fp, "wb") as fh:
                fh.write(blob)
        POOL[key] = "images/" + name
    return key


def git(*args, binary=False):
    r = subprocess.run(["git", "-C", ROOT, "-c", "core.quotePath=false"] + list(args),
                       capture_output=True)
    if binary:
        return r.stdout if r.returncode == 0 else b""
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def parse_info(md):
    info = {"name": "", "redId": "", "userId": "", "ip": "", "desc": "",
            "follows": "", "fans": "", "likes": "", "url": "", "avatar": ""}
    for line in md.splitlines():
        line = line.strip()
        if not line.startswith("- ") or "：" not in line:
            continue
        k, v = line[2:].split("：", 1)
        m = {"小红书号": "redId", "用户ID": "userId", "地区": "ip", "简介": "desc",
             "关注": "follows", "粉丝": "fans", "获赞与收藏": "likes", "主页": "url"}
        if k.strip() in m:
            info[m[k.strip()]] = v.strip()
    return info


def build_note(ndir, folder, extra):
    meta = json.loads(read(os.path.join(ndir, "数据", "数据.json"), "{}") or "{}")
    tags = [t.strip() for t in read(os.path.join(ndir, "文字", "标签.txt")).splitlines() if t.strip()]
    imgs = []
    imgdir = os.path.join(ndir, "图片")
    if os.path.isdir(imgdir):
        for name in sorted(os.listdir(imgdir)):
            if os.path.splitext(name)[1].lower() in (".webp", ".png", ".jpg", ".jpeg"):
                with open(os.path.join(imgdir, name), "rb") as fh:
                    imgs.append(pool_bytes(fh.read(), name))
    return {
        "folder": folder, "num": folder.split("_", 1)[0],
        "title": meta.get("标题") or extra.get("title") or folder.split("_", 1)[-1],
        "noteId": meta.get("笔记ID", ""), "url": meta.get("链接", ""),
        "publishTime": meta.get("发布时间", extra.get("publishTime", "")),
        "lastUpdate": meta.get("最近编辑", extra.get("lastUpdateTime", "")),
        "changeTime": meta.get("变更时间", ""),
        "pinned": bool(meta.get("置顶", False)),
        "ip": meta.get("IP属地", ""), "likes": meta.get("点赞数", ""),
        "collects": meta.get("收藏数", ""), "commentCount": meta.get("评论总数", ""),
        "shares": "",
        "history": load_history(ndir, meta.get("发布时间", extra.get("publishTime", ""))), "tags": tags,
        "author": meta.get("作者", ""), "crawlTime": meta.get("抓取时间", ""),
        "content": clean_body(read(os.path.join(ndir, "文字", "正文.txt"))),
        "images": imgs,
    }


def load_history(ndir, publish_time):
    """读历史曲线，顺手补全缺失的时间格。

    补点带 "补": true，前端把它们相邻的线段画成虚线。
    这里做补全而不是只读原因：任何一次页面重建都会自动修正所有断档，
    不依赖刷数任务恰好选中某篇笔记。
    """
    try:
        hist = json.loads(read(os.path.join(ndir, "数据", "历史.json"), "[]") or "[]")
    except Exception:
        return []
    if not hist:
        return []
    try:
        bh = bucket_hours_for(publish_time, now=datetime.now(TZ), tz=TZ)
        new, _added, _total = fill_history(hist, bh, now=datetime.now(TZ), tz=TZ)
        return new
    except Exception as e:
        log("history backfill skip %s: %s" % (os.path.basename(ndir), e))
        return hist


def load_notes(bdir):
    tp = os.path.join(bdir, "追踪清单.json")
    tracked = []
    if os.path.isfile(tp):
        try:
            tracked = json.load(open(tp, encoding="utf-8")).get("笔记", [])
        except Exception:
            tracked = []
    extra = {t["folder"]: t for t in tracked}
    # 渲染仓库里所有抓取过的笔记；追踪清单只决定刷新范围
    folders = [f for f in sorted(os.listdir(bdir))
               if os.path.isdir(os.path.join(bdir, f))
               and os.path.isfile(os.path.join(bdir, f, "数据", "数据.json"))]
    out = []
    for folder in folders:
        nd = os.path.join(bdir, folder)
        if os.path.isdir(nd):
            out.append(build_note(nd, folder, extra.get(folder, {})))
    return out


bloggers, notes = [], []
if os.path.isdir(DATA_ROOT):
    # 博主展示顺序：按清单里的 sortKey（首字母），没有则用名字
    order = {}
    try:
        for _b in json.load(open(os.path.join(DATA_ROOT, "博主清单.json"), encoding="utf-8")):
            order[_b["name"]] = _b.get("sortKey") or _b["name"]
    except Exception:
        pass
    dirs = [d for d in os.listdir(DATA_ROOT) if os.path.isdir(os.path.join(DATA_ROOT, d))]
    dirs.sort(key=lambda d: (order.get(d, d), d))
    for bname in dirs:
        bdir = os.path.join(DATA_ROOT, bname)
        if not os.path.isdir(bdir):
            continue
        info = parse_info(read(os.path.join(bdir, "博主信息.md")))
        info["name"] = bname
        av = os.path.join(ROOT, "site", "avatar_%s.png" % bname)
        if not os.path.isfile(av):
            av = os.path.join(ROOT, "site", "avatar.png")
        if os.path.isfile(av):
            with open(av, "rb") as fh:
                info["avatar"] = pool_bytes(fh.read(), os.path.basename(av))
        bloggers.append(info)
        for n in load_notes(bdir):
            n["blogger"] = bname
            notes.append(n)

raw = git("log", "--date=iso", "--name-status", "--pretty=format:@@@%H|%ad|%s")
commits, cur = [], None
for line in raw.splitlines():
    if line.startswith("@@@"):
        if cur:
            commits.append(cur)
        p = line[3:].split("|", 2)
        cur = ({"hash": p[0], "short": p[0][:7], "date": p[1], "msg": p[2], "files": []}
               if len(p) == 3 else None)
    elif line.strip() and cur is not None:
        parts = line.split("\t")
        if len(parts) >= 2:
            cur["files"].append({"status": parts[0][:1], "path": parts[1]})
if cur:
    commits.append(cur)


def split_path(path):
    parts = path.split("/")
    if len(parts) >= 4 and parts[0] == "data":
        return parts[1], parts[2], "/".join(parts[3:])
    return None, None, None


for c in commits:
    c["day"] = c["date"].split(" ")[0]
    groups = {}
    for f in c["files"]:
        b, folder, sub = split_path(f["path"])
        if not b:
            continue
        g = groups.setdefault(b + "/" + folder,
                              {"blogger": b, "folder": folder, "files": [], "subs": {}})
        g["files"].append(f)
        g["subs"].setdefault(f["status"], {}).setdefault(sub.split("/")[0], 0)
        g["subs"][f["status"]][sub.split("/")[0]] += 1
    c["notes"] = [{"blogger": g["blogger"], "folder": g["folder"],
                   "statuses": {st: {"groups": s, "total": sum(s.values())} for st, s in g["subs"].items()},
                   "files": [{"status": f["status"], "path": split_path(f["path"])[2]} for f in g["files"]]}
                  for g in groups.values()]
commits.sort(key=lambda c: c["date"])


def _labels_between(a, b):
    """两个快照之间的语义变更项。页面 badge、字段标记、变更时间都走这一个口径。"""
    out = []
    if a.get("title") != b.get("title"):
        out.append("标题")
    if a.get("content") != b.get("content"):
        out.append("正文")
    if json.dumps(a.get("tags"), ensure_ascii=False) != json.dumps(b.get("tags"), ensure_ascii=False):
        out.append("标签")
    if json.dumps(a.get("images"), ensure_ascii=False) != json.dumps(b.get("images"), ensure_ascii=False):
        out.append("图片")
    return out


def _state_dict(st):
    """把 _version_state 的元组转成 _labels_between 认识的形状。"""
    return {"title": st[0], "content": st[1], "tags": st[2], "images": st[3]}


def _version_state(commit_hash, prefix):
    """某一版本里这篇笔记的标题/正文/标签/图片清单。

    正文必须和页面渲染用同一个 clean_body 之后再比。否则「正文里只有 #标签[话题]#」
    这种版本（清完是空串）会被算成有正文，相邻两版之间就凭空多出一次
    「正文修改」——而用户在页面上看到的正文其实一模一样。
    """
    def readf(rel):
        blob = git("show", "%s:%s/%s" % (commit_hash, prefix, rel), binary=True)
        return blob.decode("utf-8", "replace") if blob else ""
    tree = git("ls-tree", "-r", commit_hash, prefix + "/图片").strip()
    # 用 blob 哈希而不是文件名：图片换了内容，文件名还是 01.webp
    imgs = tuple(sorted(l.split()[2] for l in tree.splitlines() if l.strip()))
    return (readf("文字/标题.txt").strip(), clean_body(readf("文字/正文.txt")),
            readf("文字/标签.txt"), imgs)


def _state_dict(st):
    """把 _version_state 的元组转成 _labels_between 认识的形状。"""
    return {"title": st[0], "content": st[1], "tags": st[2], "images": st[3]}


def _version_state(commit_hash, prefix):
    """某一版本里这篇笔记的标题/正文/标签/图片清单。

    正文必须和页面渲染用同一个 clean_body 之后再比。否则「正文里只有 #标签[话题]#」
    这种版本（清完是空串）会被算成有正文，相邻两版之间就凭空多出一次
    「正文修改」——而用户在页面上看到的正文其实一模一样。
    """
    def readf(rel):
        blob = git("show", "%s:%s/%s" % (commit_hash, prefix, rel), binary=True)
        return blob.decode("utf-8", "replace") if blob else ""
    tree = git("ls-tree", "-r", commit_hash, prefix + "/图片").strip()
    # 用 blob 哈希而不是文件名：图片换了内容，文件名还是 01.webp。
    # 必须排序后再转元组——ls-tree 是按路径的字节序输出的，中文路径不保证稳定，
    # 排序前后不一致会让同一组图片被算成"变了"。
    imgs = tuple(sorted(l.split()[2] for l in tree.splitlines() if l.strip()))
    # 正文聚合方式必须和 snapshots 里一致（
 拼接），否则同一内容单条多行时
    # 会被拆成多个元素，和单元素的多行字符串比永远不等。
    desc = _join_lines(readf("文字/正文.txt"))
    return (readf("文字/标题.txt").strip(), clean_body(desc),
            _join_lines(readf("文字/标签.txt")), imgs)


# 语义变更项：逐版本比较标题/正文/标签/图片，避免把“笔记全文.md 里的点赞数变化”算成文字变化
_change_times = {}
for _n in notes:
    _key = _n["blogger"] + "/" + _n["folder"]
    _prefix = "data/%s/%s" % (_n["blogger"], _n["folder"])
    _seq = [c for c in commits if any(f["path"].startswith(_prefix + "/") for f in c["files"])]
    _prev = None
    _ctime = ""
    for _c in _seq:
        _st = _version_state(_c["hash"], _prefix)
        _labels = []
        if _prev is not None:
            _labels = _labels_between(_state_dict(_prev), _state_dict(_st))
            if _labels:
                _ctime = _c["date"][:19]     # 这一版就是变更发生的时间点
        _change_times[(_c["hash"], _key)] = _ctime
        for _ch in _c["notes"]:
            if _ch["blogger"] == _n["blogger"] and _ch["folder"] == _n["folder"]:
                _ch["fields"] = _labels
        _prev = _st

note_by_key = {n["blogger"] + "/" + n["folder"]: n for n in notes}
snapshots = {}
for c in commits:
    h = c["hash"]
    snap = {}
    for item in c["notes"]:
        key = item["blogger"] + "/" + item["folder"]
        note = note_by_key.get(key)
        if not note:
            continue
        prefix = "data/%s/%s" % (item["blogger"], item["folder"])
        listing = git("ls-tree", "-r", "--name-only", h, "--", prefix).splitlines()
        if not listing:
            continue
        files = {p[len(prefix) + 1:]: p for p in listing if p.startswith(prefix + "/")}

        def show(rel):
            return git("show", "%s:%s" % (h, files[rel]), binary=True) if rel in files else b""

        try:
            meta = json.loads(show("数据/数据.json").decode("utf-8")) if "数据/数据.json" in files else {}
        except Exception:
            meta = {}
        tags = [t.strip() for t in show("文字/标签.txt").decode("utf-8", "replace").splitlines() if t.strip()]
        content = clean_body(show("文字/正文.txt").decode("utf-8", "replace"))
        imgs = []
        for path in sorted(files):
            if path.startswith("图片/"):
                blob = show(path)
                if blob:
                    imgs.append(pool_bytes(blob, path))
        snap[key] = {
            "title": meta.get("标题") or note["title"], "content": content, "tags": tags,
            "images": imgs,
            "likes": meta.get("点赞数", ""), "collects": meta.get("收藏数", ""),
            "commentCount": meta.get("评论总数", ""), "shares": meta.get("分享数", ""),
            "publishTime": meta.get("发布时间", note["publishTime"]),
            "lastUpdate": meta.get("最近编辑", note["lastUpdate"]),
            "changeTime": meta.get("变更时间", ""),
            "ip": meta.get("IP属地", note["ip"]), "author": meta.get("作者", note["author"]),
            "crawlTime": meta.get("抓取时间", ""),
        }
    if snap:
        snapshots[h] = snap

# 每个版本用自己的变更时间，取不到才退回元数据里的值
for _h, _snap in snapshots.items():
    for _k, _s in _snap.items():
        _t = _change_times.get((_h, _k))
        if _t is not None:
            _s["changeTime"] = _t

payload = {"bloggers": bloggers, "notes": notes, "commits": commits,
           "snapshots": snapshots, "pool": POOL,
           "builtAt": datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")}


def substantive(a, b):
    """Only text or images count; counters and comments do not."""
    if not a or not b:
        return True
    return bool(_labels_between(a, b))


visible = {}
for n in notes:
    key = n["blogger"] + "/" + n["folder"]
    ordered = [c for c in commits
               if any(x["folder"] == n["folder"] and x["blogger"] == n["blogger"] for x in c["notes"])]
    keep = []
    prev = None
    for c in ordered:
        snap = (snapshots.get(c["hash"]) or {}).get(key)
        if snap is None:
            # 该提交里这篇笔记不存在（被删除或尚未纳入），不是笔记自身的变更
            continue
        if prev is None or substantive(prev, snap):
            keep.append(c["hash"])
        prev = snap
    visible[key] = keep

payload["visible"] = visible

CSS = r"""
*{box-sizing:border-box}
html,body{height:100%;margin:0;overflow:hidden;overscroll-behavior:none}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
 background:#f2f2f5;color:#1d1d1f;font-size:14px;-webkit-font-smoothing:antialiased}
.app{display:grid;grid-template-columns:252px minmax(0,1fr) 308px;height:100vh;height:100dvh;overflow:hidden}
.scroll{overflow-y:auto;height:100%}
.scroll::-webkit-scrollbar{width:7px}
.scroll::-webkit-scrollbar-thumb{background:#d8d8de;border-radius:7px}
.note-list,.tl-body,.pinfo,.info{scrollbar-width:none;-ms-overflow-style:none}
.note-list::-webkit-scrollbar,.tl-body::-webkit-scrollbar,
.pinfo::-webkit-scrollbar,.info::-webkit-scrollbar{width:0;height:0;display:none}
.side{background:#fff;border-right:1px solid #ebebef;display:flex;flex-direction:column;min-height:0;overflow:hidden}
.side-top{padding:14px 14px 11px;border-bottom:1px solid #f2f2f5}
.bsearch{position:relative;margin-bottom:10px}
.bselect{width:100%;padding:7px 8px;border:1px solid #e6e6ec;border-radius:9px;
 font-size:12.5px;font-family:inherit;color:#26262e;background:#fafafb;outline:none;cursor:pointer}
.bselect:focus{border-color:#ffd0d7;background-color:#fff;box-shadow:0 0 0 3px rgba(224,26,55,.08)}
.bcard{display:flex;gap:10px;align-items:center;padding:8px;border-radius:11px;cursor:pointer;margin-bottom:11px}
.bcard:hover{background:#faf8f9}
.bav{width:44px;height:44px;border-radius:50%;object-fit:cover;flex:none;background:linear-gradient(135deg,#ff8a9b,#ff2442)}
.binfo{min-width:0;flex:1}
.bname{font-size:13px;font-weight:650;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bid{font-size:10.5px;color:#a8a8b2;margin-top:2px}
.bstats{font-size:10.5px;color:#8a8a96;margin-top:3px;display:flex;gap:9px}
.bstats b{color:#4a4a55;font-weight:600}
.side-top select{width:100%;padding:8px 10px;border:1px solid #e8e8ee;border-radius:9px;font-size:12.5px;
 background:#fafafb;color:#3a3a44;font-family:inherit;cursor:pointer;outline:none}
.sortbar{display:flex;gap:6px;margin-top:9px}
.sortbar button{flex:1;border:1px solid #ececf1;background:#fff;border-radius:8px;padding:6px 0;
 font-size:11.5px;color:#7a7a86;cursor:pointer;font-family:inherit}
.sortbar button.on{background:#fff0f2;border-color:#ffd0d7;color:#e01a37;font-weight:600}
.note-list{padding:10px;overflow-y:auto;flex:1;min-height:0}
.note-item{padding:10px 11px 9px;border-radius:10px;cursor:pointer;margin-bottom:4px}
.note-item:hover{background:#f7f7f9}
.note-item.active{background:#fff0f2;box-shadow:inset 2px 0 0 #ff2442}
.ni-times{font-size:10px;color:#bcbcc4;margin-bottom:4px}
.ni-title{font-size:12.5px;line-height:1.5;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;color:#2b2b33}
.note-item.active .ni-title{font-weight:600;color:#111}
.ni-meta{font-size:10.5px;color:#a8a8b2;margin-top:5px;display:flex;gap:9px}
.ni-meta .h{color:#ff2442}
.pin{font-size:9px;background:#ffe9ec;color:#e01a37;border-radius:4px;padding:0 4px;margin-right:4px}
.mark{font-size:9px;font-weight:700;border-radius:4px;padding:0 4px;margin-right:4px;display:inline-block;vertical-align:1px}
.mark.new{background:#e6efff;color:#1a5fd0}
.mark.bang{background:#ffd400;color:#4a3600;padding:0 6px;font-size:10px;
 box-shadow:0 0 0 1px rgba(214,164,0,.45),0 2px 6px rgba(214,164,0,.35)}

.main{background:#f2f2f5;padding:16px;overflow:hidden}
.cmp{display:grid;grid-template-columns:1fr 1fr;gap:14px;height:100%}
.pane{display:flex;flex-direction:column;background:#fff;border-radius:14px;overflow-y:auto;
 box-shadow:0 1px 3px rgba(0,0,0,.06),0 10px 30px rgba(0,0,0,.05);min-width:0;
 scrollbar-width:none;-ms-overflow-style:none}
.pane::-webkit-scrollbar{width:0;height:0;display:none}
.pane.drag{outline:2px dashed #ff2442;outline-offset:-4px}
.slot{display:flex;align-items:center;gap:8px;padding:9px 12px;border-bottom:1px solid #f2f2f5;background:#fbfbfc;min-height:44px}
.slot .side-lbl{font-size:10px;font-weight:700;color:#fff;background:#8a8a96;border-radius:4px;padding:1px 5px;flex:none}
.slot.left .side-lbl{background:#57606a}
.slot.right .side-lbl{background:#1f883d}
.slot .chip{font-family:ui-monospace,Menlo,monospace;font-size:11px;background:#fff;border:1px solid #e6e6ec;
 border-radius:6px;padding:2px 7px;color:#3a3a44}
.slot .when{font-size:10.5px;color:#a8a8b2}
.slot-tools{margin-left:auto;display:flex;align-items:center;gap:7px}
.slot-x{border:0;background:none;color:#b8b8c0;font-size:15px;line-height:1;cursor:pointer;padding:0 2px;font-family:inherit}
.slot-x:hover{color:#e01a37}
.diffchip{font-size:10px;background:#f2f4f7;color:#8a8a96;border:1px solid #e8eaee;border-radius:5px;padding:1px 6px;white-space:nowrap}
.diffchip.has{background:#dafbe1;border-color:#a7e3b8;color:#116329;font-weight:600}
.slot .lnk{margin-left:auto;font-size:10.5px;color:#8a8a96;text-decoration:none}
.slot .lnk:hover{color:#e01a37}
.pmedia{position:relative;width:100%;max-width:780px;aspect-ratio:4/3;margin:0 auto;background:#fff;display:flex;align-items:center;justify-content:center;overflow:hidden;flex:none}
.mtrack{display:flex;width:100%;height:100%;transition:transform .3s cubic-bezier(.22,.61,.36,1);will-change:transform}
.mtrack img{flex:0 0 100%;width:100%;height:100%;object-fit:contain;display:block;cursor:zoom-in}
.pmedia.changed{box-shadow:inset 0 0 0 3px #2ea043}
.imgbadge{position:absolute;top:8px;left:8px;background:#1f883d;color:#fff;font-size:10px;padding:2px 7px;border-radius:5px}
.pmedia .nav{position:absolute;top:50%;transform:translateY(-50%);width:30px;height:30px;border-radius:50%;border:0;
 background:rgba(0,0,0,.4);color:#fff;cursor:pointer;font-size:15px}
.pmedia .prev{left:8px}.pmedia .next{right:8px}
.pmedia .idx{position:absolute;bottom:8px;right:10px;background:rgba(0,0,0,.45);color:#fff;font-size:10px;padding:1px 7px;border-radius:9px}
.pinfo{flex:1 0 auto;overflow:visible;padding:18px 20px 40px;min-height:0}
.pinfo::-webkit-scrollbar{width:6px}
.pinfo::-webkit-scrollbar-thumb{background:#e2e2e8;border-radius:6px}
.p-author{display:flex;align-items:center;gap:7px;margin-bottom:10px}
.p-author img{width:26px;height:26px;border-radius:50%;object-fit:cover}
.p-author .nm{font-size:11.5px;font-weight:600;color:#3a3a44}
.p-title{font-size:16px;line-height:1.5;font-weight:700;margin:0 0 9px}
.p-title a{color:inherit;text-decoration:none}
.p-title a:hover{color:#e01a37;text-decoration:underline}
.p-text{font-size:13px;line-height:1.8;white-space:pre-wrap;word-break:break-word;color:#2b2b2f}
.p-tags{display:flex;flex-wrap:wrap;gap:7px;margin-top:10px}
.p-tag{font-size:11.5px;color:#13386c}
.p-stats{display:flex;gap:16px;margin:12px 0;padding-top:11px;border-top:1px solid #f2f2f5}
.p-stat b{font-size:13px;font-weight:650;display:block}
.p-stat > span{font-size:10px;color:#a8a8b2}
.p-stat b .up{color:#1a7f37;font-weight:700}
.p-stat b .down{color:#cf222e;font-weight:700}
.p-meta{font-size:10.5px;color:#b0b0b8;margin-top:10px;display:flex;gap:10px;flex-wrap:wrap}
.p-cm-title{margin:16px 0 4px;font-size:12px;font-weight:650;color:#3a3a44}
.p-cm{padding:9px 8px;border-bottom:1px solid #f5f5f8;border-radius:6px}
.p-cm.added{background:#eaffef;border-left:3px solid #1f883d}
.p-cm.removed{background:#fff1f0;border-left:3px solid #cf222e}
.p-cm-name{font-size:10.5px;color:#a8a8b2;margin-bottom:2px}
.p-cm-name b{color:#5f5f6b;font-size:11px}
.p-cm-text{font-size:12px;line-height:1.65;white-space:pre-wrap;word-break:break-word;color:#33333a}
.p-cm-meta{font-size:10px;color:#b0b0b8;margin-top:3px;display:flex;gap:9px}
.p-cm-sub{font-size:11px;line-height:1.6;color:#55555f;margin-top:3px;padding-left:8px;border-left:2px solid #f0f0f4}
.p-cm-sub b{color:#13386c}
mark.add{background:#dafbe1;color:#116329;border-radius:2px;padding:0 1px}
mark.del{background:#ffe3e0;color:#82071e;border-radius:2px;padding:0 1px;box-shadow:inset 0 0 0 1px #f6b3ae;text-decoration:line-through;text-decoration-color:rgba(207,34,46,.6);text-decoration-thickness:1px}
.up{color:#1a7f37;font-weight:700}
.down{color:#cf222e;font-weight:700}
.p-empty{padding:30px 10px;text-align:center;color:#b0b0b8;font-size:11.5px;line-height:1.8}

.tl{background:#fff;border-left:1px solid #ebebef;display:flex;flex-direction:column;min-height:0;overflow:hidden}
.tl-head{padding:16px 14px 12px;border-bottom:1px solid #f2f2f5}
.tl-h{font-size:13px;font-weight:650;display:flex;align-items:center;gap:6px}
.tl-h .dot{width:6px;height:6px;border-radius:50%;background:#ff2442}
.tl-link{display:inline-flex;align-items:center;gap:4px;font-size:11.5px;color:#8a8a96;
 text-decoration:none;border:1px solid #ececf1;border-radius:7px;padding:4px 9px;background:#fafafb}
.tl-link:hover{color:#e01a37;border-color:#ffd0d7;background:#fff7f8}
.tl-topline{display:flex;align-items:center;justify-content:flex-end;gap:8px;margin-bottom:10px}
.tl-updated{font-size:10.5px;color:#b0b0b8;white-space:nowrap}
.tl-tip{font-size:10.5px;color:#b0b0b8;margin-top:5px;line-height:1.5}
.fbtn{margin-top:9px;width:100%;display:flex;align-items:center;gap:6px;background:#fafafb;border:1px solid #ececf1;
 border-radius:8px;padding:7px 9px;font-size:11.5px;color:#5a5a66;cursor:pointer;font-family:inherit}
.fbtn:hover{background:#f4f4f7}
.fbtn.on{background:#fff0f2;border-color:#ffd0d7;color:#e01a37}
.fbtn .lbl{flex:1;text-align:left;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fbtn .x{color:#b8b8c0;font-size:13px}
.tl-body{padding:12px 12px 16px;overflow-y:auto;flex:1 1 50%;min-height:0;overscroll-behavior:contain}
.charts{flex:1 1 50%;min-height:230px;border-top:1px solid #f0f0f4;padding:13px 14px 16px;
 display:flex;flex-direction:column;background:#fff;overflow:hidden;position:relative}
.ch-tip{position:absolute;left:0;top:0;pointer-events:none;opacity:0;transition:opacity .12s;
 will-change:transform;background:#fff;border:1px solid #ececf1;border-radius:9px;padding:8px 11px;
 box-shadow:0 6px 20px rgba(0,0,0,.1);z-index:5;white-space:nowrap}
.ch-tip.show{opacity:1}
.tip-t{font-size:10.5px;color:#9a9aa6;margin-bottom:4px}
.tip-v{font-size:11.5px;color:#33333a;display:flex;align-items:center;gap:5px}
.tip-v i{width:7px;height:7px;border-radius:50%;background:#e01a37;display:inline-block}
.tip-v b{font-weight:650;color:#1d1d1f;margin-left:2px}
.ch-t{font-size:13px;font-weight:650;color:#1d1d1f;margin-bottom:9px;display:flex;align-items:center;gap:6px}
.charts .fbtn{margin:0 0 9px}
.ch-scroll{flex:1;min-height:0;overflow:hidden;touch-action:pan-y}
.ch-inner{display:flex;flex-direction:column;height:100%;width:100%}
.ch-row{flex:1 1 0;display:flex;align-items:center;gap:8px;min-height:0;margin-bottom:10px;min-width:0}
.ch-row:last-child{margin-bottom:0}
.ch-lab{font-size:11px;color:#a8a8b4;flex:none;width:13px;text-align:center;
 position:sticky;left:0;background:#fff;z-index:2}
.ch-svg{flex:1 1 0;min-width:0;width:auto;height:100%;display:block;overflow:hidden}
.ch-val{flex:none;font-size:10.5px;color:#8a8a96;min-width:34px;text-align:right;
 font-variant-numeric:tabular-nums}
.ch-empty{font-size:11.5px;color:#bcbcc6;padding:6px 0}
.day{font-size:10.5px;color:#a8a8b2;font-weight:600;margin:10px 0 7px;display:flex;align-items:center;gap:7px}
.day:first-child{margin-top:0}
.day::after{content:"";flex:1;height:1px;background:#f2f2f5}
.commit{position:relative;padding-left:15px;margin-bottom:9px}
.commit::before{content:"";position:absolute;left:2px;top:6px;width:6px;height:6px;border-radius:50%;background:#d0d0d8}
.commit.on::before{background:#ff2442;box-shadow:0 0 0 3px #ffe6ea}
.commit::after{content:"";position:absolute;left:4.5px;top:16px;bottom:-6px;width:1px;background:#f2f2f5}
.commit:last-child::after{display:none}
.ccard{border:1px solid #eeeef2;border-radius:9px;padding:9px 10px;cursor:grab;background:#fff;transition:.12s}
.ccard:hover{border-color:#e0e0e8}
.ccard.in-left{border-color:#57606a;background:#f6f8fa}
.ccard.in-right{border-color:#1f883d;background:#f2fdf5}
.cmsg{font-size:12px;line-height:1.5;margin-bottom:5px;color:#33333a}
.ctime-main{font-size:13px;font-weight:650;color:#1d1d1f;letter-spacing:.1px}
.ctime-sub{font-size:10.5px;color:#a8a8b2;margin-top:2px}
.chash{font-family:ui-monospace,Menlo,monospace;font-size:10.5px;color:#7a7a86;background:#f6f6f9;
 border:1px solid #eeeef2;border-radius:5px;padding:0 5px}
.ctime{font-size:10px;color:#b0b0b8;margin-left:5px}
.csum{margin-top:6px;font-size:10.5px;color:#a8a8b2}
.badge{font-size:9px;font-weight:700;border-radius:3px;padding:0 3px;margin-right:3px}
.badge.A{background:#e6f7ec;color:#1a7f45}
.badge.M{background:#fff4e0;color:#a86500}
.badge.D{background:#fdeaea;color:#c02b2b}
.tl-empty{padding:26px 8px;text-align:center;color:#b0b0b8;font-size:11.5px;line-height:1.8}

.calpop{position:fixed;z-index:120;background:#fff;border:1px solid #e6e6ec;border-radius:12px;
 box-shadow:0 12px 40px rgba(0,0,0,.15);padding:11px;width:258px;display:none}
.calpop.show{display:block}
.cal-top{display:flex;align-items:center;justify-content:space-between;margin-bottom:7px}
.cal-nav{width:23px;height:23px;border:0;background:#f6f6f9;border-radius:6px;cursor:pointer;color:#5a5a66;font-family:inherit}
.cal-t{font-size:12px;font-weight:650}
.cal-grid{display:grid;grid-template-columns:repeat(7,1fr);gap:2px}
.cal-dow{font-size:9.5px;color:#b8b8c0;text-align:center;padding:2px 0;font-weight:600}
.cal-day{font-size:11px;text-align:center;padding:5px 0;border-radius:6px;cursor:pointer;color:#3a3a44;position:relative}
.cal-day:hover{background:#f4f4f8}
.cal-day.out{color:#dcdce2;cursor:default}
.cal-day.out:hover{background:transparent}
.cal-day.rng{background:#fff0f2;border-radius:0}
.cal-day.edge{background:#ff2442;color:#fff;font-weight:600}
.cal-day.today::after{content:"";position:absolute;bottom:1px;left:50%;transform:translateX(-50%);width:3px;height:3px;border-radius:50%;background:#ff2442}
.cal-day.edge.today::after{background:#fff}
.cal-presets{display:flex;gap:5px;margin-top:9px}
.cal-presets button{flex:1;border-radius:7px;border:1px solid #ececf1;background:#fff;padding:5px 2px;
 font-size:10.5px;cursor:pointer;font-family:inherit;color:#4a4a55;white-space:nowrap}
.cal-presets button:hover{background:#fff2f4;border-color:#ffd0d7;color:#e01a37}
.lb{position:fixed;inset:0;background:rgba(0,0,0,.9);display:none;align-items:center;justify-content:center;z-index:90;cursor:zoom-out;padding:20px}
.lb.show{display:flex}
.lb img{max-width:100%;max-height:100%;object-fit:contain}

/* ---------- 移动端 ---------- */
.mbar{display:none}
.backdrop{display:none}
.sideswitch{display:none}
.sheet{position:fixed;left:0;right:0;bottom:0;z-index:80;background:#fff;border-radius:16px 16px 0 0;
 box-shadow:0 -8px 30px rgba(0,0,0,.18);padding:14px 16px 22px;transform:translateY(100%);transition:transform .2s;display:none}
.sheet.show{transform:none;display:block}
.sheet .sh-t{font-size:12.5px;font-weight:650;margin-bottom:8px}
.sheet button{width:100%;padding:10px;margin-bottom:6px;border-radius:9px;border:1px solid #ececf1;background:#fafafb;
 font-size:13px;font-family:inherit;color:#33333a}
.sheet button:last-child{margin-bottom:0}
.sheet button:active{background:#f0f0f4}
.sheet .cancel{background:#fff;border-color:#e6e6ec;color:#8a8a96}
@media (max-width:1024px){
  .app{grid-template-columns:minmax(0,1fr)}
  .side,.tl{position:fixed;top:0;bottom:0;width:min(84vw,320px);z-index:70;
   transition:transform .22s ease;background:#fff}
  .side{left:0;border-right:1px solid #ebebef;transform:translateX(-102%)}
  .tl{right:0;border-left:1px solid #ebebef;transform:translateX(102%)}
  .side.open,.tl.open{transform:none}
  .side,.tl{overscroll-behavior:contain}
  .note-list,.tl-body{overscroll-behavior:contain;-webkit-overflow-scrolling:touch}
  /* 抽屉打开时锁住底层卡片的滚动 */
  body.drawer-open{overflow:hidden;height:100%}
  body.drawer-open .main,body.drawer-open .mbar{pointer-events:none}
  body.drawer-open .pane{overflow:hidden !important;touch-action:none}
  .backdrop{display:block;position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:65;opacity:0;pointer-events:none;transition:opacity .2s}
  .backdrop.show{opacity:1;pointer-events:auto}
  .mbar{display:flex;align-items:center;gap:8px;position:fixed;top:0;left:0;right:0;height:48px;z-index:62;
   background:#fff;border-bottom:1px solid #ebebef;padding:0 10px}
  .mbar button{display:inline-flex;align-items:center;gap:5px;border:1px solid #e2e2ea;background:#fff;
   border-radius:10px;padding:8px 12px;font-size:12.5px;font-weight:600;font-family:inherit;color:#2b2b33;
   box-shadow:0 1px 2px rgba(0,0,0,.07),0 3px 10px rgba(0,0,0,.05);
   -webkit-tap-highlight-color:transparent;transition:transform .12s,background .12s}
  .mbar button .ic{width:13px;height:13px;color:#e01a37;flex:none}
  .mbar button:active{transform:scale(.96);background:#f6f6f9}
  .mbar .mtitle{flex:1;text-align:center;font-size:13px;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .main{padding:0 8px 8px;padding-top:56px}
  .cmp{display:flex;width:200%;gap:0;transform:translateX(-50%);
   transition:transform .3s cubic-bezier(.22,.61,.36,1);will-change:transform}
  .cmp.show-left{transform:translateX(0)}
  .cmp .pane{flex:0 0 50%;width:50%;min-width:0;border-radius:0}
  .sideswitch{display:flex;gap:6px;position:fixed;top:52px;left:8px;right:8px;z-index:61}
  .sideswitch button{flex:1;padding:6px;border-radius:8px;border:1px solid #ececf1;background:#fff;font-size:12px;
   font-family:inherit;color:#7a7a86}
  .sideswitch button.on{background:#fff0f2;border-color:#ffd0d7;color:#e01a37;font-weight:600}
  .main{padding-top:92px}
  .pmedia,.pinfo{touch-action:pan-y}
  .pmedia{max-width:none}
  .pinfo{padding:14px 14px 30px}
}
"""

JS = r"""
const D = DATA;
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, c => (
  {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt = (n) => {
  const s = String(n == null ? "" : n).trim();
  if (!s) return "—";
  const v = Number(s.replace(/[^\d]/g, ""));
  return isFinite(v) ? (v >= 10000 ? (v / 10000).toFixed(1).replace(/\.0$/, "") + "万" : String(v)) : s;
};
const day = (s) => (s || "").slice(0, 10) || "—";
const src = (k) => D.pool[k] || "";

const state = { blogger: "", noteIdx: 0, sort: "update", filter: { start: null, end: null },
                chartRange: { preset: "all", all: true }, calTarget: "tl",
  cal: { y: null, m: null, start: null, end: null }, L: null, R: null, imgL: 0, imgR: 0 };

const visibleNotes = () => {
  const list = D.notes.filter(n => n.blogger === state.blogger);
  const key = (n) => {
    if (state.sort === "publish") return n.publishTime || "";
    // 更新排序：变更时间 > 编辑时间 > 发布时间
    return [n.changeTime || "", n.lastUpdate || "", n.publishTime || ""].sort().pop();
  };
  return list.slice().sort((a, b) => String(key(b)).localeCompare(String(key(a))));
};
const currentNote = () => visibleNotes()[state.noteIdx];
const bloggerOf = (n) => D.bloggers.find(b => b.name === n.blogger) || {};
const profileUrl = (b) => b.url || (b.userId ? "https://www.xiaohongshu.com/user/profile/" + b.userId : "https://www.xiaohongshu.com");

function noteCommits(n) {
  if (!n) return [];
  const key = n.blogger + "/" + n.folder;
  const allow = (D.visible && D.visible[key]) || null;
  return D.commits.filter(c =>
    c.notes.some(x => x.folder === n.folder && x.blogger === n.blogger)
    && (!allow || allow.indexOf(c.hash) !== -1));
}
function snapOf(hash, n) {
  if (!hash || !n) return null;
  return (D.snapshots[hash] || {})[n.blogger + "/" + n.folder] || null;
}
function resetCommits(n) {
  const list = noteCommits(n);
  if (!list.length) {
    state.R = null; state.L = null;
  } else if (list.length > 1) {
    state.R = list[list.length - 1].hash;
    state.L = list[list.length - 2].hash;
  } else {
    // 只有一次提交：放到左侧基准，右侧留空
    state.L = list[0].hash;
    state.R = null;
  }
  state.imgL = 0; state.imgR = 0;
  // 手机端默认展示有内容的那一栏
  if (isMobile()) setSide(state.R ? "right" : "left");
}

/* ---------- diff ---------- */
function diffParts(a, b) {
  a = a || ""; b = b || "";
  if (a === b) return { left: [[0, a]], right: [[0, b]] };
  if (a.length + b.length > 4000) {
    return { left: [[1, a]], right: [[2, b]] };
  }
  const n = a.length, m = b.length;
  const dp = [];
  for (let i = 0; i <= n; i++) dp.push(new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const left = [], right = [];
  let i = 0, j = 0;
  const push = (arr, t, ch) => {
    if (arr.length && arr[arr.length - 1][0] === t) arr[arr.length - 1][1] += ch;
    else arr.push([t, ch]);
  };
  while (i < n && j < m) {
    if (a[i] === b[j]) { push(left, 0, a[i]); push(right, 0, b[j]); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) { push(left, 1, a[i]); i++; }
    else { push(right, 2, b[j]); j++; }
  }
  while (i < n) push(left, 1, a[i++]);
  while (j < m) push(right, 2, b[j++]);
  return { left, right };
}
function renderParts(parts, side) {
  return parts.map(([t, v]) => {
    const cls = t === 0 ? "" : (side === "right" ? "add" : "del");
    return cls ? '<mark class="' + cls + '">' + esc(v) + "</mark>" : esc(v);
  }).join("");
}
function numDiff(a, b, side) {
  const x = String(a == null ? "" : a), y = String(b == null ? "" : b);
  const val = side === "right" ? y : x;
  if (x === y) return esc(fmtd(val));
  const nx = Number(x.replace(/[^\d]/g, "")), ny = Number(y.replace(/[^\d]/g, ""));
  let cls = side === "right" ? "up" : "down";
  if (isFinite(nx) && isFinite(ny) && nx !== ny) {
    cls = ny > nx ? (side === "right" ? "up" : "down") : (side === "right" ? "down" : "up");
  }
  return '<span class="' + cls + '">' + esc(fmtd(val)) + "</span>";
}
function fmtd(v) {
  const s = String(v == null ? "" : v).trim();
  if (!s) return "—";
  const n = Number(s.replace(/[^\d]/g, ""));
  return isFinite(n) ? (n >= 10000 ? (n / 10000).toFixed(1).replace(/\.0$/, "") + "万" : String(n)) : s;
}
function diffSummary(base, cur) {
  if (!base || !cur) return { count: 0, parts: [] };
  const parts = [];
  if (base.title !== cur.title) parts.push("标题");
  if (base.content !== cur.content) parts.push("正文");
  if (JSON.stringify(base.tags || []) !== JSON.stringify(cur.tags || [])) parts.push("标签");
  if (JSON.stringify(base.images || []) !== JSON.stringify(cur.images || [])) parts.push("图片");
  return { count: parts.length, parts };
}

/* ---------- sidebar ---------- */
function renderBloggerSelect() {
  const sel = $("#bsel");
  if (!sel) return;
  sel.innerHTML = D.bloggers.map(b =>
    '<option value="' + esc(b.name) + '">' + esc(b.name) + "</option>").join("");
  sel.value = state.blogger;
  sel.onchange = () => pickBlogger(sel.value);
}
function pickBlogger(name) {
  if (!D.bloggers.some(b => b.name === name)) return;
  state.blogger = name;
  const sel = $("#bsel");
  if (sel) sel.value = name;
  state.noteIdx = 0;
  resetCommits(currentNote());
  renderAll();
}
function renderBCard() {
  const n = currentNote();
  const b = n ? bloggerOf(n) : (D.bloggers[0] || {});
  const el = $("#bcard");
  if (!b.name) { el.innerHTML = ""; return; }
  el.innerHTML = `${b.avatar ? `<img class="bav" src="${src(b.avatar)}" alt="">` : '<div class="bav"></div>'}
    <div class="binfo"><div class="bname">${esc(b.name)}</div>
    <div class="bid">小红书号 ${esc(b.redId || "—")}</div>
    <div class="bstats"><span>粉丝 <b>${fmt(b.fans)}</b></span><span>获赞 <b>${fmt(b.likes)}</b></span></div></div>`;
  el.title = "打开小红书主页";
  el.onclick = () => window.open(profileUrl(b), "_blank", "noopener");
}
/* ---------- 未读标记 ---------- */
const SEEN_KEY = "xhs_seen_v1";
const changeKey = (n) => n.changeTime || n.lastUpdate || "";
let seen = (() => {
  try { return JSON.parse(localStorage.getItem(SEEN_KEY)); } catch (e) { return null; }
})();
if (!seen || !seen.notes) {
  seen = { notes: {} };
  D.notes.forEach(n => { seen.notes[n.blogger + "/" + n.folder] = { u: changeKey(n) }; });
  try { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); } catch (e) {}
}
function markSeen(n) {
  if (!n) return;
  seen.notes[n.blogger + "/" + n.folder] = { u: changeKey(n) };
  try { localStorage.setItem(SEEN_KEY, JSON.stringify(seen)); } catch (e) {}
}
function unseenBadge(n) {
  const rec = seen.notes[n.blogger + "/" + n.folder];
  if (!rec) return '<span class="mark new">New</span>';
  const cur = changeKey(n);
  if (cur && cur !== rec.u) return '<span class="mark bang">!</span>';
  return "";
}

function renderList() {
  const list = visibleNotes();
  if (!list.length) { $("#nlist").innerHTML = '<div class="tl-empty">没有笔记</div>'; return; }
  if (state.noteIdx >= list.length) state.noteIdx = 0;
  $("#nlist").innerHTML = list.map((n, i) => `
    <div class="note-item ${i === state.noteIdx ? "active" : ""}" data-i="${i}" data-anchor="note-item" data-nid="${esc(n.noteId || "")}">
      <div class="ni-times">发布 ${esc(day(n.publishTime))}${n.changeTime ? " · 抓取 " + esc(day(n.changeTime)) : (n.lastUpdate ? " · 编辑 " + esc(day(n.lastUpdate)) : "")}</div>
      <div class="ni-title">${n.pinned ? '<span class="pin">置顶</span>' : ""}${unseenBadge(n)}${esc(n.title)}</div>
      <div class="ni-meta"><span class="h">♥ ${fmt(n.likes)}</span><span>💬 ${fmt(n.commentCount)}</span></div>
    </div>`).join("");
  document.querySelectorAll(".note-item").forEach(el => el.onclick = () => {
    state.noteIdx = Number(el.dataset.i);
    markSeen(currentNote());
    resetCommits(currentNote());
    if (isMobile()) closeDrawers();
    renderList(); renderCompare(); renderTimeline();
  });
  document.querySelectorAll(".sortbar button").forEach(b => b.classList.toggle("on", b.dataset.s === state.sort));
  renderBCard();
}

/* ---------- compare ---------- */
function paneHTML(side, hash, n) {
  const s = snapOf(hash, n);
  const c = hash ? D.commits.find(x => x.hash === hash) : null;
  const otherS = snapOf(side === "left" ? state.R : state.L, n);
  const sum = diffSummary(side === "right" ? otherS : null, s);
  const lbl = side === "left" ? "基准" : "对比";
  const badge = side === "right" && hash && s
    ? (sum.count
        ? `<span class="diffchip has">${sum.count} 处更新</span>`
        : `<span class="diffchip">无变化</span>`)
    : "";
  const stamp = s ? (s.crawlTime || "") : "";
  const slot = `<div class="slot ${side}">
      <span class="side-lbl">${lbl}</span>
      ${hash ? `<span class="when">${stamp ? "抓取 " + esc(stamp.slice(0, 16)) : ""}</span>`
             : '<span class="when">未选择对比笔记</span>'}
      <span class="slot-tools">${badge}${hash ? `<button class="slot-x" data-side="${side}" title="移除">×</button>` : ""}</span>
    </div>`;
  if (!hash) {
    const msg = side === "left" ? "没有更早的提交" : "未选择对比笔记，可从右侧拖入";
    return slot + `<div class="pmedia"></div><div class="pinfo"><div class="p-empty">${msg}</div></div>`;
  }
  if (!s) {
    return slot + `<div class="pmedia"></div><div class="pinfo"><div class="p-empty">这个提交里没有这篇笔记</div></div>`;
  }
  // 「基准」栏要显示它相对「对比」栏被删掉/改掉的内容，「对比」栏显示它相对「基准」栏新增的内容。
  // 所以 diff 的 a 端固定取「基准」快照，b 端固定取「对比」快照，与当前是哪一栏无关。
  const base = snapOf(state.L, n);
  const cur = snapOf(state.R, n);
  // 只选了一侧（另一侧空）时，退化成单侧展示，不做 diff 高亮
  const soloL = !base ? cur : base;
  const soloR = !cur ? base : cur;
  const dl = soloL, dr = soloR;
  const imgs = (side === "left" ? soloL : soloR).images || [];
  const idx = Math.min(side === "left" ? state.imgL : state.imgR, Math.max(0, imgs.length - 1));
  const imgChanged = base && JSON.stringify(base.images || []) !== JSON.stringify(imgs);
  const nav = imgs.length > 1
    ? `<button class="nav prev" data-side="${side}" data-d="-1">‹</button>
       <button class="nav next" data-side="${side}" data-d="1">›</button>
       <div class="idx" data-side="${side}">${idx + 1}/${imgs.length}</div>` : "";
  const track = imgs.length
    ? `<div class="mtrack" data-side="${side}" style="transform:translateX(-${idx * 100}%)">
         ${imgs.map(k => `<img src="${src(k)}" data-zoom="${src(k)}" alt="">`).join("")}
       </div>`
    : '<div class="p-empty" style="color:#888">无图片</div>';

  const t = diffParts(base ? base.title : cur.title, cur ? cur.title : base.title);
  const body = diffParts(base ? base.content : cur.content, cur ? cur.content : base.content);
  const tagsOf = x => new Set(x ? x.tags || [] : []);
  const tl = tagsOf(dl), tr = tagsOf(dr);
  const tagsHtml = Array.from(new Set([...(dl ? dl.tags : []), ...(dr ? dr.tags : [])])).map(t => {
    const inL = tl.has(t), inR = tr.has(t);
    if (side === "right" && inR && !inL) return '<span class="p-tag"><mark class="add">#' + esc(t) + "</mark></span>";
    if (side === "left" && inL && !inR) return '<span class="p-tag"><mark class="del">#' + esc(t) + "</mark></span>";
    if (!inR && side === "right") return "";
    if (!inL && side === "left") return "";
    return '<span class="p-tag">#' + esc(t) + "</span>";
  }).join("");

  const stat = (key, label) => `<div class="p-stat"><b>${numDiff(base ? base[key] : null, cur ? cur[key] : null, side)}</b><span>${label}</span></div>`;

  const L = base ? base.comments || [] : [];
  const R = cur ? cur.comments || [] : [];
  const mapL = new Map(L.map(c => [c["评论ID"], c]));
  const mapR = new Map(R.map(c => [c["评论ID"], c]));
  let cm;
  if (side === "left") {
    cm = L.map(c => {
      const r = mapR.get(c["评论ID"]);
      return cmBlock(c, !r, r, "left");
    }).join("");
  } else {
    cm = R.map(c => {
      const l = mapL.get(c["评论ID"]);
      return cmBlock(c, false, null, "right", l);
    }).join("");
  }

  return slot + `
    <div class="pmedia ${imgChanged ? "changed" : ""}">
      ${track}
      ${imgChanged ? '<div class="imgbadge">图片有更新</div>' : ""}
      ${nav}
    </div>
    <div class="pinfo">
      <div class="p-author">${(bloggerOf(n).avatar) ? `<img src="${src(bloggerOf(n).avatar)}" alt="">` : ""}
        <span class="nm">${esc((side === "left" ? dl : dr).author || n.author)}</span></div>
      <h2 class="p-title"><a href="${esc(n.url || "#")}" target="_blank" rel="noopener">${renderParts(t[side], side)}</a></h2>
      <div class="p-text">${renderParts(body[side], side)}</div>
      <div class="p-tags">${tagsHtml}</div>
      <div class="p-stats">
        ${stat("likes", "点赞")}${stat("collects", "收藏")}${stat("commentCount", "评论")}
      </div>
      <div class="p-meta"><span>发布 ${esc((side === "left" ? dl : dr).publishTime || "—")}</span></div>
    </div>`;
}

function cmBlock(c, removed, other, side, baseline) {
  const cmp = side === "right" ? baseline : other;
  const isNew = side === "right" && !cmp;
  let text;
  if (cmp) {
    const d = diffParts(cmp["内容"], c["内容"]);
    text = renderParts(d[side], side);
  } else {
    text = esc(c["内容"]);
  }
  const likeHtml = cmp && String(cmp["点赞数"]) !== String(c["点赞数"])
    ? '<span class="' + (side === "right" ? "up" : "down") + '">♥ ' + esc(c["点赞数"]) + "</span>"
    : "♥ " + esc(c["点赞数"]);
  const subs = (c["子评论"] || []).map(x => {
    const others = (cmp && cmp["子评论"]) || [];
    const same = others.some(o => o["用户"] === x["用户"] && o["内容"] === x["内容"]);
    const cls = (side === "right" && !same) ? "add" : (side === "left" && cmp && !same) ? "del" : "";
    const body = cls ? `<mark class="${cls}">${esc(x["内容"])}</mark>` : esc(x["内容"]);
    return `<div class="p-cm-sub"><b>${esc(x["用户"])}</b>：${body}</div>`;
  }).join("");
  return `<div class="p-cm ${isNew ? "added" : removed ? "removed" : ""}">
      <div class="p-cm-name"><b>${esc(c["用户"])}</b> · ${esc(c["IP属地"] || "")}</div>
      <div class="p-cm-text">${text}</div>
      <div class="p-cm-meta">${likeHtml}<span>${esc(day(c["时间"]))}</span></div>
      ${subs}
    </div>`;
}

function renderCompare() {
  const n = currentNote();
  if (!n) { $("#cmp").innerHTML = ""; return; }
  $("#cmp").innerHTML = `<section class="pane" data-side="left" data-anchor="pane-left">${paneHTML("left", state.L, n)}</section>
    <section class="pane" data-side="right" data-anchor="pane-right">${paneHTML("right", state.R, n)}</section>`;
  document.querySelectorAll(".pane").forEach(p => {
    p.addEventListener("dragover", e => { e.preventDefault(); p.classList.add("drag"); });
    p.addEventListener("dragleave", () => p.classList.remove("drag"));
    p.addEventListener("drop", e => {
      e.preventDefault(); p.classList.remove("drag");
      const h = e.dataTransfer.getData("text/plain");
      if (!h) return;
      if (p.dataset.side === "left") state.L = h; else state.R = h;
      renderCompare(); renderTimeline();
    });
  });
  document.querySelectorAll(".slot-x").forEach(btn => {
    btn.onclick = (e) => {
      e.stopPropagation();
      if (btn.dataset.side === "left") state.L = null; else state.R = null;
      renderCompare(); renderTimeline();
    };
  });
  document.querySelectorAll(".pmedia img[data-zoom]").forEach(img => {
    img.onclick = () => { $("#lbimg").src = img.dataset.zoom; $("#lb").classList.add("show"); };
  });
  const mt = document.getElementById("m-title");
  if (mt) mt.textContent = n.title;
  document.querySelectorAll(".pmedia .nav").forEach(b => {
    b.onclick = () => stepImage(Number(b.dataset.d));
  });
  if (isMobile()) {
    attachImageDrag();
    attachSideDrag();
  }
  syncScroll();
}

/* ---------- 跟手拖动 ---------- */
function applyTracks() {
  document.querySelectorAll(".mtrack").forEach(t => {
    const left = t.dataset.side === "left";
    const idx = left ? state.imgL : state.imgR;
    t.style.transition = "";
    t.style.transform = "translateX(-" + idx * 100 + "%)";
  });
  document.querySelectorAll(".pmedia .idx").forEach(el => {
    const left = el.dataset.side === "left";
    const n = currentNote();
    const s = snapOf(left ? state.L : state.R, n);
    const len = Math.max(1, s && s.images ? s.images.length : 1);
    el.textContent = ((left ? state.imgL : state.imgR) + 1) + "/" + len;
  });
}

function attachImageDrag() {
  document.querySelectorAll(".pmedia").forEach(media => {
    const track = media.querySelector(".mtrack");
    if (!track) return;
    const pane = media.closest(".pane");
    const side = pane ? pane.dataset.side : "right";
    const len = track.children.length;
    if (len <= 1) return;

    let sx = 0, sy = 0, dx = 0, dragging = false, decided = false;

    media.addEventListener("touchstart", (e) => {
      if (document.body.classList.contains("drawer-open")) return;
      if (e.touches.length !== 1) return;
      sx = e.touches[0].clientX;
      sy = e.touches[0].clientY;
      dx = 0; dragging = true; decided = false;
      track.style.transition = "none";
    }, { passive: true });

    media.addEventListener("touchmove", (e) => {
      if (!dragging) return;
      dx = e.touches[0].clientX - sx;
      const dy = e.touches[0].clientY - sy;
      if (!decided) {
        if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
        if (Math.abs(dy) > Math.abs(dx)) { dragging = false; track.style.transition = ""; applyTracks(); return; }
        decided = true;
      }
      const idx = side === "left" ? state.imgL : state.imgR;
      const atStart = idx === 0 && dx > 0;          // 第一张再往右拉：阻尼，不回绕
      const atEnd = idx === len - 1 && dx < 0;      // 最后一张再往左拉：阻尼
      const offset = (atStart || atEnd) ? dx * 0.25 : dx;
      track.style.transform = "translateX(calc(" + (-idx * 100) + "% + " + offset + "px))";
    }, { passive: true });

    media.addEventListener("touchend", () => {
      if (!dragging) return;
      dragging = false;
      const idx = side === "left" ? state.imgL : state.imgR;
      const w = media.clientWidth || 1;
      let next = idx;
      if (dx <= -w * 0.18) next = Math.min(len - 1, idx + 1);
      else if (dx >= w * 0.18) next = Math.max(0, idx - 1);
      setImageIndex(next);
    }, { passive: true });
  });
}

function setImageIndex(idx) {
  const n = currentNote();
  const sl = snapOf(state.L, n), sr = snapOf(state.R, n);
  const lenL = Math.max(1, sl && sl.images ? sl.images.length : 1);
  const lenR = Math.max(1, sr && sr.images ? sr.images.length : 1);
  state.imgL = Math.min(idx, lenL - 1);
  state.imgR = Math.min(idx, lenR - 1);
  applyTracks();
}

function attachSideDrag() {
  const cmp = document.getElementById("cmp");
  if (!cmp) return;

  document.querySelectorAll(".pinfo").forEach(el => {
    let sx = 0, sy = 0, dx = 0, dragging = false, decided = false;

    el.addEventListener("touchstart", (e) => {
      if (document.body.classList.contains("drawer-open")) return;
      if (e.touches.length !== 1) return;
      sx = e.touches[0].clientX;
      sy = e.touches[0].clientY;
      dx = 0; dragging = true; decided = false;
      cmp.style.transition = "none";
    }, { passive: true });

    el.addEventListener("touchmove", (e) => {
      if (!dragging) return;
      dx = e.touches[0].clientX - sx;
      const dy = e.touches[0].clientY - sy;
      if (!decided) {
        if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
        if (Math.abs(dy) > Math.abs(dx)) { dragging = false; cmp.style.transition = ""; snapSide(); return; }
        decided = true;
      }
      const half = cmp.offsetWidth / 2;
      const base = cmp.classList.contains("show-left") ? 0 : -half;
      const atLeft = cmp.classList.contains("show-left") && dx > 0;
      const atRight = !cmp.classList.contains("show-left") && dx < 0;
      const offset = (atLeft || atRight) ? dx * 0.25 : dx;
      cmp.style.transform = "translateX(" + (base + offset) + "px)";
    }, { passive: true });

    el.addEventListener("touchend", () => {
      if (!dragging) return;
      dragging = false;
      const threshold = Math.min(120, cmp.offsetWidth / 5);
      if (dx <= -threshold) setSide("right");
      else if (dx >= threshold) setSide("left");
      else snapSide();
    }, { passive: true });
  });
}

function snapSide() {
  const cmp = document.getElementById("cmp");
  if (!cmp) return;
  cmp.style.transition = "";
  cmp.style.transform = "";
}

function syncScroll() {
  const panes = Array.from(document.querySelectorAll(".pane"));
  if (panes.length < 2) return;

  // 谁是用户正在操作的那一侧，就由谁驱动另一侧；
  // 程序设置 scrollTop 产生的 scroll 事件因为"不是 leader"会被直接忽略，不会回声。
  let leader = null;

  panes.forEach(el => {
    const takeLead = () => { leader = el; };
    el.addEventListener("wheel", takeLead, { passive: true });
    el.addEventListener("touchstart", takeLead, { passive: true });
    el.addEventListener("pointerdown", takeLead);
    el.addEventListener("mouseenter", takeLead);

    el.addEventListener("scroll", () => {
      if (leader !== el) return;
      const maxSelf = Math.max(1, el.scrollHeight - el.clientHeight);
      const ratio = Math.min(1, Math.max(0, el.scrollTop / maxSelf));
      panes.forEach(other => {
        if (other === el) return;
        const maxOther = Math.max(1, other.scrollHeight - other.clientHeight);
        other.scrollTop = ratio * maxOther;
      });
    }, { passive: true });
  });
}

/* ---------- timeline ---------- */
function inRange(d) {
  if (!state.filter.start) return true;
  const end = state.filter.end || state.filter.start;
  return d >= state.filter.start && d <= end;
}
function commitTime(c, n) {
  const s = snapOf(c.hash, n) || {};
  // 优先用内容变更时间，其次用该版本被捕获的时间，最后才退回发布时间
  return s.changeTime || s.lastUpdate || c.date || s.publishTime || "";
}

function renderTimeline() {
  renderCharts();
  const n = currentNote();
  const all = noteCommits(n);
  const list = all.filter(c => inRange(commitTime(c, n).slice(0, 10)));
  const PRESET_LABEL = { "24h": "近24小时", today: "当日", "5d": "近5日", all: "全部" };
  $("#flbl").textContent = state.filter.preset
    ? PRESET_LABEL[state.filter.preset]
    : !state.filter.start ? "全部"
      : (state.filter.end && state.filter.end !== state.filter.start
          ? state.filter.start + " ~ " + state.filter.end : state.filter.start);
  $("#fbtn").classList.toggle("on", !!state.filter.start);
  if (!list.length) {
    $("#tlbody").innerHTML = '<div class="tl-empty">' + (all.length ? "该时间段内没有记录" : "这篇笔记还没有提交记录") + "</div>";
    return;
  }
  const name = { A: "新增", M: "修改", D: "删除" };
  const byDay = {};
  list.forEach(c => {
    const d = commitTime(c, n).slice(0, 10);
    (byDay[d] = byDay[d] || []).push(c);
  });
  $("#tlbody").innerHTML = Object.keys(byDay).sort().map(d => {
    const cards = byDay[d].sort((a, b) => commitTime(a, n).localeCompare(commitTime(b, n))).map(c => {
      const ch = c.notes.find(x => x.folder === n.folder && x.blogger === n.blogger);
      const badges = Object.keys(ch.statuses).map(st =>
        '<span class="badge ' + st + '">' + (name[st] || st) + "</span>").join(" ");
      const flds = (ch.fields || []).join(" · ");
      const cls = c.hash === state.L ? "in-left" : c.hash === state.R ? "in-right" : "";
      const on = (c.hash === state.L || c.hash === state.R) ? "on" : "";
      return `<div class="commit ${on}"><div class="ccard ${cls}" draggable="true" data-anchor="commit-card" data-h="${esc(c.hash)}">
        <div class="ctime-main">${esc(commitTime(c, n).slice(11, 16))}</div>
        <div class="csum">${badges}${flds ? " " + esc(flds) : ""}</div></div></div>`;
    }).join("");
    return '<div class="day">' + esc(d) + "</div>" + cards;
  }).join("");
  document.querySelectorAll(".ccard").forEach(el => {
    el.addEventListener("dragstart", e => {
      e.dataTransfer.setData("text/plain", el.dataset.h);
      e.dataTransfer.effectAllowed = "copy";
    });
    el.addEventListener("click", (ev) => {
      if (isMobile()) { ev.stopPropagation(); openSheet(el.dataset.h); }
    });
  });
}
function chartPath(pts) {
  if (pts.length < 2) return "";
  const clamp = (v, a, b) => Math.min(Math.max(v, Math.min(a, b)), Math.max(a, b));
  let d = "M" + pts[0].x + "," + pts[0].y;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    // 控制点限制在相邻两点构成的矩形内，避免突变处过冲画出钩子
    const c1x = clamp(p1.x + (p2.x - p0.x) / 6, p1.x, p2.x);
    const c1y = clamp(p1.y + (p2.y - p0.y) / 6, p1.y, p2.y);
    const c2x = clamp(p2.x - (p3.x - p1.x) / 6, p1.x, p2.x);
    const c2y = clamp(p2.y - (p3.y - p1.y) / 6, p1.y, p2.y);
    d += "C" + c1x.toFixed(2) + "," + c1y.toFixed(2) + " " +
         c2x.toFixed(2) + "," + c2y.toFixed(2) + " " + p2.x.toFixed(2) + "," + p2.y.toFixed(2);
  }
  return d;
}

// 按段生成路径：[{d, dashed}]。补点（该格无真实观测）左右相邻的段画虚线。
function chartSegments(pts, flags) {
  if (pts.length < 2) return [];
  const clamp = (v, a, b) => Math.min(Math.max(v, Math.min(a, b)), Math.max(a, b));
  const segs = [];
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    const c1x = clamp(p1.x + (p2.x - p0.x) / 6, p1.x, p2.x);
    const c1y = clamp(p1.y + (p2.y - p0.y) / 6, p1.y, p2.y);
    const c2x = clamp(p2.x - (p3.x - p1.x) / 6, p1.x, p2.x);
    const c2y = clamp(p2.y - (p3.y - p1.y) / 6, p1.y, p2.y);
    const d = "M" + p1.x.toFixed(2) + "," + p1.y.toFixed(2) +
              "C" + c1x.toFixed(2) + "," + c1y.toFixed(2) + " " +
              c2x.toFixed(2) + "," + c2y.toFixed(2) + " " + p2.x.toFixed(2) + "," + p2.y.toFixed(2);
    // 任一端是补点 → 这一段是推测出来的，画虚线
    const dashed = !!(flags && (flags[i] || flags[i + 1]));
    segs.push({ d, dashed });
  }
  return segs;
}

function chartBucketHours(n) {
  // 按发布天数决定整张图的粒度：≤5 天按小时，5-10 天按 6 小时，>10 天按天
  const t = Date.parse(String(n.publishTime || "").replace(" ", "T"));
  if (!t) return 1;
  const days = (Date.now() - t) / 86400000;
  return days <= 5 ? 2 : days <= 10 ? 12 : 24;
}

function bucketize(hist, bh) {
  // 把历史点按当前粒度归并：同一格取最后一个观测值
  const map = new Map();
  for (const p of hist) {
    const t = String(p.t || "");
    if (t.length < 10) continue;
    let key, label;
    if (bh >= 24) {
      key = t.slice(0, 10);
      label = key;
    } else {
      const hh = Math.floor(Number(t.slice(11, 13) || 0) / bh) * bh;
      key = t.slice(0, 10) + " " + String(hh).padStart(2, "0");
      label = key + ":00";
    }
    // 补点标记：该格没有真实观测时 p.补 为 true，渲染时相邻线段画虚线
    map.set(key, { t: label, 赞: p["赞"], 藏: p["藏"], 评: p["评"], 补: p["补"] === true });
  }
  return [...map.values()].sort((a, b) => String(a.t).localeCompare(String(b.t)));
}

function chartRangeMs() {
  const now = Date.now();
  const r = state.chartRange || {};
  if (r.all) return [-Infinity, Infinity];
  const end = r.end ? r.end.getTime() + 86400000 - 1 : now;
  const start = r.start ? r.start.getTime() : now - 86400000;
  return [start, end];
}

function bucketTimeMs(label) {
  // "2026-11-30 15:00" 或 "2026-11-30"
  const s = String(label).trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/);
  if (!m) return NaN;
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
                  Number(m[4] || 0), Number(m[5] || 0)).getTime();
}

function fmtDay(d) {
  if (!(d instanceof Date)) return "";
  const p = x => String(x).padStart(2, "0");
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
}
function ymdDate(s) {
  const m = String(s || "").match(/^(\d{4})-(\d{2})-(\d{2})$/);
  return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null;
}
function bindChartFilter() {
  const b = $("#cfbtn"), x = $("#cfclear");
  if (b) b.onclick = (e) => { e.stopPropagation(); openCal("chart", b); };
  if (x) x.onclick = (e) => {
    e.stopPropagation();
    state.chartRange = null;
    renderCharts();
  };
}

function renderCharts() {
  const box = $("#charts");
  if (!box) return;
  const n = currentNote();
  const raw = ((n && n.history) || []).filter(h => h && h.t);
  const head = '<div class="ch-t">数据趋势</div>';
  if (!raw.length) {
    box.innerHTML = head + '<div class="ch-empty">数据点不足，等待后续抓取</div>';
    return;
  }
  const bhAge = chartBucketHours(n || {});
  const [rs, re] = chartRangeMs();
  const inRange = raw.filter(p => {
    const t = bucketTimeMs(p.t);
    return t >= rs && t <= re;
  });
  // 区间内出现过哪一级的数据，就用哪一级渲染（优先级：天 > 6 小时 > 小时）
  const pubMs = Date.parse(String((n || {}).publishTime || "").replace(" ", "T")) || 0;
  const levelOf = (p) => {
    if (!pubMs) return 1;
    const age = (bucketTimeMs(p.t) - pubMs) / 86400000;
    return age <= 5 ? 2 : age <= 10 ? 12 : 24;
  };
  const bh = inRange.length ? Math.max(...inRange.map(levelOf)) : bhAge;
  box.dataset.bh = String(bh);     // 便于调试：当前横轴粒度（1/6/24 小时）
  const hist = bucketize(inRange, bh);
  const CH_PRESET = { "24h": "近24小时", today: "当日", "5d": "近5日", all: "全部" };
  const label = (state.chartRange && state.chartRange.preset) ? CH_PRESET[state.chartRange.preset]
    : (state.chartRange && state.chartRange.start)
      ? (fmtDay(state.chartRange.start) === fmtDay(state.chartRange.end || state.chartRange.start)
          ? fmtDay(state.chartRange.start)
          : fmtDay(state.chartRange.start) + " ~ " + fmtDay(state.chartRange.end || state.chartRange.start))
      : "近24小时";
  const btn = '<button class="fbtn" id="cfbtn"><svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="2" y="3" width="12" height="11" rx="2"/><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3"/></svg><span class="lbl" id="cflbl">' + esc(label) +
    '</span><span class="x" id="cfclear">' + (state.chartRange ? "×" : "") + "</span></button>";
  if (!hist.length) {
    box.innerHTML = head + btn + '<div class="ch-empty">该时间段内没有数据</div>';
    bindChartFilter();
    return;
  }
  const series = [["赞", "赞"], ["藏", "藏"], ["评", "评"]].map(([label2, key]) => ({
    label: label2, vals: hist.map(h => Number(h[key]) || 0), times: hist.map(h => h.t || "")
  }));

  box.innerHTML = head + btn +
    '<div class="ch-scroll" id="chscroll"><div class="ch-inner" id="chinner">' +
    series.map(s =>
      '<div class="ch-row"><span class="ch-lab">' + s.label + '</span>' +
      '<svg class="ch-svg"></svg></div>').join("") +
    "</div></div>" + '<div class="ch-tip" id="chtip"></div>';
  bindChartFilter();

  // 图表始终适配容器宽度：点多了靠手指滑动查看各个点的数值，不做横向滚动
  const scroller = $("#chscroll"), inner = $("#chinner");

  const tip = $("#chtip");
  let tx = 0, ty = 0, cx = 0, cy = 0, raf = 0;
  const ease = () => {
    cx += (tx - cx) * 0.22;
    cy += (ty - cy) * 0.22;
    tip.style.transform = "translate3d(" + cx.toFixed(2) + "px," + cy.toFixed(2) + "px,0)";
    if (Math.abs(tx - cx) > 0.3 || Math.abs(ty - cy) > 0.3) {
      raf = requestAnimationFrame(ease);
    } else {
      cx = tx; cy = ty; raf = 0;
    }
  };

  box.querySelectorAll(".ch-row").forEach((row, si) => {
    const svg = row.querySelector(".ch-svg");
    const s = series[si];
    const w = Math.max(40, svg.clientWidth || row.clientWidth - 21);
    const h = Math.max(18, svg.clientHeight || 60);
    svg.setAttribute("viewBox", "0 0 " + w + " " + h);

    const min = Math.min(...s.vals), max = Math.max(...s.vals);
    // 波动太小时按最大值 8% 铺开，别把 1-2 个数的变化画成大起大落
    const span = Math.max(1, max - min, max * 0.08);
    // 左右各留 14px，给平滑曲线留出转弯空间，避免贴边或被裁
    const padv = Math.min(14, Math.max(8, w * 0.06));
    // 等距排列：数据点已按小时补全，横轴均匀更好读
    const X = i => s.vals.length > 1 ? padv + (i / (s.vals.length - 1)) * (w - padv * 2) : w / 2;
    const Y = v => (h - padv) - ((v - min) / span) * (h - padv * 2);
    const pts = s.vals.map((v, i) => ({ x: X(i), y: Y(v) }));
    const flags = hist.map(h => h["补"] === true);
    const segs = chartSegments(pts, flags);
    const strokeAttr = ' fill="none" stroke="#e01a37" stroke-width="1.5" ' +
                       'stroke-linecap="round" stroke-linejoin="round"';
    const pathEls = segs.map(sg =>
      '<path d="' + sg.d + '"' + strokeAttr +
      (sg.dashed ? ' stroke-dasharray="4 3" opacity=".55"' : "") + '/>').join("");
    // 每个点负责的横向区间：与相邻点各占一半距离，点距越宽带越宽
    const edges = pts.map((p, i) => {
      const left = i === 0 ? 0 : (pts[i - 1].x + p.x) / 2;
      const right = i === pts.length - 1 ? w : (p.x + pts[i + 1].x) / 2;
      return [left, right];
    });

    svg.innerHTML =
      '<rect class="hband" x="0" y="0" width="0" height="' + h + '" fill="rgba(224,26,55,.07)" opacity="0"/>' +
      pathEls +
      (pts.length === 1 ? '<circle cx="' + pts[0].x.toFixed(2) + '" cy="' + pts[0].y.toFixed(2) +
                          '" r="2.6" fill="#e01a37"/>' : "") +
      '<circle class="hdot" cx="0" cy="0" r="3.2" fill="#e01a37" opacity="0"/>';

    const band = svg.querySelector(".hband");
    const hdot = svg.querySelector(".hdot");

    const showAt = (ev) => {
      const r = svg.getBoundingClientRect();
      const mx = ((ev.clientX - r.left) / Math.max(1, r.width)) * w;
      // 找离手指/鼠标最近的真实数据点
      let idx = 0, best = Infinity;
      pts.forEach((pt, i) => {
        const d = Math.abs(pt.x - mx);
        if (d < best) { best = d; idx = i; }
      });
      const p = pts[idx];
      // 竖框宽度 = 该点与相邻点的中点间距，再放宽 12%，并保持以点为中心
      let bw = (edges[idx][1] - edges[idx][0]) * 1.12;
      bw = Math.max(8, Math.min(w, bw));
      const bLeft = Math.max(0, Math.min(w - bw, p.x - bw / 2));
      band.setAttribute("x", bLeft.toFixed(2));
      band.setAttribute("width", bw.toFixed(2));
      band.setAttribute("opacity", "1");
      hdot.setAttribute("cx", p.x.toFixed(2));
      hdot.setAttribute("cy", p.y.toFixed(2));
      hdot.setAttribute("opacity", "1");

      tip.innerHTML = '<div class="tip-t">' + esc(s.times[idx]) + (flags[idx] ? " · 补" : "") + "</div>" +
        '<div class="tip-v"><i' + (flags[idx] ? ' style="opacity:.45"' : "") + '></i>' +
        s.label + " <b>" + s.vals[idx] + "</b>" +
        (flags[idx] ? ' <span style="opacity:.5;font-size:11px">缺失推算</span>' : "") + "</div>";
      const firstShow = !tip.classList.contains("show");
      tip.classList.add("show");
      const br = box.getBoundingClientRect();
      const tw = tip.offsetWidth, th = tip.offsetHeight;
      let x = ev.clientX - br.left + 14;
      // 优先放在手指上方，避免被遮挡；顶部放不下时才落到下方
      let y = ev.clientY - br.top - th - 14;
      if (y < 4) y = ev.clientY - br.top + 28;
      if (x + tw > br.width - 8) x = ev.clientX - br.left - tw - 14;
      tx = Math.max(4, x);
      ty = Math.max(4, y);
      if (firstShow) {
        cx = tx; cy = ty;
        tip.style.transform = "translate3d(" + cx.toFixed(2) + "px," + cy.toFixed(2) + "px,0)";
      }
      if (!raf) raf = requestAnimationFrame(ease);
    };
    const hideAt = () => {
      tip.classList.remove("show");
      band.setAttribute("opacity", "0");
      hdot.setAttribute("opacity", "0");
    };

    svg.addEventListener("mousemove", showAt);
    svg.addEventListener("mouseleave", hideAt);

    // 手指在曲线上滑动：跟随指出最近数据点的数值
    let tActive = false;
    svg.addEventListener("touchstart", (e) => {
      if (e.touches.length !== 1) return;
      tActive = true;
      showAt(e.touches[0]);
    }, { passive: true });
    svg.addEventListener("touchmove", (e) => {
      if (!tActive) return;
      showAt(e.touches[0]);
      if (e.cancelable) e.preventDefault();
    }, { passive: false });
    svg.addEventListener("touchend", () => { tActive = false; hideAt(); }, { passive: true });
    svg.addEventListener("touchcancel", () => { tActive = false; hideAt(); }, { passive: true });
  });
}

/* ---------- 行为埋点 ---------- */
const UX = (() => {
  const buf = [];
  let sid = "anon";
  try {
    sid = localStorage.getItem("xhs_ux_sid") || "";
    if (!sid) {
      sid = Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
      localStorage.setItem("xhs_ux_sid", sid);
    }
  } catch (e) {}

  const now = () => Date.now();
  function ctx() {
    const n = currentNote() || {};
    return { sid, blogger: state.blogger || "", note: n.noteId || n.folder || "",
             vp: innerWidth + "x" + innerHeight, lang: navigator.language || "" };
  }
  function add(ev) {
    if (buf.length > 500) buf.shift();
    buf.push(ev);
  }
  function anchorOf(el) {
    const a = el && el.closest && el.closest("[data-anchor]");
    return a ? a.getAttribute("data-anchor") : "";
  }
  function send(final) {
    if (!buf.length) return;
    const body = JSON.stringify(Object.assign(ctx(), { events: buf.splice(0) }));
    try {
      if (final && navigator.sendBeacon) {
        navigator.sendBeacon("/api/log", new Blob([body], { type: "application/json" }));
        return;
      }
      fetch("/api/log", { method: "POST", headers: { "Content-Type": "application/json" },
                          body, keepalive: true }).catch(() => {});
    } catch (e) {}
  }

  // 点击
  document.addEventListener("click", (e) => {
    add({ t: "click", a: anchorOf(e.target), x: Math.round(e.clientX), y: Math.round(e.clientY),
          tag: (e.target.tagName || "").toLowerCase(), nid: (e.target.closest("[data-nid]") || {}).dataset?.nid || "" });
  }, true);

  // 拖动（鼠标/触摸统一用 pointer）
  let pd = null;
  document.addEventListener("pointerdown", (e) => {
    pd = { x: e.clientX, y: e.clientY, t: now(), a: anchorOf(e.target) };
  }, true);
  document.addEventListener("pointerup", (e) => {
    if (!pd) return;
    const dx = e.clientX - pd.x, dy = e.clientY - pd.y;
    if (Math.abs(dx) > 8 || Math.abs(dy) > 8) {
      add({ t: "drag", a: pd.a, dx: Math.round(dx), dy: Math.round(dy),
            ms: now() - pd.t, tag: (e.target.tagName || "").toLowerCase() });
    }
    pd = null;
  }, true);

  // 滑动（触摸）
  let ts0 = null;
  document.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1) { ts0 = null; return; }
    ts0 = { x: e.touches[0].clientX, y: e.touches[0].clientY, t: now(), a: anchorOf(e.target) };
  }, { capture: true, passive: true });
  document.addEventListener("touchend", (e) => {
    if (!ts0) return;
    const t = e.changedTouches[0];
    const dx = t.clientX - ts0.x, dy = t.clientY - ts0.y;
    if (Math.abs(dx) > 12 || Math.abs(dy) > 12) {
      add({ t: "swipe", a: ts0.a, dx: Math.round(dx), dy: Math.round(dy),
            ms: now() - ts0.t, dir: Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "r" : "l") : (dy > 0 ? "d" : "u") });
    }
    ts0 = null;
  }, { capture: true, passive: true });

  // 滚动（节流）
  let lastScroll = 0;
  document.addEventListener("scroll", (e) => {
    const t = now();
    if (t - lastScroll < 400) return;
    lastScroll = t;
    const el = e.target === document ? document.documentElement : e.target;
    if (!(el instanceof Element)) return;
    add({ t: "scroll", a: anchorOf(el) || (el.id ? "#" + el.id : el.className.toString().split(" ")[0]),
          top: Math.round(el.scrollTop), h: Math.round(el.scrollHeight), vh: Math.round(el.clientHeight) });
  }, true);

  // 切换博主 / 笔记
  document.addEventListener("change", (e) => {
    if (e.target && e.target.id === "bsel") add({ t: "select", a: "blogger-select", v: e.target.value });
  }, true);

  // 页面可见性与离开
  document.addEventListener("visibilitychange", () => {
    add({ t: "vis", v: document.visibilityState });
    if (document.visibilityState === "hidden") send(true);
  });
  window.addEventListener("pagehide", () => send(true));
  setInterval(() => send(false), 5000);

  add({ t: "view", w: innerWidth, h: innerHeight, dpr: window.devicePixelRatio || 1,
        mobile: matchMedia("(max-width:1024px)").matches });
  return { add, send };
})();

function renderAll() { renderList(); renderCompare(); renderTimeline(); renderCharts(); }

/* ---------- calendar ---------- */
const pad = (x) => String(x).padStart(2, "0");
const ymd = (y, m, d) => y + "-" + pad(m + 1) + "-" + pad(d);
const today = new Date().toISOString().slice(0, 10);
function renderCal() {
  const y = state.cal.y, m = state.cal.m;
  const sd = new Date(y, m, 1).getDay();
  const dim = new Date(y, m + 1, 0).getDate();
  const pd = new Date(y, m, 0).getDate();
  const cells = [];
  for (let i = sd - 1; i >= 0; i--) cells.push({ d: pd - i, out: 1 });
  for (let d = 1; d <= dim; d++) cells.push({ d, out: 0 });
  while (cells.length % 7) cells.push({ d: cells.length - dim - sd + 1, out: 1 });
  const inSel = c => {
    if (c.out || !state.cal.start) return false;
    const s = ymd(y, m, c.d), a = state.cal.start, b = state.cal.end;
    return b ? (s >= a && s <= b) : s === a;
  };
  const edge = c => {
    if (c.out || !state.cal.start) return false;
    const s = ymd(y, m, c.d);
    return s === state.cal.start || s === (state.cal.end || state.cal.start);
  };
  const dow = ["日","一","二","三","四","五","六"].map(x => '<div class="cal-dow">' + x + "</div>").join("");
  const body = cells.map(c => {
    const s = ymd(y, m, c.d);
    const cls = ["cal-day", c.out ? "out" : "", edge(c) ? "edge" : "", (!edge(c) && inSel(c)) ? "rng" : "",
                 s === today ? "today" : ""].join(" ");
    return '<div class="' + cls + '" data-day="' + (c.out ? "" : s) + '">' + c.d + "</div>";
  }).join("");
  $("#calbody").innerHTML = `<div class="cal-top"><button class="cal-nav" data-nav="-1">‹</button>
    <div class="cal-t">${y} 年 ${m + 1} 月</div><button class="cal-nav" data-nav="1">›</button></div>
    <div class="cal-grid">${dow}${body}</div>`;
  $("#calbody").querySelectorAll("[data-nav]").forEach(b => b.onclick = (ev) => {
    ev.stopPropagation();     // 重渲染会让被点节点脱离，冒泡到 document 会被当成“点外部”
    let nm = state.cal.m + Number(b.dataset.nav), ny = state.cal.y;
    if (nm < 0) { nm = 11; ny--; } if (nm > 11) { nm = 0; ny++; }
    state.cal.m = nm; state.cal.y = ny; renderCal();
  });
  $("#calbody").querySelectorAll(".cal-day:not(.out)").forEach(el => el.onclick = (ev) => {
    ev.stopPropagation();
    const s = el.dataset.day;
    if (!state.cal.start || state.cal.end) {
      state.cal.start = s;
      state.cal.end = null;
      renderCal();
      return;      // 选完第一天保持打开，等第二天
    }
    if (s < state.cal.start) { state.cal.end = state.cal.start; state.cal.start = s; }
    else { state.cal.end = s; }
    renderCal();
    applyCal();    // 选完第二天才应用并关闭
  });
}

function applyPreset(kind) {
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  let start = null, end = null, all = false;
  if (kind === "24h") { start = new Date(now.getTime() - 86400000); end = now; }
  else if (kind === "today") { start = today; end = today; }
  else if (kind === "5d") { start = new Date(today.getTime() - 4 * 86400000); end = today; }
  else { all = true; }

  if (state.calTarget === "chart") {
    state.chartRange = all ? { preset: "all", all: true } : { preset: kind, start, end };
    renderCharts();
  } else {
    if (all) {
      state.filter.start = null; state.filter.end = null; state.filter.preset = "all";
    } else if (kind === "24h") {
      const y = new Date(today.getTime() - 86400000);
      state.filter.start = fmtDay(y); state.filter.end = fmtDay(today); state.filter.preset = "24h";
    } else {
      state.filter.start = fmtDay(start); state.filter.end = fmtDay(end); state.filter.preset = kind;
    }
    renderTimeline();
  }
  state.cal.start = null;
  state.cal.end = null;
  $("#calpop").classList.remove("show");
}

function applyCal() {
  if (state.calTarget === "chart") {
    const s = state.cal.start, e2 = state.cal.end || state.cal.start;
    state.chartRange = s ? { start: ymdDate(s), end: ymdDate(e2) } : null;
    $("#calpop").classList.remove("show");
    renderCharts();
  } else {
    state.filter.start = state.cal.start;
    state.filter.end = state.cal.end || state.cal.start;
    state.filter.preset = state.cal.start ? null : "all";
    $("#calpop").classList.remove("show");
    renderTimeline();
  }
}

function openCal(target, anchor) {
  state.calTarget = target || "tl";
  const d = new Date();
  state.cal.y = d.getFullYear();
  state.cal.m = d.getMonth();
  if (state.calTarget === "chart") {
    const r = state.chartRange || {};
    state.cal.start = r.start ? fmtDay(r.start) : null;
    state.cal.end = r.end ? fmtDay(r.end) : null;
  } else {
    state.cal.start = state.filter.start;
    state.cal.end = state.filter.end;
  }
  renderCal();
  const pop = $("#calpop");
  const el = anchor || $("#fbtn");
  const r = el.getBoundingClientRect();
  pop.classList.add("show");
  pop.style.left = Math.max(8, Math.min(r.left - 30, window.innerWidth - 270)) + "px";
  pop.style.top = Math.min(r.bottom + 6, window.innerHeight - 390) + "px";
}

/* ---------- 移动端交互 ---------- */
const mq = window.matchMedia("(max-width:1024px)");
const isMobile = () => mq.matches;
let pendingHash = null;

function closeDrawers() {
  document.querySelectorAll(".side,.tl").forEach(e => e.classList.remove("open"));
  $("#backdrop").classList.remove("show");
  document.body.classList.remove("drawer-open");
}
function openDrawer(sel) {
  closeDrawers();
  const el = document.querySelector(sel);
  if (el) el.classList.add("open");
  $("#backdrop").classList.add("show");
  document.body.classList.add("drawer-open");
}
function closeSheet() {
  $("#sheet").classList.remove("show");
  pendingHash = null;
}
function openSheet(hash) {
  pendingHash = hash;
  $("#sheet").classList.add("show");
}

function setSide(side) {
  const left = side === "left";
  const cmp = document.getElementById("cmp");
  if (cmp) {
    // 清掉拖动时写入的行内样式，交回 CSS 过渡
    cmp.style.transform = "";
    cmp.style.transition = "";
    cmp.classList.toggle("show-left", left);
  }
  document.querySelectorAll("#sideswitch button").forEach(x =>
    x.classList.toggle("on", x.dataset.s === side));
}

function stepImage(d) {
  const n = currentNote();
  const sl = snapOf(state.L, n), sr = snapOf(state.R, n);
  const lenL = Math.max(1, (sl && sl.images ? sl.images.length : 1));
  const lenR = Math.max(1, (sr && sr.images ? sr.images.length : 1));
  if (lenL <= 1 && lenR <= 1) return;

  state.imgL = (state.imgL + d + lenL) % lenL;
  state.imgR = (state.imgR + d + lenR) % lenR;

  // 只做位移，不重建 DOM，才有滑动过渡
  document.querySelectorAll(".mtrack").forEach(t => {
    const left = t.dataset.side === "left";
    t.style.transform = "translateX(-" + ((left ? state.imgL : state.imgR) * 100) + "%)";
  });
  document.querySelectorAll(".pmedia .idx").forEach(el => {
    const left = el.dataset.side === "left";
    const len = left ? lenL : lenR;
    el.textContent = ((left ? state.imgL : state.imgR) + 1) + "/" + len;
  });
}

// 横向滑动：左侧回调 = 向左滑，右侧回调 = 向右滑
function addSwipe(el, onLeft, onRight) {
  let sx = 0, sy = 0, tracking = false;
  el.addEventListener("touchstart", (e) => {
    if (e.touches.length !== 1) { tracking = false; return; }
    sx = e.touches[0].clientX;
    sy = e.touches[0].clientY;
    tracking = true;
  }, { passive: true });
  el.addEventListener("touchend", (e) => {
    if (!tracking) return;
    tracking = false;
    const t = e.changedTouches[0];
    const dx = t.clientX - sx, dy = t.clientY - sy;
    if (Math.abs(dx) < 50) return;
    if (Math.abs(dx) < Math.abs(dy) * 1.4) return;   // 竖向滚动，不算滑动
    if (dx < 0) onLeft(); else onRight();
  }, { passive: true });
}
$("#m-notes").onclick = () => openDrawer(".side");
$("#m-log").onclick = () => openDrawer(".tl");
$("#backdrop").onclick = () => { closeDrawers(); closeSheet(); };
$("#sh-left").onclick = () => {
  if (pendingHash) { state.L = pendingHash; renderCompare(); renderTimeline(); }
  closeSheet();
};
$("#sh-right").onclick = () => {
  if (pendingHash) { state.R = pendingHash; renderCompare(); renderTimeline(); }
  closeSheet();
};
// 点击弹层以外的地方即取消
document.addEventListener("click", (e) => {
  const sh = $("#sheet");
  if (!sh || !sh.classList.contains("show")) return;
  if (!sh.contains(e.target)) closeSheet();
});
document.querySelectorAll("#sideswitch button").forEach(b => {
  b.onclick = () => setSide(b.dataset.s);
});

state.blogger = state.blogger || (D.bloggers[0] || {}).name || "";
renderBloggerSelect();
resetCommits(currentNote());
// 不在启动时标记已读：默认展示的那篇如果刚有更新，也要让红色/黄色提醒显示出来
renderAll();

$("#tlupdated").textContent = D.builtAt ? "抓取于 " + D.builtAt : "";
document.querySelectorAll(".sortbar button").forEach(b => b.onclick = () => {
  state.sort = b.dataset.s; renderList(); renderCompare(); renderTimeline();
});
$("#fbtn").onclick = (e) => { e.stopPropagation(); openCal("tl", e.currentTarget); };
$("#fclear").onclick = (e) => { e.stopPropagation(); state.filter.start = null; state.filter.end = null; state.filter.preset = "all"; renderTimeline(); };
$("#calapply") && ($("#calapply").onclick = () => applyCal());
document.querySelectorAll(".cal-presets button").forEach(b => b.onclick = (ev) => {
  ev.stopPropagation();
  applyPreset(b.dataset.p);
});
document.addEventListener("click", (e) => {
  const pop = $("#calpop");
  if (pop.classList.contains("show") && !pop.contains(e.target) && !$("#fbtn").contains(e.target)
      && !($("#cfbtn") && $("#cfbtn").contains(e.target))) pop.classList.remove("show");
});
$("#lb").onclick = () => $("#lb").classList.remove("show");
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { $("#lb").classList.remove("show"); $("#calpop").classList.remove("show"); }
});
"""

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__ · 小红书笔记对比</title>
<style>__CSS__</style>
</head>
<body>
<div class="app">
  <aside class="side">
    <div class="side-top">
      <div class="bsearch">
        <select id="bsel" class="bselect" data-anchor="blogger-select"></select>
      </div>
      <div class="bcard" id="bcard"></div>
      <div class="sortbar">
        <button data-s="update" data-anchor="sort-update">按抓取时间</button>
        <button data-s="publish" data-anchor="sort-publish">按发布时间</button>
      </div>
    </div>
    <div class="note-list" id="nlist"></div>
  </aside>
  <main class="main"><div class="cmp" id="cmp"></div></main>
  <aside class="tl">
    <div class="tl-head">
      <div class="tl-topline">
        <span class="tl-updated" id="tlupdated"></span>
      </div>
      <div class="tl-h"><span class="dot"></span>抓取记录</div>
      <button class="fbtn" id="fbtn" data-anchor="filter-btn">
        <svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="2" y="3" width="12" height="11" rx="2"/><path d="M2 6.5h12M5.5 1.5v3M10.5 1.5v3"/></svg>
        <span class="lbl" id="flbl"></span><span class="x" id="fclear">×</span>
      </button>
    </div>
    <div class="tl-body" id="tlbody"></div>
    <div class="charts" id="charts" data-anchor="chart-panel"></div>
  </aside>
</div>
<div class="mbar">
  <button id="m-notes"><svg class="ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M2.5 4h11M2.5 8h11M2.5 12h7"/></svg>笔记</button>
  <span class="mtitle" id="m-title"></span>
  <button id="m-log"><svg class="ic" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><circle cx="8" cy="8" r="5.8"/><path d="M8 4.6V8l2.4 1.4"/></svg>变更</button>
</div>
<div class="sideswitch" id="sideswitch">
  <button data-s="left">基准</button>
  <button data-s="right" class="on">对比</button>
</div>
<div class="backdrop" id="backdrop"></div>
<div class="sheet" id="sheet">
  <button id="sh-left">设为基准</button>
  <button id="sh-right">设为对比</button>
</div>
<div class="calpop" id="calpop">
  <div id="calbody"></div>
  <div class="cal-presets">
    <button data-p="24h">近24小时</button>
    <button data-p="today">当日</button>
    <button data-p="5d">近5日</button>
    <button data-p="all">全部</button>
  </div>
</div>
<div class="lb" id="lb"><img id="lbimg" src="" alt=""></div>
<script>const DATA = __DATA__;</script>
<script>__JS__</script>
</body>
</html>
"""


def main():
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    title = bloggers[0]["name"] if bloggers else "笔记"
    doc = (HTML.replace("__TITLE__", title).replace("__CSS__", CSS)
               .replace("__DATA__", json.dumps(payload, ensure_ascii=False))
               .replace("__JS__", JS))
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(doc)

    # 清掉没有被引用的历史图片
    used = {os.path.basename(v) for v in POOL.values()}
    if os.path.isdir(IMG_DIR):
        for f in os.listdir(IMG_DIR):
            if f not in used:
                try:
                    os.remove(os.path.join(IMG_DIR, f))
                except OSError:
                    pass

    print("WROTE", OUT, len(doc))
    print("NOTES", len(notes), "COMMITS", len(commits), "SNAPSHOTS", len(snapshots), "POOL", len(POOL))


if __name__ == "__main__":
    main()
