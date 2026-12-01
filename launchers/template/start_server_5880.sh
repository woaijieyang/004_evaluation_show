#!/usr/bin/env bash
# 5880上的真实启动入口：路径已配置，直接运行即可。
set -euo pipefail

ROOT=/shareNFS_40/24_ZhangXin
SHOW="$ROOT/E2E-AD-show/001-bench2drive"
CONFIG="$SHOW/config/default.json"

cd "$ROOT"
source "$ROOT/environments/activate_anaconda.sh"
export E2E_SHOW_PYTHON="$ROOT/environments/anaconda3/bin/python"

bash "$SHOW/b2d-show.sh" --config "$CONFIG" start
bash "$SHOW/b2d-show.sh" --config "$CONFIG" status
printf '\n5880测评页面已就绪，已有服务会复用。\n'
printf '请在本机运行同目录的Windows或macOS脚本，自动转发并打开浏览器。\n'
printf '只启动网页；不会启动或重跑CARLA和模型。\n'
