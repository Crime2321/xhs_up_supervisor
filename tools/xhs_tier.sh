#!/usr/bin/env bash
# Hermes 定时任务入口：小红书刷数（按层级 + 可选博主）
#   参数: tier 1/2   blogger（可省略，省略则处理全部博主）
set -uo pipefail
REPO=/home/ubuntu/xhs_up_supervisor
LOG=$REPO/logs/refresh.log
TIER="${1:-1}"
BLOGGER="${2:-}"

case "$TIER" in
  1) MAX_JITTER=31 ;;
  2) MAX_JITTER=61 ;;
  *) MAX_JITTER=31 ;;
esac

JITTER=$(( RANDOM % MAX_JITTER ))
mkdir -p "$REPO/logs"
printf '[%s] tier %s%s jitter: %ss\n' "$(date '+%F %T')" "$TIER" "${BLOGGER:+ · $BLOGGER}" "$JITTER" >>"$LOG"
sleep "$JITTER"

cd "$REPO" || { echo "[小红书刷数] 仓库目录不存在"; exit 1; }

if bash "$REPO/tools/refresh_pipeline.sh" "$TIER" "$BLOGGER"; then
  exit 0
fi

echo "[小红书刷数失败] tier $TIER${BLOGGER:+ · $BLOGGER} · $(date '+%F %H:%M')"
echo
echo "最近日志："
tail -20 "$LOG" 2>/dev/null || echo "(无日志)"
exit 1
