from conftest import mp3_bytes

from forro_beats.mixxx.offsets import decoder_lag, lame_tag


def test_lame_delay_gives_mixxx_lag(tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(mp3_bytes(delay=576))
    assert lame_tag(f) == ("LAME3.100", 576)
    assert decoder_lag(f) == (-1105, "lame-header")


def test_without_id3_tag(tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(mp3_bytes(delay=1105 - 529, id3=False))
    assert decoder_lag(f) == (-1105, "lame-header")


def test_no_info_frame_is_unknown(tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(mp3_bytes(delay=None))
    assert decoder_lag(f) == (None, "no LAME header")


def test_lossless_and_unsupported(tmp_path):
    assert decoder_lag(tmp_path / "a.flac") == (0, "lossless-assumed")
    assert decoder_lag(tmp_path / "a.WAV") == (0, "lossless-assumed")
    assert decoder_lag(tmp_path / "a.m4a") == (None, "unsupported format")
    assert decoder_lag(tmp_path / "a.ogg") == (0, "vorbis-assumed")
    assert decoder_lag(tmp_path / "a.opus") == (None, "unsupported format")
