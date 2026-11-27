import base64
import json
import sqlite3

import pytest
from conftest import add_track, make_db

from forro_beats import cli
from forro_beats.mixxx import grid_transfer, library
from forro_beats.mixxx.library import connect_read_only

OURS_SUB = "beat_this=forro-ft1|forro_beats=0.1.0.dev0"


def row(db_path, location):
    db = sqlite3.connect(db_path)
    try:
        return db.execute("SELECT l.bpm, l.bpm_lock, l.beats_version, l.beats_sub_version, l.beats FROM library l "
                          "JOIN track_locations tl ON l.location = tl.id WHERE tl.location = ?",
                          (location.as_posix(),)).fetchone()
    finally:
        db.close()


@pytest.fixture
def libs(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    files = {}
    for name in "abcdef":
        files[name] = music / f"{name}.ogg"
        files[name].write_bytes(b"x" * 100)
    src_path, dst_path = tmp_path / "src" / "mixxxdb.sqlite", tmp_path / "dst" / "mixxxdb.sqlite"
    src_path.parent.mkdir()
    dst_path.parent.mkdir()
    src, dst = make_db(src_path), make_db(dst_path)
    for name in "abcdf":
        add_track(src, files[name], 95.0, 1, "BeatMap-1.0", OURS_SUB, f"grid-{name}".encode())
    add_track(src, files["e"], 120.0, 0, "BeatGrid-2.0", "mixxx-own", b"mixxx")  # not ours: not exported
    add_track(dst, files["a"], 190.0, 0, "BeatGrid-2.0", "qm", b"other")          # replaced
    add_track(dst, files["b"], 100.0, 1, "BeatGrid-2.0", "qm", b"hand")           # locked by the user: kept
    add_track(dst, files["c"], sample_rate=48000)                                 # other sample rate: kept
    add_track(dst, files["d"], bpm=None)                                          # no grid yet: written
    src.close()
    dst.close()
    return tmp_path, src_path, dst_path, files


def test_export_only_ours(libs, capsys):
    tmp, src, _, files = libs
    out = tmp / "grids.json"
    assert cli.main(["mixxx-grid-export", str(out), "--db", str(src)]) == 0
    assert "exported 5 grids" in capsys.readouterr().out
    data = json.loads(out.read_text(encoding="utf-8"))
    assert sorted(g["location"] for g in data["grids"]) == sorted(files[n].as_posix() for n in "abcdf")
    assert all(g["size"] == 100 and g["bpm"] == 95.0 and g["bpm_lock"] == 1 for g in data["grids"])
    assert base64.b64decode(data["grids"][0]["beats"]).startswith(b"grid-")


def test_import_dry_run_then_apply_then_undo(libs, capsys):
    tmp, src, dst, files = libs
    out = tmp / "grids.json"
    plan = tmp / "plans" / "grids.csv"
    assert cli.main(["mixxx-grid-export", str(out), "--db", str(src)]) == 0

    before = dst.read_bytes()
    assert cli.main(["mixxx-grid-import", str(out), "--db", str(dst), "--plan", str(plan)]) == 0
    assert dst.read_bytes() == before
    text = capsys.readouterr().out
    assert "2  write" in text and "BPM locked here" in text and "different sample rate" in text
    assert "not in this library" in text

    assert cli.main(["mixxx-grid-import", str(out), "--db", str(dst), "--plan", str(plan), "--apply"]) == 0
    assert "wrote 2 grids, skipped 0" in capsys.readouterr().out
    assert row(dst, files["a"]) == (95.0, 1, "BeatMap-1.0", OURS_SUB, b"grid-a")
    assert row(dst, files["d"]) == (95.0, 1, "BeatMap-1.0", OURS_SUB, b"grid-d")
    assert row(dst, files["b"]) == (100.0, 1, "BeatGrid-2.0", "qm", b"hand")
    assert list((dst.parent / "forro-beats-backups").glob("mixxxdb-*.sqlite"))

    assert cli.main(["mixxx-grid-import", str(out), "--db", str(dst), "--plan", str(plan), "--apply"]) == 0
    text = capsys.readouterr().out
    assert "2  skip: already the same" in text and "nothing to write" in text

    log = next(plan.parent.glob("*-apply.jsonl"))
    assert cli.main(["mixxx-undo", str(log), "--db", str(dst)]) == 0
    assert row(dst, files["a"]) == (190.0, 0, "BeatGrid-2.0", "qm", b"other")
    assert row(dst, files["d"]) == (None, 0, None, None, None)


def test_old_export_files_still_import(libs, capsys):
    tmp, src, dst, files = libs
    data = {"source": "elsewhere", "exported": "2026-11-01T10:00:00",
            "grids": [{"location": files["a"].as_posix(), "size": 100, "samplerate": 44100, "bpm": 95.0,
                       "bpm_lock": 1, "beats_version": "BeatMap-1.0", "beats_sub_version": OURS_SUB,
                       "beats": base64.b64encode(b"grid-a").decode("ascii")}]}
    out = tmp / "old.json"
    out.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main(["mixxx-grid-import", str(out), "--db", str(dst), "--plan", str(tmp / "p.csv"), "--apply"]) == 0
    assert row(dst, files["a"]) == (95.0, 1, "BeatMap-1.0", OURS_SUB, b"grid-a")


def test_different_file_is_skipped(libs):
    tmp, src, dst, files = libs
    conn = connect_read_only(src)
    try:
        data = grid_transfer.export(grid_transfer.read_tracks(conn), src)
    finally:
        conn.close()
    files["a"].write_bytes(b"y" * 101)
    conn = connect_read_only(dst)
    try:
        rows = grid_transfer.read_tracks(conn)
    finally:
        conn.close()
    reasons = {g["location"]: reason for _, reason, g, _ in grid_transfer.plan(data["grids"], rows)}
    assert reasons[files["a"].as_posix()] == "different file (size differs)"


def test_refuses_while_mixxx_runs(libs, monkeypatch):
    tmp, src, dst, files = libs
    out = tmp / "grids.json"
    assert cli.main(["mixxx-grid-export", str(out), "--db", str(src)]) == 0
    monkeypatch.setattr(library, "mixxx_running", lambda db: ["mixxx (pid 3)"])
    before = dst.read_bytes()
    assert cli.main(["mixxx-grid-import", str(out), "--db", str(dst), "--plan", str(tmp / "p.csv"),
                     "--apply"]) == 2
    assert dst.read_bytes() == before
