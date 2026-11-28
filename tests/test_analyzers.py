import json
from importlib.metadata import EntryPoint

import numpy as np
import pytest
import soundfile as sf
from conftest import FakeProvider, add_track, make_db, ogg_tagged, steady_beats

from forro_beats import __version__
from forro_beats import cli
from forro_beats.analyzers import AnalysisError, Analyzer, beats as beats_analyzer, cache, registry, run
from forro_beats.beatfile import Beats
from forro_beats.catalog import grids
from forro_beats.catalog.store import Catalog
from forro_beats.config import load_config
from forro_beats.mixxx.library import read_tracks
from forro_beats.mixxx.writer import Options, plan_track

SPOTIFY = "4pM0pt6j9F1qBQjGsU3Y2X"
REAL_AVAILABLE = registry.available


class FakeAnalyzer(Analyzer):
    name = "fake"
    fields = ("tempo_guess",)
    calls: list = []

    @property
    def version(self):
        return f"v{self.settings.get('model', 'm0')}"

    def analyze(self, path, ctx):
        FakeAnalyzer.calls.append(path.name)
        if path.name.startswith("bad"):
            raise AnalysisError("cannot read it")
        ctx.notes.append("a note")
        return {"tempo_guess": (100, "guess")}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Results go to a test cache; the fake analyzer is registered."""
    monkeypatch.setattr(cache, "default_dir", lambda: tmp_path / "analyses")
    FakeAnalyzer.calls = []
    def available():
        known = REAL_AVAILABLE()
        known["fake"] = type("EP", (), {"load": staticmethod(lambda: FakeAnalyzer)})()
        return known

    monkeypatch.setattr(registry, "available", available)


def wav(path, seconds=200.0, rate=8000):
    sf.write(path, np.zeros(int(seconds * rate), dtype=np.int16), rate, subtype="PCM_16")
    return path


def test_registry_has_beats_and_entry_points(monkeypatch):
    third = EntryPoint("loudness", "forro_beats.analyzers.base:Analyzer", registry.GROUP)
    clash = EntryPoint("beats", "forro_beats.analyzers.base:Analyzer", registry.GROUP)
    monkeypatch.setattr(registry, "entry_points", lambda group: [third, clash] if group == registry.GROUP else [])
    known = REAL_AVAILABLE()
    assert known["beats"].value == "forro_beats.analyzers.beats:BeatsAnalyzer"
    assert known["loudness"] is third
    assert known["stems"].value == "forro_beats.analyzers.stems:StemsAnalyzer"
    assert isinstance(registry.load("beats", {"model": "x.ckpt"}), beats_analyzer.BeatsAnalyzer)
    with pytest.raises(registry.UnknownAnalyzer):
        registry.load("nope")


def test_cache_round_trip_and_mismatch(tmp_path):
    where = cache.path_for(tmp_path, "fake", "v1", "ogg-vorbis:abc")
    cache.write(where, "fake", "v1", "ogg-vorbis:abc", {"x": ({"a": [1.5]}, "measured")}, ["n"])
    assert cache.read(where, "fake", "v1", "ogg-vorbis:abc") == ({"x": ({"a": [1.5]}, "measured")}, ["n"])
    assert cache.read(where, "fake", "v2", "ogg-vorbis:abc") is None
    assert cache.path_for(tmp_path, "fake", "v2", "ogg-vorbis:abc") != where
    where.write_text("{", encoding="utf-8")
    assert cache.read(where, "fake", "v1", "ogg-vorbis:abc") is None


def test_run_keys_files_caches_and_shares_duplicates(tmp_path):
    tagged = ogg_tagged(tmp_path / "tagged.ogg", {"SPOTIFY_URI": f"spotify:track:{SPOTIFY}"})
    a = wav(tmp_path / "a.wav", 1.0)
    copy = tmp_path / "copy.wav"
    copy.write_bytes(a.read_bytes())
    bad = wav(tmp_path / "bad.wav", 2.0)
    analyzer = FakeAnalyzer()
    with Catalog.open(tmp_path / "c.sqlite", create=True) as catalog:
        report = run.run(catalog, [tagged, a, copy, bad, tmp_path / "missing.ogg"], [analyzer], [("fake", {})])
        assert sorted(FakeAnalyzer.calls) == ["a.wav", "bad.wav", "tagged.ogg"]  # copy shares a.wav's result
        assert report.status == {("fake", "analyzed"): 3, ("fake", "failed"): 1}
        assert report.unreadable == 1 and len(report.errors) == 2
        assert report.notes == {("fake", "a note"): 3}
        facts = catalog.facts(["tempo_guess"])
        assert {f.key.split(":")[0] for f in facts} == {"spotify", "audio"} and len(facts) == 2
        assert {(f.source, f.source_version, f.kind) for f in facts} == {("fake:vm0", "vm0", "guess")}
        assert catalog.tracks()[f"spotify:{SPOTIFY}"].spotify_id == SPOTIFY

        report = run.run(catalog, [tagged, a], [analyzer], [("fake", {})])
        assert report.status == {("fake", "cached"): 2} and len(FakeAnalyzer.calls) == 3
        assert report.notes == {("fake", "a note"): 2} and report.facts == {"same": 2}
        run.run(catalog, [a], [analyzer], [("fake", {})], force=True)
        assert len(FakeAnalyzer.calls) == 4


def test_run_rejects_undeclared_fields(tmp_path):
    class Sloppy(FakeAnalyzer):
        def analyze(self, path, ctx):
            return {"other": (1, "guess")}

    with Catalog.open(tmp_path / "c.sqlite", create=True) as catalog:
        report = run.run(catalog, [wav(tmp_path / "a.wav", 1.0)], [Sloppy()], [("fake", {})])
    assert report.status == {("fake", "failed"): 1} and "undeclared" in report.errors[0][2]


class FakeTracker:
    model_stem = "fake"

    def __init__(self, beats):
        self.beats = beats

    def beats_for(self, path):
        return self.beats


def beats_facts(path, beats):
    analyzer = beats_analyzer.BeatsAnalyzer({"model": "fake"})
    analyzer._tracker = FakeTracker(beats)
    ctx = run.file_context(path)
    return analyzer.analyze(path, ctx), ctx


def writer_plan(tmp_path, path, beats, rate):
    db = make_db(tmp_path / "mixxxdb.sqlite")
    add_track(db, path, sample_rate=rate, duration=sf.info(str(path)).duration)
    (row,) = read_tracks(db).values()
    db.close()
    return plan_track(row, FakeProvider(default=beats), Options())


def tempo_change(n=300):
    """107 BPM, then 112: no single straight grid, so a BeatMap."""
    ibis = np.where(np.arange(n) < n // 2, 60 / 107, 60 / 112)
    times = np.round(2.0 + np.concatenate([[0], np.cumsum(ibis[:-1])]), 6)
    return Beats(times, np.arange(n) % 2 + 1)


@pytest.mark.parametrize("beats", [steady_beats(), steady_beats(bpm=150.0, n=600), tempo_change(400),
                                   steady_beats(n=600, start=-30.0)], ids=["grid", "halved", "map", "edges"])
def test_grid_fact_is_what_the_writer_plans(tmp_path, beats):
    path = wav(tmp_path / "a.wav", 200.0)
    facts, ctx = beats_facts(path, beats)
    p = writer_plan(tmp_path, path, beats, 8000)
    assert p["action"] == "write"
    value, kind = facts["grid"]
    assert kind == "measured" and value["sample_rate"] == 8000 and value["lag_frames"] == 0
    assert grids.blob(value) == p["_blob"] and value["version"] == p["new_version"]
    assert value["sub_version"] == p["sub_version"] and value["bpm"] == p["_bpm"] and value["bpm_lock"] == 0
    assert ("|halved=1" in value["sub_version"]) == bool(p["halved"])
    assert facts["beats"][0]["times"] == list(beats.times) and facts["beats"][0]["numbers"] == list(beats.numbers)
    json.dumps(facts)  # storable as given


def test_too_few_beats_gives_beats_but_no_grid(tmp_path):
    path = wav(tmp_path / "a.wav", 10.0)
    facts, ctx = beats_facts(path, Beats(np.array([1.0, 1.5, 2.0]), None))
    assert set(facts) == {"beats"} and facts["beats"][0]["numbers"] is None
    assert ctx.notes == ["no grid: too few beats"]


def test_unknown_decoder_offset_gives_no_grid(tmp_path):
    path = tmp_path / "a.m4a"
    path.write_bytes(b"\0" * 100)
    analyzer = beats_analyzer.BeatsAnalyzer({"model": "fake"})
    analyzer._tracker = FakeTracker(steady_beats())
    ctx = run.file_context(path)
    assert set(analyzer.analyze(path, ctx)) == {"beats"} and "decoder offset unknown" in ctx.notes[0]


def test_version_names_checkpoint_by_content(tmp_path):
    ckpt = tmp_path / "forro-ft1.ckpt"
    ckpt.write_bytes(b"weights")
    v1 = beats_analyzer.BeatsAnalyzer({"model": str(ckpt)}).version
    assert v1.startswith("forro-ft1.") and v1.endswith(f"/{__version__}")
    ckpt.write_bytes(b"other weights")
    assert beats_analyzer.BeatsAnalyzer({"model": str(ckpt)}).version != v1
    assert beats_analyzer.BeatsAnalyzer({}).version == f"final0/{__version__}"


def test_check_names_the_extra(monkeypatch, tmp_path):
    monkeypatch.setattr(beats_analyzer, "find_spec", lambda name: None)
    assert "install forro-beats[beats]" in beats_analyzer.BeatsAnalyzer({}).check()
    monkeypatch.setattr(beats_analyzer, "find_spec", lambda name: object())
    assert beats_analyzer.BeatsAnalyzer({}).check() is None
    assert "no model checkpoint" in beats_analyzer.BeatsAnalyzer({"model": str(tmp_path / "x.ckpt")}).check()


def test_cli_missing_extra_exits_2_with_hint(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(beats_analyzer, "find_spec", lambda name: None)
    assert cli.main(["analyze", "--with", "beats", "--catalog", str(tmp_path / "c.sqlite"), "x.ogg"]) == 2
    assert "install forro-beats[beats]" in capsys.readouterr().err
    assert not (tmp_path / "c.sqlite").exists()


def test_cli_argument_errors(tmp_path):
    for argv in (["--with", "nope", "x.ogg"], ["--with", "fake,beats", "--model", "m", "x.ogg"],
                 ["--with", "fake"], ["--with", "fake", "--db", "x.sqlite", "x.ogg"]):
        with pytest.raises(SystemExit) as e:
            cli.main(["analyze", *argv])
        assert e.value.code == 2


def test_cli_runs_and_reports(tmp_path, capsys):
    a = wav(tmp_path / "a.wav", 1.0)
    catalog = tmp_path / "c.sqlite"
    assert cli.main(["analyze", "--with", "fake", "--model", "m1", "--catalog", str(catalog), str(a)]) == 0
    out = capsys.readouterr().out
    assert "analyzer: fake:vm1" in out and "fake: 1 analyzed" in out and "1 added" in out
    assert cli.main(["analyze", "--with", "fake", "--model", "m1", "--catalog", str(catalog), str(a)]) == 0
    assert "fake: 1 cached" in capsys.readouterr().out
    assert cli.main(["analyze", "--with", "fake", "--catalog", str(catalog), str(tmp_path / "bad.wav")]) == 1


def test_cli_analyzes_a_library(tmp_path, capsys):
    a = wav(tmp_path / "a.wav", 1.0)
    db = make_db(tmp_path / "mixxxdb.sqlite")
    add_track(db, a)
    db.close()
    assert cli.main(["analyze", "--with", "fake", "--catalog", str(tmp_path / "c.sqlite"), "--db",
                     str(tmp_path / "mixxxdb.sqlite")]) == 0
    assert "(1 tracks)" in capsys.readouterr().out and FakeAnalyzer.calls == ["a.wav"]


def test_config_analyze_settings(tmp_path, monkeypatch):
    path = tmp_path / "config.toml"
    path.write_text('[analyze.beats]\nmodel = "~/models/forro-ft1.ckpt"\n', encoding="utf-8")
    monkeypatch.setenv("FORRO_CONFIG", str(path))
    assert load_config().analyze == {"beats": {"model": "~/models/forro-ft1.ckpt"}}
    path.write_text('analyze = 3\n', encoding="utf-8")
    with pytest.raises(Exception, match="analyze"):
        load_config()


def test_framework_imports_without_torch():
    import subprocess
    import sys

    code = ("import sys, forro_beats.cli, forro_beats.analyzers.run, forro_beats.analyzers.beats, "
            "forro_beats.analyzers.stems; "
            "assert not {'torch', 'beat_this', 'demucs', 'mutagen'} & set(sys.modules), sorted(sys.modules)")
    subprocess.run([sys.executable, "-c", code], check=True)
