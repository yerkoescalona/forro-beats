import hashlib
import os
import sqlite3

import pytest
from conftest import add_track, make_db, mp3_bytes, steady_beats

from forro_beats import cli
from forro_beats.beatfile import write_beats
from forro_beats.mixxx import events, library
from forro_beats.mixxx.library import MixxxCheckError
from forro_beats.mixxx.proto import BEAT_GRID, encode_beat_grid

NAME = "Forró de Pé-de-Serra – São João"
OLD_BLOB = encode_beat_grid(99.0, 0)


@pytest.fixture
def setup(tmp_path):
    music = tmp_path / "Music"
    music.mkdir()
    (music / f"{NAME}.mp3").write_bytes(mp3_bytes())
    (music / "Locked.mp3").write_bytes(mp3_bytes())
    db_path = tmp_path / "Mixxx" / "mixxxdb.sqlite"
    db_path.parent.mkdir()
    db = make_db(db_path)
    track = add_track(db, music / f"{NAME}.mp3", bpm=99.0, version=BEAT_GRID, sub_version="mixxx",
                      beats=OLD_BLOB)
    add_track(db, music / "Locked.mp3", lock=1)
    db.close()
    beats_dir = tmp_path / "beats"
    for stem in (NAME, "Locked"):
        b = steady_beats()
        write_beats(beats_dir / f"{stem}.beats", b.times, b.numbers)
    return tmp_path, db_path, beats_dir, track


def blob(db_path, track):
    db = sqlite3.connect(db_path)
    try:
        return db.execute("SELECT beats FROM library WHERE id = ?", (track,)).fetchone()[0]
    finally:
        db.close()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_dry_run_plans_and_leaves_library_alone(setup, capsys):
    tmp, db_path, beats_dir, _ = setup
    before = digest(db_path)
    assert cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir),
                     "--plan", str(tmp / "plan.csv")]) == 0
    out = capsys.readouterr().out
    assert "dry run: nothing written" in out and "1  write" in out and "1  skip: BPM locked" in out
    assert NAME in (tmp / "plan.csv").read_text(encoding="utf-8-sig")
    assert digest(db_path) == before
    assert not (db_path.parent / "forro-beats-backups").exists()


def test_apply_backs_up_logs_and_restore_undoes_it(setup, capsys):
    tmp, db_path, beats_dir, track = setup
    assert cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--apply",
                     "--plan", str(tmp / "plan.csv")]) == 0
    out = capsys.readouterr().out
    assert blob(db_path, track) != OLD_BLOB
    (saved,) = (db_path.parent / "forro-beats-backups").iterdir()
    assert not os.access(saved, os.W_OK)
    (log,) = tmp.glob("*-apply.jsonl")
    assert OLD_BLOB.hex() in log.read_text(encoding="utf-8")
    assert "wrote 1 grids, skipped 0" in out and str(log) in out
    assert "forro-beats mixxx-undo" in out and "forro-beats mixxx-restore" in out and str(saved) in out

    assert cli.main(["mixxx-restore", str(saved), "--db", str(db_path)]) == 0
    assert blob(db_path, track) == OLD_BLOB
    assert os.access(db_path, os.W_OK)


@pytest.mark.parametrize("check", [lambda db: ["mixxx.exe (pid 9)"],
                                   lambda db: (_ for _ in ()).throw(MixxxCheckError("no tasklist"))])
def test_apply_refuses_while_mixxx_runs_or_cannot_be_checked(setup, monkeypatch, capsys, check):
    tmp, db_path, beats_dir, _ = setup
    monkeypatch.setattr(library, "mixxx_running", check)
    before = digest(db_path)
    assert cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--apply",
                     "--plan", str(tmp / "plan.csv")]) == 2
    assert "refusing to write" in capsys.readouterr().err
    assert digest(db_path) == before
    assert not (db_path.parent / "forro-beats-backups").exists()


def test_reanalyze_warning(setup, capsys):
    tmp, db_path, beats_dir, _ = setup
    (db_path.parent / "mixxx.cfg").write_text("[BPM]\nReanalyzeWhenSettingsChange 1\n", encoding="utf-8")
    cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--plan", str(tmp / "p.csv")])
    assert "--lock" in capsys.readouterr().err
    cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--plan", str(tmp / "p.csv"),
              "--lock"])
    assert "--lock" not in capsys.readouterr().err


