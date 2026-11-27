import numpy as np
import pytest
import soundfile as sf

from forro_beats import inference
from forro_beats.inference import BeatsDir, DecodeError, LibsndfileTooOld, Tracker


class FakeModel:
    def __init__(self):
        self.calls = 0

    def __call__(self, signal, sr):
        self.calls += 1
        assert signal.ndim == 2 and sr == 22050
        beats = np.round(0.5 + 0.5 * np.arange(8), 6)
        return beats, beats[::4]


def test_tracker_caches_by_file(tmp_path):
    audio = tmp_path / "São João.wav"
    sf.write(audio, np.zeros((22050, 2)), 22050)
    tracker = Tracker("final0", cache_dir=tmp_path / "cache")
    tracker._a2b = model = FakeModel()
    b = tracker.beats_for(audio)
    assert list(b.numbers) == [1, 2, 3, 4, 1, 2, 3, 4]
    (cached,) = (tmp_path / "cache").iterdir()
    assert cached.name.startswith("São João.") and cached.suffix == ".beats" and len(cached.stem) == 8 + 1 + 10
    assert np.array_equal(tracker.beats_for(audio).times, b.times) and model.calls == 1
    assert tracker.model_stem == "final0"


def test_unreadable_file_is_a_decode_error(tmp_path):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not audio")
    with pytest.raises(DecodeError, match="bad.wav"):
        Tracker(cache_dir=tmp_path).beats_for(bad)


def test_old_libsndfile_cannot_read_mp3(tmp_path, monkeypatch):
    monkeypatch.setattr(sf, "available_formats", lambda: {"WAV": "", "FLAC": ""})
    mp3 = tmp_path / "a.mp3"
    mp3.write_bytes(b"\0")
    with pytest.raises(LibsndfileTooOld, match="libsndfile"):
        inference.read_audio(mp3)


def test_beats_dir_names_model_from_tracker_json(tmp_path):
    (tmp_path / "tracker.json").write_text('{"model": "models/forro-ft1.ckpt"}', encoding="utf-8")
    (tmp_path / "a.beats").write_text("1.0\t1\n1.5\t2\n", encoding="utf-8")
    d = BeatsDir(tmp_path)
    assert d.model_stem == "forro-ft1"
    assert list(d.beats_for(tmp_path / "music" / "a.mp3").numbers) == [1, 2]
    assert d.beats_for(tmp_path / "b.mp3") is None


def test_cache_dir_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(inference.sys, "platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert inference.default_cache_dir() == tmp_path / "forro-beats" / "beats"


def test_missing_beat_this_says_which_extra_to_install(tmp_path, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "beat_this.inference", None)
    audio = tmp_path / "a.wav"
    sf.write(audio, np.zeros((22050, 2)), 22050)
    with pytest.raises(inference.InferenceUnavailable, match=r"forro-beats\[inference\]"):
        Tracker(cache_dir=tmp_path / "cache").beats_for(audio)


def test_cache_survives_retagging_and_renaming(tmp_path):
    from conftest import mp3_bytes

    audio = tmp_path / "a.mp3"
    audio.write_bytes(mp3_bytes(id3=True))
    tracker = Tracker("final0", cache_dir=tmp_path / "cache")
    before = tracker.cache_path(audio)
    audio.write_bytes(mp3_bytes(id3=False))  # tag removed: new size and mtime, same audio
    assert tracker.cache_path(audio) == before


def test_old_cache_entry_is_copied_to_the_new_key(tmp_path):
    audio = tmp_path / "a.wav"
    sf.write(audio, np.zeros((22050, 2)), 22050)
    tracker = Tracker("final0", cache_dir=tmp_path / "cache")
    tracker._a2b = model = FakeModel()
    legacy = tracker.legacy_cache_path(audio)
    legacy.parent.mkdir()
    legacy.write_text("1.0\t1\n1.5\t2\n2.0\t1\n", encoding="utf-8")
    assert legacy != tracker.cache_path(audio)
    b = tracker.beats_for(audio)
    assert list(b.times) == [1.0, 1.5, 2.0] and model.calls == 0
    assert tracker.cache_path(audio).is_file() and legacy.is_file()
