import csv
import json
import os
import sqlite3
import sys

import pytest
from conftest import add_track, write_schema_settings

from forro_beats.mixxx import library
from forro_beats.mixxx.gateway import (Change, Changeset, GuardError, apply, check_writable, missing_columns,
                                       preview_rows, read_log, schema_version, undo, write_preview)
from forro_beats.mixxx.library import MixxxCheckError, connect_read_only, read_hotcues, read_tracks

OLD_A, NEW_A = b"\x00old-a\xff", b"\x00new-a\xfe"
OLD_B, NEW_B = b"\x00old-b", b"\x00new-b"


def populate(db_path, tmp_path):
    db = sqlite3.connect(db_path)
    a = add_track(db, tmp_path / "Forró – São João.mp3", bpm=100.0, version="BeatGrid-2.0", beats=OLD_A)
    b = add_track(db, tmp_path / "b.flac", bpm=90.0, version="BeatMap-1.0", beats=OLD_B)
    db.close()
    return a, b


def execute(db_path, sql, params=()):
    db = sqlite3.connect(db_path)
    try:
        rows = db.execute(sql, params).fetchall()
        db.commit()
        return rows
    finally:
        db.close()


def dirs(tmp_path):
    return {"backup_dir": tmp_path / "backups", "log_dir": tmp_path / "logs"}


def test_real_schema_has_every_required_column(mixxx_db):
    conn = connect_read_only(mixxx_db)
    try:
        assert schema_version(conn) == 39
        assert missing_columns(conn) == []
    finally:
        conn.close()


def test_read_tracks_and_hotcues_on_real_schema(mixxx_db, tmp_path):
    a, b = populate(mixxx_db, tmp_path)
    execute(mixxx_db, "INSERT INTO cues (track_id, type, position, length, hotcue) VALUES (?, 1, 4410, 0, 0)",
            (a,))
    conn = connect_read_only(mixxx_db)
    try:
        rows = read_tracks(conn)
        cues = read_hotcues(conn)
    finally:
        conn.close()
    assert {r.id for r in rows.values()} == {a, b}
    assert rows[tmp_path / "Forró – São João.mp3"].beats == OLD_A
    assert cues == {a: [2205.0]}


def test_check_writable_passes_on_real_schema(mixxx_db):
    check_writable(mixxx_db)


def test_unknown_schema_is_refused_unless_allowed(mixxx_db):
    db = sqlite3.connect(mixxx_db)
    write_schema_settings(db, 43)
    db.close()
    with pytest.raises(GuardError, match="schema version 43"):
        check_writable(mixxx_db)
    check_writable(mixxx_db, allow_schemas={43})


def test_missing_schema_version_is_refused(mixxx_db):
    execute(mixxx_db, "DELETE FROM settings WHERE name = 'mixxx.schema.version'")
    with pytest.raises(GuardError, match="schema version unknown"):
        check_writable(mixxx_db)


@pytest.mark.parametrize("sql, missing", [
    ("ALTER TABLE library DROP COLUMN beats_sub_version", "library.beats_sub_version"),
    ("DROP TABLE cues", "cues.track_id"),
])
def test_missing_required_column_is_refused(mixxx_db, sql, missing):
    execute(mixxx_db, sql)
    with pytest.raises(GuardError, match=missing):
        check_writable(mixxx_db)


def test_library_held_open_is_refused(mixxx_db, monkeypatch):
    monkeypatch.setattr(library, "mixxx_running", lambda path: ["mixxx (pid 42)"])
    with pytest.raises(GuardError, match="pid 42"):
        check_writable(mixxx_db)


def test_library_refused_when_open_check_fails(mixxx_db, monkeypatch):
    def fail(path):
        raise MixxxCheckError("no tasklist")
    monkeypatch.setattr(library, "mixxx_running", fail)
    with pytest.raises(GuardError, match="cannot tell"):
        check_writable(mixxx_db)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc")
