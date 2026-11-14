#!/bin/zsh
# 备份真库（docs/postgres.md 第 7 节）：pg_dump 的自定义格式，只导 tradeledger 这个库，服务开着也能跑。
# 用法：scripts/backup.sh <目录>
# 恢复：先建一个新库，再 pg_restore -d 新库 文件；在新库里看对了再换过去
set -euo pipefail
[ $# -eq 1 ] || { echo "用法：scripts/backup.sh <目录>" >&2; exit 1; }
PG_BIN="${TRADELEDGER_PG_BIN:-/Applications/Postgres.app/Contents/Versions/18/bin}"
mkdir -p "$1"
OUT="$1/tradeledger-$(date +%Y%m%d-%H%M%S).dump"
"$PG_BIN/pg_dump" -Fc -f "$OUT" -d "${TRADELEDGER_DB:-dbname=tradeledger user=tradeledger}"
echo "备份好了：$OUT"
