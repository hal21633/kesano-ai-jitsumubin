"""バックアップと復旧。SQLite のオンラインバックアップ → gzip、14世代保持。"""
from __future__ import annotations

import gzip
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path

from .db import JST


def backup(db_path: Path, out_dir: Path, keep: int = 14) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(JST).strftime("%Y%m%d-%H%M%S")
    tmp = out_dir / f"db-{stamp}.sqlite"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(tmp))
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    gz = tmp.with_suffix(".sqlite.gz")
    with tmp.open("rb") as f, gzip.open(gz, "wb") as g:
        shutil.copyfileobj(f, g)
    tmp.unlink()
    olds = sorted(out_dir.glob("db-*.sqlite.gz"))
    for old in olds[:-keep]:
        old.unlink()
    return gz


def verify(gz: Path) -> bool:
    tmp = gz.with_suffix("")  # .sqlite
    with gzip.open(gz, "rb") as g, tmp.open("wb") as f:
        shutil.copyfileobj(g, f)
    try:
        con = sqlite3.connect(str(tmp))
        ok = con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        con.close()
        return ok
    finally:
        tmp.unlink(missing_ok=True)


def restore(gz: Path, db_path: Path) -> Path:
    """現在のDBを .before-restore として退避してから復元する。"""
    if not verify(gz):
        raise RuntimeError("バックアップが破損しています")
    if db_path.exists():
        shutil.copy2(db_path, db_path.with_suffix(".before-restore.sqlite"))
    for suffix in ("-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    with gzip.open(gz, "rb") as g, db_path.open("wb") as f:
        shutil.copyfileobj(g, f)
    return db_path


def latest(out_dir: Path) -> Path | None:
    files = sorted(out_dir.glob("db-*.sqlite.gz"))
    return files[-1] if files else None