def test_real_open_connection_is_refused(mixxx_db):
    conn = sqlite3.connect(mixxx_db)
    try:
        with pytest.raises(GuardError, match="open"):
            check_writable(mixxx_db)
    finally:
        conn.close()


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="permissions")
def test_read_only_file_is_refused(mixxx_db):
    mixxx_db.chmod(0o444)
    with pytest.raises(GuardError, match="not writable"):
        check_writable(mixxx_db)


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(GuardError, match="no database"):
        check_writable(tmp_path / "nothing.sqlite")


def test_apply_writes_skips_changed_rows_backs_up_and_logs(mixxx_db, tmp_path):
    a, b = populate(mixxx_db, tmp_path)
    changes = [Change("library", "id", a, "beats", OLD_A, NEW_A),
               Change("library", "id", b, "beats", OLD_B, NEW_B),
               Change("library", "id", a, "bpm", 100.0, 107.0)]
    execute(mixxx_db, "UPDATE library SET beats = ? WHERE id = ?", (b"edited in Mixxx", b))

    result = apply(mixxx_db, Changeset("grids", changes), **dirs(tmp_path))

    assert result.written == [changes[0], changes[2]]
    ((skipped, reason),) = result.skipped
    assert skipped == changes[1] and "expected" in reason
    assert execute(mixxx_db, "SELECT beats, bpm FROM library WHERE id = ?", (a,)) == [(NEW_A, 107.0)]
    assert execute(mixxx_db, "SELECT beats FROM library WHERE id = ?", (b,)) == [(b"edited in Mixxx",)]

    assert result.backup.parent == tmp_path / "backups" and not os.access(result.backup, os.W_OK)
    assert execute(result.backup, "SELECT beats FROM library WHERE id = ?", (a,)) == [(OLD_A,)]

    header, logged = read_log(result.log)
    assert header["description"] == "grids" and header["schema_version"] == 39
    assert {"db", "hostname", "platform", "package_version", "time", "backup"} <= set(header)
    assert logged == [changes[0], changes[2]]  # blobs round-trip through {"hex": ...}
    lines = result.log.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[1])["old"] == {"hex": OLD_A.hex()}
    assert not list((tmp_path / "logs").glob("*.part"))


def test_apply_only_updates_library_rows(mixxx_db, tmp_path):
    result = apply(mixxx_db, Changeset("x", [Change("library", "id", 999, "bpm", None, 120.0)]),
                   **dirs(tmp_path))
    assert result.written == [] and result.skipped[0][1] == "row not found"
    assert execute(mixxx_db, "SELECT COUNT(*) FROM library") == [(0,)]


@pytest.mark.parametrize("change", [
    Change("library; DROP TABLE library; --", "id", 1, "bpm", 1.0, 2.0),
    Change("library", "id", 1, "bpm = 0; --", 1.0, 2.0),
    Change("library", "id = id OR 1", 1, "bpm", 1.0, 2.0),
    Change("library", "id", 1, "id", 1, 2),
])
def test_apply_rejects_unknown_identifiers(mixxx_db, tmp_path, change):
    a, _ = populate(mixxx_db, tmp_path)
    with pytest.raises(GuardError):
        apply(mixxx_db, Changeset("bad", [Change("library", "id", a, "bpm", 100.0, 1.0), change]),
              **dirs(tmp_path))
    assert execute(mixxx_db, "SELECT bpm FROM library WHERE id = ?", (a,)) == [(100.0,)]
    assert not (tmp_path / "logs").exists() or not list((tmp_path / "logs").iterdir())


def test_apply_refused_by_guard_makes_no_backup(mixxx_db, tmp_path, monkeypatch):
    a, _ = populate(mixxx_db, tmp_path)
    monkeypatch.setattr(library, "mixxx_running", lambda path: ["mixxx (pid 1)"])
    with pytest.raises(GuardError):
        apply(mixxx_db, Changeset("x", [Change("library", "id", a, "bpm", 100.0, 1.0)]), **dirs(tmp_path))
    assert not (tmp_path / "backups").exists()


