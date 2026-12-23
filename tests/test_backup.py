import sqlite3
from contextlib import closing

import pytest

from app import backup


@pytest.fixture
def db_file(tmp_path, monkeypatch):
    path = tmp_path / "db.sqlite3"
    with closing(sqlite3.connect(path)) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("CREATE TABLE t (x)")
        con.execute("INSERT INTO t VALUES (42)")
        con.commit()
    monkeypatch.setattr(backup.settings, "database_url", f"sqlite+aiosqlite:///{path}")
    return path


def test_backup_is_a_readable_copy(db_file):
    target = backup.daily_backup()
    assert sqlite3.connect(target).execute("SELECT x FROM t").fetchone() == (42,)
    assert target.parent == db_file.parent / "backups"


def test_only_one_backup_per_day(db_file):
    target = backup.daily_backup()
    before = target.stat().st_mtime_ns
    assert backup.daily_backup() == target
    assert target.stat().st_mtime_ns == before


def test_old_backups_are_removed(db_file, monkeypatch):
    monkeypatch.setattr(backup.settings, "backup_keep", 3)
    folder = db_file.parent / "backups"
    folder.mkdir()
    for day in range(1, 6):
        (folder / f"{backup.PREFIX}2020-01-0{day}.sqlite3").touch()
    (folder / "mia.sqlite3").touch()
    target = backup.daily_backup()
    assert sorted(p.name for p in folder.iterdir()) == [
        "mia.sqlite3", f"{backup.PREFIX}2020-01-04.sqlite3", f"{backup.PREFIX}2020-01-05.sqlite3", target.name,
    ]


def test_failed_backup_keeps_the_good_ones(db_file, monkeypatch):
    monkeypatch.setattr(backup.settings, "backup_keep", 1)
    folder = db_file.parent / "backups"
    folder.mkdir()
    good = folder / f"{backup.PREFIX}2020-01-01.sqlite3"
    good.touch()
    db_file.write_bytes(b"esto no es una base de datos" * 100)
    with pytest.raises(Exception):
        backup.daily_backup()
    assert list(folder.iterdir()) == [good]


def test_disabled(db_file, monkeypatch):
    monkeypatch.setattr(backup.settings, "backup_keep", 0)
    assert backup.daily_backup() is None
