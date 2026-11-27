#!/bin/zsh
# 备份真库：真库在 r76s 的 Docker 里（11-27 从 Mac 搬过去的，compose.yaml），在那台机器的库容器里 pg_dump，
# 导到这台电脑上的目录。自定义格式，只导 tradeledger 这个库，服务开着也能跑。
# 用法：scripts/backup.sh <目录>（换服务器用 TRADELEDGER_DEPLOY_HOST，和 deploy.sh 一样）
# 恢复：先建一个新库，再 pg_restore --no-owner --role=tradeledger -d 新库 文件；在新库里看对了再换过去
set -euo pipefail
[ $# -eq 1 ] || { echo "用法：scripts/backup.sh <目录>" >&2; exit 1; }
host=${TRADELEDGER_DEPLOY_HOST:-root@192.168.2.1}
mkdir -p "$1"
OUT="$1/tradeledger-$(date +%Y%m%d-%H%M%S).dump"
umask 077
ssh -o StrictHostKeyChecking=yes "$host" \
  'cd /opt/tradeledger && docker compose -p tradeledger -f compose.yaml exec -T -u postgres db pg_dump -Fc -U postgres tradeledger' \
  > "$OUT.part"
mv "$OUT.part" "$OUT"
echo "备份好了：$OUT"
