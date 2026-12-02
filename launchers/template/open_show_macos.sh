#!/usr/bin/env bash
# macOS模板，已预填5880；换服务器时只改下面几项。
set -euo pipefail
SSH_TARGET="24_zhangxin@10.176.42.47"
SSH_PORT=22
LOCAL_PORT=29530
REMOTE_PORT=29530
if [[ "${1:-b2d}" == "vl" ]]; then
  LOCAL_PORT=29540
  REMOTE_PORT=29540
fi
SSH_KEY=""  # 留空使用这台Mac已有的SSH配置/agent；需要时填本机私钥路径。

url="http://127.0.0.1:$LOCAL_PORT/"
command -v ssh >/dev/null || { printf '未找到ssh。\n' >&2; exit 1; }
command -v curl >/dev/null || { printf '未找到curl。\n' >&2; exit 1; }
command -v open >/dev/null || { printf '请在macOS本机运行这个脚本。\n' >&2; exit 1; }

viewer_ready() {
  curl --noproxy '*' --fail --silent --max-time 1 "${url}api/health" \
    | grep -Eq '"service"[[:space:]]*:[[:space:]]*"E2E-AD-show"'
}
if viewer_ready; then
  printf '本机此端口已有E2E-AD页面，直接打开；请保持原转发窗口运行。\n'
  open "$url"
  exit 0
fi

# 只启动一个有界的浏览器等待任务；SSH失败或Ctrl+C时回收它。
(
  for ((i=0; i<300; i++)); do
    if viewer_ready; then open "$url"; exit 0; fi
    sleep 1
  done
  printf '等待页面超时，请确认服务器脚本已启动，或手动打开 %s\n' "$url"
) &
opener_pid=$!
cleanup() {
  kill "$opener_pid" 2>/dev/null || true
  wait "$opener_pid" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf '正在连接 %s，按提示完成认证；就绪后自动打开 %s\n' "$SSH_TARGET" "$url"
printf '保持本机终端打开；Ctrl+C只结束本次转发。\n'
args=(-N -T -p "$SSH_PORT" -o ExitOnForwardFailure=yes
      -o ConnectTimeout=15 -o ServerAliveInterval=15 -o ServerAliveCountMax=3
      -L "127.0.0.1:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT")
if [ -n "$SSH_KEY" ]; then args+=(-i "$SSH_KEY"); fi
status=0
failures=0
while :; do
  started=$SECONDS
  status=0
  ssh "${args[@]}" "$SSH_TARGET" || status=$?
  if [ "$status" -eq 0 ] || [ "$status" -eq 130 ]; then break; fi
  if [ $((SECONDS-started)) -ge 30 ]; then failures=0; fi
  failures=$((failures+1))
  if [ "$failures" -ge 3 ]; then break; fi
  printf 'SSH异常退出%s，3秒后重连，第%s/3次。\n' "$status" "$failures"
  sleep 3
done
if [ "$status" -ne 0 ]; then
  printf '连接退出：先确认普通ssh能登录；端口占用时把LOCAL_PORT改成29531。\n' >&2
fi
exit "$status"
