from conftest import ogg_tagged

from forro_beats.tags import file_ids, spotify_id, vorbis_comments

ID = "4uLU6hMCjMI75M1A2tKUQC"


def test_reads_comments_spread_over_pages(tmp_path):
    f = ogg_tagged(tmp_path / "a.ogg", {"TITLE": "Forró", "METADATA_BLOCK_PICTURE": "x" * 70000,
                                        "spotify_uri": f"spotify:track:{ID}"})
    tags = vorbis_comments(f)
    assert tags["TITLE"] == ["Forró"]
    assert tags["SPOTIFY_URI"] == [f"spotify:track:{ID}"]
    assert vorbis_comments(tmp_path / "missing.ogg") == {}
    (tmp_path / "b.mp3").write_bytes(b"ID3" + bytes(100))
    assert vorbis_comments(tmp_path / "b.mp3") == {}


def test_spotify_id_forms():
    assert spotify_id(f"spotify:track:{ID}") == ID
    assert spotify_id(f" https://open.spotify.com/track/{ID}?si=abc123 ") == ID
    assert spotify_id(f"https://open.spotify.com/intl-de/track/{ID}/") == ID
    assert spotify_id(ID) == ID
    for bad in (None, "", "spotify:album:" + ID, f"https://open.spotify.com/album/{ID}", "short",
                "spotify:local:a:b:c:1", ID + "x"):
        assert spotify_id(bad) is None


def test_file_ids_from_tags(tmp_path):
    f = ogg_tagged(tmp_path / "a.ogg", {"SPOTIFY_URI": f"spotify:track:{ID}", "ISRC": " br0000000001 "})
    assert file_ids(f) == (ID, "BR0000000001")
    g = ogg_tagged(tmp_path / "b.ogg", {"TITLE": "no ids"})
    assert file_ids(g) == (None, None)
    assert file_ids(tmp_path / "missing.ogg") == (None, None)
