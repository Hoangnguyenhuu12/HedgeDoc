"""
Backups of the data folder: documents, their index, accounts, settings and conversations.
Each one is a zip file in BACKUP_DIR. scripts/restore_backup.py brings one back.
"""

import logging
import os
import sqlite3
import tempfile
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("hedgedoc")

PATTERN = "hedgedoc-*.zip"
DAY = 86400
DATABASES = (".db", ".sqlite3")
SKIPPED = ("-wal", "-shm", "-journal", ".log")

last_error: Optional[str] = None


def existing(folder: Path) -> List[Path]:
    """Oldest first: the names carry the time."""
    return sorted(Path(folder).glob(PATTERN))


def latest(folder: Path) -> Optional[Dict[str, Any]]:
    found = existing(folder)
    if not found:
        return None
    info = found[-1].stat()
    return {"time": info.st_mtime, "size_mb": round(info.st_size / 1024 ** 2, 1), "count": len(found)}


def make(data: Path, folder: Path, keep: int = 7) -> Path:
    """The caller makes sure that no document is being added or removed meanwhile."""
    data, folder = Path(data).resolve(), Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    partial = folder / "unfinished.tmp"
    try:
        with tempfile.TemporaryDirectory(prefix="hedgedoc_backup_") as temp, \
                zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            for path in sorted(data.rglob("*")):
                if not path.is_file() or path.name.endswith(SKIPPED) or folder in path.parents:
                    continue
                name = path.relative_to(data).as_posix()
                if path.suffix in DATABASES:
                    # A database in use cannot simply be copied: its newest changes are in another file
                    copy = Path(temp) / "copy"
                    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(copy)) as target:
                        source.backup(target)
                    z.write(copy, name)
                    copy.unlink()
                else:
                    z.write(path, name)
        # Two in one second must not replace each other
        while (final := folder / f"hedgedoc-{time.strftime('%Y-%m-%d-%H%M%S')}.zip").exists():
            time.sleep(0.2)
        os.replace(partial, final)
    finally:
        partial.unlink(missing_ok=True)
    for old in existing(folder)[:-keep]:
        old.unlink()
    return final


def run(action: Callable[[], Path]) -> Path:
    """Makes a backup and remembers a failure, so that the owner gets to see it."""
    global last_error
    try:
        path = action()
        last_error = None
        return path
    except Exception as exc:
        logger.exception("Backup failed")
        last_error = str(exc)
        raise


def start_daily(action: Callable[[], Path], folder: Path) -> None:
    """One backup a day while the server runs; soon after the start if the last one is older than that."""
    def loop():
        time.sleep(120)
        while True:
            newest = latest(folder)
            if not newest or time.time() - newest["time"] > DAY:
                try:
                    run(action)
                except Exception:
                    pass  # noted by run(); tried again in an hour
            time.sleep(3600)

    threading.Thread(target=loop, daemon=True).start()
