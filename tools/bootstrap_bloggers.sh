#!/usr/bin/env bash
# 新博主首次全量抓取：串行、带锁、完成后重建页面并提交
set -uo pipefail
REPO=/home/ubuntu/xhs_up_supervisor
LOG=$REPO/logs/bootstrap.log
cd "$REPO" || exit 1
mkdir -p logs

exec 9>"$REPO/logs/.refresh.lock"
if ! flock -w 600 9; then
  echo "[$(date '+%F %T')] lock timeout" >>"$LOG"
  exit 1
fi

say() { printf '[%s] %s\n' "$(date '+%F %T')" "$*" >>"$LOG"; }

say "===== 开始引导新博主 ====="
for b in "小查饿了" "芳龄富婆Cattyllo"; do
  say "--- $b ---"
  python3 tools/refresh.py --blogger "$b" --tier 1 >>"$LOG" 2>&1
  say "$b 完成 (exit $?)"
done

say "--- 重建页面 ---"
python3 tools/build_site.py >>"$LOG" 2>&1 && sudo ./publish.sh >>"$LOG" 2>&1
git add -A >>"$LOG" 2>&1
git commit -m "data: 新增博主 小查饿了 / 芳龄富婆Cattyllo 首次全量" >>"$LOG" 2>&1
timeout 300 git push origin main >>"$LOG" 2>&1 || say "push failed"
say "===== 引导结束 ====="
