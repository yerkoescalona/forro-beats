"""Turn Beat This! beats into the grid Mixxx should store.

Extra beats (a second beat a sixteenth away, on the syncopated hit) are dropped, single
missing beats filled, xote optionally halved to the user's level, beats before and after the
steady pulse dropped, and the result is either one constant grid (studio tracks) or every beat
(tracks whose tempo moves).
"""

from dataclasses import dataclass, field

import numpy as np

EXTRA_BEAT_RATIO = 0.6
# A beat belongs to a straight grid if it is within 25 ms of it (Mixxx uses the same tolerance
# for its constant regions, src/track/beatutils.cpp).
GRID_TOLERANCE = 0.025
CONSTANT_MIN_COVERAGE = 0.9  # share of beats on one straight grid to store a constant grid
LOCAL_IBIS = 9       # intervals in the rolling median that gives the local tempo
HALVE_MIN_S = 8.0    # halving needs one stretch this long above the halving tempo
DOUBLE_TOL = 0.2     # octaves: a fast stretch 1.74 times the tempo around it counts double
BEAT1_MAJORITY = 2 / 3  # share of nearby beat-1s that must agree to choose which half to keep
LEVEL_TOL = 0.25     # octaves: a local tempo this close to the reference, its double or half is in
                     # level; x1.5, x3 and x4 are not, a drifting live band is
REGULAR_TOL = 0.15   # an interval this close to the local one, relatively, is regular
REGULAR_SHARE = 0.6  # share of regular intervals that makes a stretch regular
STEADY_BEATS = 8     # the steady pulse starts and ends with a run of this many beats
STEADY_TOL_S, STEADY_TOL = 0.05, 0.1  # adjacent intervals in a run differ by at most max(s, share)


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
    halved_spans: list[tuple[float, float]] = field(default_factory=list)  # seconds, where halved


def _local_ibi(times: np.ndarray, i: int, width: int = 8) -> float:
    lo, hi = max(0, i - width), min(len(times) - 1, i + width)
    return float(np.median(np.diff(times[lo:hi + 1])))


def dominant_ibi(times: np.ndarray) -> float:
    """The inter-beat interval holding most of the track's time: a reference tempo that stretches
    counted double or irregular intros do not pull, as they do a median over beats."""
    ibis = np.diff(times)
    ibis = ibis[ibis > 0]
    if not len(ibis):
        return float("nan")
    logs = np.log2(ibis)
    hist, edges = np.histogram(logs, np.arange(logs.min() - 0.05, logs.max() + 0.1, 0.05), weights=ibis)
    centre = (edges[:-1] + edges[1:]) / 2
    mode = centre[np.argmax(np.convolve(hist, np.ones(3), "same"))]
    return float(np.median(ibis[np.abs(logs - mode) < 0.1]))


def in_level(ibi: float, ref: float) -> bool:
    """ibi is the reference interval, its double or its half."""
    return bool(np.min(np.abs(np.log2(ibi / ref) - np.array([-1.0, 0.0, 1.0]))) <= LEVEL_TOL)


def _regular(ibis: np.ndarray, ibi: float, gaps: bool = False) -> bool:
    """Most intervals are ibi (or, with gaps, whole multiples of it)."""
    q = ibis / ibi
    if gaps:
        q = q / np.maximum(1, np.round(q))
    return len(ibis) > 0 and np.mean(np.abs(q - 1) <= REGULAR_TOL) >= REGULAR_SHARE


