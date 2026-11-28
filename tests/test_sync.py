import hashlib
import json
import sqlite3

import pytest
from conftest import add_track, make_db, ogg_tagged

from forro_beats import cli
from forro_beats.catalog import grids
from forro_beats.catalog.store import Catalog, Fact
from forro_beats.mixxx import sync
from forro_beats.mixxx.library import TrackRow
from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, encode_beat_grid, encode_beat_map
from forro_beats.mixxx.writer import GRID_COLUMNS

A, B, C, D = ("A" * 22, "B" * 22, "C" * 22, "D" * 22)
T = "2026-01-01T00:00:00+00:00"


def ours(blob: bytes) -> str:
    return f"beat_this=fake|forro_beats=0.1|sha={grids.blob_sha(blob)}"


def grid_value(frames, sample_rate=44100, lock=1, sub_version=None):
    blob = encode_beat_map(frames)
    return {"version": BEAT_MAP, "sample_rate": sample_rate, "lag_frames": 0, "bpm": 107.0, "bpm_lock": lock,
            "sub_version": sub_version or ours(blob), "frames": frames}


def make_library(path, music, rows):
    """rows: (file name, tags, add_track kwargs, comment)"""
    db = make_db(path)
    db.execute("ALTER TABLE library ADD COLUMN rating INTEGER DEFAULT 0")
    db.execute("ALTER TABLE library ADD COLUMN genre TEXT")
    ids = {}
    for name, tags, kwargs, comment in rows:
        location = music / name
        if name.endswith(".ogg"):
            ogg_tagged(location, tags)
        else:
            location.write_bytes(b"audio bytes of " + name.encode())
        ids[name] = add_track(db, location, **kwargs)
        db.execute("UPDATE library SET comment = ? WHERE id = ?", (comment, ids[name]))
    db.commit()
    db.close()
    return ids


def columns(db_path, track, names):
    db = sqlite3.connect(db_path)
    try:
        row = db.execute(f"SELECT {', '.join(names)} FROM library WHERE id = ?", (track,)).fetchone()
        return dict(zip(names, (bytes(v) if isinstance(v, bytes) else v for v in row)))
    finally:
        db.close()


def features(db_path):
    db = sqlite3.connect(db_path)
    try:
        return {r[0]: r[1:] for r in db.execute("SELECT track_id, energy, valence FROM forro_track_features")}
    finally:
        db.close()


