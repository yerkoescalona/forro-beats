"""What an analyzer is: a program that turns an audio file into catalog facts."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class Unavailable(RuntimeError):
    """The analyzer cannot run on this machine (a missing extra, an unusable library)."""


class AnalysisError(RuntimeError):
    """The analyzer could not analyse this file."""


@dataclass
class Context:
    """What is known about a file before an analyzer looks at it."""
    digest: str                  # audio digest (forro_beats.audiohash), the result cache key
    key: str                     # catalog key
    spotify_id: str | None
    isrc: str | None
    lag_frames: int | None       # Mixxx's decode behind libsndfile's (forro_beats.mixxx.offsets); None: unknown
    lag_source: str
    sample_rate: int | None      # as libsndfile reads the file; None when it cannot
    duration: float | None       # seconds
    notes: list[str] = field(default_factory=list)  # why a field was left out, for the summary


class Analyzer:
    """Subclass, or provide the same attributes. A factory (usually the class) takes a settings dict:
    the [analyze.<name>] table of the config file plus command-line options such as model."""

    name: str = ""
    fields: tuple[str, ...] = ()   # the fact fields analyze() may return
    extra: str | None = None       # the forro-beats extra that installs what it needs

    def __init__(self, settings: dict | None = None):
        self.settings = dict(settings or {})

    @property
    def version(self) -> str:
        """Changes whenever results may change: the analyzer's code and its model's identity."""
        raise NotImplementedError

    def check(self) -> str | None:
        """None when the analyzer can run here, else what to install or fix."""
        return None

    def analyze(self, path: Path, ctx: Context) -> dict[str, tuple[Any, str]]:
        """{field: (value, kind)} for the file; kind is 'measured' or 'guess'. Raises AnalysisError
        for this file, Unavailable when nothing can be analysed."""
        raise NotImplementedError
