"""Небольшие служебные операции: ежедневная резервная копия и ротация."""

import os
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path


def _prune(directory: Path, stem: str, suffix: str, keep: int):
    if keep <= 0:
        return
    candidates = [
        path
        for path in directory.iterdir()
        if path.is_file()
        and path.name.startswith(stem + "-")
        and path.suffix == suffix
    ]
    candidates.sort(key=lambda path: path.name)
    for old in candidates[:-keep]:
        old.unlink()


def backup_sqlite(db_path, backup_dir=None, keep=14, now=None):
    """Создаёт не более одной согласованной копии SQLite в календарный день."""
    source = Path(db_path)
    if not source.is_file():
        return None
    backup_dir = (
        Path(backup_dir) if backup_dir is not None else source.parent / "backups"
    )
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y-%m-%d")
    suffix = source.suffix or ".db"
    target = backup_dir / f"{source.stem}-{stamp}{suffix}"
    if target.exists():
        return target
    temp = target.with_name(target.name + ".tmp")
    if temp.exists():
        temp.unlink()
    src_conn = sqlite3.connect(str(source))
    dst_conn = sqlite3.connect(str(temp))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    os.replace(temp, target)
    _prune(backup_dir, source.stem, suffix, keep)
    return target


def backup_file(path, backup_dir=None, keep=14, now=None):
    """Ежедневная атомарная копия небольшого файла (например, состояния)."""
    source = Path(path)
    if not source.is_file():
        return None
    backup_dir = (
        Path(backup_dir) if backup_dir is not None else source.parent / "backups"
    )
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now()).strftime("%Y-%m-%d")
    suffix = source.suffix or ".bak"
    target = backup_dir / f"{source.stem}-{stamp}{suffix}"
    if target.exists():
        return target
    temp = target.with_name(target.name + ".tmp")
    shutil.copy2(source, temp)
    os.replace(temp, target)
    _prune(backup_dir, source.stem, suffix, keep)
    return target
