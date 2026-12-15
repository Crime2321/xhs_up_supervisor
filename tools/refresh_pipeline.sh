#!/usr/bin/env bash
# 刷数流水线：按层级检查 -> 有变化才重建、发布、提交
#   用法: refresh_pipeline.sh <tier>     tier=1/2/3
set -uo pipefail

REPO=/home/ubuntu/xhs_up_supervisor
TIER="${1:-1}"
BLOGGER="${2:-}"
LOG=$REPO/logs/refresh.log
LOCK=$REPO/logs/.refresh.lock
MAX_TRY=3

mkdir -p "$REPO/logs"

# 同一个浏览器不能被两轮同时占用：拿到锁再跑，等不到就退出
exec 9>"$LOCK"
if ! flock -w 1800 9; then
  echo "[$(date '+%F %T')] tier $TIER: lock timeout, skip" >>"$LOG"
  exit 0
fi

say() { printf '[%s] %s\n' "$(date '+%F %T')" "$*" >>"$LOG"; }

say "===== tier $TIER start (pid $$) ====="

attempt=1
while [ "$attempt" -le "$MAX_TRY" ]; do
  say "--- tier $TIER attempt $attempt/$MAX_TRY ---"

  rm -f /tmp/refresh_result_*.json /tmp/refresh_result.json
  if [ -n "$BLOGGER" ]; then
    python3 "$REPO/tools/refresh.py" --tier "$TIER" --blogger "$BLOGGER" >>"$LOG" 2>&1
  else
    python3 "$REPO/tools/refresh.py" --tier "$TIER" >>"$LOG" 2>&1
  fi
  rc=$?

  if [ "$rc" -eq 0 ]; then
    say "no change, skip build"
    say "===== tier $TIER OK (no change) ====="
    exit 0
  fi

  if [ "$rc" -eq 10 ]; then
    say "changes found: commit data first, then rebuild"
    # 先提交数据，让随后的构建能在 git log 里看到这次提交；
    # 否则新导出的笔记会因为"没有提交记录"而在页面上显示为空。
    if ! ( cd "$REPO" \
           && git add -A \
           && { git diff --cached --quiet || git commit -m "data: 自动刷数 (tier $TIER)"; } ) >>"$LOG" 2>&1; then
      say "commit data failed"
    fi
    if python3 "$REPO/tools/build_site.py" >>"$LOG" 2>&1 \
       && "$REPO/publish.sh" >>"$LOG" 2>&1 \
       && ( cd "$REPO" \
            && git add -A \
            && { git diff --cached --quiet || git commit -m "build: 页面重建 (tier $TIER)"; } \
            && { timeout 300 git push origin main || say "push failed (network)"; } ) >>"$LOG" 2>&1; then
      if python3 "$REPO/tools/notify_changes.py" --queue >>"$LOG" 2>&1; then
        nohup python3 "$REPO/tools/notify_changes.py" --drain \
          >>"$REPO/logs/notify.log" 2>&1 </dev/null 9>&- &
      else
        say "notify queue failed"
      fi
      say "===== tier $TIER OK (published) ====="
      exit 0
    fi
    say "build/publish/commit failed"
  else
    say "refresh failed (exit $rc)"
  fi

  sleep 60
  attempt=$((attempt + 1))
done

say "===== tier $TIER FAILED after $MAX_TRY attempts ====="
exit 1
