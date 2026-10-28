"""Turn Beat This! beats into the grid Mixxx should store.

Extra beats (a second beat a sixteenth away, on the syncopated hit) are dropped, single
missing beats filled, xote optionally halved to the user's level, and the result is either
one constant grid (studio tracks) or every beat (tracks whose tempo moves).
"""

from dataclasses import dataclass

import numpy as np

EXTRA_BEAT_RATIO = 0.6
# A beat belongs to a straight grid if it is within 25 ms of it (Mixxx uses the same tolerance
# for its constant regions, src/track/beatutils.cpp).
GRID_TOLERANCE = 0.025
CONSTANT_MIN_COVERAGE = 0.9  # share of beats on one straight grid to store a constant grid


@dataclass
class Grid:
    times: np.ndarray        # every beat, seconds, Beat This! (libsndfile) timeline, ironed
    downbeats: np.ndarray    # bool per beat
    constant: bool
    bpm: float
    anchor: float            # a beat-1 time the constant grid passes through
    coverage: float          # share of beats within GRID_TOLERANCE of one straight grid
    regions: int             # straight-tempo regions found
    dropped: int
    filled: int
    halved: bool


def _local_ibi(times: np.ndarray, i: int, width: int = 8) -> float:
    lo, hi = max(0, i - width), min(len(times) - 1, i + width)
    return float(np.median(np.diff(times[lo:hi + 1])))


