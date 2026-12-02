#!/usr/bin/env python3
"""生成定时任务看板页面 site/jobs.html（数据由 /jobs.json 实时拉取）。"""
import os

ROOT = "/home/ubuntu/xhs_up_supervisor"
OUT = os.path.join(ROOT, "site", "jobs.html")

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>定时任务看板</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f6f6f8;color:#26262e;
 font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",sans-serif}
.wrap{max-width:1180px;margin:0 auto;padding:22px 18px 40px}
h1{font-size:18px;margin:0 0 4px}
.sub{font-size:12.5px;color:#8a8a96;margin-bottom:16px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;margin-bottom:14px}
.legend i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.card{background:#fff;border:1px solid #ececf1;border-radius:12px;padding:14px 16px}
.grid{display:grid;grid-template-columns:150px repeat(24,1fr);gap:3px;align-items:center}
.hd{font-size:10.5px;color:#9a9aa6;text-align:center;padding-bottom:2px}
.jb{font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-right:6px}
.jb b{font-weight:600}
.jb span{color:#9a9aa6;font-size:11px;margin-left:4px}
.cell{height:24px;border-radius:5px;background:#f1f1f5;position:relative}
.cell .blk{position:absolute;inset:0;border-radius:5px;display:flex;align-items:center;
 justify-content:center;font-size:9.5px;color:#fff;font-variant-numeric:tabular-nums}
.s-done{background:#16a34a}
.s-run{background:#f59e0b}
.s-late{background:#dc2626}
.s-wait{background:#e3e3ea}
.s-wait .blk{color:#9a9aa6}
.now{outline:2px solid #2563eb;outline-offset:-2px}
.tip{position:fixed;pointer-events:none;background:#26262e;color:#fff;font-size:11.5px;
 padding:5px 8px;border-radius:6px;opacity:0;transition:opacity .12s;z-index:9;white-space:pre}
.foot{margin-top:12px;font-size:11.5px;color:#9a9aa6}
.err{color:#dc2626;font-size:12.5px}
</style>
</head>
<body>
<div class="wrap">
  <h1>定时任务看板</h1>
  <div class="sub" id="sub">加载中…</div>
  <div class="legend">
    <span><i class="s-done"></i>已完成</span>
    <span><i class="s-run"></i>运行中</span>
    <span><i class="s-late"></i>到点未执行</span>
    <span><i class="s-wait"></i>未到时间</span>
  </div>
  <div class="card"><div class="grid" id="grid"></div></div>
  <div class="foot" id="foot"></div>
</div>
<div class="tip" id="tip"></div>
<script>
const TIP = document.getElementById("tip");
let data = null;

function pad(n){ return String(n).padStart(2, "0"); }

function render() {
  if (!data) return;
  const grid = document.getElementById("grid");
  const rows = [];
  rows.push('<div class="hd"></div>' + data.hours.map(h => '<div class="hd">' + pad(h) + "</div>").join(""));
  const nowH = new Date().getHours();
  for (const j of data.jobs) {
    const byHour = {};
    for (const c of j.cells) byHour[c.h] = c;
    rows.push('<div class="jb"><b>' + j.blogger + "</b><span>" + j.tier + "</span></div>");
    for (const h of data.hours) {
      const c = byHour[h];
      if (!c) { rows.push('<div class="cell"></div>'); continue; }
      const cls = "cell" + (h === nowH ? " now" : "");
      const label = c.trigger ? c.trigger.slice(0, 5) : (j.minute != null ? pad(j.minute) : "");
      const extra = c.status === "done" && c.end ? "\\n完成 " + c.end.slice(0, 8) : "";
      rows.push('<div class="' + cls + '" data-tip="' + j.blogger + " · " + j.tier +
        "\\n计划 " + pad(h) + ":" + pad(j.minute) +
        (c.trigger ? "\\n触发 " + c.trigger.slice(0, 8) : "") + extra + '">' +
        '<div class="blk s-' + c.status + '">' + label + "</div></div>");
    }
  }
  grid.innerHTML = rows.join("");
  document.getElementById("sub").textContent =
    data.day + " · 更新于 " + data.generated.slice(11) + (data.running.length ? " · 运行中: " + data.running.join("、") : "");
}

function load() {
  fetch("/jobs.json?t=" + Date.now(), { cache: "no-store" })
    .then(r => r.json())
    .then(d => { data = d; render(); })
    .catch(e => {
      document.getElementById("foot").innerHTML = '<span class="err">数据加载失败：' + e + "</span>";
    });
}

document.addEventListener("mouseover", (e) => {
  const el = e.target.closest("[data-tip]");
  if (!el) return;
  TIP.textContent = el.dataset.tip;
  TIP.style.opacity = 1;
  const r = el.getBoundingClientRect();
  TIP.style.left = Math.min(r.left, innerWidth - 200) + "px";
  TIP.style.top = (r.top - 46) + "px";
});
document.addEventListener("mouseout", (e) => {
  if (e.target.closest("[data-tip]")) TIP.style.opacity = 0;
});

load();
setInterval(load, 20000);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        fh.write(HTML)
    print("WROTE", OUT, len(HTML))
