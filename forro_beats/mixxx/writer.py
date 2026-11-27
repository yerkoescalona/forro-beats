"""Plan and write Beat This! grids into a Mixxx library."""

import csv
import hashlib
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

import mir_eval
import numpy as np

from forro_beats import __version__
from forro_beats.grid import build_grid, constant_grid_first_frame, mixxx_frames, shift_half_beat
from forro_beats.inference import DecodeError
from forro_beats.mixxx.gateway import Change, Changeset
from forro_beats.mixxx.library import TrackRow
from forro_beats.mixxx.offsets import decoder_lag
from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, encode_beat_grid, encode_beat_map
from forro_beats.text import fold


def agreement(ref: np.ndarray, est: np.ndarray, window: float) -> float:
    if len(ref) < 2 or len(est) < 2:
        return 0.0
    return float(mir_eval.beat.f_measure(ref, est, f_measure_threshold=window))


def grid_times(grid, row, lag):
    """The grid's beats over the track (Beat This! timeline), its Mixxx version string and blob."""
    sr = row.sample_rate
    if grid.constant:
        first = constant_grid_first_frame(grid, sr, lag)
        period = sr * 60.0 / grid.bpm
        times = (first + period * np.arange(int(row.duration * sr / period) + 1) + lag) / sr
        return times, BEAT_GRID, encode_beat_grid(grid.bpm, first)
    frames = mixxx_frames(grid.times, sr, lag)
    frames = frames[(frames >= 0) & (frames < row.duration * sr)]
    return (frames + lag) / sr, BEAT_MAP, encode_beat_map(frames)


@dataclass
class Options:
    only: list[str] | None = None
    under: Path | None = None
    limit: int | None = None
    halve_above: float = 130.0
    max_agreement: float = 0.9
    include_locked: bool = False
    include_edited: bool = False
    replace_other_models: bool = False
    mp3_lag_frames: int | None = None


PLAN_COLUMNS = ["action", "reason", "track", "old_version", "old_bpm", "new_version", "new_bpm", "halved",
                "coverage", "regions", "agreement_f", "lag_frames", "lag_source", "sub_version", "path"]
OURS = "forro_beats="
STORED_MODEL = re.compile(r"beat_this=([^|]*)")
STORED_SHA = re.compile(r"\|sha=([0-9a-f]+)")
AGREEMENT_WINDOW = 0.07  # s
EDGE_TOLERANCE = 0.001  # s
MIN_BEATS = 4


def blob_sha(blob: bytes) -> str:
    """The blob fingerprint written into the sub_version: first 12 hex digits of its sha1."""
    return hashlib.sha1(bytes(blob)).hexdigest()[:12]


def _norm(path) -> str:
    text = str(path).replace("\\", "/")
    return text.lower() if sys.platform == "win32" else text


def is_under(location: Path, directory: Path) -> bool:
    loc, top = _norm(location), _norm(os.path.abspath(Path(directory).expanduser())).rstrip("/")
    return loc == top or loc.startswith(top + "/")


def selected(row: TrackRow, options: Options) -> str:
    """Why a filter leaves the track out, or '' when it is a candidate."""
    if options.only and not any(fold(q) in fold(row.location.name) for q in options.only):
        return "name filter"
    if options.under is not None and not is_under(row.location, options.under):
        return "folder filter"
    return ""


def track_lag(path: Path, options: Options) -> tuple[int | None, str]:
    lag, source = decoder_lag(path)
    if lag is None and source == "no LAME header" and options.mp3_lag_frames is not None:
        return options.mp3_lag_frames, "override"
    return lag, source


