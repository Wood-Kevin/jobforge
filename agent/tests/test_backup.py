import sqlite3

import pytest

from jobforge_agent.db import backup
from jobforge_agent.db.connect import open_connection


def test_daily_backup_once_per_day_and_keeps_seven(db, paths):
    made = [backup.daily_backup(paths.db, paths.backups, today=f"202610{d:02d}") for d in range(1, 11)]
    assert all(made)
    assert backup.daily_backup(paths.db, paths.backups, today="20261010") is None
    kept = sorted(p.name for p in paths.backups.glob("daily-*.db"))
    assert kept == [f"daily-202610{d:02d}.db" for d in range(4, 11)]
    assert all(backup.integrity(p) == "ok" for p in paths.backups.glob("daily-*.db"))


def test_restore_round_trip(db, paths):
    db.execute("UPDATE settings SET value = '1' WHERE key = 'discovery_paused'")
    saved = backup.backup_to(paths.db, paths.backups / "manual.db")
    db.execute("UPDATE settings SET value = '0' WHERE key = 'discovery_paused'")
    db.close()
    backup.restore(paths.db, saved)
    conn = open_connection(paths.db, "readonly", readonly=True)
    assert conn.execute("SELECT value FROM settings WHERE key = 'discovery_paused'").fetchone()[0] == "1"


def test_restore_refuses_a_corrupt_source(db, paths, tmp_path):
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"SQLite format 3\x00" + b"\x00" * 4000)
    with pytest.raises(Exception):
        backup.restore(paths.db, bad)
    assert db.execute("SELECT count(*) FROM settings").fetchone()[0] >= 1  # live DB untouched


def test_restore_keeps_the_current_database_and_refuses_a_newer_source(db, paths):
    db.execute("UPDATE settings SET value = '1' WHERE key = 'discovery_paused'")
    saved = backup.backup_to(paths.db, paths.backups / "pre-migrate-v7-x.db")
    db.execute("UPDATE settings SET value = '0' WHERE key = 'discovery_paused'")  # recorded "after the upgrade"
    version = db.execute("PRAGMA user_version").fetchone()[0]
    db.close()
    with pytest.raises(backup.SourceNewer):
        backup.restore(paths.db, saved, paths.backups, max_version=version - 1)
    assert not list(paths.backups.glob("before-restore-*"))  # refused before anything changed
    kept = backup.restore(paths.db, saved, paths.backups, max_version=version)
    assert kept.name.startswith(f"before-restore-v{version}-") and backup.integrity(kept) == "ok"
    old = sqlite3.connect(kept)
    assert old.execute("SELECT value FROM settings WHERE key = 'discovery_paused'").fetchone()[0] == "0"  # newer data kept
    old.close()
    conn = open_connection(paths.db, "readonly", readonly=True)
    assert conn.execute("SELECT value FROM settings WHERE key = 'discovery_paused'").fetchone()[0] == "1"


def test_backup_leaves_no_side_files(db, paths):
    dest = backup.backup_to(paths.db, paths.backups / "daily-x.db")
    assert backup.integrity(dest) == "ok" and backup.schema_version(dest) >= 1
    assert sorted(p.name for p in paths.backups.iterdir()) == ["daily-x.db"]


def test_the_nightly_backup_runs_off_the_event_loop(paths, monkeypatch):
    # Copying and integrity-checking the whole database held the loop 4-5 s a night (loopwatch, 2026-11-07),
    # and the loop answers the window's health check.
    import asyncio
    import threading

    from jobforge_agent.agent import AgentRuntime
    runtime = AgentRuntime(paths)
    runtime.start()
    threads = []

    def recording(*a, **kw):
        threads.append(threading.get_ident())
        runtime.stop_event.set()
        return None
    monkeypatch.setattr(backup, "daily_backup", recording)

    async def go():
        runtime.stop_event = asyncio.Event()
        await asyncio.wait_for(runtime.maintenance(), timeout=10)
        return threading.get_ident()
    try:
        loop_thread = asyncio.run(go())
    finally:
        runtime.finish()
    assert len(threads) == 1 and threads[0] != loop_thread and runtime.last_maintenance_error is None
