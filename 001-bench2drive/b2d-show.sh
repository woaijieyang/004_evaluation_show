#!/usr/bin/env bash
# 统一入口按自身目录定位；用户选择查看器Python，模型环境由原测评脚本负责。
set -euo pipefail
SHOW_HOME="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SHOW_PYTHON="${E2E_SHOW_PYTHON:-python3}"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$SHOW_HOME${PYTHONPATH:+:$PYTHONPATH}"
exec "$SHOW_PYTHON" -m b2d_show.cli "$@"
