"""Online SQLite and SQLCipher snapshots for the backup cog."""

import asyncio
import logging
import re
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

from .db_connect import connect_database


# Existing snapshots have second precision. New ones include microseconds.
_SNAPSHOT = re.compile(r"database_[0-9]{8}_[0-9]{6}(?:_[0-9]{6})?\.db")


def _rotate_snapshots(latest: Path, source: Path, limit: int) -> None:
    older = [
        path for path in latest.parent.iterdir()
        if path != latest and _SNAPSHOT.fullmatch(path.name)
        and not path.is_symlink() and path.is_file() and not path.samefile(source)
    ]
    older.sort(key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True)
    for path in older[limit - 1:]:
        path.unlink()
        logging.info("Removed old database backup %s", path)


async def _write_snapshot(source: Path, snapshot: Path) -> None:
    # aiosqlite runs backup() on the source worker. Open it last so that on
    # cancellation it drains before the target connection is closed.
    cancelled = threading.Event()
    deadline = time.monotonic() + 300

    def progress(status, remaining, total):
        if cancelled.is_set() or time.monotonic() > deadline:
            raise TimeoutError("Database backup interrupted or timed out")

    async with connect_database(snapshot) as target:
        async with connect_database(source.as_uri() + "?mode=ro", uri=True) as db:
            try:
                await db.backup(target, pages=256, progress=progress, sleep=0.1)
            finally:
                cancelled.set()
        # Publish one self-contained file, including when the source uses WAL.
        if await target.execute_fetchall("PRAGMA journal_mode=DELETE") != [("delete",)]:
            raise RuntimeError("Backup requires a standalone database file")

    async with connect_database(snapshot.as_uri() + "?mode=ro", uri=True) as restored:
        if await restored.execute_fetchall("PRAGMA integrity_check") != [("ok",)]:
            raise RuntimeError("Backup integrity check failed")


async def create_database_backup(source: Path, folder: Path, limit: int) -> Path:
    """Validate a private snapshot before atomically publishing and rotating it."""
    if limit < 1:
        raise ValueError("Backup retention must be positive")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".backup-") as workdir:
        snapshot = Path(workdir) / "snapshot.db"
        snapshot.touch(mode=0o600)
        await _write_snapshot(source.resolve(), snapshot)
        latest = folder / f"database_{datetime.now():%Y%m%d_%H%M%S_%f}.db"
        if latest.exists() or latest.is_symlink():
            raise FileExistsError(latest)
        snapshot.replace(latest)

    try:
        await asyncio.to_thread(_rotate_snapshots, latest, source, limit)
    except OSError:
        # The snapshot is already valid. Retry retention with the next backup.
        logging.exception("Could not rotate database backups in %s", folder)
    return latest
