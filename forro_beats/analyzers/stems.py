"""Demucs stems as an NI-style Song.stem.mp4 next to Song.ogg, the file a stem-aware Mixxx plays."""

import shutil
import tempfile
from importlib.util import find_spec
from pathlib import Path

from forro_beats import __version__
from forro_beats.analyzers.base import AnalysisError, Analyzer, Context, Unavailable
from forro_beats.inference import app_dir
from forro_beats.stems import StemError
from forro_beats.stems.mp4 import CODECS, ORDER

DEFAULT_MODEL = "htdemucs"


def work_root() -> Path:
    """Where the temporary WAVs go: on disk, since /tmp is often memory."""
    return app_dir() / "tmp"


class StemsAnalyzer(Analyzer):
    """Settings: model, a Demucs model name (default htdemucs); codec, aac or alac (default aac); out_dir,
    the folder for the stem files (default: next to each audio file)."""

    name = "stems"
    fields = ("stem",)
    extra = "stems"

    def __init__(self, settings: dict | None = None):
        super().__init__(settings)
        self.model = str(self.settings.get("model") or DEFAULT_MODEL)
        self.codec = str(self.settings.get("codec") or "aac")
        out_dir = self.settings.get("out_dir")
        self.out_dir = Path(out_dir).expanduser() if out_dir else None
        self._separator = None

    @property
    def version(self) -> str:
        return f"{self.model}/{self.codec}/{__version__}"

    def check(self) -> str | None:
        missing = [name for module, name in (("demucs", "Demucs"), ("torch", "PyTorch"), ("mutagen", "mutagen"))
                   if find_spec(module) is None]
        if missing:
            names = " and ".join([", ".join(missing[:-1]), missing[-1]] if len(missing) > 1 else missing)
            return (f"the stems analyzer needs {names}, which {'is' if len(missing) == 1 else 'are'} "
                    f"not installed: install forro-beats[{self.extra}]")
        if tools := [t for t in ("ffmpeg", "ffprobe") if shutil.which(t) is None]:
            return f"the stems analyzer needs {' and '.join(tools)} on the PATH: install ffmpeg"
        if self.codec not in CODECS:
            return f"[analyze.stems] codec must be one of {', '.join(CODECS)}, got {self.codec!r}"
        return None

    def separator(self):
        if self._separator is None:
            from forro_beats.stems.separate import DemucsSeparator

            self._separator = DemucsSeparator(self.model)
        return self._separator

    def destination(self, path: Path) -> Path:
        name = f"{path.stem}.stem.mp4"
        return self.out_dir / name if self.out_dir is not None else path.with_name(name)

    def analyze(self, path: Path, ctx: Context) -> dict:
        from forro_beats.stems import check, tags
        from forro_beats.stems.mp4 import mux
        from forro_beats.stems.place import place

        path = Path(path)
        dest = self.destination(path)
        try:
            if dest.exists():
                if problems := check.problems(dest, allow_cover=True):
                    raise AnalysisError(f"{dest} exists and is not a usable stem file ({'; '.join(problems)}); "
                                        "not overwritten")
                ctx.notes.append("kept the stem file already there")
                codec = check.probe(dest)["streams"][0].get("codec_name")
                return {"stem": ({"model": tags.read_model(dest), "codec": codec, "streams": len(ORDER)},
                                 "measured")}
            root = work_root()
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="stems-", dir=root) as tmp:
                tmp = Path(tmp)
                wavs = self.separator()(path, tmp)
                made = tmp / dest.name
                mux(wavs, made, title=path.stem, codec=self.codec)
                if problems := check.problems(made):
                    raise AnalysisError(f"the stem file made fails Mixxx's checks: {'; '.join(problems)}")
                atom = check.stem_atom(made)
                if not tags.copy_tags(path, made, model=self.model):
                    ctx.notes.append("no tags copied: the source has no Vorbis comments")
                if problems := check.problems(made, allow_cover=True):
                    raise AnalysisError(f"the tagged stem file fails Mixxx's checks: {'; '.join(problems)}")
                if check.stem_atom(made) != atom:
                    raise AnalysisError("tagging changed the stem manifest")
                place(made, dest)
        except FileExistsError as e:
            raise AnalysisError(f"{e}; not overwritten") from e
        except StemError as e:
            raise AnalysisError(str(e)) from e
        except ImportError as e:
            raise Unavailable(f"the stems analyzer cannot import {e.name}: install forro-beats[{self.extra}]") from e
        return {"stem": ({"model": self.model, "codec": self.codec, "streams": len(ORDER)}, "measured")}
