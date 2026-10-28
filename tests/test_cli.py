import hashlib
import os
import sqlite3

import pytest
from conftest import add_track, make_db, mp3_bytes, steady_beats

from forro_beats import cli
from forro_beats.beatfile import write_beats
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
    assert OLD_BLOB.hex() in (tmp / "plan-applied.csv").read_text(encoding="utf-8-sig")
    assert "forro-beats mixxx-restore" in out and str(saved) in out

    assert cli.main(["mixxx-restore", str(saved), "--db", str(db_path)]) == 0
    assert blob(db_path, track) == OLD_BLOB
    assert os.access(db_path, os.W_OK)


@pytest.mark.parametrize("check", [lambda db: ["mixxx.exe (pid 9)"],
                                   lambda db: (_ for _ in ()).throw(MixxxCheckError("no tasklist"))])
def test_apply_refuses_while_mixxx_runs_or_cannot_be_checked(setup, monkeypatch, capsys, check):
    tmp, db_path, beats_dir, _ = setup
    monkeypatch.setattr(cli, "mixxx_running", check)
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
