#!/bin/sh
# 备份 r76s 上的真库（方案第 13 节）：ssh 过去，在库的容器里跑 pg_dump（自定义格式，只导 tradeledger 这个库），存到本机给的目录。
# 服务开着也能跑，拿到的是同一时刻完整的一份。连哪台和 deploy.sh 一样：TRADELEDGER_DEPLOY_HOST，没写是 root@192.168.2.1。
# 用法：scripts/backup.sh <目录>
# 恢复：在 r76s 上先建一个新库，再把文件喂给库的容器里的 pg_restore（docker compose … exec -T db pg_restore -U postgres -d 新库 < 文件）；
# 在新库里看对了再换过去
set -eu
[ $# -eq 1 ] || { echo "用法：scripts/backup.sh <目录>" >&2; exit 1; }
host=${TRADELEDGER_DEPLOY_HOST:-root@192.168.2.1}
umask 077  # 里面是真实的数：新建的目录、备份文件只有自己能读
mkdir -p "$1"
out="$1/tradeledger-$(date +%Y%m%d-%H%M%S).dump"
part="$out.part"
trap 'rm -f "$part"' EXIT

set -- -o StrictHostKeyChecking=yes
if [ -n "${TRADELEDGER_KNOWN_HOSTS:-}" ]; then
    set -- "$@" -o "UserKnownHostsFile=$TRADELEDGER_KNOWN_HOSTS"
fi
# 没跑完的写在 .part 里，跑完、不是空的才改成 .dump
ssh "$@" "$host" 'cd /opt/tradeledger &&
    docker compose -p tradeledger -f compose.yaml exec -T -u postgres db pg_dump -Fc -U tradeledger -d tradeledger' > "$part"
[ -s "$part" ] || { echo "备份是空的，没存" >&2; exit 1; }
mv "$part" "$out"
echo "备份好了：$out"
