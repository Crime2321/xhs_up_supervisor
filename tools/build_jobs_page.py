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
.wrap{max-width:1320px;margin:0 auto;padding:22px 18px 40px}
h1{font-size:18px;margin:0 0 4px}
.sub{font-size:12.5px;color:#8a8a96;margin-bottom:12px}
.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px}
.rbtn{display:inline-flex;align-items:center;gap:6px;border:1px solid #e6e6ec;background:#fff;
 border-radius:9px;padding:6px 11px;font-size:12.5px;font-family:inherit;color:#33333a;cursor:pointer}
.rbtn:hover{border-color:#d8d8e2}
.rbtn.on{background:#fff0f2;border-color:#ffd0d7;color:#e01a37;font-weight:600}
.presets{display:none;position:absolute;z-index:20;background:#fff;border:1px solid #ececf1;
 border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.1);padding:10px;margin-top:34px}
.presets.show{display:block}
.presets button{display:block;width:100%;text-align:left;border:0;background:none;padding:7px 9px;
 border-radius:7px;font-size:12.5px;font-family:inherit;color:#33333a;cursor:pointer}
.presets button:hover{background:#fff2f4;color:#e01a37}
.presets .dates{display:flex;gap:6px;margin-top:8px;padding-top:8px;border-top:1px solid #f0f0f4}
.presets input{border:1px solid #e6e6ec;border-radius:7px;padding:5px 7px;font-size:12px;font-family:inherit}
.presets .ok{border:0;background:#e01a37;color:#fff;border-radius:7px;padding:6px 10px;font-size:12px;cursor:pointer}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12.5px;margin-bottom:14px}
.legend i{display:inline-block;width:11px;height:11px;border-radius:3px;margin-right:6px;vertical-align:-1px}
.card{background:#fff;border:1px solid #ececf1;border-radius:12px;padding:14px 16px;overflow-x:auto}
.grid{display:grid;gap:3px;align-items:center;min-width:620px}
.hd{font-size:10px;color:#9a9aa6;text-align:center;padding-bottom:2px;white-space:nowrap}
.jb{font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-right:6px}
.jb b{font-weight:600}
.jb span{color:#9a9aa6;font-size:11px;margin-left:4px}
.cell{height:24px;border-radius:5px;background:transparent;position:relative}
.cell.none{background:transparent;border:1px dashed #e7e7ee}
.cell.slot{background:#ececf1}
.cell .blk{position:absolute;inset:0;border-radius:5px;display:flex;align-items:center;
 justify-content:center;font-size:9.5px;color:#fff;font-variant-numeric:tabular-nums}
.s-done{background:#16a34a}
.s-run{background:#f59e0b}
.s-late{background:#dc2626}
.s-failed{background:#dc2626}
.s-wait{background:#dcdce4}
.s-wait .blk{color:#8a8a96}
.nowcol{outline:2px solid #2563eb;outline-offset:-2px}
.tip{position:fixed;pointer-events:auto;background:#26262e;color:#fff;font-size:11.5px;
 padding:6px 9px;border-radius:6px;opacity:0;transition:opacity .12s;z-index:9;white-space:pre;
 user-select:text;cursor:text}
/* 消失的框必须同时不接收鼠标，否则会继续遮挡它盖住的格子 */
.tip.off{pointer-events:none}
.foot{margin-top:12px;font-size:11.5px;color:#9a9aa6}
.err{color:#dc2626}
</style>
</head>
<body>
<div class="wrap">
  <h1>定时任务看板</h1>
  <div class="sub" id="sub">加载中…</div>
  <div class="bar">
    <div style="position:relative">
      <button class="rbtn" id="rbtn">近24小时 ▾</button>
      <div class="presets" id="presets">
        <button data-p="24h">近24小时</button>
        <button data-p="today">当日</button>
        <button data-p="3d">近3日</button>
        <div class="dates">
          <input type="date" id="dfrom"><input type="date" id="dto">
          <button class="ok" id="dapply">应用</button>
        </div>
      </div>
    </div>
  </div>
  <div class="legend">
    <span><i class="s-done"></i>已完成</span>
    <span><i class="s-run"></i>运行中</span>
    <span><i class="s-late"></i>失败</span>
    <span><i class="s-wait"></i>未到时间</span>
    <span><i style="border:1px dashed #cfcfda;background:transparent"></i>该时段无任务</span>
  </div>
  <div class="card"><div class="grid" id="grid"></div></div>
  <div class="foot" id="foot"></div>
</div>
<div class="tip" id="tip"></div>
<script>
const TIP = document.getElementById("tip");
let data = null;
let range = { kind: "24h" };
const pad = n => String(n).padStart(2, "0");

function qs() {
  if (range.kind === "24h") return "";
  if (range.kind === "3d") {
    const now = new Date();
    const from = new Date(now.getTime() - 71 * 3600 * 1000);
    return "?from=" + fmt(from) + "&to=" + fmt(now);
  }
  if (range.kind === "today") {
    const now = new Date();
    const from = new Date(now); from.setHours(0, 0, 0, 0);
    return "?from=" + fmt(from) + "&to=" + fmt(now);
  }
  if (range.kind === "custom" && range.from && range.to) {
    return "?from=" + range.from + "&to=" + range.to;
  }
  return "";
}
function fmt(d) {
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) +
         "T" + pad(d.getHours());
}

function render() {
  if (!data) return;
  const slots = data.slots || [];
  const n = slots.length;
  const grid = document.getElementById("grid");
  grid.style.gridTemplateColumns = "132px repeat(" + n + ", minmax(26px,1fr))";
  const rows = [];
  rows.push('<div class="hd"></div>' + slots.map(s => '<div class="hd">' + s.label.replace(" ", "<br>") + "</div>").join(""));
  const nowKey = data.generated.slice(11, 13);
  for (const j of data.jobs) {
    rows.push('<div class="jb"><b>' + j.blogger + "</b><span>" + j.tier + "</span></div>");
    j.cells.forEach((c, i) => {
      const s = slots[i];
      if (c.status === "none") {
        rows.push('<div class="cell none"></div>');
        return;
      }
      const isNow = s.d === data.generated.slice(0, 10) && Number(nowKey) === s.h;
      const tip = (c.id ? c.id + "\\n" : "") +
        (c.untriggered ? "未触发" : "计划 " + c.sched) +
        (c.attempts > 1 ? "\\n尝试 " + c.attempts + " 轮" : "") +
        (c.total ? "\\n应读 " + c.total + " 篇 · 成功 " + c.ok + " 篇" : "") +
        (c.end ? "\\n完成 " + c.end : "") +
        (c.fails ? "\\n抓取失败 " + c.fails + " 次" : "") +
        (c.failedTitles && c.failedTitles.length
          ? "\\n未抓到 " + c.failedTitles.length + " 篇：" + c.failedTitles.slice(0, 5).join("、") +
            (c.failedTitles.length > 5 ? " 等" : "")
          : "");
      const label = c.trigger ? c.trigger.slice(0, 5) : (c.sched || "");
      rows.push('<div class="cell slot' + (isNow ? " nowcol" : "") + '" data-tip="' + tip + '">' +
        '<div class="blk s-' + c.status + '">' + label + "</div></div>");
    });
  }
  grid.innerHTML = rows.join("");
  document.getElementById("sub").textContent =
    data.from.replace("T", " ") + " → " + data.to.replace("T", " ") +
    " · 更新于 " + data.generated.slice(11) +
    (data.running.length ? " · 运行中: " + data.running.join("、") : "") +
    " · 共 " + n + " 小时";
}

function load() {
  fetch("/jobs.json" + qs() + (qs() ? "&" : "?") + "t=" + Date.now(), { cache: "no-store" })
    .then(r => r.json())
    .then(d => { data = d; render(); })
    .catch(e => { document.getElementById("foot").innerHTML = '<span class="err">加载失败：' + e + "</span>"; });
}

const presets = document.getElementById("presets");
document.getElementById("rbtn").onclick = (e) => { e.stopPropagation(); presets.classList.toggle("show"); };
presets.querySelectorAll("button[data-p]").forEach(b => b.onclick = (e) => {
  e.stopPropagation();
  range = { kind: b.dataset.p };
  document.getElementById("rbtn").textContent = b.textContent + " ▾";
  presets.classList.remove("show");
  load();
});
document.getElementById("dapply").onclick = (e) => {
  e.stopPropagation();
  const f = document.getElementById("dfrom").value, t = document.getElementById("dto").value;
  if (!f || !t) return;
  range = { kind: "custom", from: f + "T00", to: t + "T23" };
  document.getElementById("rbtn").textContent = f + " ~ " + t + " ▾";
  presets.classList.remove("show");
  load();
};
document.addEventListener("click", (e) => {
  if (!presets.contains(e.target) && e.target.id !== "rbtn") presets.classList.remove("show");
});

document.addEventListener("mouseover", (e) => {
  if (e.target.closest("#tip")) return;
  const el = e.target.closest("[data-tip]");
  if (!el) return;
  TIP.textContent = el.dataset.tip;
  TIP.classList.remove("off");
  TIP.style.opacity = 1;
  const r = el.getBoundingClientRect();
  // 框放在鼠标所指格子的正上方，留 8px 间隙；按框实际高度定位，避免矮框被推太远
  TIP.style.left = Math.min(r.left, innerWidth - 240) + "px";
  TIP.style.top = "0px";
  const th = TIP.offsetHeight;
  const top = r.top - th - 8;
  TIP.style.top = (top < 4 ? r.bottom + 8 : top) + "px";
});
/* 隐藏悬停框：同时置为非交互，避免继续遮挡下层格子 */
function hideTip() {
  TIP.style.opacity = 0;
  TIP.classList.add("off");
}
/* 离开格子：如果进入的是悬停框则保持显示（可选中复制），否则立即隐藏 */
document.addEventListener("mouseout", (e) => {
  if (e.target.closest("#tip")) return;
  const el = e.target.closest("[data-tip]");
  if (!el) return;
  const to = e.relatedTarget;
  if (to && el.contains(to)) return;                    // 格子内部移动
  if (to && to.closest && to.closest("#tip")) return;   // 进了悬停框，保持
  hideTip();
});
/* 离开悬停框：立即隐藏且不再遮挡 */
document.addEventListener("mouseout", (e) => {
  const t = e.target.closest("#tip");
  if (!t) return;
  const to = e.relatedTarget;
  if (to && t.contains(to)) return;                     // 框内部移动
  if (to && to.closest && to.closest("[data-tip]")) return; // 回到格子，交给格子逻辑
  hideTip();
});

const today = new Date();
document.getElementById("dfrom").value = fmt(new Date(today.getTime() - 86400000)).slice(0, 10);
document.getElementById("dto").value = fmt(today).slice(0, 10);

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
