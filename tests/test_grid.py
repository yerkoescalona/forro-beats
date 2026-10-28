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
