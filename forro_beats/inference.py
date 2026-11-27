"""Beats and downbeats from audio with Beat This!, cached as .beats files."""

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np

from forro_beats.audiohash import audio_digest
from forro_beats.beatfile import Beats, read_beats, write_beats


class DecodeError(RuntimeError):
    """The audio file could not be read."""


class LibsndfileTooOld(RuntimeError):
    """The installed libsndfile cannot decode MP3."""


class InferenceUnavailable(RuntimeError):
    """Beat This! (and PyTorch) are not installed."""


def app_dir() -> Path:
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "forro-beats"
    return Path.home() / ".cache" / "forro-beats"


def default_cache_dir() -> Path:
    return app_dir() / "beats"


def read_audio(path: Path) -> tuple[np.ndarray, int]:
    """Decode with libsndfile, the timeline the grid offsets are measured against."""
    import soundfile as sf

    if path.suffix.lower() == ".mp3" and "MP3" not in sf.available_formats():
        raise LibsndfileTooOld(f"libsndfile {sf.__libsndfile_version__} cannot read MP3 (needs 1.1.0 or newer)")
    try:
        return sf.read(path, dtype="float64")
    except Exception as e:
        raise DecodeError(f"cannot decode {path}: {e}") from e


class Tracker:
    """Beat This! loaded once, on first use. model: checkpoint path or Beat This! name."""

    def __init__(self, model: str = "final0", cache_dir: Path | None = None):
        self.model = model
        self.model_stem = Path(model).stem
        self.cache_dir = cache_dir or default_cache_dir()
        self._a2b = None
        checkpoint = Path(model).expanduser()
        if checkpoint.is_file():
            st = checkpoint.stat()
            self.model_id = f"{checkpoint.resolve()}|{st.st_size}|{st.st_mtime_ns}"
        else:
            self.model_id = model

    def _cache_file(self, path: Path, key: str) -> Path:
        return self.cache_dir / f"{path.stem}.{hashlib.sha1(key.encode('utf-8')).hexdigest()[:10]}.beats"

    def cache_path(self, path: Path) -> Path:
        """Keyed on the model and the audio content, so re-tagging or moving a file keeps it."""
        path = Path(path).absolute()
        return self._cache_file(path, f"{self.model_id}|{audio_digest(path)}")

    def legacy_cache_path(self, path: Path) -> Path:
        """Where older versions cached this file: keyed on path, size and mtime."""
        path = Path(path).absolute()
        st = path.stat()
        return self._cache_file(path, f"{self.model_id}|{path}|{st.st_size}|{st.st_mtime_ns}")

    def _model(self):
        if self._a2b is None:
            try:
                from beat_this.inference import Audio2Beats
            except ImportError as e:
                raise InferenceUnavailable(
                    f"Beat This! is not installed ({e}); running a model needs the inference extra: "
                    "install forro-beats[inference]") from e

            checkpoint = Path(self.model).expanduser()
            self._a2b = Audio2Beats(checkpoint_path=str(checkpoint) if checkpoint.is_file() else self.model,
                                    device="cpu", float16=False, dbn=False)
        return self._a2b

    def beats_for(self, path: Path) -> Beats:
        cached = self.cache_path(path)
        if not cached.is_file():
            legacy = self.legacy_cache_path(path)
            if legacy.is_file():
                partial = cached.with_name(cached.name + ".part")
                shutil.copyfile(legacy, partial)
                os.replace(partial, cached)
        if cached.is_file():
            return read_beats(cached)
        signal, sr = read_audio(Path(path))
        beats, downbeats = self._model()(signal, sr)
        numbers = None
        if len(downbeats):
            from beat_this.utils import infer_beat_numbers

            try:
                numbers = infer_beat_numbers(beats, downbeats)
            except ValueError:
                numbers = None
        partial = cached.with_name(cached.name + ".part")
        write_beats(partial, np.asarray(beats), numbers)
        os.replace(partial, cached)
        # Read back so cached and fresh results are the same, rounded values.
        return read_beats(cached)


class BeatsDir:
    """Precomputed DIR/<stem>.beats files; never loads a model."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.model_stem = self.directory.name
        info = self.directory / "tracker.json"
        if info.is_file():
            model = json.loads(info.read_text(encoding="utf-8")).get("model")
            if model:
                self.model_stem = Path(model).stem

    def beats_for(self, path: Path) -> Beats | None:
        beats_file = self.directory / f"{Path(path).stem}.beats"
        return read_beats(beats_file) if beats_file.is_file() else None
