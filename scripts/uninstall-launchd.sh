#!/bin/zsh
# 卸掉开机自启；库和代码不动
set -euo pipefail
LABEL=local.tradeledger
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
echo "卸掉了"
