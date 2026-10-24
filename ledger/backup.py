"""「备份」按钮（方案第 13 节）：用 SQLite 自带的备份接口把库拷到移动硬盘上的文件夹，记上次备份的时间。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import db


class BackupError(Exception):
    pass


def backup(conn: sqlite3.Connection, folder: str | None = None) -> dict:
    folder = folder or db.setting(conn, "backup_dir")
    if not folder:
        raise BackupError("先填备份到哪个文件夹（移动硬盘上的，比如 /Volumes/硬盘名/ledger-backup）")
    target = Path(folder).expanduser()
    if not target.is_absolute():
        raise BackupError("备份文件夹要写完整的路径")
    if target.parts[:2] == ("/", "Volumes") and len(target.parts) > 2:
        volume = Path("/Volumes") / target.parts[2]
        if not volume.exists():
            raise BackupError(f"移动硬盘没插，找不到 {volume}")
    resolved = target.resolve()
    if resolved.is_relative_to(db.ROOT) and not resolved.is_relative_to(db.ROOT / "data"):
        raise BackupError("备份不能放在 ledger 文件夹里（会被 git 带上），放移动硬盘")
    if not target.parent.exists():
        raise BackupError(f"找不到 {target.parent}")
    target.mkdir(exist_ok=True)

    now = db.now_bj()
    dest = target / f"ledger-{now:%Y%m%d-%H%M}.db"
    if dest.exists():
        dest = target / f"ledger-{now:%Y%m%d-%H%M%S}.db"
    out = sqlite3.connect(dest)
    try:
        conn.backup(out)
    finally:
        out.close()
    db.set_setting(conn, "backup_dir", str(target))
    db.set_setting(conn, "last_backup_at", now.isoformat(timespec="seconds"))
    return {"path": str(dest), "at": now.isoformat(timespec="seconds")}
