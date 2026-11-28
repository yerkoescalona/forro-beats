"""The grid forro-beats would write for a track's Beat This! beats, as Mixxx stores it. Shared by the
library writer and the beats analyzer, so both decide and encode a grid the same way."""

import hashlib

import numpy as np

from forro_beats import __version__
from forro_beats.grid import Grid, build_grid, constant_grid_first_frame, mixxx_frames
from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, encode_beat_grid, encode_beat_map

MIN_BEATS = 4
HALVE_ABOVE = 130.0  # BPM


def blob_sha(blob: bytes) -> str:
    """The blob fingerprint written into the sub_version: first 12 hex digits of its sha1."""
    return hashlib.sha1(bytes(blob)).hexdigest()[:12]


def grid_times(grid, row, lag):
    """The grid's beats over the track (Beat This! timeline), its Mixxx version string and blob.
    row: anything with sample_rate and duration (seconds) of Mixxx's decode."""
    sr = row.sample_rate
    if grid.constant:
        first = constant_grid_first_frame(grid, sr, lag)
        period = sr * 60.0 / grid.bpm
        times = (first + period * np.arange(int(row.duration * sr / period) + 1) + lag) / sr
        return times, BEAT_GRID, encode_beat_grid(grid.bpm, first)
    frames = mixxx_frames(grid.times, sr, lag)
    frames = frames[(frames >= 0) & (frames < row.duration * sr)]
    return (frames + lag) / sr, BEAT_MAP, encode_beat_map(frames)


def irregular_halving(unhalved: np.ndarray, grid) -> str:
    """'' if the halved stretches, all together, are a steady grid at half the tracker's tempo there;
    else their tempo. Not so in 3/4, say, where every other beat is not steady, or where the tracker
    counted three or four times."""
    def bpm(t):
        inside = np.zeros(len(t), dtype=bool)
        for start, end in grid.halved_spans:
            inside |= (t >= start) & (t <= end)
        ibis = np.diff(t)[inside[:-1] & inside[1:]]
        return 60.0 / float(np.median(ibis)) if len(ibis) else float("nan")

    before, after = bpm(unhalved), bpm(grid.times)
    if abs(np.log(after / (before / 2))) <= np.log(1.08):
        return ""
    return f"{after:.0f} BPM where {before:.0f} was halved"


def choose_grid(beats, halve_above: float = HALVE_ABOVE) -> tuple[Grid | None, str]:
    """The grid for a track's beats, or None and why not (too few beats, irregular halving)."""
    if len(beats.times) < MIN_BEATS:
        return None, "too few beats"
    grid = build_grid(beats.times, beats.numbers, True, halve_above=halve_above)
    if grid.halved:
        irregular = irregular_halving(build_grid(beats.times, beats.numbers, False).times, grid)
        if irregular:
            return None, f"halving gave an irregular grid ({irregular})"
    return grid, ""


def sub_version(model_stem: str, halved: bool, blob: bytes) -> str:
    """The beats_sub_version written with the blob."""
    return (f"beat_this={model_stem}|forro_beats={__version__}" + ("|halved=1" if halved else "")
            + f"|sha={blob_sha(blob)}")
