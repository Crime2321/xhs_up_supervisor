#!/usr/bin/env bash
# 小红书刷数流水线
#   1. 增量检测有编辑的笔记并更新内容
#   2. 重建可视化页面
#   3. 发布到 nginx
#   4. 提交并推送
# 失败重试 3 次，仍失败则通过 Hermes 推送到微信。
set -uo pipefail

REPO=/home/ubuntu/xhs_up_supervisor
PY=/usr/bin/python3
HERMES=/home/ubuntu/.hermes/hermes-agent/venv/bin/python
LOG=$REPO/logs/refresh.log
LOCK=$REPO/logs/.refresh.lock
MAX_TRY=3

mkdir -p "$REPO/logs"

# 防止重叠执行
exec 9>"$LOCK"
if ! flock -n 9; then
  echo "[$(date '+%F %T')] previous run still active, skip" >>"$LOG"
  exit 0
fi

say() { printf '[%s] %s\n' "$(date '+%F %T')" "$*" >>"$LOG"; }

notify() {
  local subject="$1" body="$2"
  "$HERMES" -m hermes_cli.main send --to weixin --subject "$subject" "$body" >>"$LOG" 2>&1 || true
}

run_step() {
  local name="$1"; shift
  say "STEP $name"
  if "$@" >>"$LOG" 2>&1; then
    say "OK   $name"
    return 0
  fi
  say "FAIL $name (exit $?)"
  return 1
}

say "===== refresh started (pid $$) ====="
ok=1
attempt=1
while [ "$attempt" -le "$MAX_TRY" ]; do
  say "--- attempt $attempt/$MAX_TRY ---"
  ok=1
  run_step refresh  "$PY" "$REPO/tools/refresh.py"      || ok=0
  [ "$ok" -eq 1 ] && { run_step build "$PY" "$REPO/tools/build_site.py" || ok=0; }
  [ "$ok" -eq 1 ] && { run_step publish "$REPO/publish.sh" || ok=0; }
  [ "$ok" -eq 1 ] && {
    run_step commit bash -c "cd $REPO && git add -A && { git diff --cached --quiet || git commit -m 'data: 自动刷数'; } && { git push origin main || true; }" || ok=0
  }
  [ "$ok" -eq 1 ] && break
  sleep 60
  attempt=$((attempt + 1))
done

if [ "$ok" -ne 1 ]; then
  tail_msg=$(tail -40 "$LOG" | tail -15)
  notify "[小红书刷数失败]" "连续 ${MAX_TRY} 次失败，需人工检查。

最后日志：
${tail_msg}"
  say "===== refresh FAILED, notified ====="
  exit 1
fi

say "===== refresh OK ====="
exit 0