def test_undo_reverts_only_rows_still_at_new(mixxx_db, tmp_path):
    a, b = populate(mixxx_db, tmp_path)
    changes = [Change("library", "id", a, "beats", OLD_A, NEW_A), Change("library", "id", b, "beats", OLD_B, NEW_B)]
    applied = apply(mixxx_db, Changeset("grids", changes), **dirs(tmp_path))
    execute(mixxx_db, "UPDATE library SET beats = ? WHERE id = ?", (b"fixed by hand", b))

    result = undo(mixxx_db, applied.log, **dirs(tmp_path))

    assert [c.key for c in result.written] == [a]
    assert [c.key for c, _ in result.skipped] == [b]
    assert execute(mixxx_db, "SELECT id, beats FROM library ORDER BY id") == [(a, OLD_A), (b, b"fixed by hand")]
    assert result.backup != applied.backup and result.log != applied.log
    header, logged = read_log(result.log)
    assert header["operation"] == "undo" and logged == [Change("library", "id", a, "beats", NEW_A, OLD_A)]


def test_side_table_rows_are_inserted_and_undo_clears_them(mixxx_db, tmp_path):
    a, _ = populate(mixxx_db, tmp_path)
    execute(mixxx_db, "CREATE TABLE forro_track_features (track_id INTEGER PRIMARY KEY, rhythm TEXT, "
                      "tempo REAL DEFAULT 0)")
    changes = [Change("forro_track_features", "track_id", a, "rhythm", None, "baião"),
               Change("forro_track_features", "track_id", a, "tempo", None, 95.0)]
    result = apply(mixxx_db, Changeset("features", changes), **dirs(tmp_path))
    assert result.written == changes
    assert execute(mixxx_db, "SELECT track_id, rhythm, tempo FROM forro_track_features") == [(a, "baião", 95.0)]
    lines = [json.loads(x) for x in result.log.read_text(encoding="utf-8").splitlines()]
    assert [x["inserted"] for x in lines[1:]] == [True, False]

    undone = undo(mixxx_db, result.log, **dirs(tmp_path))
    assert len(undone.written) == 2
    assert execute(mixxx_db, "SELECT track_id, rhythm, tempo FROM forro_track_features") == [(a, None, None)]


def test_preview_rows_and_csv(tmp_path):
    cs = Changeset("p", [Change("library", "id", 3, "beats", OLD_A, NEW_A), Change("library", "id", 3, "bpm", 1.0, 2.0)])
    rows = preview_rows(cs)
    assert rows[0]["old"].startswith(f"<{len(OLD_A)} bytes sha1 ") and rows[1]["new"] == 2.0
    write_preview(cs, tmp_path / "preview.csv")
    with (tmp_path / "preview.csv").open(encoding="utf-8-sig") as f:
        assert [r["column"] for r in csv.DictReader(f)] == ["beats", "bpm"]


def test_a_row_is_written_whole_or_skipped_whole(mixxx_db, tmp_path):
    a, b = populate(mixxx_db, tmp_path)
    changes = [Change("library", "id", a, "beats", OLD_A, NEW_A),
               Change("library", "id", b, "beats", OLD_B, NEW_B),
               Change("library", "id", a, "bpm", 100.0, 107.0),
               Change("library", "id", b, "bpm", 90.0, 95.0)]
    execute(mixxx_db, "UPDATE library SET bpm = 91.0 WHERE id = ?", (b,))  # b's beats unchanged, bpm not

    result = apply(mixxx_db, Changeset("grids", changes), **dirs(tmp_path))

    assert result.written == [changes[0], changes[2]]
    assert [c for c, _ in result.skipped] == [changes[1], changes[3]]
    assert {reason for _, reason in result.skipped} == {"bpm is 91.0, expected 90.0"}
    assert execute(mixxx_db, "SELECT beats, bpm FROM library WHERE id = ?", (b,)) == [(OLD_B, 91.0)]


def test_two_changes_to_one_column_chain(mixxx_db, tmp_path):
    a, _ = populate(mixxx_db, tmp_path)
    changes = [Change("library", "id", a, "bpm", 100.0, 101.0), Change("library", "id", a, "bpm", 101.0, 102.0)]
    assert apply(mixxx_db, Changeset("x", changes), **dirs(tmp_path)).written == changes
    assert execute(mixxx_db, "SELECT bpm FROM library WHERE id = ?", (a,)) == [(102.0,)]