def own_grid_history(row: TrackRow, beats, lag: int, halve: bool, halve_above: float) -> str:
    """How a stored forro-beats grid from the same model relates to the grids it could have written:
    'halving changed', 'shifted' (moved half a beat) or 'edited'."""
    stored = bytes(row.beats)
    choices = [(halve, halve_above), (not halve, halve_above)]
    if "|halved=1" in row.beats_sub_version:
        choices.append((True, None))  # written when halving took the whole track
    for halve_it, above in choices:
        try:
            grid = build_grid(beats.times, beats.numbers, halve_it, halve_above=above)
        except Exception:
            continue
        if (halve_it, above) != (halve, halve_above) and grid_times(grid, row, lag)[2] == stored:
            return "halving changed"
        if grid_times(shift_half_beat(grid), row, lag)[2] == stored:
            return "shifted"
    return "edited"


def same_inside_span(stored: np.ndarray, new: np.ndarray, tolerance: float = EDGE_TOLERANCE) -> bool:
    """Whether the stored beats inside the new grid's span [first, last new beat] are the new beats:
    as many, each within tolerance of one. Beats outside the span (the edges) may differ."""
    if len(new) == 0:
        return False
    inside = stored[(stored >= new[0] - tolerance) & (stored <= new[-1] + tolerance)]
    if len(inside) != len(new):
        return False
    nearest = np.clip(np.searchsorted(new, inside), 1, len(new) - 1)
    gap = np.minimum(np.abs(inside - new[nearest - 1]), np.abs(inside - new[nearest]))
    return bool(np.all(gap <= tolerance))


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


def plan_track(row: TrackRow, provider, options: Options) -> dict:
    """One plan row: action 'write' or 'skip', with the reason and the new grid's numbers.

    provider.beats_for(path) returns Beats, or None when there are none for the track;
    provider.model_stem names the model in the sub_version written.
    """
    out = {"track": row.location.stem, "path": str(row.location), "old_version": row.beats_version,
           "old_bpm": f"{row.bpm:.3f}" if row.bpm else ""}
    if not row.location.is_file():
        return {**out, "action": "skip", "reason": "file not found"}
    lag, source = track_lag(row.location, options)
    out.update(lag_frames="" if lag is None else lag, lag_source=source)
    if source == "unsupported format":
        return {**out, "action": "skip", "reason": "unsupported format"}
    if lag is None:
        return {**out, "action": "skip", "reason": "decoder offset unknown"}
    if row.bpm_lock and not options.include_locked:
        return {**out, "action": "skip", "reason": "BPM locked"}
    try:
        beats = provider.beats_for(row.location)
    except DecodeError:
        return {**out, "action": "skip", "reason": "cannot decode"}
    if beats is None:
        return {**out, "action": "skip", "reason": "no beats file"}
    if len(beats.times) < MIN_BEATS:
        return {**out, "action": "skip", "reason": "too few beats"}

    grid = build_grid(beats.times, beats.numbers, True, halve_above=options.halve_above)
    halve = grid.halved
    irregular = irregular_halving(build_grid(beats.times, beats.numbers, False).times, grid) if halve else ""
    if irregular:
        return {**out, "action": "skip", "reason": f"halving gave an irregular grid ({irregular})"}
    new_times, version, blob = grid_times(grid, row, lag)
    stored = row.beat_times(lag)
    agree = agreement(stored, new_times, AGREEMENT_WINDOW)
    sub_version = (f"beat_this={provider.model_stem}|forro_beats={__version__}" + ("|halved=1" if halve else "")
                   + f"|sha={blob_sha(blob)}")
    out.update({
        "new_version": version, "new_bpm": f"{grid.bpm:.3f}", "halved": int(halve),
        "coverage": round(grid.coverage, 3), "regions": grid.regions, "agreement_f": round(agree, 3),
        "sub_version": sub_version, "_blob": blob, "_bpm": grid.bpm,
    })
    if blob == bytes(row.beats):
        return {**out, "action": "skip", "reason": "unchanged"}
    if OURS in row.beats_sub_version:
        found = STORED_MODEL.search(row.beats_sub_version)
        model = found.group(1) if found else "unknown"
        if model != provider.model_stem:
            if not options.replace_other_models:
                return {**out, "action": "skip", "reason": f"written by forro-beats with model {model}, kept"}
        else:
            # Our own untouched grids are replaced whatever the agreement; edited ones are the user's.
            reason = own_grid_reason(row, beats, lag, halve, options, stored, new_times)
            if reason.startswith("replacing"):
                return {**out, "action": "write", "reason": reason}
            elif not options.include_edited:
                return {**out, "action": "skip", "reason": reason}
    if agree >= options.max_agreement:
        return {**out, "action": "skip", "reason": "current grid already agrees"}
    return {**out, "action": "write", "reason": ""}


