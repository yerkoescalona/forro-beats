"""Beat This! beats, and the grid forro-beats would write into Mixxx for them."""

import hashlib
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

from forro_beats import __version__
from forro_beats.analyzers.base import AnalysisError, Analyzer, Context, Unavailable
from forro_beats.catalog import grids
from forro_beats.inference import DecodeError, InferenceUnavailable, LibsndfileTooOld, Tracker
from forro_beats.mixxx.new_grid import HALVE_ABOVE, choose_grid, grid_times, sub_version
from forro_beats.mixxx.proto import BEAT_MAP, decode

DEFAULT_MODEL = "final0"


def _looks_like_path(model: str) -> bool:
    return "/" in model or "\\" in model or Path(model).suffix.lower() == ".ckpt"


def file_sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


class BeatsAnalyzer(Analyzer):
    """Settings: model, a Beat This! checkpoint file or model name (default final0)."""

    name = "beats"
    fields = ("beats", "grid")
    extra = "beats"

    def __init__(self, settings: dict | None = None):
        super().__init__(settings)
        self.model = str(self.settings.get("model") or DEFAULT_MODEL)
        self.model_stem = Path(self.model).stem
        self._version: str | None = None
        self._tracker: Tracker | None = None

    @property
    def version(self) -> str:
        """<model>/<forro-beats version>; a checkpoint file is named by its stem and content hash."""
        if self._version is None:
            checkpoint = Path(self.model).expanduser()
            tag = f"{checkpoint.stem}.{file_sha1(checkpoint)[:8]}" if checkpoint.is_file() else self.model
            self._version = f"{tag}/{__version__}"
        return self._version

    def check(self) -> str | None:
        missing = [name for module, name in (("beat_this", "Beat This!"), ("torch", "PyTorch"))
                   if find_spec(module) is None]
        if missing:
            return (f"the beats analyzer needs {' and '.join(missing)}, which are not installed: "
                    f"install forro-beats[{self.extra}]")
        if _looks_like_path(self.model) and not Path(self.model).expanduser().is_file():
            return f"no model checkpoint at {self.model}"
        return None

    def tracker(self) -> Tracker:
        if self._tracker is None:
            self._tracker = Tracker(self.model)
        return self._tracker

    def analyze(self, path: Path, ctx: Context) -> dict:
        try:
            beats = self.tracker().beats_for(Path(path))
        except (InferenceUnavailable, LibsndfileTooOld) as e:
            raise Unavailable(str(e)) from e
        except DecodeError as e:
            raise AnalysisError(str(e)) from e
        numbers = None if beats.numbers is None else [int(n) for n in beats.numbers]
        facts = {"beats": ({"times": [float(t) for t in beats.times], "numbers": numbers}, "measured")}
        if ctx.lag_frames is None:
            ctx.notes.append(f"no grid: decoder offset unknown ({ctx.lag_source})")
            return facts
        if not ctx.sample_rate or not ctx.duration:
            ctx.notes.append("no grid: sample rate unknown")
            return facts
        grid, reason = choose_grid(beats, HALVE_ABOVE)
        if grid is None:
            ctx.notes.append(f"no grid: {reason}")
            return facts
        row = SimpleNamespace(sample_rate=ctx.sample_rate, duration=ctx.duration)
        _, version, blob = grid_times(grid, row, ctx.lag_frames)
        if version == BEAT_MAP and not decode(version, blob)["frames"]:
            ctx.notes.append("no grid: no beats inside the track")
            return facts
        value = grids.value_from_row(version, sub_version(self.model_stem, grid.halved, blob), blob, grid.bpm, 0,
                                     ctx.sample_rate, ctx.lag_frames)
        facts["grid"] = (value, "measured")
        return facts
