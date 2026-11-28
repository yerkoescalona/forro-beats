import json
import sqlite3

import pytest
from conftest import add_track, make_db, ogg_tagged

from forro_beats import cli
from forro_beats.catalog import facts_csv, grids, importers
from forro_beats.catalog.fields import FactError
from forro_beats.catalog.resolve import resolve
from forro_beats.catalog.store import FORMAT_VERSION, Catalog, CatalogError, Fact, default_path, track_key
from forro_beats.config import load_config
from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, encode_beat_grid, encode_beat_map

A, B, C = ("A" * 22, "B" * 22, "C" * 22)
HEADER = "#,Song,Artist,BPM,Spotify Track Id,ISRC\n"


def fact(field="energy", value=50, kind="measured", source="s", created_at="2026-01-01T00:00:00+00:00", key="k"):
    return Fact(key, field, value, kind, source, None, created_at)


def test_keys_prefer_spotify_then_isrc_then_digest():
    assert track_key(A, "br1") == f"spotify:{A}"
    assert track_key(None, "br1") == "isrc:BR1"
    assert track_key(digest="ogg-vorbis:ab") == "audio:ogg-vorbis:ab"
    assert track_key() is None


def test_default_path(monkeypatch, tmp_path):
    assert default_path(tmp_path / "c.sqlite") == tmp_path / "c.sqlite"
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert default_path() == tmp_path / "forro" / "catalog.sqlite"


