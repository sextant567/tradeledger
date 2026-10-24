#!/bin/zsh
# 开机自启、挂了自动拉起（和 Polaris 一样用 launchd）。只监听 127.0.0.1:8100，日志在 data/logs/
# 改了代码以后再跑一次这个脚本（会重新打包页面、重启服务）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LABEL=local.ledger
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

cd "$ROOT"
uv sync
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
    <string>ledger.server:app</string>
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

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "装好了：http://127.0.0.1:8100（卸掉用 scripts/uninstall-launchd.sh）"
