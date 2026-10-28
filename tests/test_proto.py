import pytest

from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, decode, encode_beat_grid, encode_beat_map


def test_beat_grid_blob_matches_mixxx_bytes():
    # Stored by Mixxx 2.5.0 for "Bruna Black - Feira de Mangaio" (107.8333 BPM, first beat 14403)
    mixxx = bytes.fromhex("0A09095555555555F55A40120308C370")
    assert encode_beat_grid(107.83333333333333, 14403) == mixxx
    assert decode(BEAT_GRID, mixxx) == {"bpm": pytest.approx(107.8333333), "first_frame": 14403}


def test_beat_map_round_trip_including_negative_frames():
    frames = [-1105, 0, 25000, 2**31 - 1]
    assert decode(BEAT_MAP, encode_beat_map(frames)) == {"frames": frames}
