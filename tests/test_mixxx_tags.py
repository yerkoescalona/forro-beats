import json
import sqlite3

import pytest
from conftest import add_track, make_db, ogg_tagged

from forro_beats import cli
from forro_beats.mixxx import library
from forro_beats.mixxx.playlist_tags import add_tags

HEADER = "#,Song,Artist,BPM,Spotify Track Id,ISRC\n"
A, B, B_RELINKED, C, Z = (c * 22 for c in "ABDCZ")


def comments(db_path) -> dict[str, str]:
    db = sqlite3.connect(db_path)
    try:
        return dict(db.execute("SELECT tl.location, l.comment FROM library l "
                               "JOIN track_locations tl ON l.location = tl.id").fetchall())
    finally:
        db.close()


def test_add_tags_keeps_comment_and_skips_present_tags():
    assert add_tags("", ["#vinil", "#bh"]) == "#vinil #bh"
    assert add_tags("great intro #bh", ["#vinil", "#bh"]) == "great intro #bh #vinil"
    assert add_tags("#vinil", ["#vinil"]) == "#vinil"


@pytest.fixture
def lib(tmp_path):
    music = tmp_path / "music"
    music.mkdir()
    a = ogg_tagged(music / "a.ogg", {"SPOTIFY_URI": f"spotify:track:{A}", "ISRC": "BR0000000001"})
    b = ogg_tagged(music / "b.ogg", {"SPOTIFY_URI": f"spotify:track:{B_RELINKED}", "ISRC": "br0000000002"})
    c = ogg_tagged(music / "c.ogg", {"SPOTIFY_URI": f"spotify:track:{C}"})
    db_path = tmp_path / "Mixxx" / "mixxxdb.sqlite"
    db_path.parent.mkdir()
    db = make_db(db_path)
    for location, comment in ((a, "nice break"), (b, None), (c, "#bh")):
        track = add_track(db, location)
        db.execute("UPDATE library SET comment = ? WHERE id = ?", (comment, track))
    db.commit()
    db.close()
    vinil = tmp_path / "vinil.csv"
    vinil.write_text(HEADER + f"1,a,X,95,{A},BR0000000001\n2,b,Y,92,{B},BR0000000002\n3,b,Y,92,{B},BR0000000002\n"
                     f"4,gone,Z,90,{Z},BR0000000009\n", encoding="utf-8")
    bh = tmp_path / "bh.csv"
    bh.write_text(HEADER + f"1,a,X,95,{A},BR0000000001\n2,c,W,100,{C},\n", encoding="utf-8")
    return {"db": db_path, "a": a.as_posix(), "b": b.as_posix(), "c": c.as_posix(), "vinil": vinil, "bh": bh,
            "plan": tmp_path / "plans" / "tags.csv"}


def test_dry_run_writes_nothing(lib, capsys):
    before = comments(lib["db"])
    assert cli.main(["mixxx-tags", f"{lib['vinil']}=#vinil", f"{lib['bh']}=bh", "--db", str(lib["db"]), "-v",
                     "--plan", str(lib["plan"])]) == 0
    out = capsys.readouterr().out
    assert "3 tracks, 3 with a Spotify ID" in out
    assert "#vinil        3 in playlist: 1 by Spotify ID, 1 by ISRC, 1 not in library" in out
    assert "not in library: Z - gone" in out
    assert "2 tracks get new tags" in out and "dry run" in out
    assert lib["plan"].is_file()
    assert comments(lib["db"]) == before
    assert not (lib["db"].parent / "forro-beats-backups").exists()


def test_apply_adds_tags_backs_up_and_undoes(lib, capsys):
    assert cli.main(["mixxx-tags", f"{lib['vinil']}=#vinil", f"{lib['bh']}=#bh", "--db", str(lib["db"]),
                     "--plan", str(lib["plan"]), "--apply"]) == 0
    assert comments(lib["db"]) == {lib["a"]: "nice break #vinil #bh", lib["b"]: "#vinil", lib["c"]: "#bh"}
    out = capsys.readouterr().out
    assert "wrote 2 comments, skipped 0" in out and "mixxx-undo" in out
    backups = list((lib["db"].parent / "forro-beats-backups").glob("mixxxdb-*.sqlite"))
    assert len(backups) == 1
    assert comments(backups[0])[lib["a"]] == "nice break"
    log = next(lib["plan"].parent.glob("*-apply.jsonl"))
    assert json.loads(log.read_text(encoding="utf-8").splitlines()[0])["kind"] == "header"

    assert cli.main(["mixxx-undo", str(log), "--db", str(lib["db"])]) == 0
    assert comments(lib["db"]) == {lib["a"]: "nice break", lib["b"]: None, lib["c"]: "#bh"}


def test_refuses_while_mixxx_runs(lib, monkeypatch, capsys):
    monkeypatch.setattr(library, "mixxx_running", lambda db: ["mixxx (pid 3)"])
    before = comments(lib["db"])
    assert cli.main(["mixxx-tags", f"{lib['vinil']}=#vinil", "--db", str(lib["db"]), "--plan", str(lib["plan"]),
                     "--apply"]) == 2
    assert "Mixxx is running" in capsys.readouterr().err
    assert comments(lib["db"]) == before
    assert not (lib["db"].parent / "forro-beats-backups").exists()


def test_bad_playlist_argument_is_a_usage_error(lib):
    with pytest.raises(SystemExit):
        cli.main(["mixxx-tags", "no-tag.csv", "--db", str(lib["db"])])