def drop_extra_beats(times: np.ndarray, ones: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Of two beats closer than 0.6 of a beat, keep the one that continues the previous spacing."""
    keep_t, keep_1, dropped = [times[0]], [ones[0]], 0
    for i in range(1, len(times)):
        t, ibi = times[i], _local_ibi(times, i)
        if t - keep_t[-1] >= EXTRA_BEAT_RATIO * ibi:
            keep_t.append(t)
            keep_1.append(ones[i])
            continue
        dropped += 1
        if len(keep_t) >= 2:
            expected = keep_t[-2] + ibi
            if abs(t - expected) < abs(keep_t[-1] - expected):
                keep_t[-1], keep_1[-1] = t, ones[i] or keep_1[-1]
    return np.array(keep_t), np.array(keep_1, dtype=bool), dropped


def fill_missing_beats(times: np.ndarray, ones: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    out_t, out_1, filled = [times[0]], [ones[0]], 0
    for i in range(1, len(times)):
        gap, ibi = times[i] - out_t[-1], _local_ibi(times, i)
        k = int(round(gap / ibi))
        if k >= 2 and abs(gap / k - ibi) < 0.2 * ibi:
            out_t.extend(out_t[-1] + gap * np.arange(1, k) / k)
            out_1.extend([False] * (k - 1))
            filled += k - 1
        out_t.append(times[i])
        out_1.append(ones[i])
    return np.array(out_t), np.array(out_1, dtype=bool), filled


def halve(times: np.ndarray, ones: np.ndarray, window: int = 16) -> tuple[np.ndarray, np.ndarray]:
    """Keep every other beat. Which half is decided locally, by the parity most beat-1s have
    within +-window beats, because a tracker's bar counting can flip parity part-way."""
    idx = np.arange(len(times))
    keep = np.zeros(len(times), dtype=bool)
    for i in idx:
        lo, hi = max(0, i - window), min(len(times), i + window + 1)
        local = idx[lo:hi][ones[lo:hi]]
        parity = int(np.bincount(local % 2, minlength=2).argmax()) if len(local) else 0
        keep[i] = i % 2 == parity
    kept_t, kept_1 = times[keep], ones[keep]
    # A parity switch leaves two kept beats one tracker beat apart; drop the second.
    spacing = np.diff(kept_t, prepend=-np.inf) > 1.5 * np.median(np.diff(times))
    spacing[0] = True
    return kept_t[spacing], kept_1[spacing]


def mark_beat_ones(times: np.ndarray, ones: np.ndarray, user_ones: np.ndarray, window: float = 0.07):
    """Within the span the user tapped, beat 1 is where the user put it."""
    if not len(user_ones):
        return ones
    span = (times >= user_ones[0] - 1.0) & (times <= user_ones[-1] + 1.0)
    nearest = np.min(np.abs(times[:, None] - user_ones[None, :]), axis=1) <= window
    return np.where(span, nearest, ones)


def straight_regions(times: np.ndarray) -> list[tuple[int, int, np.ndarray]]:
    """Split beats into runs that each fit one straight grid within GRID_TOLERANCE.

    Returns (start, end, (period, offset)) per run, beats start..end-1, fitted on the run index.
    """
    regions, start, n = [], 0, len(times)
    while start < n:
        end, fit = start + 1, np.array([0.0, times[start]])
        while end < n:
            idx = np.arange(end + 1 - start)
            trial = np.polyfit(idx, times[start:end + 1], 1) if len(idx) >= 2 else fit
            if len(idx) >= 3 and np.max(np.abs(times[start:end + 1] - np.polyval(trial, idx))) > GRID_TOLERANCE:
                break
            fit, end = trial, end + 1
        regions.append((start, end, fit))
        start = end
    return regions


def build_grid(times: np.ndarray, numbers: np.ndarray | None, halve_tempo: bool,
               user_ones: np.ndarray | None = None) -> Grid:
    ones = numbers == 1 if numbers is not None else np.zeros(len(times), dtype=bool)
    times, ones, dropped = drop_extra_beats(np.asarray(times, float), ones)
    times, ones, filled = fill_missing_beats(times, ones)
    if user_ones is not None:
        ones = mark_beat_ones(times, ones, user_ones)
    if halve_tempo:
        times, ones = halve(times, ones)

    regions = straight_regions(times)
    # Test the longest straight run as one grid for the whole track.
    start, end, (period, offset) = max(regions, key=lambda r: r[1] - r[0])
    k = np.round((times - offset) / period)
    on_grid = np.abs(times - (offset + k * period)) <= GRID_TOLERANCE
    if on_grid.sum() >= 3:
        period, offset = np.polyfit(k[on_grid], times[on_grid], 1)
        on_grid = np.abs(times - (offset + k * period)) <= GRID_TOLERANCE
    coverage = float(on_grid.mean())
    constant = coverage >= CONSTANT_MIN_COVERAGE

    if constant:
        ones_on = np.flatnonzero(ones & on_grid)
        first_one = ones_on[0] if len(ones_on) else int(np.flatnonzero(on_grid)[0])
        anchor = float(offset + k[first_one] * period)
        ironed = times
    else:
        ironed = times.copy()
        for s, e, fit in regions:
            if e - s >= 4:
                ironed[s:e] = np.polyval(fit, np.arange(e - s))
        anchor = float(ironed[np.flatnonzero(ones)[0]] if ones.any() else ironed[0])
        period = float(np.median(np.diff(ironed)))
    return Grid(ironed, ones, constant, 60.0 / period, anchor, coverage, len(regions),
                dropped, filled, halve_tempo)


def mixxx_frames(seconds, sample_rate: int, lag_frames: int) -> np.ndarray:
    """Beat This! timeline to Mixxx frames; lag = libsndfile frame minus Mixxx frame (MP3: -1105)."""
    return np.floor(np.asarray(seconds) * sample_rate - lag_frames).astype(np.int64)


def constant_grid_first_frame(grid: Grid, sample_rate: int, lag_frames: int) -> int:
    """First beat at or after frame 0, as Mixxx stores it (the grid runs on in both directions)."""
    period_frames = sample_rate * 60.0 / grid.bpm
    anchor = grid.anchor * sample_rate - lag_frames
    return int(np.floor(anchor - np.floor(anchor / period_frames) * period_frames))


def cue_phase(beats: np.ndarray, cues: np.ndarray) -> float:
    """Circular mean position of the cues between grid beats, in beats, in (-0.5, 0.5]."""
    cues = cues[(cues > beats[0]) & (cues < beats[-1])]
    if not len(cues):
        return float("nan")
    i = np.searchsorted(beats, cues, side="right") - 1
    phi = (cues - beats[i]) / (beats[i + 1] - beats[i])
    angle = np.angle(np.mean(np.exp(2j * np.pi * phi))) / (2 * np.pi)
    return 0.5 if angle <= -0.5 else float(angle)


def shift_half_beat(grid: Grid) -> Grid:
    """The same grid moved by half a beat: midpoints for a tempo-following grid."""
    times = grid.times[:-1] + np.diff(grid.times) / 2
    anchor = grid.anchor + 30.0 / grid.bpm
    return Grid(times, np.zeros(len(times), dtype=bool), grid.constant, grid.bpm, anchor, grid.coverage,
                grid.regions, grid.dropped, grid.filled, grid.halved)
