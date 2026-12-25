import sqlite3
from datetime import date
from pathlib import Path

from lazy_traveler.ops.backup import backup


def test_backup_copies_and_keeps_the_newest(db_path: Path, tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    for d in range(1, 10):
        out = backup(db_path, folder, keep=7, today=date(2027, 1, d))
    assert sorted(p.name for p in folder.iterdir())[0] == "lazy_traveler-2027-01-03.sqlite"
    assert len(list(folder.iterdir())) == 7
    con = sqlite3.connect(out)
    assert con.execute("SELECT count(*) FROM city").fetchone()[0] > 0
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
