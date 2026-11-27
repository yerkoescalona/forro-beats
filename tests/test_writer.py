import csv
import sqlite3

import numpy as np
import pytest
from conftest import FakeProvider, add_track, make_db, mp3_bytes, steady_beats

from forro_beats.beatfile import Beats

from forro_beats.mixxx.library import read_tracks
from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, decode, encode_beat_grid
from forro_beats.mixxx.writer import Options, apply, plan_library, plan_track, write_plan

OURS = "beat_this=fake|forro_beats=0.1.0.dev0"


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
    assert p["sub_version"] == OURS and p["halved"] == 0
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
    assert p["sub_version"] == OURS + "|halved=1"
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
    assert float(p["new_bpm"]) == pytest.approx(77, abs=1) and p["sub_version"] == OURS + "|halved=1"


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


def test_apply_writes_and_logs(lib):
    tmp, db = lib
    track = add_track(db, mp3(tmp, "a.mp3"), bpm=99.0, version=BEAT_GRID, sub_version="mixxx",
                      beats=encode_beat_grid(99.0, 0))
    by_path = read_tracks(db)
    plan = plan_library(list(by_path.values()), FakeProvider(default=steady_beats()), Options())
    assert apply(tmp / "mixxxdb.sqlite", plan, by_path, lock=True, log_path=tmp / "log.csv") == 1
    check = sqlite3.connect(tmp / "mixxxdb.sqlite")
    bpm, sub, blob, lock = check.execute(
        "SELECT bpm, beats_sub_version, beats, bpm_lock FROM library WHERE id = ?", (track,)).fetchone()
    check.close()
    assert (sub, blob, lock) == (OURS, plan[0]["_blob"], 1) and bpm == pytest.approx(107, abs=0.01)
    log = list(csv.DictReader((tmp / "log.csv").open(encoding="utf-8-sig")))
    assert log[0]["old_beats_hex"] == encode_beat_grid(99.0, 0).hex() and log[0]["old_sub_version"] == "mixxx"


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
    # still subject to the agreement check
    assert one(db, provider, max_agreement=0.5)["reason"] == "current grid already agrees"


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