def own_grid_reason(row: TrackRow, beats, lag: int, halve: bool, options: Options, stored: np.ndarray,
                    new_times: np.ndarray) -> str:
    """For a grid forro-beats wrote with the same model: a 'replacing ...' reason when it is still
    ours as written, else why it is kept (the user edited it)."""
    edited = "edited in Mixxx after forro-beats wrote it"
    shifted = "moved half a beat after forro-beats wrote it, kept"
    found = STORED_SHA.search(row.beats_sub_version)
    if found:
        if found.group(1) == blob_sha(row.beats):
            return "replacing an older forro-beats grid"
        history = own_grid_history(row, beats, lag, halve, options.halve_above)
        return shifted if history == "shifted" else edited
    history = own_grid_history(row, beats, lag, halve, options.halve_above)
    if history == "halving changed":
        return "replacing a forro-beats grid: halving changed"
    if history == "shifted":
        return shifted
    if same_inside_span(stored, new_times):
        return "replacing an older forro-beats grid (edges only)"
    return edited


def plan_library(rows: list[TrackRow], provider, options: Options, progress=None) -> list[dict]:
    """Plan rows for every track; filtered-out tracks are listed as skips without analysis."""
    plan, candidates = [], []
    for row in rows:
        reason = selected(row, options)
        if reason:
            plan.append({"track": row.location.stem, "path": str(row.location), "action": "skip",
                         "reason": reason, "old_version": row.beats_version})
        else:
            candidates.append(row)
    if options.limit is not None:
        for row in candidates[options.limit:]:
            plan.append({"track": row.location.stem, "path": str(row.location), "action": "skip",
                         "reason": "over --limit", "old_version": row.beats_version})
        candidates = candidates[:options.limit]
    for i, row in enumerate(candidates, 1):
        p = plan_track(row, provider, options)
        if progress:
            progress(i, len(candidates), p)
        plan.append(p)
    return plan


def write_plan(plan: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: Excel on Windows shows accents only with the byte-order mark
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=PLAN_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(plan)


GRID_COLUMNS = ("bpm", "bpm_lock", "beats_version", "beats_sub_version", "beats")


def stored_values(db: sqlite3.Connection) -> dict[int, dict]:
    """The grid columns of every library row as stored (NULLs kept), by library id."""
    rows = db.execute(f"SELECT id, {', '.join(GRID_COLUMNS)} FROM library")
    return {r[0]: dict(zip(GRID_COLUMNS, r[1:])) for r in rows}


def _same(a, b) -> bool:
    norm = (lambda v: bytes(v) if isinstance(v, (bytearray, memoryview)) else v)
    return norm(a) == norm(b)


def build_changeset(plan: list[dict], rows: dict[Path, TrackRow], stored: dict[int, dict], lock: bool,
                    description: str = "forro-beats grids") -> Changeset:
    """The plan's 'write' rows as library changes from their stored values; bpm_lock only with lock."""
    changes = []
    for p in plan:
        if p["action"] != "write":
            continue
        row = rows[Path(p["path"])]
        old = stored[row.id]
        new = {"bpm": p["_bpm"], "beats_version": p["new_version"], "beats_sub_version": p["sub_version"],
               "beats": p["_blob"]}
        if lock:
            new["bpm_lock"] = 1
        changes += [Change("library", "id", row.id, column, old[column], value)
                    for column, value in new.items() if not _same(old[column], value)]
    return Changeset(description, changes)
