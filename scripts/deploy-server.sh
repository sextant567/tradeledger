#!/bin/sh
set -eu
umask 077
source_dir=$1
tag=$2
cd /opt/tradeledger
exec 9>deploy.lock
flock -n 9 || { echo '已有一个发布正在运行' >&2; exit 1; }

candidate=$PWD/compose.next.yaml
current=$PWD/compose.yaml
export TRADELEDGER_IMAGE_TAG=$tag
compose() { docker compose -p tradeledger -f "$candidate" "$@"; }
trap 'rm -f "$candidate"' EXIT
cp "$source_dir/compose.yaml" "$candidate"
compose config -q

if ! docker image inspect "tradeledger:$tag" >/dev/null 2>&1; then
    echo "正在服务器上构建 tradeledger:$tag，日志在 $PWD/build.log"
    # 这台服务器有 Docker 27，但没有 Buildx 插件。
    if ! DOCKER_BUILDKIT=0 docker build --force-rm -t "tradeledger:$tag" "$source_dir" > build.log 2>&1; then
        tail -n 80 build.log >&2
        exit 1
    fi
fi

mkdir -p secrets
if [ ! -s secrets/pg_admin ]; then
    openssl rand -hex 32 > secrets/pg_admin.next
    mv secrets/pg_admin.next secrets/pg_admin
fi
if [ ! -s secrets/app_pgpass ]; then
    password=$(openssl rand -hex 32)
    printf 'db:5432:tradeledger:tradeledger:%s\n' "$password" > secrets/app_pgpass.next
    chown 10001:10001 secrets/app_pgpass.next
    mv secrets/app_pgpass.next secrets/app_pgpass
fi

if [ ! -f "$current" ]; then
    echo '正在启动 PostgreSQL 并初始化空库'
    compose up -d --wait --wait-timeout 120 db
    password=$(cut -d: -f5 secrets/app_pgpass)
    compose exec -T -u postgres db psql -Xq -v ON_ERROR_STOP=1 -U postgres -d postgres <<SQL
SELECT 'CREATE ROLE tradeledger' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tradeledger') \gexec
ALTER ROLE tradeledger LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD '$password';
SELECT 'CREATE DATABASE tradeledger OWNER tradeledger TEMPLATE template0 ENCODING ''UTF8'' LOCALE_PROVIDER builtin BUILTIN_LOCALE ''C.UTF-8'''
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'tradeledger') \gexec
REVOKE CONNECT, TEMPORARY ON DATABASE tradeledger FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE tradeledger TO tradeledger;
SQL
fi

previous=$(cat current-tag 2>/dev/null || true)
echo '正在启动 TradeLedger 并检查页面和数据库连接'
if compose up -d --no-deps --wait --wait-timeout 120 app &&
    curl -fsS --max-time 8 http://192.168.2.1:8100/ >/dev/null; then
    mv "$candidate" "$current"
    printf '%s\n' "$tag" > current-tag.next
    mv current-tag.next current-tag
else
    compose logs --tail 30 app >&2
    if [ -n "$previous" ]; then
        TRADELEDGER_IMAGE_TAG=$previous docker compose -p tradeledger -f "$current" up -d --no-deps --wait --wait-timeout 120 app
    fi
    exit 1
fi

if [ -n "$previous" ] && [ "$previous" != "$tag" ]; then
    printf '%s\n' "$previous" > previous-tag
fi
rollback=$(cat previous-tag 2>/dev/null || true)
for old in $(docker image ls tradeledger --format '{{.Tag}}'); do
    case $old in "$tag"|"$rollback"|'<none>') continue ;; esac
    docker image rm "tradeledger:$old" || true
done
docker image prune -f --filter label=org.tradeledger.build=true
echo "TradeLedger 已部署: $tag"
