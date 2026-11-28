import csv
import sqlite3

import numpy as np
import pytest
from conftest import FakeProvider, add_track, make_db, mp3_bytes, steady_beats

from forro_beats import __version__
from forro_beats.beatfile import Beats

from forro_beats.mixxx import gateway
from forro_beats.mixxx.library import connect_read_only, read_tracks
from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, decode, encode_beat_grid, encode_beat_map
from forro_beats.mixxx.writer import (Options, blob_sha, build_changeset, plan_library, plan_track, stored_values,
                                      write_plan)

OURS = f"beat_this=fake|forro_beats={__version__}"


def ours(p, halved=False):
    """The sub_version written for plan row p."""
    return OURS + ("|halved=1" if halved else "") + f"|sha={blob_sha(p['_blob'])}"


@pytest.fixture
def lib(tmp_path):
    db = make_db(tmp_path / "mixxxdb.sqlite")
    yield tmp_path, db
    db.close()


def mp3(directory, name, **kwargs):
    path = directory / name
    path.write_bytes(mp3_bytes(**kwargs))
    return path


def rows(db):
    return list(read_tracks(db).values())


def one(db, provider=None, **options):
    (row,) = rows(db)
    return plan_track(row, provider or FakeProvider(default=steady_beats()), Options(**options))


