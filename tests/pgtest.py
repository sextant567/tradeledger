"""测试用的临时 PostgreSQL（docs/postgres.md 第 5 节）：一次 pytest 起一个实例（Postgres.app 的 initdb，放在临时目录，
只听 127.0.0.1 一个空端口），先建一个升好级的模板库，每个测试要的库从模板复制、测完删。和 5432 上的真库没关系。"""
from __future__ import annotations

import hashlib
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

import psycopg

from tradeledger import db

PG_BIN = Path(os.environ.get("TRADELEDGER_PG_BIN") or "/Applications/Postgres.app/Contents/Versions/18/bin")
TEMPLATE = "tl_template"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Cluster:
    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="tradeledger-pg-"))
        self.port = _free_port()
        self.made: list[str] = []
        subprocess.run([PG_BIN / "initdb", "-D", self.dir / "data", "-U", "postgres", "--auth=trust", "--encoding=UTF8",
                        "--locale-provider=builtin", "--builtin-locale=C.UTF-8", "--no-sync"],
                       check=True, capture_output=True)
        options = (f"-c listen_addresses=127.0.0.1 -p {self.port} -c unix_socket_directories='' -c max_connections=300 "
                   "-c fsync=off -c synchronous_commit=off -c full_page_writes=off")
        subprocess.run([PG_BIN / "pg_ctl", "-D", self.dir / "data", "-l", self.dir / "log", "-o", options, "-w", "start"],
                       check=True, capture_output=True)
        with self._admin() as c:
            c.execute(f"CREATE DATABASE {TEMPLATE}")
        db.connect(self.dsn(TEMPLATE)).close()  # 升好级，之后复制出来的都是升好级的

    def dsn(self, name: str) -> str:
        return f"host=127.0.0.1 port={self.port} user=postgres dbname={name}"

    def _admin(self) -> psycopg.Connection:
        return psycopg.connect(self.dsn("postgres"), autocommit=True)

    def database(self, key) -> str:
        """key（一般是 tmp_path / "t.db"）对应的库的连接串：同一个 key 是同一个库，第一次要时从模板复制。"""
        name = "t_" + hashlib.sha1(str(key).encode()).hexdigest()[:24]
        if name not in self.made:
            with self._admin() as c:
                c.execute(f"CREATE DATABASE {name} TEMPLATE {TEMPLATE} STRATEGY FILE_COPY")
            self.made.append(name)
        return self.dsn(name)

    def drop_made(self) -> None:
        if not self.made:
            return
        with self._admin() as c:
            for name in self.made:
                c.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        self.made.clear()

    def stop(self) -> None:
        subprocess.run([PG_BIN / "pg_ctl", "-D", self.dir / "data", "-m", "immediate", "-w", "stop"], capture_output=True)
        shutil.rmtree(self.dir, ignore_errors=True)


CLUSTER: Cluster | None = None


def testdb(key) -> str:
    """测试里原来写 tmp_path / "t.db" 的地方：换成这个库的连接串。"""
    assert CLUSTER is not None, "临时 PG 还没起（tests/conftest.py 的 pg_cluster）"
    return CLUSTER.database(key)


testdb.__test__ = False  # 名字是 test 开头，别让 pytest 当成测试
