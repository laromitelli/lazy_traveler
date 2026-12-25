"""Nightly SQLite backup (INFRA, I4): a consistent copy with SQLite's backup API (safe while the app and a
refresh are using the database), one file per day, the newest `keep` kept."""

import sqlite3
from datetime import date
from pathlib import Path

PREFIX = "lazy_traveler-"


def backup(db_path: Path, folder: Path, keep: int = 7, today: date | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{PREFIX}{(today or date.today()).isoformat()}.sqlite"
    tmp = target.with_suffix(".tmp")
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")  # one self-contained file
        finally:
            dst.close()
    finally:
        src.close()
    tmp.replace(target)
    for old in sorted(folder.glob(f"{PREFIX}*.sqlite"))[:-keep]:
        old.unlink()
    return target