def test_new_grid_is_written(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    p = one(db)
    assert (p["action"], p["reason"]) == ("write", "")
    assert p["lag_frames"] == -1105 and p["lag_source"] == "lame-header"
    assert p["new_version"] == BEAT_GRID and float(p["new_bpm"]) == pytest.approx(107, abs=0.01)
    assert p["sub_version"] == ours(p) and p["halved"] == 0
    # Mixxx keeps the 1105-frame delay: its first beat is later than Beat This!'s 2.0 s
    first = decode(BEAT_GRID, p["_blob"])["first_frame"]
    period = 44100 * 60 / 107
    offset = (first - (2.0 * 44100 + 1105)) % period
    assert min(offset, period - offset) < 1


def test_our_grid_left_as_is_is_unchanged(lib):
    tmp, db = lib
    path = mp3(tmp, "a.mp3")
    add_track(db, path)
    blob = one(db)["_blob"]
    db.execute("UPDATE library SET beats_version = ?, beats_sub_version = ?, beats = ?, bpm = 107",
               (BEAT_GRID, OURS, blob))
    db.commit()
    assert one(db)["reason"] == "unchanged"


def test_our_grid_edited_in_mixxx_is_kept(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"), bpm=100, version=BEAT_GRID, sub_version=OURS,
              beats=encode_beat_grid(100.0, 1234))
    assert one(db)["reason"] == "edited in Mixxx after forro-beats wrote it"
    assert one(db, include_edited=True)["action"] == "write"


def test_locked(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"), lock=1)
    assert one(db)["reason"] == "BPM locked"
    assert one(db, include_locked=True)["action"] == "write"


def test_missing_file_and_unsupported_format(lib):
    tmp, db = lib
    add_track(db, tmp / "gone.mp3")
    (tmp / "b.m4a").write_bytes(b"\0" * 100)
    add_track(db, tmp / "b.m4a")
    provider = FakeProvider(default=steady_beats())
    plan = plan_library(rows(db), provider, Options())
    assert [p["reason"] for p in plan] == ["file not found", "unsupported format"]
    assert provider.calls == []


def test_unknown_mp3_offset_needs_override(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3", delay=None))
    assert one(db)["reason"] == "decoder offset unknown"
    p = one(db, mp3_lag_frames=-1105)
    assert (p["action"], p["lag_frames"], p["lag_source"]) == ("write", -1105, "override")


def test_above_130_bpm_is_halved(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "xote.mp3"))
    p = one(db, FakeProvider(default=steady_beats(bpm=136, n=400)))
    assert p["halved"] == 1 and float(p["new_bpm"]) == pytest.approx(68, abs=0.01)
    assert p["sub_version"] == ours(p, halved=True)
    p = one(db, FakeProvider(default=steady_beats(bpm=125, n=400)))
    assert p["halved"] == 0
    p = one(db, FakeProvider(default=steady_beats(bpm=125, n=400)), halve_above=120)
    assert p["halved"] == 1


def partly_double(n=260, spans=((40, 60), (120, 140))) -> Beats:
    """A live xote speeding up from 76 to 78 BPM, the tracker counting double inside spans."""
    beats = 2.0 + np.concatenate([[0], np.cumsum(60.0 / np.linspace(76, 78, n - 1))])
    mids = beats[:-1] + np.diff(beats) / 2
    inside = np.any([(mids > a) & (mids < b) for a, b in spans], axis=0)
    times = np.round(np.sort(np.concatenate([beats, mids[inside]])), 6)
    return Beats(times, np.where(np.isin(times, beats[::2]), 1, 2))


def test_only_stretches_above_130_bpm_are_halved(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "xote.mp3"))
    p = one(db, FakeProvider(default=partly_double()))
    assert (p["action"], p["halved"]) == ("write", 1)
    assert float(p["new_bpm"]) == pytest.approx(77, abs=1) and p["sub_version"] == ours(p, halved=True)


def test_our_grid_halved_throughout_is_replaced(lib):
    from forro_beats.grid import build_grid
    from forro_beats.mixxx.writer import grid_times

    tmp, db = lib
    add_track(db, mp3(tmp, "xote.mp3"))
    beats = partly_double(n=300, spans=((0, 100),))  # median above 130: halved throughout before
    (row,) = rows(db)
    version, blob = grid_times(build_grid(beats.times, beats.numbers, True), row, -1105)[1:]
    store(db, version, OURS + "|halved=1", blob)
    p = one(db, FakeProvider(default=beats))
    assert (p["action"], p["reason"], p["halved"]) == ("write", "replacing a forro-beats grid: halving changed", 1)


def test_grid_that_already_agrees_is_kept(lib):
    tmp, db = lib
    path = mp3(tmp, "a.mp3")
    add_track(db, path)
    first = decode(BEAT_GRID, one(db)["_blob"])["first_frame"]
    # Mixxx's own grid, 2 ms away from ours
    db.execute("UPDATE library SET beats_version = ?, beats_sub_version = ?, beats = ?, bpm = 107",
               (BEAT_GRID, "mixxx-beats-1.0", encode_beat_grid(107.0, first + 88)))
    db.commit()
    p = one(db)
    assert p["reason"] == "current grid already agrees" and p["agreement_f"] == 1.0
    assert one(db, max_agreement=1.01)["action"] == "write"


def test_tempo_following_grid_for_a_drifting_band(lib):
    import numpy as np

    from forro_beats.beatfile import Beats

    tmp, db = lib
    add_track(db, mp3(tmp, "live.mp3"))
    ibi = np.linspace(0.62, 0.60, 300)
    times = 1.0 + np.concatenate([[0], np.cumsum(ibi)])
    p = one(db, FakeProvider(default=Beats(times, np.arange(len(times)) % 2 + 1)))
    assert p["action"] == "write" and p["new_version"] == BEAT_MAP


def test_filters_accents_and_plan_csv(lib):
    tmp, db = lib
    name = "Forró de Pé-de-Serra – São João.mp3"
    (tmp / "crate").mkdir()
    add_track(db, mp3(tmp / "crate", name))
    add_track(db, mp3(tmp, "Other.mp3"))
    add_track(db, mp3(tmp / "crate", "Xote.mp3"))
    provider = FakeProvider(default=steady_beats())
    plan = plan_library(rows(db), provider, Options(only=["forro de pe", "SAO JOAO"]))
    assert {p["track"]: p["reason"] for p in plan} == {
        "Forró de Pé-de-Serra – São João": "", "Other": "name filter", "Xote": "name filter"}
    plan = plan_library(rows(db), provider, Options(under=tmp / "crate"))
    assert {p["track"]: p["action"] for p in plan} == {
        "Forró de Pé-de-Serra – São João": "write", "Other": "skip", "Xote": "write"}
    plan = plan_library(rows(db), provider, Options(under=tmp / "crate", limit=1))
    assert [p["reason"] for p in plan] == ["folder filter", "over --limit", ""]

    out = tmp / "plan.csv"
    write_plan(plan, out)
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    with out.open(encoding="utf-8-sig", newline="") as f:
        written = list(csv.DictReader(f))
    assert written[2]["track"] == "Forró de Pé-de-Serra – São João"
    assert list(written[0]) == ["action", "reason", "track", "old_version", "old_bpm", "new_version", "new_bpm",
                                "halved", "coverage", "regions", "agreement_f", "lag_frames", "lag_source",
                                "sub_version", "path"]


def test_no_beats_file(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    assert one(db, FakeProvider())["reason"] == "no beats file"


def apply_plan(tmp, db, lock=False, change=None):
    """Plan, optionally change the library behind the plan's back, then write through the gateway."""
    by_path = read_tracks(db)
    stored = stored_values(db)
    plan = plan_library(list(by_path.values()), FakeProvider(default=steady_beats()), Options())
    if change:
        db.execute(change)
        db.commit()
    db.close()
    changeset = build_changeset(plan, by_path, stored, lock)
    result = gateway.apply(tmp / "mixxxdb.sqlite", changeset, backup_dir=tmp / "backups", log_dir=tmp / "logs")
    return plan, changeset, result


def test_apply_writes_and_logs(tmp_path):
    db = make_db(tmp_path / "mixxxdb.sqlite")
    track = add_track(db, mp3(tmp_path, "a.mp3"), bpm=99.0, version=BEAT_GRID, sub_version="mixxx",
                      beats=encode_beat_grid(99.0, 0))
    plan, changeset, result = apply_plan(tmp_path, db, lock=True)
    assert {c.column for c in changeset.changes} == {"bpm", "bpm_lock", "beats_version", "beats_sub_version",
                                                     "beats"} - {"beats_version"}  # BeatGrid before and after
    assert {c.key for c in result.written} == {track} and result.skipped == []
    check = sqlite3.connect(tmp_path / "mixxxdb.sqlite")
    bpm, sub, blob, lock = check.execute(
        "SELECT bpm, beats_sub_version, beats, bpm_lock FROM library WHERE id = ?", (track,)).fetchone()
    check.close()
    assert (sub, blob, lock) == (ours(plan[0]), plan[0]["_blob"], 1) and bpm == pytest.approx(107, abs=0.01)
    _, logged = gateway.read_log(result.log)
    old = {c.column: c.old for c in logged}
    assert old["beats"] == encode_beat_grid(99.0, 0) and old["beats_sub_version"] == "mixxx" and old["bpm_lock"] == 0


def test_track_changed_after_planning_is_skipped_others_written(tmp_path):
    db = make_db(tmp_path / "mixxxdb.sqlite")
    a = add_track(db, mp3(tmp_path, "a.mp3"), bpm=99.0, version=BEAT_GRID, sub_version="mixxx",
                  beats=encode_beat_grid(99.0, 0))
    b = add_track(db, mp3(tmp_path, "b.mp3"), bpm=99.0, version=BEAT_GRID, sub_version="mixxx",
                  beats=encode_beat_grid(99.0, 0))
    _, _, result = apply_plan(tmp_path, db, change=f"UPDATE library SET beats = x'00' WHERE id = {b}")
    assert {c.key for c in result.written} == {a}
    assert {c.key for c, _ in result.skipped} == {b}
    assert all("beats is" in reason for _, reason in result.skipped)
    check = connect_read_only(tmp_path / "mixxxdb.sqlite")
    try:
        assert check.execute("SELECT beats, bpm FROM library WHERE id = ?", (b,)).fetchone() == (b"\x00", 99.0)
    finally:
        check.close()


def store(db, version, sub_version, blob):
    db.execute("UPDATE library SET beats_version = ?, beats_sub_version = ?, beats = ?, bpm = 100",
               (version, sub_version, blob))
    db.commit()


def other_model_track(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"), bpm=100, version=BEAT_GRID, sub_version="beat_this=final0|forro_beats=1",
              beats=encode_beat_grid(100.0, 1234))
    return db


def test_grid_from_another_model_is_kept(lib):
    db = other_model_track(lib)
    assert one(db)["reason"] == "written by forro-beats with model final0, kept"
    assert one(db, include_edited=True)["reason"] == "written by forro-beats with model final0, kept"


def test_grid_from_another_model_is_replaced_when_asked(lib):
    db = other_model_track(lib)
    p = one(db, replace_other_models=True)
    assert (p["action"], p["reason"]) == ("write", "")


def test_our_grid_with_the_other_halving_choice_is_replaced(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "xote.mp3"))
    provider = FakeProvider(default=steady_beats(bpm=136, n=400))
    unhalved = one(db, provider, halve_above=200)
    assert unhalved["halved"] == 0
    store(db, unhalved["new_version"], "beat_this=fake|forro_beats=1", unhalved["_blob"])
    p = one(db, provider)
    assert (p["action"], p["reason"], p["halved"]) == ("write", "replacing a forro-beats grid: halving changed", 1)
    # our own grid: the agreement check does not apply
    assert one(db, provider, max_agreement=0.5)["action"] == "write"


def test_our_grid_moved_half_a_beat_is_kept(lib):
    from forro_beats.grid import build_grid, shift_half_beat
    from forro_beats.mixxx.writer import grid_times

    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    beats = steady_beats()
    (row,) = rows(db)
    version, blob = grid_times(shift_half_beat(build_grid(beats.times, beats.numbers, False)), row, -1105)[1:]
    store(db, version, OURS, blob)
    assert one(db)["reason"] == "moved half a beat after forro-beats wrote it, kept"
    assert one(db, include_edited=True)["action"] == "write"


def test_our_grid_edited_by_hand_is_still_kept(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    store(db, BEAT_GRID, "beat_this=fake|forro_beats=0.0.1|halved=1", encode_beat_grid(103.0, 777))
    assert one(db)["reason"] == "edited in Mixxx after forro-beats wrote it"
    assert one(db, include_edited=True)["action"] == "write"


def drifting() -> Beats:
    """A band slowing down: written as a tempo-following map."""
    times = 1.0 + np.concatenate([[0], np.cumsum(np.linspace(0.62, 0.60, 300))])
    return Beats(np.round(times, 6), np.arange(len(times)) % 2 + 1)


def test_our_untouched_grid_with_sha_is_replaced_even_when_it_agrees(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    first = decode(BEAT_GRID, one(db)["_blob"])["first_frame"]
    older = encode_beat_grid(107.0, first + 88)  # what an older builder wrote, 2 ms away
    store(db, BEAT_GRID, OURS + f"|sha={blob_sha(older)}", older)
    p = one(db)
    assert (p["action"], p["reason"]) == ("write", "replacing an older forro-beats grid")
    assert p["agreement_f"] == 1.0


def test_our_grid_with_sha_edited_in_mixxx_is_kept(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    written = encode_beat_grid(107.0, 1000)
    store(db, BEAT_GRID, OURS + f"|sha={blob_sha(written)}", encode_beat_grid(107.0, 1500))
    assert one(db)["reason"] == "edited in Mixxx after forro-beats wrote it"
    assert one(db, include_edited=True)["action"] == "write"


def test_our_grid_with_sha_moved_half_a_beat_is_labelled_shifted(lib):
    from forro_beats.grid import build_grid, shift_half_beat
    from forro_beats.mixxx.writer import grid_times

    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    beats = steady_beats()
    (row,) = rows(db)
    version, blob = grid_times(shift_half_beat(build_grid(beats.times, beats.numbers, False)), row, -1105)[1:]
    store(db, version, OURS + "|sha=0123456789ab", blob)
    assert one(db)["reason"] == "moved half a beat after forro-beats wrote it, kept"


def test_legacy_grid_differing_only_at_the_edges_is_replaced(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "live.mp3"))
    provider = FakeProvider(default=drifting())
    new = one(db, provider)
    assert new["new_version"] == BEAT_MAP
    frames = decode(BEAT_MAP, new["_blob"])["frames"]
    period = frames[1] - frames[0]
    older = encode_beat_map([frames[0] - period] + frames + [frames[-1] + period])  # one more beat each end
    store(db, BEAT_MAP, OURS, older)
    p = one(db, provider)
    assert (p["action"], p["reason"]) == ("write", "replacing an older forro-beats grid (edges only)")
    assert p["agreement_f"] >= 0.9


def test_legacy_grid_shifted_15_ms_is_kept_as_edited(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "live.mp3"))
    provider = FakeProvider(default=drifting())
    frames = decode(BEAT_MAP, one(db, provider)["_blob"])["frames"]
    store(db, BEAT_MAP, OURS, encode_beat_map([f + round(0.015 * 44100) for f in frames]))
    assert one(db, provider)["reason"] == "edited in Mixxx after forro-beats wrote it"
    # an edited grid is the user's, so the agreement check applies to it
    assert one(db, provider, include_edited=True)["reason"] == "current grid already agrees"
    assert one(db, provider, include_edited=True, max_agreement=1.01)["action"] == "write"


def test_agreement_still_applies_to_mixxx_grids_with_a_sha_like_sub_version(lib):
    tmp, db = lib
    add_track(db, mp3(tmp, "a.mp3"))
    first = decode(BEAT_GRID, one(db)["_blob"])["first_frame"]
    mixxx_grid = encode_beat_grid(107.0, first + 88)
    store(db, BEAT_GRID, f"mixxx|sha={blob_sha(mixxx_grid)}", mixxx_grid)
    assert one(db)["reason"] == "current grid already agrees"
