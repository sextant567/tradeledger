#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
host=${TRADELEDGER_DEPLOY_HOST:-root@192.168.2.1}
archive=$(mktemp)
stage=$(mktemp -d)
trap 'rm -f "$archive"; rm -r "$stage"' EXIT

tag=$(git rev-parse --short=12 HEAD)
case ${1:-} in
    '')
        git archive -o "$archive" HEAD -- Dockerfile .dockerignore compose.yaml pyproject.toml uv.lock \
            frontend tradeledger scripts/deploy-server.sh
        ;;
    --bootstrap)
        git archive -o "$archive" HEAD -- pyproject.toml uv.lock frontend tradeledger
        tar -xf "$archive" -C "$stage"
        mkdir "$stage/scripts"
        cp Dockerfile .dockerignore compose.yaml "$stage/"
        cp tradeledger/server.py "$stage/tradeledger/"
        cp scripts/deploy-server.sh "$stage/scripts/"
        COPYFILE_DISABLE=1 tar --format=ustar -cf "$archive" -C "$stage" .
        tag="bootstrap-$(git hash-object "$archive" | cut -c1-12)"
        ;;
    *) printf '用法: %s [--bootstrap]\n' "$0" >&2; exit 2 ;;
esac

set -- -o StrictHostKeyChecking=yes
if [ -n "${TRADELEDGER_KNOWN_HOSTS:-}" ]; then
    set -- "$@" -o "UserKnownHostsFile=$TRADELEDGER_KNOWN_HOSTS"
fi
ssh "$@" "$host" "set -eu
    umask 077
    mkdir -p /opt/tradeledger
    stage=\$(mktemp -d /opt/tradeledger/source.XXXXXXXX)
    trap 'rm -r \"\$stage\"' EXIT
    tar -xf - -C \"\$stage\"
    sh \"\$stage/scripts/deploy-server.sh\" \"\$stage\" '$tag'" < "$archive"
