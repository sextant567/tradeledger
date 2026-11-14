#!/bin/zsh
# 开机自启、挂了自动拉起（launchd）。只监听 127.0.0.1:8100，日志在 data/logs/
# 改了代码以后再跑一次这个脚本（会重新打包页面、重启服务）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL=local.tradeledger
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

cd "$ROOT"
uv sync
# 库在本机 Postgres.app 的 tradeledger（docs/postgres.md）。SQLite 的库还在、PG 里还没有数据的，是还没搬家：不装，
# 不然常驻连到一个空库上
if [ -f data/tradeledger.db ] && ! .venv/bin/python - <<'PY'
import sys
from tradeledger import db
try:
    c = db.connect(upgrade=False, readonly=True)
    sys.exit(0 if c.execute("SELECT count(*) FROM changes").fetchone()[0] else 1)
except Exception:
    sys.exit(1)
PY
then
  echo "data/tradeledger.db 还在，PG 的 tradeledger 里还没有数据：先搬家（docs/postgres.md 第 8 节），再装" >&2
  exit 1
fi
(cd frontend && npm ci --no-audit --no-fund && npm run build)
mkdir -p data/logs "$HOME/Library/LaunchAgents"

cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$ROOT/.venv/bin/uvicorn</string>
    <string>tradeledger.server:app</string>
    <string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>8100</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$ROOT/data/logs/server.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/logs/server.log</string>
</dict>
</plist>
PLIST

DOMAIN="gui/$(id -u)"
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
# bootout 不等旧的退干净就返回，这时 bootstrap 会报「5: Input/output error」、服务就停在那儿了；等它真退了再装（最多 10 秒）
for i in {1..50}; do
  launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || break
  sleep 0.2
done
if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
  echo "旧的服务 10 秒还没退出，过一会儿再跑一次这个脚本" >&2
  exit 1
fi
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "装好了：http://127.0.0.1:8100（卸掉用 scripts/uninstall-launchd.sh）"
