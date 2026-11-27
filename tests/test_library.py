import os
import sqlite3
import subprocess
import sys

import pytest
from conftest import add_track, make_db

from forro_beats.mixxx import library
from forro_beats.mixxx.library import (MixxxCheckError, backup, default_db_path, mixxx_running,
                                       reanalyze_enabled, restore)


def touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")
    return path


def test_default_db_path_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_db_path() is None
    db = touch(tmp_path / "Mixxx" / "mixxxdb.sqlite")
    assert default_db_path() == db


def test_default_db_path_macos_prefers_sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOME", str(tmp_path))
    plain = touch(tmp_path / "Library" / "Application Support" / "Mixxx" / "mixxxdb.sqlite")
    assert default_db_path() == plain
    sandboxed = touch(tmp_path / "Library" / "Containers" / "org.mixxx.mixxx" / "Data" / "Library"
                      / "Application Support" / "Mixxx" / "mixxxdb.sqlite")
    assert default_db_path() == sandboxed


def test_default_db_path_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    db = touch(tmp_path / ".mixxx" / "mixxxdb.sqlite")
    assert default_db_path() == db


def fake_run(stdout="", returncode=0, exc=None):
    def run(command, **kwargs):
        if exc:
            raise exc
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr="")
    return run


@pytest.mark.parametrize("stdout, expected", [
    ('"mixxx.exe","4242","Console","1","312.448 K"\r\n', ["mixxx.exe (pid 4242)"]),
    ('"MIXXX.EXE","7","Console","1","1 K"\r\n', ["MIXXX.EXE (pid 7)"]),
    ("INFORMACIÓN: no hay tareas ejecutándose que coincidan con los criterios especificados.\r\n", []),
    ("INFORMATION: Es werden keine Aufgaben mit den angegebenen Kriterien ausgeführt.\r\n", []),
    ("", []),
])
def test_mixxx_running_windows(monkeypatch, tmp_path, stdout, expected):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(library.subprocess, "run", fake_run(stdout))
    assert mixxx_running(tmp_path / "mixxxdb.sqlite") == expected


def test_mixxx_running_windows_without_tasklist_refuses(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(library.subprocess, "run", fake_run(exc=FileNotFoundError("tasklist")))
    with pytest.raises(MixxxCheckError, match="tasklist"):
        mixxx_running(tmp_path / "mixxxdb.sqlite")
    monkeypatch.setattr(library.subprocess, "run", fake_run(returncode=1))
    with pytest.raises(MixxxCheckError):
        mixxx_running(tmp_path / "mixxxdb.sqlite")


def test_mixxx_running_macos(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(library.subprocess, "run", fake_run("", returncode=1))
    assert mixxx_running(tmp_path / "db") == []
    monkeypatch.setattr(library.subprocess, "run", fake_run("812\n"))
    assert mixxx_running(tmp_path / "db") == ["mixxx (pid 812)"]
    monkeypatch.setattr(library.subprocess, "run", fake_run(returncode=3))
    with pytest.raises(MixxxCheckError):
        mixxx_running(tmp_path / "db")


def test_mixxx_running_linux_sees_open_library(tmp_path):
    db_path = tmp_path / "mixxxdb.sqlite"
    db = make_db(db_path)
    try:
        assert any(f"pid {os.getpid()}" in u for u in mixxx_running(db_path))
    finally:
        db.close()
    assert mixxx_running(db_path) == []


@pytest.mark.parametrize("text, expected", [
    ("[BPM]\nReanalyzeWhenSettingsChange 1\n", True),
    ("[Library]\nFoo 1\n\n[BPM]\nBPMDetectionEnabled 1\n  ReanalyzeWhenSettingsChange 0\n", False),
    ("[BPM]\nBPMDetectionEnabled 1\n", False),
    ("[Other]\nReanalyzeWhenSettingsChange 1\n", False),
    ("[BPM]\nReanalyzeWhenSettingsChange\tyes\n", False),
])
def test_reanalyze_enabled(tmp_path, text, expected):
    db = tmp_path / "mixxxdb.sqlite"
    assert reanalyze_enabled(db) is None
    (tmp_path / "mixxx.cfg").write_text(text, encoding="utf-8")
    assert reanalyze_enabled(db) is expected


def test_restore_round_trip_keeps_library_writable(tmp_path):
    db_path = tmp_path / "Música" / "mixxxdb.sqlite"
    db_path.parent.mkdir()
    db = make_db(db_path)
    track = add_track(db, tmp_path / "a.mp3", bpm=100.0, beats=b"old")
    db.close()
    saved = backup(db_path, tmp_path / "backups")
    assert not os.access(saved, os.W_OK)
    db = sqlite3.connect(db_path)
    db.execute("UPDATE library SET beats = ? WHERE id = ?", (b"new", track))
    db.commit()
    db.close()
    restore(saved, db_path)
    db = sqlite3.connect(db_path)
    assert db.execute("SELECT beats FROM library WHERE id = ?", (track,)).fetchone()[0] == b"old"
    db.close()
    assert os.access(db_path, os.W_OK)


def test_restore_refuses_while_mixxx_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "mixxx_running", lambda db: ["mixxx (pid 1)"])
    with pytest.raises(MixxxCheckError, match="running"):
        restore(tmp_path / "backup.sqlite", tmp_path / "mixxxdb.sqlite")


def test_default_db_path_linux_flatpak(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    flatpak = touch(tmp_path / ".var" / "app" / "org.mixxx.Mixxx" / ".mixxx" / "mixxxdb.sqlite")
    assert default_db_path() == flatpak
    native = touch(tmp_path / ".mixxx" / "mixxxdb.sqlite")
    assert default_db_path() == native


def test_backups_in_the_same_second_get_their_own_files(tmp_path):
    db_path = tmp_path / "mixxxdb.sqlite"
    make_db(db_path).close()
    first, second = backup(db_path, tmp_path / "b"), backup(db_path, tmp_path / "b")
    assert first != second and first.is_file() and second.is_file()
