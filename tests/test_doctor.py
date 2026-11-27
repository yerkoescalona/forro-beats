import json
import sqlite3
import subprocess
import sys

import pytest
from conftest import make_db, write_schema_settings

from forro_beats import cli, doctor
from forro_beats.config import Config
from forro_beats.mixxx import events, library

VERIFIED = [{"kind": "path", "path": "/usr/bin/mixxx", "version": "2.5.0", "error": None}]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(doctor, "mixxx_installs", lambda: [dict(i) for i in VERIFIED])
    return tmp_path


@pytest.fixture
def db_path(home):
    path = home / "lib" / "mixxxdb.sqlite"
    path.parent.mkdir()
    make_db(path).close()
    return path


def test_report_keys_on_a_healthy_library(db_path):
    db = sqlite3.connect(db_path)
    db.executescript("CREATE TABLE forro_track_features (track_id INTEGER PRIMARY KEY);"
                     "INSERT INTO library (mixxx_deleted) VALUES (0), (0), (1);")
    db.close()
    report = doctor.diagnose(db_path)
    assert {"package_version", "os", "python", "sqlite", "config", "mixxx_installs", "verified_builds",
            "default_target", "databases", "problems", "exit_code"} <= set(report)
    (db,) = report["databases"]
    assert db["default"] and db["writable"] and db["schema_version"] == 39 and db["tracks"] == 2
    assert db["journal_mode"] == "delete" and db["forro_track_features"] and db["forro_triggers"] == []
    assert db["triggers"]["version"] is None and not db["triggers"]["broken"]
    assert db["open_by"] == []
    assert report["mixxx_installs"][0]["verified"] is True
    assert report["exit_code"] == 0, report["problems"]
    json.dumps(report)


def test_open_library_is_a_warning_unknown_schema_blocks(db_path, monkeypatch):
    monkeypatch.setattr(library, "mixxx_running", lambda path: ["mixxx (pid 7)"])
    report = doctor.diagnose(db_path)
    assert report["exit_code"] == 1 and report["databases"][0]["open_by"] == ["mixxx (pid 7)"]
    monkeypatch.undo()
    db = sqlite3.connect(db_path)
    write_schema_settings(db, 43)
    db.close()
    assert doctor.diagnose(db_path)["exit_code"] == 2
    assert doctor.diagnose(db_path, allow_schemas=[43])["exit_code"] == 0
    assert doctor.diagnose(db_path, Config(allow_schemas=(43,)))["exit_code"] == 0


def test_missing_default_blocks_and_other_libraries_only_warn(home, db_path):
    report = doctor.diagnose(home / "nowhere.sqlite", Config(targets={"other": db_path}))
    assert report["exit_code"] == 2
    db = sqlite3.connect(db_path)
    write_schema_settings(db, 43)
    db.close()
    report = doctor.diagnose("other", Config(targets={"other": db_path}))
    assert report["exit_code"] == 2 and report["databases"][0]["name"] == "other"
    flatpak = home / "home" / ".var" / "app" / "org.mixxx.Mixxx" / ".mixxx" / "mixxxdb.sqlite"
    flatpak.parent.mkdir(parents=True)
    make_db(flatpak).close()
    report = doctor.diagnose(None, Config(targets={"other": db_path}))
    assert report["default_target"] == str(flatpak)
    assert report["exit_code"] == 1 and len(report["databases"]) == 2


def test_unverified_or_missing_mixxx_is_a_warning(db_path, monkeypatch):
    monkeypatch.setattr(doctor, "mixxx_installs", lambda: [{"kind": "path", "path": "/opt/mixxx",
                                                            "version": "2.6.0-alpha", "error": None}])
    assert doctor.diagnose(db_path)["exit_code"] == 1
    assert doctor.diagnose(db_path, Config(verified_builds=("2.6.0-alpha",)))["exit_code"] == 0
    monkeypatch.setattr(doctor, "mixxx_installs", lambda: [])
    assert doctor.diagnose(db_path)["exit_code"] == 1


def test_mixxx_version_is_read_from_its_output(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/mixxx" if name == "mixxx" else None)
    monkeypatch.setattr(doctor.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="Using preferences ScaleFactor 1\n\nMixxx 2.5.0\n", stderr=""))
    assert doctor.mixxx_installs() == [{"kind": "path", "path": "/usr/bin/mixxx", "version": "2.5.0",
                                        "error": None}]


def test_cli_doctor_exit_codes_and_json(db_path, home, capsys):
    out = home / "report" / "doctor.json"
    assert cli.main(["doctor", "--db", str(db_path), "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert str(db_path) in text and "schema 39" in text and "writable: yes" in text
    assert json.loads(out.read_text(encoding="utf-8"))["databases"][0]["path"] == str(db_path)
    assert cli.main(["doctor", "--db", str(home / "missing.sqlite")]) == 2
    assert "BLOCKED" in capsys.readouterr().out


def test_cli_doctor_reports_a_broken_config(db_path, tmp_path, monkeypatch, capsys):
    bad = tmp_path / "bad.toml"
    bad.write_text("[mixxx\n", encoding="utf-8")
    monkeypatch.setenv("FORRO_CONFIG", str(bad))
    assert cli.main(["doctor", "--db", str(db_path)]) == 2
    assert "bad.toml" in capsys.readouterr().out


def test_installed_triggers_warn_and_broken_ones_block(db_path, capsys):
    db = sqlite3.connect(db_path)
    events.install_triggers(db)
    db.close()
    report = doctor.diagnose(db_path)
    (info,) = report["databases"]
    assert info["triggers"]["current"] and info["triggers"]["version"] == events.TRIGGERS_VERSION
    assert report["exit_code"] == 1
    assert any("mixxx-triggers remove" in p["message"] and "before upgrading Mixxx" in p["message"]
               for p in report["problems"] if p["level"] == "warning")
    assert "forro triggers: version 1, 5 triggers, current, 0 events" in doctor.format_report(report)

    db = sqlite3.connect(db_path)
    db.execute("DROP TABLE forro_events")
    db.close()
    report = doctor.diagnose(db_path)
    assert report["exit_code"] == 2 and report["databases"][0]["triggers"]["broken"]
    assert "BROKEN" in doctor.format_report(report)


def test_configured_binaries_are_reported(db_path, home, monkeypatch):
    extra = home / "opt" / "mixxx"
    extra.parent.mkdir()
    extra.write_text("", encoding="utf-8")
    monkeypatch.setattr(doctor, "_version_of", lambda path: ("2.6.0-beta", None))
    report = doctor.diagnose(db_path, Config(mixxx_binaries=(extra, home / "gone" / "mixxx")))
    by_path = {i["path"]: i for i in report["mixxx_installs"]}
    assert by_path[str(extra)]["kind"] == "config" and by_path[str(extra)]["version"] == "2.6.0-beta"
    assert by_path[str(extra)]["verified"] is False
    assert by_path[str(home / "gone" / "mixxx")]["error"] == "not found"
    assert report["exit_code"] == 1
    report = doctor.diagnose(db_path, Config(mixxx_binaries=(extra,), verified_builds=("2.6.0-beta",)))
    assert report["exit_code"] == 0