@pytest.fixture
def setup(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    locked_blob = encode_beat_grid(120.0, 10)
    edited_blob = encode_beat_map([1, 2, 3])
    (tmp_path / "Mixxx").mkdir()
    ids = make_library(tmp_path / "Mixxx" / "mixxxdb.sqlite", music, [
        ("a.ogg", {"SPOTIFY_URI": f"spotify:track:{A}", "ISRC": "BR1"}, {}, "nice #bh"),
        ("b.ogg", {"SPOTIFY_URI": f"spotify:track:{B}", "ISRC": "BR2"}, {}, None),  # relinked: catalog has D
        ("c.ogg", {"SPOTIFY_URI": f"spotify:track:{C}"},
         {"lock": 1, "version": BEAT_GRID, "sub_version": "", "beats": locked_blob, "bpm": 120.0}, ""),
        ("e.ogg", {"SPOTIFY_URI": "spotify:track:" + "E" * 22},
         {"version": BEAT_MAP, "sub_version": "beat_this=fake|forro_beats=0.1|sha=000000000000",
          "beats": edited_blob, "bpm": 100.0}, ""),
        ("u.wav", {}, {}, ""),
    ])
    cat_path = tmp_path / "catalog.sqlite"
    with Catalog.open(cat_path, create=True) as cat:
        cat.add_track(f"spotify:{D}", D, "BR2")
        for key, field, value, kind, source in [
            (f"spotify:{A}", "energy", 60, "measured", "essentia"),
            (f"spotify:{A}", "valence", 70, "measured", "essentia"),
            (f"spotify:{A}", "playlist", "#vinil", "label", "exportify:#vinil"),
            (f"spotify:{A}", "playlist", "#bh", "label", "exportify:#bh"),
            (f"spotify:{A}", "grid", grid_value([100, 20000, 40000]), "measured", "mixxx-grid"),
            (f"spotify:{A}", "rating", 4, "label", "forro-dj"),
            (f"spotify:{A}", "rhythm", "xote", "guess", "guesser"),
            (f"spotify:{D}", "playlist", "#vinil", "label", "exportify:#vinil"),
            (f"spotify:{D}", "energy", 33, "measured", "essentia"),
            (f"spotify:{C}", "grid", grid_value([5, 50000]), "measured", "mixxx-grid"),
            ("spotify:" + "E" * 22, "grid", grid_value([7, 70000]), "measured", "mixxx-grid"),
            ("audio:file:" + hashlib.sha1(b"audio bytes of u.wav").hexdigest(), "rhythm", "baiao",
             "label", "by-ear"),
        ]:
            cat.add_fact(key, field, value, kind, source, created_at=T)
        cat.commit()
    return {"db": tmp_path / "Mixxx" / "mixxxdb.sqlite", "catalog": cat_path, "ids": ids, "music": music,
            "plan": tmp_path / "plans" / "sync.csv", "locked_blob": locked_blob, "edited_blob": edited_blob}


def run(setup, *extra):
    return cli.main(["sync", "--db", str(setup["db"]), "--catalog", str(setup["catalog"]),
                     "--plan", str(setup["plan"]), *extra])


def test_dry_run_reports_and_writes_nothing(setup, capsys):
    before = setup["db"].read_bytes()
    assert run(setup) == 0
    out = capsys.readouterr().out
    assert "5 tracks: 4 by Spotify ID, 0 by ISRC, 1 by audio digest" in out
    assert "playlist      2 with a value,     2 to change" in out
    assert "grid          3 with a value,     1 to change; 1 BPM locked here, not by forro-beats, " \
           "1 edited in Mixxx after forro-beats wrote it" in out
    assert "rating        1 with a value,     1 to change" in out
    assert "dry run" in out and setup["plan"].is_file()
    assert setup["db"].read_bytes() == before


def test_apply_writes_through_the_gateway_and_is_idempotent(setup, capsys):
    ids = setup["ids"]
    assert run(setup, "--apply") == 0
    assert columns(setup["db"], ids["a.ogg"], ["comment", "rating", "genre"]) == \
        {"comment": "nice #bh #vinil", "rating": 4, "genre": None}
    assert columns(setup["db"], ids["b.ogg"], ["comment"])["comment"] == "#vinil"  # by ISRC
    assert features(setup["db"]) == {ids["a.ogg"]: (60, 70), ids["b.ogg"]: (33, None)}
    a = columns(setup["db"], ids["a.ogg"], GRID_COLUMNS)
    blob = encode_beat_map([100, 20000, 40000])
    assert (a["beats"], a["beats_sub_version"], a["bpm_lock"], a["bpm"]) == (blob, ours(blob), 1, 107.0)
    assert columns(setup["db"], ids["c.ogg"], ["beats"])["beats"] == setup["locked_blob"]
    assert columns(setup["db"], ids["e.ogg"], ["beats"])["beats"] == setup["edited_blob"]
    capsys.readouterr()
    assert run(setup) == 0
    assert "0 changes in 0 rows" in capsys.readouterr().out


def test_include_locked_and_rating_kept(setup, capsys):
    db = sqlite3.connect(setup["db"])
    db.execute("UPDATE library SET rating = 2 WHERE id = ?", (setup["ids"]["a.ogg"],))
    db.commit()
    db.close()
    assert run(setup, "--include-locked", "--apply") == 0
    assert "1 rated in Mixxx" in capsys.readouterr().out
    assert columns(setup["db"], setup["ids"]["a.ogg"], ["rating"])["rating"] == 2
    assert columns(setup["db"], setup["ids"]["c.ogg"], ["beats"])["beats"] == encode_beat_map([5, 50000])


def test_rhythm_into_genre_marks_guesses(setup, capsys):
    assert run(setup, "--fields", "rhythm", "--apply") == 0
    out = capsys.readouterr().out
    assert "1 kind guess" in out and "1 kind label" in out
    assert columns(setup["db"], setup["ids"]["a.ogg"], ["genre", "comment"]) == \
        {"genre": "xote?", "comment": "nice #bh"}
    assert columns(setup["db"], setup["ids"]["u.wav"], ["genre"])["genre"] == "baiao"


def test_unmapped_field_and_config_fields(setup, tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit):
        run(setup, "--fields", "theme")
    assert "cannot sync theme" in capsys.readouterr().err
    config = tmp_path / "config.toml"
    config.write_text('[sync]\nfields = ["energy"]\n', encoding="utf-8")
    monkeypatch.setenv("FORRO_CONFIG", str(config))
    assert run(setup) == 0
    out = capsys.readouterr().out
    assert "fields: energy;" in out and "playlist" not in out


def test_other_machine_with_other_sample_rate_gets_converted_grid(tmp_path, capsys):
    music = tmp_path / "elsewhere"
    music.mkdir()
    db_path = tmp_path / "other.sqlite"
    ids = make_library(db_path, music, [("a.ogg", {"SPOTIFY_URI": f"spotify:track:{A}"}, {"sample_rate": 48000}, "")])
    cat_path = tmp_path / "catalog.sqlite"
    with Catalog.open(cat_path, create=True) as cat:
        cat.add_fact(f"spotify:{A}", "grid", grid_value([44100, 88200]), "measured", "mixxx-grid", created_at=T)
        cat.commit()
    assert cli.main(["sync", "--db", str(db_path), "--catalog", str(cat_path), "--plan",
                     str(tmp_path / "p.csv"), "--apply"]) == 0
    got = columns(db_path, ids["a.ogg"], GRID_COLUMNS)
    assert got["beats"] == encode_beat_map([48000, 96000])
    assert got["beats_sub_version"] == ours(got["beats"])


def test_quintile_cuts_and_stars_as_forro_dj():
    assert sync.quintile_cuts([]) == [0, 0, 0, 0]
    assert sync.quintile_cuts([7]) == [7, 7, 7, 7]
    assert sync.quintile_cuts([10, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]) == [2, 4, 6, 8]
    assert [sync.stars_for(n, [2, 4, 6, 8]) for n in range(1, 11)] == [1, 1, 2, 2, 3, 3, 4, 4, 5, 5]


def test_ratings_from_plays_reproduce_forro_dj_plan(tmp_path):
    # forro-dj's TestPlanejarAvaliacoes: tracks 1-10 with 1-10 plays get 2 per star; track 100 has no
    # plays; track 102 has 10 plays and rating 2, so it counts for the quintiles but keeps its rating.
    plays = {i: i for i in range(1, 11)} | {102: 10}
    ids = [*range(1, 11), 100, 102]
    tracks = [TrackRow(i, tmp_path / f"{i}.ogg", 44100, 200.0, 0.0, False, "", "", b"") for i in ids]
    stored = {i: {"comment": "", "rating": 2 if i == 102 else 0} for i in ids}
    library = sync.Library(tracks, stored, {})
    keys = {i: [f"spotify:{i}"] for i in ids}
    facts = {f"spotify:{i}": [Fact(f"spotify:{i}", "plays", n, "measured", "spotify-streaming-history", None, T)]
             for i, n in plays.items()}
    changeset, report = sync.plan(library, keys, facts, sync.Options(fields=("rating",)))
    got = {c.key: c.new for c in changeset.changes if c.column == "rating"}
    assert got == {1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 4, 9: 5, 10: 5}
    assert report.rating_cuts == (2, 4, 6, 8) and report.with_plays == 11
    assert report.fields["rating"] == {"with value": 11, "changed": 10, "from plays": 11, "rated in Mixxx": 1}


def test_rating_fact_wins_over_plays(setup, tmp_path, capsys):
    history = tmp_path / "history"
    history.mkdir()
    entries = [(A, 3), (B, 5), (C, 1)]
    (history / "Streaming_History_Audio_2025.json").write_text(json.dumps(
        [{"ms_played": 60000, "spotify_track_uri": f"spotify:track:{s}", "master_metadata_track_name": "t",
          "master_metadata_album_artist_name": "a"} for s, n in entries for _ in range(n)]), encoding="utf-8")
    assert cli.main(["catalog-import-plays", str(history), "--catalog", str(setup["catalog"])]) == 0
    assert run(setup, "--fields", "rating", "--apply") == 0
    out = capsys.readouterr().out
    assert "rating        3 with a value,     3 to change; 2 from plays" in out
    assert "by quintiles over 3 tracks with plays: 1*: 1-1, 4*: 2-3, 5*: more than 3" in out
    # Cut-offs 1, 1, 1, 3: B (5 plays) gets 5 stars, C (1 play) 1 star; A keeps its rating fact (4).
    got = {n: columns(setup["db"], setup["ids"][n], ["rating"])["rating"] for n in ("a.ogg", "b.ogg", "c.ogg")}
    assert got == {"a.ogg": 4, "b.ogg": 5, "c.ogg": 1}
