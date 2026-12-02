#!/usr/bin/env bash
# 独立框架入口；模型解释器由官方测评脚本决定。
set -euo pipefail
SHOW_HOME="$(cd -- "$(dirname -- "$0")" && pwd)"
export E2E_SHOW_HOME="$SHOW_HOME"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$SHOW_HOME${PYTHONPATH:+:$PYTHONPATH}"
SHOW_PYTHON="${E2E_SHOW_PYTHON:-python3}"
exec "$SHOW_PYTHON" -m b2d_show.cli "$@"
