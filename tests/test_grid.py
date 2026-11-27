import numpy as np
import pytest

from forro_beats.grid import build_grid, constant_grid_first_frame, mixxx_frames

IBI = 60.0 / 107


def numbered(times, k=2):
    return np.arange(len(times)) % k + 1


def test_steady_track_gives_constant_grid_and_drops_syncopation_beats():
    beats = 2.0 + IBI * np.arange(200)
    extra = beats[10::7] - IBI / 4  # tracker also fires on the sixteenth before some beats
    times = np.sort(np.concatenate([beats, extra]))
    nums = np.ones(len(times), int) * 2
    nums[np.isin(times, beats[::2])] = 1
    g = build_grid(times, nums, halve_tempo=False)
    assert g.constant and g.dropped == len(extra)
    assert g.bpm == pytest.approx(107, abs=0.01)
    assert (g.anchor - 2.0) / IBI == pytest.approx(round((g.anchor - 2.0) / IBI), abs=1e-6)


def test_drifting_band_gets_tempo_following_grid():
    ibi = np.linspace(0.62, 0.60, 300)  # live band speeding up by 3 %
    times = 1.0 + np.concatenate([[0], np.cumsum(ibi)])
    g = build_grid(times, numbered(times), halve_tempo=False)
    assert not g.constant
    assert np.max(np.abs(g.times - times)) < 0.026


def test_halving_keeps_the_downbeat_parity():
    eighths = 1.0 + (IBI / 2) * np.arange(160)
    nums = np.arange(160) % 4 + 1  # tracker counts 4 eighths per bar, beat 1 on index 0
    g = build_grid(eighths, nums, halve_tempo=True)
    assert g.bpm == pytest.approx(107, abs=0.01)
    assert g.anchor == pytest.approx(1.0, abs=1e-6)


def test_frames_move_into_mixxx_timeline():
    # libsndfile drops the 1105-frame encoder delay that Mixxx keeps, so Mixxx frames are later
    assert mixxx_frames([1.0], 48000, -1105)[0] == 48000 + 1105
    g = build_grid(1.0 + IBI * np.arange(64), numbered(1.0 + IBI * np.arange(64)), False)
    first = constant_grid_first_frame(g, 48000, -1105)
    assert 0 <= first < 48000 * IBI


def test_cues_half_a_beat_off_move_the_grid():
    from forro_beats.grid import cue_phase, shift_half_beat

    beats = 1.0 + IBI * np.arange(100)
    cues = beats[10:40:2] + IBI / 2 + 0.01  # the user's beat-1 marks, between grid beats
    assert abs(cue_phase(beats, cues)) == pytest.approx(0.5, abs=0.03)
    g = build_grid(beats + 0.0, numbered(beats), halve_tempo=False)
    moved = shift_half_beat(g)
    assert abs(cue_phase(moved.times, cues)) < 0.05


def doubled(times, spans):
    """The tracker counting double inside spans (seconds): a beat added halfway between beats there."""
    mids = times[:-1] + np.diff(times) / 2
    inside = np.zeros(len(mids), dtype=bool)
    for start, end in spans:
        inside |= (mids > start) & (mids < end)
    return np.sort(np.concatenate([times, mids[inside]]))


@pytest.mark.parametrize("with_downbeats", [True, False])
def test_only_the_stretches_counted_double_are_halved(with_downbeats):
    beats = 1.0 + 60.0 / 77 * np.arange(260)  # a xote at 77 BPM, about 200 s
    times = doubled(beats, [(40, 60), (120, 140)])
    nums = None
    if with_downbeats:
        nums = np.full(len(times), 2)
        nums[np.isin(times, beats[::2])] = 1
    assert (60 / np.diff(build_grid(times, nums, True).times)).min() < 45  # halving it all
    g = build_grid(times, nums, True, halve_above=130.0)
    assert g.halved and len(g.halved_spans) == 2
    bpm = 60 / np.diff(g.times)
    assert bpm.min() > 60 and bpm.max() < 100
    assert len(g.times) == len(beats) and np.max(np.abs(g.times - beats)) < 1e-6


def test_a_track_counted_double_throughout_is_halved_as_before():
    beats = 1.0 + 60.0 / 75 * np.arange(200)
    times = doubled(beats, [(0, 1000)])
    g = build_grid(times, numbered(times, 4), True, halve_above=130.0)
    assert g.halved and g.bpm == pytest.approx(75, abs=0.01)
    whole = build_grid(times, numbered(times, 4), True)
    assert np.array_equal(g.times, whole.times) and g.anchor == whole.anchor


def test_a_track_never_above_the_limit_is_left_alone():
    times = 1.0 + 0.6 * np.arange(300)  # 100 BPM
    g = build_grid(times, numbered(times), True, halve_above=130.0)
    plain = build_grid(times, numbered(times), False)
    assert not g.halved and g.halved_spans == []
    assert np.array_equal(g.times, plain.times) and g.bpm == plain.bpm and g.anchor == plain.anchor


def mixxx_local_bpm(times, span=4):
    """Mixxx's local BPM at each beat: the 2 * span beats around it (BpmControl::updateLocalBpm)."""
    lo = np.clip(np.arange(len(times)) - span, 0, max(0, len(times) - 1 - 2 * span))
    hi = np.minimum(lo + 2 * span, len(times) - 1)
    return 60.0 * (hi - lo) / (times[hi] - times[lo])


def test_an_irregular_intro_gets_no_invented_beats():
    # Beat This! before the band comes in: extra beats a sixteenth apart and a 0.56 s gap first.
    intro = np.array([0.26, 0.82, 0.94, 1.28, 1.42, 1.84, 1.98, 2.10, 2.44, 2.54, 2.68])
    beats = 3.0 + IBI * np.arange(150)
    times = np.concatenate([intro, beats])
    g = build_grid(times, numbered(times), True, halve_above=130.0)
    assert np.isin(g.times[g.times < 3.0], intro).all()
    assert g.filled == 0
    assert mixxx_local_bpm(g.times).max() < 140
    assert g.times[0] <= 3.0 and np.isin(beats, g.times).all()


def test_a_steady_track_keeps_every_beat():
    rng = np.random.default_rng(0)
    beats = np.round(1.0 + IBI * np.arange(300) + rng.normal(0, 0.008, 300), 2)  # 50 fps, like Beat This!
    extra = beats[10::9] - 0.14
    times = np.sort(np.concatenate([beats, extra]))
    g = build_grid(times, numbered(times), True, halve_above=130.0)
    assert g.dropped == len(extra) and g.filled == 0
    assert np.array_equal(g.times, beats)


def test_a_single_missing_beat_in_a_steady_section_is_filled():
    beats = 1.0 + IBI * np.arange(200)
    times = np.delete(beats, 120)
    g = build_grid(times, numbered(times), True, halve_above=130.0)
    assert g.filled == 1 and len(g.times) == len(beats)
    assert np.max(np.abs(g.times - beats)) < 1e-6
