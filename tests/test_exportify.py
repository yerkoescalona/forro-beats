from forro_beats import exportify

ID = "4uLU6hMCjMI75M1A2tKUQC"


def test_reads_every_column_with_clean_headers(tmp_path):
    path = tmp_path / "list.csv"
    path.write_text(f" #,Song , Artist,Energy,Spotify Track Id,ISRC\n1,Feira,Bruna,70,{ID},br0000000001\n"
                    "2,Short row,X\n", encoding="utf-8-sig")
    rows = exportify.read_rows(path)
    assert rows[0] == {"#": "1", "Song": "Feira", "Artist": "Bruna", "Energy": "70", "Spotify Track Id": ID,
                       "ISRC": "br0000000001"}
    assert rows[1]["Spotify Track Id"] == ""
    assert exportify.track_id(rows[0]) == ID and exportify.track_id(rows[1]) is None
    assert exportify.isrc(rows[0]) == "BR0000000001"
    assert exportify.label(rows[0]) == "Bruna - Feira"
