#!/usr/bin/env bash
# 四个新博主首抓（只落盘监控窗口内的笔记），完成后重建发布
set -uo pipefail
REPO=/home/ubuntu/xhs_up_supervisor
LOG=$REPO/logs/bootstrap2.log
cd "$REPO" || exit 1
exec 9>"$REPO/logs/.refresh.lock"
flock -w 1200 9 || { echo "lock timeout" >>"$LOG"; exit 1; }

say() { printf '[%s] %s\n' "$(date '+%F %T')" "$*" >>"$LOG"; }

for b in "男高地蛋" "詠詠詠兒" "cancan" "鲨鱼小酥"; do
  say "--- $b ---"
  python3 tools/refresh.py --blogger "$b" --tier 1 >>"$LOG" 2>&1
  say "$b 完成 (exit $?)"
  sleep 20
done

say "--- 重建页面 ---"
python3 tools/build_site.py >>"$LOG" 2>&1 && sudo ./publish.sh >>"$LOG" 2>&1
git add -A >>"$LOG" 2>&1
git commit -m "data: 新增 4 个博主首抓" >>"$LOG" 2>&1
timeout 300 git push origin main >>"$LOG" 2>&1 || say "push failed"
say "===== 结束 ====="