def drop_extra_beats(times: np.ndarray, ones: np.ndarray, ref: float | None = None,
                     steady: tuple[float, float] = (np.inf, -np.inf)) -> tuple[np.ndarray, np.ndarray, int]:
    """Of two beats closer than 0.6 of a beat, keep the one that continues the previous spacing.
    A beat is the local interval; outside the steady span (seconds), it is the level of the reference
    ref nearest to it (ref, its half or double) where neither the local interval nor most intervals
    around are in level with ref and they are irregular (an intro without a steady pulse, where the
    extra beats pull the local median)."""
    keep_t, keep_1, dropped = [times[0]], [ones[0]], 0
    for i in range(1, len(times)):
        t, ibi = times[i], _local_ibi(times, i)
        if ref is not None and not steady[0] <= t <= steady[1] and not in_level(ibi, ref):
            around = np.diff(times[max(0, i - 8):min(len(times) - 1, i + 8) + 1])
            if not _regular(around, ibi) and np.mean([in_level(x, ref) for x in around]) < REGULAR_SHARE:
                ibi = ref * 2.0 ** np.clip(np.round(np.log2(ibi / ref)), -1, 1)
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


def fill_missing_beats(times: np.ndarray, ones: np.ndarray, ref: float | None = None,
                       steady: tuple[float, float] = (np.inf, -np.inf)) -> tuple[np.ndarray, np.ndarray, int]:
    """Fill a gap of whole beats at the local interval. Outside the steady span (seconds), only where
    that interval is in level with the reference ref and the intervals around the gap are regular:
    never from the spacing of an irregular intro or outro."""
    out_t, out_1, filled = [times[0]], [ones[0]], 0
    ibis = np.diff(times)
    for i in range(1, len(times)):
        gap, ibi = times[i] - out_t[-1], _local_ibi(times, i)
        k = int(round(gap / ibi))
        if ref is not None and k >= 2 and not steady[0] <= out_t[-1] <= times[i] <= steady[1]:
            around = np.delete(ibis[max(0, i - 9):i + 8], min(i - 1, 8))
            k = k if in_level(ibi, ref) and _regular(around, ibi, gaps=True) else 0
        if k >= 2 and abs(gap / k - ibi) < 0.2 * ibi:
            out_t.extend(out_t[-1] + gap * np.arange(1, k) / k)
            out_1.extend([False] * (k - 1))
            filled += k - 1
        out_t.append(times[i])
        out_1.append(ones[i])
    return np.array(out_t), np.array(out_1, dtype=bool), filled


def steady_span(times: np.ndarray) -> tuple[int, int]:
    """(a, b): beats a..b-1 run from the first to the last run of STEADY_BEATS beats whose adjacent
    intervals agree; the whole track when there is no such run."""
    ibis = np.diff(times)
    agree = np.abs(np.diff(ibis)) <= np.maximum(STEADY_TOL_S, STEADY_TOL * ibis[:-1])
    # Beats i..i+STEADY_BEATS-1 are a run when the STEADY_BEATS-2 interval pairs among them agree.
    need = STEADY_BEATS - 2
    if len(agree) < need:
        return 0, len(times)
    runs = np.flatnonzero(np.convolve(agree, np.ones(need, dtype=int), "valid") == need)
    if not len(runs):
        return 0, len(times)
    return int(runs[0]), int(runs[-1]) + STEADY_BEATS


def local_bpm(times: np.ndarray) -> np.ndarray:
    """Tempo at each beat interval: the median of the LOCAL_IBIS intervals around it."""
    ibis, half = np.diff(times), LOCAL_IBIS // 2
    return np.array([60.0 / np.median(ibis[max(0, i - half):i + half + 1]) for i in range(len(ibis))])


def fast_stretches(times: np.ndarray, above: float) -> list[tuple[int, int]]:
    """(a, b) per run of beats whose local tempo is above `above` BPM: beats a..b inclusive."""
    if len(times) < 2:
        return []
    fast = np.concatenate([[0], local_bpm(times) > above, [0]]).astype(int)
    edges = np.flatnonzero(np.diff(fast))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2])]


