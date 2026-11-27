import sqlite3

import pytest
from conftest import add_track, make_db, ogg_tagged

from forro_beats import cli
from forro_beats.mixxx import gateway, library
from forro_beats.mixxx.features import read_features, read_values

HEADER = " #,Song,Artist,Energy,Valence,Spotify Track Id,ISRC\n"
A, B, B_RELINKED, Q, Z = (c * 22 for c in "ABDQZ")


def features(db_path) -> dict[int, tuple]:
    db = sqlite3.connect(db_path)
    try:
        return {r[0]: r[1:] for r in db.execute("SELECT track_id, energy, valence, stem FROM forro_track_features")}
    finally:
        db.close()


def table_sql(db_path) -> str | None:
    db = sqlite3.connect(db_path)
    try:
        row = db.execute("SELECT sql FROM sqlite_master WHERE name = 'forro_track_features'").fetchone()
        return row[0] if row else None
    finally:
        db.close()


@pytest.fixture
def lib(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    a = ogg_tagged(music / "a.ogg", {"SPOTIFY_URI": f"spotify:track:{A}", "ISRC": "BR0000000001"})
    b = ogg_tagged(music / "b.ogg", {"SPOTIFY_URI": f"spotify:track:{B_RELINKED}", "ISRC": "br0000000002"})
    c = ogg_tagged(music / "c.ogg", {"TITLE": "no ids"})
    d = music / "d.stem.m4a"
    d.write_bytes(b"fake stem")
    db_path = tmp_path / "Mixxx" / "mixxxdb.sqlite"
    db_path.parent.mkdir()
    db = make_db(db_path)
    for location in (a, b, c, d):
        track = add_track(db, location)
        db.execute("UPDATE library SET artist = 'X', title = ? WHERE id = ?", (location.name, track))
    db.commit()
    db.close()
    one = tmp_path / "one.csv"
    one.write_text(HEADER + f"1,a,X,72,31,{A},BR0000000001\n2,b,Y,40,88,{B},BR0000000002\n"
                   f"3,gone,Z,50,50,{Z},BR0000000009\n4,blank,Z,,,{Q},\n", encoding="utf-8")
    two = tmp_path / "two.csv"
    two.write_text(HEADER + f"1,a,X,10,10,{A},BR0000000001\n", encoding="utf-8")
    return {"db": db_path, "one": one, "two": two, "music": music, "plan": tmp_path / "plans" / "features.csv"}


def run(lib, *args) -> int:
    return cli.main(["mixxx-features", *map(str, args), "--db", str(lib["db"]), "--plan", str(lib["plan"])])


def test_read_features_keeps_first_and_counts_conflicts(lib):
    by_id, by_isrc, conflicts = read_features([lib["one"], lib["two"]])
    assert by_id == {A: (72, 31), B: (40, 88), Z: (50, 50)}
    assert by_isrc["BR0000000002"] == (40, 88)
    assert conflicts == 1


def test_dry_run_writes_nothing(lib, capsys):
    assert run(lib, lib["one"]) == 0
    out = capsys.readouterr().out
    assert "CSV: 3 tracks with Energy/Valence" in out
    assert "matched: 2 library tracks (1 by Spotify ID, 1 by ISRC), 2 unmatched" in out
    assert "stem" not in out
    assert "2 of 4 rows would change forro_track_features (table does not exist yet)" in out
    assert "dry run" in out
    assert table_sql(lib["db"]) is None


def test_apply_creates_table_upserts_backs_up_and_undoes(lib, capsys):
    assert run(lib, lib["one"], "--apply") == 0
    # Unmatched tracks get no row; stem is computed by Mixxx and never written.
    assert features(lib["db"]) == {1: (72, 31, None), 2: (40, 88, None)}
    assert table_sql(lib["db"]) == ("CREATE TABLE forro_track_features (track_id INTEGER PRIMARY KEY, "
                                    "energy INTEGER, valence INTEGER, stem INTEGER)")
    backups = list((lib["db"].parent / "forro-beats-backups").glob("mixxxdb-*.sqlite"))
    assert len(backups) == 1 and table_sql(backups[0]) is None
    first_log = next(lib["plan"].parent.glob("*-apply.jsonl"))
    header, _ = gateway.read_log(first_log)
    assert header["created_tables"] == ["forro_track_features"]

    # A later run with fewer CSVs keeps the values it has nothing to say about.
    assert run(lib, lib["two"], "--apply") == 0
    assert features(lib["db"]) == {1: (10, 10, None), 2: (40, 88, None)}
    capsys.readouterr()
    assert run(lib, lib["two"]) == 0
    assert "0 of 4 rows would change" in capsys.readouterr().out

    # Undoing the first apply after the second: track 1 changed since, so it stays; track 2 goes NULL.
    assert cli.main(["mixxx-undo", str(first_log), "--db", str(lib["db"])]) == 0
    assert features(lib["db"]) == {1: (10, 10, None), 2: (None, None, None)}


def test_refuses_while_mixxx_runs(lib, monkeypatch):
    monkeypatch.setattr(library, "mixxx_running", lambda db: ["mixxx (pid 3)"])
    assert run(lib, lib["one"], "--apply") == 2
    assert table_sql(lib["db"]) is None
    assert not (lib["db"].parent / "forro-beats-backups").exists()


def values_csv(lib, tmp_path):
    music = lib["music"]
    out = tmp_path / "values.csv"
    out.write_text("path,energy,valence,source\n"
                   f"{(music / 'a.ogg').as_posix()},55,66,oof\n"
                   f"{(music / 'c.ogg').as_posix()},12.4,99.6,fit\n"
                   f"{(music / 'c.ogg').as_posix()},1,1,fit\n"
                   f"{(music / 'b.ogg').as_posix()},,70,fit\n"
                   f"{(music / 'gone.ogg').as_posix()},50,50,fit\n", encoding="utf-8")
    return out


def test_read_values_keeps_first_and_skips_incomplete(lib, tmp_path):
    by_path, conflicts = read_values(values_csv(lib, tmp_path))
    music = lib["music"]
    assert by_path == {(music / "a.ogg").as_posix(): (55, 66), (music / "c.ogg").as_posix(): (12, 100),
                       (music / "gone.ogg").as_posix(): (50, 50)}
    assert conflicts == 1


def test_values_replace_playlist_csvs_by_exact_path(lib, tmp_path, capsys):
    values = values_csv(lib, tmp_path)
    assert run(lib, "--values", values) == 0
    out = capsys.readouterr().out
    assert "values: 3 paths with Energy/Valence (1 repeated with other values; first kept)" in out
    assert "matched: 2 library tracks by path, 2 unmatched; 1 value paths not in the library" in out
    assert table_sql(lib["db"]) is None

    # Spotify values first, then --values overwrites the tracks it covers and keeps the rest.
    assert run(lib, lib["one"], "--apply") == 0
    assert run(lib, "--values", values, "--apply") == 0
    assert features(lib["db"]) == {1: (55, 66, None), 2: (40, 88, None), 3: (12, 100, None)}


def test_stem_values_of_older_runs_are_left_alone(lib):
    db = sqlite3.connect(lib["db"])
    db.execute(gateway.SIDE_TABLES["forro_track_features"])
    db.execute("INSERT INTO forro_track_features VALUES (1, 5, 5, 1), (3, NULL, NULL, 1)")
    db.commit()
    db.close()
    assert run(lib, lib["one"], "--apply") == 0
    assert features(lib["db"]) == {1: (72, 31, 1), 2: (40, 88, None), 3: (None, None, 1)}


def test_values_and_playlist_csvs_are_exclusive(lib, tmp_path):
    with pytest.raises(SystemExit):
        run(lib, lib["one"], "--values", values_csv(lib, tmp_path))
    with pytest.raises(SystemExit):
        run(lib)
