from forro_beats import exportify, playlist_csv

ID = "4uLU6hMCjMI75M1A2tKUQC"


def test_reads_every_column_with_clean_headers(tmp_path):
    path = tmp_path / "list.csv"
    path.write_text(f" #,Song , Artist,Energy,Spotify Track Id,ISRC\n1,Feira,Bruna,70,{ID},br0000000001\n"
                    "2,Short row,X\n", encoding="utf-8-sig")
    rows = playlist_csv.read_rows(path)
    assert rows[0] == {"#": "1", "Song": "Feira", "Artist": "Bruna", "Energy": "70", "Spotify Track Id": ID,
                       "ISRC": "br0000000001"}
    assert rows[1]["Spotify Track Id"] == ""
    assert playlist_csv.track_id(rows[0]) == ID and playlist_csv.track_id(rows[1]) is None
    assert playlist_csv.isrc(rows[0]) == "BR0000000001"
    assert playlist_csv.label(rows[0]) == "Bruna - Feira"


def test_old_module_name_still_imports():
    assert exportify.read_rows is playlist_csv.read_rows and exportify.track_id is playlist_csv.track_id