def test_no_library_found_lists_paths(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(cli.sys, "platform", "linux")
    assert cli.main(["mixxx"]) == 2
    assert str(tmp_path / ".mixxx" / "mixxxdb.sqlite") in capsys.readouterr().err


def test_apply_refuses_unknown_schema_unless_allowed(setup, capsys):
    tmp, db_path, beats_dir, track = setup
    db = sqlite3.connect(db_path)
    db.execute("UPDATE settings SET value = '43' WHERE name = 'mixxx.schema.version'")
    db.commit()
    db.close()
    args = ["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--apply", "--plan", str(tmp / "p.csv")]
    assert cli.main(args) == 2
    assert "schema version 43" in capsys.readouterr().err
    assert blob(db_path, track) == OLD_BLOB
    assert cli.main(args + ["--allow-schema", "43"]) == 0
    assert blob(db_path, track) != OLD_BLOB


def test_restore_refuses_while_mixxx_runs(setup, monkeypatch, capsys):
    tmp, db_path, _, _ = setup
    saved = library.backup(db_path, tmp / "b")
    monkeypatch.setattr(library, "mixxx_running", lambda db: ["mixxx (pid 3)"])
    assert cli.main(["mixxx-restore", str(saved), "--db", str(db_path)]) == 2
    assert "refusing to restore" in capsys.readouterr().err


def test_apply_on_real_mixxx_schema(mixxx_db, tmp_path, capsys):
    music = tmp_path / "Music"
    music.mkdir()
    (music / f"{NAME}.mp3").write_bytes(mp3_bytes())
    db = sqlite3.connect(mixxx_db)
    track = add_track(db, music / f"{NAME}.mp3", bpm=99.0, version=BEAT_GRID, sub_version="mixxx", beats=OLD_BLOB)
    db.close()
    b = steady_beats()
    write_beats(tmp_path / "beats" / f"{NAME}.beats", b.times, b.numbers)
    assert cli.main(["mixxx", "--db", str(mixxx_db), "--beats-dir", str(tmp_path / "beats"), "--apply",
                     "--plan", str(tmp_path / "plan.csv")]) == 0
    assert blob(mixxx_db, track) != OLD_BLOB


def test_beats_without_beat_this_names_the_extra(tmp_path, monkeypatch, capsys):
    import sys

    import numpy as np
    import soundfile as sf

    monkeypatch.setitem(sys.modules, "beat_this.inference", None)
    audio = tmp_path / "a.wav"
    sf.write(audio, np.zeros((22050, 2)), 22050)
    assert cli.main(["beats", str(audio), "-o", str(tmp_path), "--cache", str(tmp_path / "cache")]) == 2
    assert "forro-beats[inference]" in capsys.readouterr().err


def test_apply_then_undo_from_its_log(setup, capsys):
    tmp, db_path, beats_dir, track = setup
    assert cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--apply",
                     "--plan", str(tmp / "plan.csv")]) == 0
    (log,) = tmp.glob("*-apply.jsonl")
    capsys.readouterr()
    assert cli.main(["mixxx-undo", str(log), "--db", str(db_path)]) == 0
    assert "reverted 1 rows, skipped 0" in capsys.readouterr().out
    assert blob(db_path, track) == OLD_BLOB
    assert len(list(tmp.glob("*-undo.jsonl"))) == 1
    assert cli.main(["mixxx-undo", str(log), "--db", str(db_path)]) == 0  # nothing left to revert
    out = capsys.readouterr().out
    assert "reverted 0 rows, skipped 1" in out and "skip: " in out


def test_apply_skips_a_track_changed_since_planning(setup, monkeypatch, capsys):
    tmp, db_path, beats_dir, track = setup
    real = cli.gateway.apply

    def edit_then_apply(path, changeset, **kw):
        db = sqlite3.connect(path)
        db.execute("UPDATE library SET beats = x'01' WHERE id = ?", (track,))
        db.commit()
        db.close()
        return real(path, changeset, **kw)

    monkeypatch.setattr(cli.gateway, "apply", edit_then_apply)
    assert cli.main(["mixxx", "--db", str(db_path), "--beats-dir", str(beats_dir), "--apply",
                     "--plan", str(tmp / "plan.csv")]) == 0
    out = capsys.readouterr().out
    assert "wrote 0 grids, skipped 1" in out and "skip: beats is" in out
    assert blob(db_path, track) == b"\x01"


def test_triggers_install_status_remove(setup, capsys):
    tmp, db_path, _, _ = setup
    assert cli.main(["mixxx-triggers", "status", "--db", str(db_path)]) == 0
    assert "forro triggers: none" in capsys.readouterr().out
    assert cli.main(["mixxx-triggers", "install", "--db", str(db_path)]) == 0
    out = capsys.readouterr().out
    assert "triggers installed" in out and "backup:" in out
    assert cli.main(["mixxx-triggers", "install", "--db", str(db_path)]) == 0
    out = capsys.readouterr().out
    assert "already installed" in out and "backup:" not in out
    assert cli.main(["mixxx-triggers", "status", "--db", str(db_path)]) == 0
    assert "current" in capsys.readouterr().out
    assert cli.main(["mixxx-triggers", "remove", "--db", str(db_path), "--drop-tables"]) == 0
    assert "removed 5 triggers" in capsys.readouterr().out
    conn = library.connect_read_only(db_path)
    try:
        status = events.trigger_status(conn)
    finally:
        conn.close()
    assert status["triggers"] == [] and not status["events_table"]
    assert len(list((db_path.parent / "forro-beats-backups").iterdir())) == 2


def test_triggers_install_refused_while_mixxx_runs(setup, monkeypatch, capsys):
    tmp, db_path, _, _ = setup
    monkeypatch.setattr(library, "mixxx_running", lambda db: ["mixxx (pid 3)"])
    assert cli.main(["mixxx-triggers", "install", "--db", str(db_path)]) == 2
    assert "refusing to install triggers" in capsys.readouterr().err
    assert not (db_path.parent / "forro-beats-backups").exists()


def test_target_names_a_configured_library(setup, monkeypatch, capsys):
    tmp, db_path, beats_dir, _ = setup
    config = tmp / "config.toml"
    config.write_text(f"[mixxx.targets]\ncopy = '{db_path.as_posix()}'\n", encoding="utf-8")
    monkeypatch.setenv("FORRO_CONFIG", str(config))
    assert cli.main(["mixxx", "--target", "copy", "--beats-dir", str(beats_dir),
                     "--plan", str(tmp / "plan.csv")]) == 0
    assert str(db_path) in capsys.readouterr().out
    assert cli.main(["mixxx-triggers", "status", "--target", "nope"]) == 2
    assert "no target 'nope'" in capsys.readouterr().err
