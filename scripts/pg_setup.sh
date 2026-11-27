#!/bin/zsh
# 在本机 Postgres.app 开着的实例上建编的库用的角色（docs/postgres.md 第 2 节）。跑过的再跑不出错，不删任何东西。
#   tradeledger_demo  能登录、能建库：检查页面、比模型用的编的库（scripts/demo_data.py、scripts/chat_eval.py），连不了真库
# 真库在 r76s 上（compose.yaml），角色和库是 scripts/deploy-server.sh 第一次发布时建的，这里不建。
# 用 Postgres.app 默认的超级用户（和电脑用户同名）连；密码没有就生成一个，写进 ~/.pgpass（0600），连接串里不写密码。
# pg_hba.conf 要加的行最后打印出来，你自己加、自己重新载入；加了以后这个角色要密码，Postgres.app 不再弹框问
set -euo pipefail
PG_BIN="${TRADELEDGER_PG_BIN:-/Applications/Postgres.app/Contents/Versions/18/bin}"
PGPASS="$HOME/.pgpass"

password_for() {  # ~/.pgpass 里有的用它的，没有的生成一个写进去（只写这一行，不动别的）
  local role=$1 pw=""
  [ -f "$PGPASS" ] && pw=$(awk -F: -v r="$role" '$1 == "localhost" && $4 == r { print $5; exit }' "$PGPASS")
  if [ -z "$pw" ]; then
    pw=$(openssl rand -hex 24)  # 不用 tr … | head：pipefail 下 tr 被 SIGPIPE 打断算失败，脚本一声不吭就停了
    touch "$PGPASS"
    chmod 600 "$PGPASS"
    print -r -- "localhost:*:*:$role:$pw" >> "$PGPASS"
  fi
  print -r -- "$pw"
}

DEMO_PW=$(password_for tradeledger_demo)

# 密码从标准输入进 psql，不出现在命令行（ps 看得到命令行）
"$PG_BIN/psql" -X -q -v ON_ERROR_STOP=1 -d postgres <<SQL
SELECT 'CREATE ROLE tradeledger_demo' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'tradeledger_demo') \gexec
ALTER ROLE tradeledger_demo LOGIN NOSUPERUSER CREATEDB NOCREATEROLE PASSWORD '$DEMO_PW';
SQL

HBA=$("$PG_BIN/psql" -X -A -t -d postgres -c 'SHOW hba_file')
cat <<EOF
建好了：角色 tradeledger_demo；密码在 $PGPASS。

还差一步，你自己做：在 $HBA 里，默认那几行（trust）的前面加上这三行（以前加过、写着 tradeledger_demo 的不用再加），
local   all   tradeledger_demo                  scram-sha-256
host    all   tradeledger_demo   127.0.0.1/32   scram-sha-256
host    all   tradeledger_demo   ::1/128        scram-sha-256
然后重新载入：$PG_BIN/psql -X -d postgres -c 'SELECT pg_reload_conf()'
试一下（不该弹框）：$PG_BIN/psql -X -d postgres -U tradeledger_demo -c 'SELECT current_user'
EOF
