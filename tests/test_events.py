import sqlite3

import pytest
from conftest import add_track

from forro_beats.mixxx import events, gateway
from forro_beats.mixxx.gateway import Change, Changeset

OLD, NEW = b"\x00old", b"\x00new"


@pytest.fixture
def lib(mixxx_db, tmp_path):
    """A real-schema library with one track and the triggers installed."""
    db = sqlite3.connect(mixxx_db)
    track = add_track(db, tmp_path / "a.mp3", bpm=100.0, version="BeatGrid-2.0", sub_version="mixxx", beats=OLD)
    assert events.install_triggers(db) is True
    db.commit()
    yield mixxx_db, db, track
    db.close()


def kinds(db, since=0):
    return [(e["kind"], e["track_id"], e["detail"]) for e in events.read_events(db, since)]


def update_track_unchanged(db, track):
    """What TrackDAO::updateTrack does on every save: rewrite every column but location."""
    columns = [r[0] for r in db.execute("SELECT name FROM pragma_table_info('library')")
               if r[0] not in ("id", "location")]
    db.execute(f"UPDATE library SET {', '.join(f'{c} = {c}' for c in columns)} WHERE id = ?", (track,))
    db.commit()


def test_install_is_idempotent_and_versioned(lib):
    _, db, _ = lib
    status = events.trigger_status(db)
    assert status["current"] and status["version"] == events.TRIGGERS_VERSION
    assert set(status["triggers"]) == set(events.TRIGGERS) and status["events"] == 0
    assert events.install_triggers(db) is False
    db.execute("UPDATE forro_meta SET value = '0' WHERE key = 'triggers_version'")
    db.execute("DROP TRIGGER forro_track_moved")
    db.commit()
    assert not events.trigger_status(db)["current"]
    assert events.install_triggers(db) is True
    assert events.trigger_status(db)["current"]


def test_unchanged_rewrite_logs_nothing_a_changed_grid_logs_one_event(lib):
    _, db, track = lib
    update_track_unchanged(db, track)
    assert kinds(db) == []
    db.execute("UPDATE library SET beats = ? WHERE id = ?", (NEW, track))
    db.commit()
    update_track_unchanged(db, track)
    assert kinds(db) == [("grid", track, "mixxx")]
    db.execute("UPDATE library SET beats_sub_version = 'mixxx-2' WHERE id = ?", (track,))
    db.commit()
    assert kinds(db)[-1] == ("grid", track, "mixxx-2")


def test_added_hidden_unhidden_moved_removed(lib, tmp_path):
    _, db, track = lib
    other = add_track(db, tmp_path / "b.flac")
    location = db.execute("SELECT location FROM library WHERE id = ?", (other,)).fetchone()[0]
    db.execute("UPDATE library SET mixxx_deleted = 1 WHERE id = ?", (other,))
    db.execute("UPDATE library SET mixxx_deleted = 1 WHERE id = ?", (other,))  # unchanged: nothing
    db.execute("UPDATE library SET mixxx_deleted = 0 WHERE id = ?", (other,))
    db.execute("UPDATE track_locations SET location = location WHERE id = ?", (location,))
    db.execute("UPDATE track_locations SET location = '/music/new/b.flac' WHERE id = ?", (location,))
    db.execute("DELETE FROM library WHERE id = ?", (other,))
    db.commit()
    assert kinds(db) == [("added", other, None), ("hidden", other, None), ("unhidden", other, None),
                         ("moved", other, "/music/new/b.flac"), ("removed", other, None)]
    assert {e["location_id"] for e in events.read_events(db)} == {location}
    first = events.read_events(db)[0]
    assert first["time"].endswith("Z") and "T" in first["time"]
    assert kinds(db, since=events.read_events(db)[-2]["id"]) == [("removed", other, None)]


def test_apply_and_undo_leave_no_events_but_keep_earlier_ones(lib, tmp_path):
    path, db, track = lib
    db.execute("UPDATE library SET beats = ? WHERE id = ?", (NEW, track))  # a change made in Mixxx
    db.commit()
    db.close()
    dirs = {"backup_dir": tmp_path / "backups", "log_dir": tmp_path / "logs"}
    changes = [Change("library", "id", track, "beats", NEW, b"\x00ours"),
               Change("library", "id", track, "beats_sub_version", "mixxx", "beat_this=x"),
               Change("library", "id", track, "bpm", 100.0, 107.0)]
    applied = gateway.apply(path, Changeset("grid", changes), **dirs)
    assert len(applied.written) == 3
    gateway.undo(path, applied.log, **dirs)
    db = sqlite3.connect(path)
    try:
        assert kinds(db) == [("grid", track, "mixxx")]
        assert db.execute("SELECT beats, bpm FROM library WHERE id = ?", (track,)).fetchone() == (NEW, 100.0)
    finally:
        db.close()


def test_drop_column_fails_with_triggers_and_works_after_remove(lib):
    _, db, _ = lib
    with pytest.raises(sqlite3.OperationalError):
        db.execute("ALTER TABLE library DROP COLUMN beats_sub_version")
    assert sorted(events.remove_triggers(db)) == sorted(events.TRIGGERS)
    db.commit()
    db.execute("ALTER TABLE library DROP COLUMN beats_sub_version")
    status = events.trigger_status(db)
    assert status["triggers"] == [] and status["events_table"] and status["version"] is None


def test_remove_can_drop_the_tables(lib):
    _, db, _ = lib
    events.remove_triggers(db, drop_tables=True)
    db.commit()
    assert events.trigger_status(db) == {"version": None, "triggers": [], "events_table": False, "events": None,
                                         "broken": False, "current": False}
    assert events.read_events(db) == [] and events.max_event_id(db) is None


def test_broken_state_is_detected(lib):
    _, db, track = lib
    db.execute("DROP TABLE forro_events")
    db.commit()
    assert events.trigger_status(db)["broken"]
    with pytest.raises(sqlite3.OperationalError, match="forro_events"):
        db.execute("UPDATE library SET beats = ? WHERE id = ?", (NEW, track))
    db.rollback()
    events.remove_triggers(db)
    db.commit()
    db.execute("UPDATE library SET beats = ? WHERE id = ?", (NEW, track))


def test_guarded_install_backs_up_and_skips_when_current(mixxx_db, tmp_path):
    saved, changed = gateway.install_triggers(mixxx_db, backup_dir=tmp_path / "b")
    assert changed and saved.parent == tmp_path / "b"
    assert gateway.install_triggers(mixxx_db, backup_dir=tmp_path / "b") == (None, False)
    saved, dropped = gateway.remove_triggers(mixxx_db, backup_dir=tmp_path / "b")
    assert len(dropped) == len(events.TRIGGERS) and len(list((tmp_path / "b").iterdir())) == 2
