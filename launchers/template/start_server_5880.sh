#!/usr/bin/env bash
# 5880上的真实启动入口：路径已配置，直接运行即可。
set -euo pipefail

ROOT=/shareNFS_40/24_ZhangXin
SHOW="$ROOT/E2E-AD-show/001-bench2drive"
ENTRY=b2d-show.sh
case "${1:-b2d}" in
  b2d|001) ;;
  vl|b2dvl|002) SHOW="$ROOT/E2E-AD-show/002-bench2drive-VL"; ENTRY=b2dvl-show.sh ;;
  *) printf '用法：bash start_server_5880.sh [b2d|vl]\n' >&2; exit 2 ;;
esac
CONFIG="$SHOW/config/default.json"

cd "$ROOT"
source "$ROOT/environments/activate_anaconda.sh"
export E2E_SHOW_PYTHON="$ROOT/environments/anaconda3/bin/python"

bash "$SHOW/$ENTRY" --config "$CONFIG" start
bash "$SHOW/$ENTRY" --config "$CONFIG" status
printf '\n5880测评页面已就绪，已有服务会复用。\n'
printf '请在本机运行同目录的Windows或macOS脚本，自动转发并打开浏览器。\n'
printf '只启动网页；不会启动或重跑CARLA和模型。\n'