def double_stretches(times: np.ndarray, above: float, reach: int = 16) -> list[tuple[int, int]]:
    """The fast_stretches at least about twice the tempo of the slower beats within `reach` intervals
    around them (all of them, when there are none): a tracker counting double, not a stretch a bit
    off tempo or in triplets."""
    stretches = fast_stretches(times, above)
    if not stretches:
        return []
    bpm = local_bpm(times)
    slow = np.ones(len(bpm), dtype=bool)
    for a, b in stretches:
        slow[a:b] = False
    out = []
    for a, b in stretches:
        near = np.r_[max(0, a - reach):a, b:min(len(bpm), b + reach)]
        near = near[slow[near]]
        if not len(near) or np.log2(np.median(bpm[a:b]) / np.median(bpm[near])) >= 1 - DOUBLE_TOL:
            out.append((a, b))
    return out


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


def halve_stretches(times: np.ndarray, ones: np.ndarray, above: float,
                    window: int = 16) -> tuple[np.ndarray, np.ndarray, list[tuple[float, float]]]:
    """Keep every other tracker beat in the double_stretches above `above` BPM, once one of them
    lasts HALVE_MIN_S; the rest of the track is left as it is. Returns the beats and the halved spans
    in seconds.

    Which half is decided locally: the parity of the beat-1s within +-window beats when at least
    BEAT1_MAJORITY of them agree, else the half that lands on the nearest boundary beat, so the kept
    beats continue the neighbouring stretch."""
    n = len(times)
    stretches = double_stretches(times, above)
    if not any(times[b] - times[a] >= HALVE_MIN_S for a, b in stretches):
        return times, ones, []
    keep = np.ones(n, dtype=bool)
    for a, b in stretches:
        ibis = np.diff(times[a:b + 1])
        steps = np.maximum(1, np.round(ibis / np.median(ibis))).astype(int)
        # Tracker beats counted through intervals that are already at the slower level; beats next
        # to such an interval are kept whatever their parity.
        pos = a + np.concatenate([[0], np.cumsum(steps)])
        slow = np.zeros(len(pos), dtype=bool)
        slow[:-1] |= steps >= 2
        slow[1:] |= steps >= 2
        marks = pos[ones[a:b + 1]]
        last = -2
        for i, p, at_slow in zip(range(a, b + 1), pos, slow):
            votes = np.bincount(marks[np.abs(marks - p) <= window] % 2, minlength=2)
            if votes.max() > 0 and votes.max() >= BEAT1_MAJORITY * votes.sum():
                parity = int(votes.argmax())
            elif b < n - 1 and (a == 0 or b - i < i - a):
                parity = pos[-1] % 2
            else:
                parity = a % 2
            # A parity switch would keep two beats one tracker beat apart; keep the first.
            keep[i] = (at_slow or p % 2 == parity) and p - last >= 2
            last = p if keep[i] else last
    spans = [(float(times[a]), float(times[b])) for a, b in stretches]
    return times[keep], ones[keep], spans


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
               user_ones: np.ndarray | None = None, halve_above: float | None = None) -> Grid:
    """halve_tempo halves the stretches faster than halve_above BPM, or the whole track when it is None."""
    ones = numbers == 1 if numbers is not None else np.zeros(len(times), dtype=bool)
    times = np.asarray(times, float)
    ref = dominant_ibi(times)
    local, _, _ = drop_extra_beats(times, ones)
    a, b = steady_span(local)
    steady = (local[a], local[b - 1])
    times, ones, dropped = drop_extra_beats(times, ones, ref, steady)
    times, ones, filled = fill_missing_beats(times, ones, ref, steady)
    if user_ones is not None:
        ones = mark_beat_ones(times, ones, user_ones)
    spans = []
    if halve_tempo and halve_above is None:
        spans = [(float(times[0]), float(times[-1]))]
        times, ones = halve(times, ones)
    elif halve_tempo:
        times, ones, spans = halve_stretches(times, ones, halve_above)
    # Mixxx's beat map starts at the first beat it gets: no beats before or after the steady pulse.
    a, b = steady_span(times)
    times, ones, dropped = times[a:b], ones[a:b], dropped + a + len(times) - b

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
                dropped, filled, bool(spans), spans)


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
                grid.regions, grid.dropped, grid.filled, grid.halved, grid.halved_spans)
