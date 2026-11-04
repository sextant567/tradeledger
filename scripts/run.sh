#!/bin/zsh
# 手动起（开发、调试用）：前台跑，Ctrl-C 停。平时用 launchd 常驻（scripts/install-launchd.sh）
set -euo pipefail
cd "$(dirname "$0")/.."
[ -d frontend/dist ] || (cd frontend && npm run build)
exec uv run uvicorn tradeledger.server:app --host 127.0.0.1 --port "${TRADELEDGER_PORT:-8100}"