def test_config_catalog_and_sync_fields(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('catalog = "~/cat.sqlite"\n[sync]\nfields = ["energy", "grid"]\n', encoding="utf-8")
    config = load_config(path)
    assert config.catalog.name == "cat.sqlite" and "~" not in str(config.catalog)
    assert config.sync_fields == ("energy", "grid")
    assert load_config(tmp_path / "none.toml").sync_fields is None


def test_catalog_creates_records_meta_and_keeps_same_facts(tmp_path):
    path = tmp_path / "sub" / "catalog.sqlite"
    with pytest.raises(CatalogError, match="no catalog"):
        Catalog.open(path)
    with Catalog.open(path, create=True) as cat:
        assert cat.meta()["format_version"] == str(FORMAT_VERSION)
        key = f"spotify:{A}"
        assert cat.add_fact(key, "energy", 40, "measured", "x", created_at="2026-01-01T01:00:00+01:00") == "added"
        assert cat.add_fact(key, "energy", 40, "measured", "x") == "same"
        assert cat.add_fact(key, "energy", 41, "measured", "x", created_at="2026-02-01T00:00:00Z") == "updated"
        assert cat.add_fact(key, "energy", 41, "measured", "y") == "added"
        cat.commit()
        facts = cat.facts(["energy"])
        assert [(f.source, f.value, f.created_at) for f in facts][0] == ("x", 41, "2026-02-01T00:00:00+00:00")
        assert len(facts) == 2
        for bad in [("energy", 101, "measured"), ("energy", "50", "measured"), ("rating", 0, "label"),
                    ("energy", 5, "opinion"), ("Bad Field", 1, "label"), ("grid", {"version": "x"}, "measured")]:
            with pytest.raises(FactError):
                cat.add_fact("k", *bad, "src")
        assert cat.add_fact("k", "dj_note", {"any": "json"}, "label", "forro-dj") == "added"


def test_newer_format_is_refused(tmp_path):
    path = tmp_path / "c.sqlite"
    Catalog.open(path, create=True).close()
    db = sqlite3.connect(path)
    db.execute("UPDATE meta SET value = ? WHERE key = 'format_version'", (str(FORMAT_VERSION + 1),))
    db.commit()
    db.close()
    with pytest.raises(CatalogError, match="update forro-beats"):
        Catalog.open(path)


def test_resolve_kind_then_newest_and_playlist_union():
    got = resolve([fact(value=10, kind="guess", created_at="2026-09-01T00:00:00+00:00"),
                   fact(value=20, kind="measured", created_at="2026-01-01T00:00:00+00:00"),
                   fact(value=30, kind="measured", created_at="2026-02-01T00:00:00+00:00", source="t"),
                   fact("rhythm", "xote", "guess"),
                   fact("rhythm", "baiao", "label", created_at="2025-01-01T00:00:00+00:00"),
                   fact("playlist", "#vinil", "label", "playlist:#vinil"),
                   fact("playlist", "#bh", "label", "playlist:#bh")])
    assert got["energy"].value == 30 and got["energy"].source == "t"
    assert got["rhythm"].value == "baiao" and got["rhythm"].kind == "label"
    assert got["playlist"].value == ["#bh", "#vinil"]


def test_facts_csv_round_trip_and_line_numbers(tmp_path):
    good = tmp_path / "facts.csv"
    rows = [facts_csv.FactRow(A, "BR1", "energy", 50, "measured", "dj", "1", "2026-01-01T00:00:00+00:00"),
            facts_csv.FactRow(None, "BR2", "theme", 'saudade, "sertão"', "guess", "dj", None,
                              "2026-01-01T00:00:00+00:00")]
    facts_csv.write_facts(good, rows)
    back, errors = facts_csv.read_facts(good)
    assert errors == [] and [r.value for r in back] == [50, 'saudade, "sertão"']
    assert good.read_text(encoding="utf-8").splitlines()[0] == ",".join(facts_csv.COLUMNS)

    bad = tmp_path / "bad.csv"
    bad.write_text(",".join(facts_csv.COLUMNS) + "\n"
                   f"{A},,energy,50,measured,dj,,2026-01-01T00:00:00Z\n"
                   ",,energy,50,measured,dj,,2026-01-01T00:00:00Z\n"
                   f"{A},,theme,saudade,guess,dj,,2026-01-01T00:00:00Z\n"
                   f"{A},,energy,500,measured,dj,,2026-01-01T00:00:00Z\n", encoding="utf-8")
    back, errors = facts_csv.read_facts(bad)
    assert len(back) == 1
    assert errors[0].startswith("line 3: no spotify_id and no isrc")
    assert errors[1].startswith("line 4: value is not JSON")
    assert errors[2].startswith("line 5: energy:")


def test_import_facts_is_all_or_nothing_and_export(tmp_path, capsys):
    cat = tmp_path / "c.sqlite"
    bad = tmp_path / "bad.csv"
    bad.write_text(",".join(facts_csv.COLUMNS) + f"\n{A},,energy,50,measured,dj,,2026-01-01T00:00:00Z\n"
                   ",,energy,50,measured,dj,,2026-01-01T00:00:00Z\n", encoding="utf-8")
    assert cli.main(["catalog-import-facts", str(bad), "--catalog", str(cat)]) == 2
    assert "line 3: no spotify_id" in capsys.readouterr().err
    with Catalog.open(cat) as c:
        assert c.facts() == []
    good = tmp_path / "good.csv"
    good.write_text(",".join(facts_csv.COLUMNS) + f"\n{A},br1,rating,4,label,forro-dj,0.3,2026-01-01T00:00:00Z\n"
                    ",BR2,plays,12,measured,forro-dj,,2026-01-01T00:00:00Z\n", encoding="utf-8")
    assert cli.main(["catalog-import-facts", str(good), "--catalog", str(cat)]) == 0
    with Catalog.open(cat) as c:
        c.add_fact("audio:file:00", "energy", 1, "measured", "x")
        c.commit()
    out = tmp_path / "out.csv"
    assert cli.main(["catalog-export-facts", str(out), "--catalog", str(cat)]) == 0
    assert "1 facts known only by audio digest left out" in capsys.readouterr().out
    rows, errors = facts_csv.read_facts(out)
    assert errors == []
    assert {(r.spotify_id, r.isrc, r.field, r.value) for r in rows} == {(A, "BR1", "rating", 4),
                                                                        (None, "BR2", "plays", 12)}
    assert cli.main(["catalog-export-facts", str(out), "--field", "plays", "--catalog", str(cat)]) == 0
    assert [r.field for r in facts_csv.read_facts(out)[0]] == ["plays"]


def test_import_playlists_replaces_the_playlist_snapshot(tmp_path):
    csv1 = tmp_path / "v.csv"
    csv1.write_text(HEADER + f"1,a,X,95,{A},br1\n2,b,Y,92,{B},\n3,b,Y,92,{B},\n4,c,Z,90,,BR3\n5,d,W,90,,\n",
                    encoding="utf-8")
    with Catalog.open(tmp_path / "c.sqlite", create=True) as cat:
        stats, = importers.import_playlists(cat, [(csv1, "#vinil")])
        assert (stats["rows"], stats["keys"], stats["added"], stats["no id"]) == (5, 3, 3, 1)
        assert cat.tracks()[f"spotify:{A}"].isrc == "BR1"
        assert cat.tracks()["isrc:BR3"].artist == "Z"
        csv1.write_text(HEADER + f"1,a,X,95,{A},br1\n", encoding="utf-8")
        stats, = importers.import_playlists(cat, [(csv1, "#vinil")])
        assert (stats["same"], stats["removed"]) == (1, 2)
        assert [f.key for f in cat.facts(["playlist"])] == [f"spotify:{A}"]


def test_import_playlists_removes_the_tags_old_exportify_facts(tmp_path):
    csv1 = tmp_path / "v.csv"
    csv1.write_text(HEADER + f"1,a,X,95,{A},br1\n", encoding="utf-8")
    with Catalog.open(tmp_path / "c.sqlite", create=True) as cat:
        for key, tag in [(f"spotify:{A}", "#vinil"), (f"spotify:{B}", "#vinil"), (f"spotify:{A}", "#bh")]:
            cat.add_track(key, key.split(":")[1], None)
            cat.add_fact(key, "playlist", tag, "label", f"exportify:{tag}")
        stats, = importers.import_playlists(cat, [(csv1, "#vinil")])
        assert (stats["added"], stats["migrated"]) == (1, 2)
        assert {(f.key, f.source) for f in cat.facts(["playlist"])} == {(f"spotify:{A}", "playlist:#vinil"),
                                                                        (f"spotify:{A}", "exportify:#bh")}


def test_import_values_rhythms_and_themes(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    tagged = ogg_tagged(music / "a.ogg", {"SPOTIFY_URI": f"spotify:track:{A}", "ISRC": "br1"})
    untagged = music / "b.wav"
    untagged.write_bytes(b"RIFF-not-really-audio")
    values = tmp_path / "values.csv"
    values.write_text(f"path,energy,valence,source\n{tagged},67.4,98,oof\n{untagged},10,,oof\n"
                      f"{music / 'gone.ogg'},1,2,oof\n", encoding="utf-8")
    rhythms = tmp_path / "rhythms.csv"
    rhythms.write_text("track_id,rhythm,date,path\n"
                       f"X - a,forro,2026-10-27T21:15:38,{tagged}\nX - a,xote,2026-10-28T10:00:00,{tagged}\n"
                       f"Y - b,baiao,2026-10-27T21:15:38,{untagged}\n", encoding="utf-8")
    themes = tmp_path / "themes"
    themes.mkdir()
    (themes / "P_themes.csv").write_text("Song,Artist,Spotify Track Id,ISRC,primary_theme,secondary_theme\n"
                                         f"a,X,{A},BR1,saudade,sertao\nc,Z,{C},,,\n", encoding="utf-8")
    (themes / "unmatched.csv").write_text("whatever\n", encoding="utf-8")
    with Catalog.open(tmp_path / "c.sqlite", create=True) as cat:
        s = importers.import_values(cat, values)
        assert (s["keys"], s["added"], s["file not found"]) == (2, 3, 1)
        s = importers.import_rhythms(cat, rhythms)
        assert s["keys by type"] == {"audio": 1, "spotify": 1}
        s = importers.import_themes(cat, [themes])
        assert (s["files"], s["keys"], s["no theme"]) == (1, 1, 1)
        facts = {(f.key.split(":")[0], f.field): (f.value, f.kind, f.source) for f in cat.facts()}
    assert facts[("spotify", "energy")] == (67, "measured", "essentia-calibrated")
    assert facts[("audio", "energy")] == (10, "measured", "essentia-calibrated")
    assert ("audio", "valence") not in facts
    assert facts[("spotify", "rhythm")] == ("xote", "label", "by-ear")
    assert facts[("audio", "rhythm")] == ("baiao", "label", "by-ear")
    assert facts[("spotify", "theme")] == ("saudade", "guess", "forro-themes")
    assert facts[("spotify", "theme_secondary")] == ("sertao", "guess", "forro-themes")


def ours(blob: bytes, model="fake") -> str:
    return f"beat_this={model}|forro_beats=0.1|sha={grids.blob_sha(blob)}"


def test_import_mixxx_grids_takes_forro_beats_grids_read_only(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    a = ogg_tagged(music / "a.ogg", {"SPOTIFY_URI": f"spotify:track:{A}"})
    b = ogg_tagged(music / "b.ogg", {"SPOTIFY_URI": f"spotify:track:{B}"})
    db_path = tmp_path / "mixxxdb.sqlite"
    db = make_db(db_path)
    blob = encode_beat_map([100, 20000, 40000])
    add_track(db, a, bpm=107.0, lock=1, version=BEAT_MAP, sub_version=ours(blob), beats=blob)
    other = encode_beat_grid(100.0, 5)
    add_track(db, b, bpm=100.0, version=BEAT_GRID, sub_version="rounding=V4", beats=other)
    db.close()
    before = db_path.read_bytes()
    with Catalog.open(tmp_path / "c.sqlite", create=True) as cat:
        s = importers.import_mixxx_grids(cat, db_path)
        (f,) = cat.facts(["grid"])
    assert (s["keys"], s["not forro-beats"]) == (1, 1)
    assert f.key == f"spotify:{A}" and f.source == "mixxx-grid" and f.source_version == "fake"
    assert f.value["frames"] == [100, 20000, 40000] and f.value["bpm_lock"] == 1 and f.value["lag_frames"] == 0
    assert grids.blob(f.value) == blob
    assert db_path.read_bytes() == before


def test_convert_grid_between_sample_rates_and_lags():
    blob = encode_beat_map([44100, 88200])
    value = {"version": BEAT_MAP, "sample_rate": 44100, "lag_frames": 0, "bpm": 60.0, "bpm_lock": 0,
             "sub_version": ours(blob), "frames": [44100, 88200]}
    assert grids.convert(value, 44100, 0) is value
    moved = grids.convert(value, 48000, -1105, duration=10.0)
    assert moved["frames"] == [49105, 97105]
    assert moved["sub_version"].endswith(f"|sha={grids.blob_sha(grids.blob(moved))}")
    grid = {**value, "version": BEAT_GRID, "first_frame": 441, "sub_version": "beat_this=x|sha=000000000000"}
    del grid["frames"]
    converted = grids.convert(grid, 48000, 0)
    assert converted["first_frame"] == 480 and converted["sub_version"] == grid["sub_version"]
    with pytest.raises(ValueError, match="offset is unknown"):
        grids.convert({**value, "lag_frames": None}, 48000, 0)


def test_catalog_status_cli(tmp_path, capsys):
    cat = tmp_path / "c.sqlite"
    assert cli.main(["catalog-status", "--catalog", str(cat)]) == 2
    assert not cat.exists()
    csv1 = tmp_path / "v.csv"
    csv1.write_text(HEADER + f"1,a,X,95,{A},br1\n", encoding="utf-8")
    assert cli.main(["catalog-import-playlists", f"{csv1}=vinil", "--catalog", str(cat)]) == 0
    capsys.readouterr()
    assert cli.main(["catalog-status", "--catalog", str(cat)]) == 0
    out = capsys.readouterr().out
    assert "format version 1" in out and "1 tracks, 1 keys (1 spotify)" in out
    assert "playlist         label     playlist:#vinil                   1      1" in out
    assert cli.main(["catalog-import-exportify", f"{csv1}=vinil", "--catalog", str(cat)]) == 0
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    help_text = capsys.readouterr().out
    assert "catalog-import-playlists" in help_text and "exportify" not in help_text.lower()


def history_entry(ms, uri, artist="Luiz Gonzaga", title="Asa Branca", **private):
    return {"ts": "2024-01-01T00:00:00Z", "ms_played": ms, "spotify_track_uri": uri,
            "master_metadata_album_artist_name": artist, "master_metadata_track_name": title,
            "ip_addr": "192.0.2.1", **private}


def test_import_plays_counts_listened_plays_per_spotify_id(tmp_path, capsys):
    history = tmp_path / "history"
    history.mkdir()
    # As forro-dj's contarReproducoes test: 200 s and 31 s count, a 5 s skip does not, nor a play
    # without a track (here also a podcast episode).
    (history / "Streaming_History_Audio_2024.json").write_text(json.dumps([
        history_entry(200000, f"spotify:track:{A}"),
        history_entry(31000, f"spotify:track:{A}", title="Asa Branca - Remaster"),
        history_entry(5000, f"spotify:track:{A}"),
        history_entry(900000, None, artist=None, title=None),
        history_entry(900000, "spotify:episode:" + "E" * 22, artist=None, title=None),
        history_entry(30000, f"spotify:track:{B}", artist="Trio Nordestino", title="Xote"),
    ]), encoding="utf-8")
    (history / "Streaming_History_Video_2024.json").write_text("[]", encoding="utf-8")
    cat_path = tmp_path / "c.sqlite"
    with Catalog.open(cat_path, create=True) as cat:
        stats = importers.import_plays(cat, [history])
        assert (stats["files"], stats["entries"], stats["plays"], stats["short"], stats["no track id"],
                stats["keys"], stats["added"]) == (1, 6, 3, 1, 2, 2, 2)
        plays = {f.key: (f.value, f.kind, f.source) for f in cat.facts(["plays"])}
        assert plays == {f"spotify:{A}": (2, "measured", "spotify-streaming-history"),
                         f"spotify:{B}": (1, "measured", "spotify-streaming-history")}
        assert (cat.tracks()[f"spotify:{B}"].artist, cat.tracks()[f"spotify:{B}"].title) == ("Trio Nordestino", "Xote")
        stored = " ".join(str(v) for (v,) in cat.conn.execute("SELECT value FROM fact UNION ALL SELECT artist "
                                                              "FROM track"))
        assert "192.0.2.1" not in stored and "2024-01-01" not in stored
    (history / "Streaming_History_Audio_2024.json").write_text(json.dumps([
        history_entry(200000, f"spotify:track:{A}")]), encoding="utf-8")
    assert cli.main(["catalog-import-plays", str(history), "--catalog", str(cat_path)]) == 0
    out = capsys.readouterr().out
    assert "1 files, 1 entries, 1 plays of at least 30 s, 1 tracks" in out and "1 updated" in out
    assert "1 removed" in out
    with Catalog.open(cat_path) as cat:
        assert [(f.key, f.value) for f in cat.facts(["plays"])] == [(f"spotify:{A}", 1)]
    assert cli.main(["catalog-import-plays", str(tmp_path / "empty"), "--catalog", str(tmp_path / "new.sqlite")]) == 2
    assert not (tmp_path / "new.sqlite").exists()
