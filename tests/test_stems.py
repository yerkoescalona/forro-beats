import base64
import json
import shutil
import struct
import subprocess
import zlib

import numpy as np
import pytest
import soundfile as sf

from forro_beats import __version__
from forro_beats import cli
from forro_beats.analyzers import AnalysisError, run
from forro_beats.analyzers import stems as stems_analyzer
from forro_beats.stems import StemError, check, mp4, place, tags

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg and ffprobe are not on the PATH")
RATE = 44100


def tone(path, freq, seconds=1.0, rate=RATE):
    t = np.arange(int(seconds * rate)) / rate
    left = 0.2 * np.sin(2 * np.pi * freq * t)
    sf.write(path, np.stack([left, 0.5 * left], axis=1).astype(np.float32), rate, subtype="FLOAT")
    return path


def fake_wavs(folder):
    folder.mkdir(parents=True, exist_ok=True)
    return {name: tone(folder / f"{name}.wav", 220 * (i + 1)) for i, name in enumerate(mp4.ORDER)}


class FakeSeparator:
    """Writes tones instead of running Demucs."""

    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def __call__(self, path, folder):
        self.calls.append(path.name)
        wavs = fake_wavs(folder)
        if self.fail:
            raise StemError("separation failed")
        return wavs


def box(kind, payload=b""):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def tops(data):
    return [(k, data[p + h:p + s]) for p, s, h, k in mp4.boxes(data, 0, len(data))]


def png_bytes():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def ogg_source(path):
    """A tagged Ogg Vorbis file with a front cover."""
    from mutagen.flac import Picture
    from mutagen.oggvorbis import OggVorbis

    t = np.arange(RATE) / RATE
    sf.write(path, np.stack([np.sin(2 * np.pi * 440 * t)] * 2, axis=1) * 0.2, RATE, format="OGG", subtype="VORBIS")
    ogg = OggVorbis(path)
    ogg["title"], ogg["artist"], ogg["album"] = "Feira", "Bruna Black", "Mangaio"
    ogg["albumartist"], ogg["date"], ogg["tracknumber"], ogg["genre"] = "Bruna Black", "2019", "3/12", "Forró"
    pic = Picture()
    pic.type, pic.mime, pic.data = 3, "image/png", png_bytes()
    ogg["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
    ogg.save()
    return path


def test_stem_atom_added_to_moov_with_and_without_udta(tmp_path):
    manifest = mp4.manifest_bytes()
    plain = tmp_path / "plain.mp4"
    plain.write_bytes(box(b"ftyp", b"M4A ") + box(b"mdat", b"x" * 10) + box(b"moov", box(b"mvhd", b"h")))
    mp4.add_stem_atom(plain, manifest)
    data = plain.read_bytes()
    (k, moov), = [t for t in tops(data) if t[0] == "moov"]
    assert [kind for _, _, _, kind in mp4.boxes(moov, 0, len(moov))] == ["mvhd", "udta"]
    with open(plain, "rb") as f:
        assert f.read(check.seek_till_atom(f, ["moov", "udta", "stem"])) == manifest

    tagged = tmp_path / "tagged.mp4"
    tagged.write_bytes(box(b"mdat", b"x") + box(b"moov", box(b"udta", box(b"meta", b"m"))))
    mp4.add_stem_atom(tagged, manifest)
    assert check.stem_atom(tagged) == manifest
    (_, moov), = [t for t in tops(tagged.read_bytes()) if t[0] == "moov"]
    (_, udta), = tops(moov)
    assert [k for k, _ in tops(udta)] == ["meta", "stem"]
    assert json.loads(manifest) == mp4.MANIFEST


def test_stem_atom_needs_moov_last(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(box(b"moov", box(b"mvhd")) + box(b"mdat", b"x"))
    with pytest.raises(StemError, match="moov"):
        mp4.add_stem_atom(bad, mp4.manifest_bytes())


@needs_ffmpeg
@pytest.mark.parametrize("codec", ["aac", "alac"])
def test_mux_passes_mixxx_checks(tmp_path, codec):
    out = tmp_path / "Song.stem.mp4"
    mp4.mux(fake_wavs(tmp_path / "wavs"), out, title="Song", codec=codec)
    assert check.problems(out) == [] and check.problems(out, allow_cover=True) == []
    assert check.stem_atom(out) == mp4.manifest_bytes()
    info = check.probe(out)
    streams = info["streams"]
    assert [s["codec_name"] for s in streams] == [codec] * 5
    assert [s["disposition"]["default"] for s in streams] == [1, 0, 0, 0, 0]
    assert {s["sample_rate"] for s in streams} == {str(RATE)} and {s["channels"] for s in streams} == {2}
    assert info["format"]["tags"]["major_brand"] == "M4A " and info["format"]["tags"]["title"] == "Song"


@needs_ffmpeg
def test_checks_catch_missing_manifest_and_streams(tmp_path):
    wavs = fake_wavs(tmp_path / "wavs")
    four = tmp_path / "four.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for name in mp4.ORDER[:4]:
        cmd += ["-i", str(wavs[name])]
    cmd += [x for i in range(4) for x in ("-map", f"{i}:a")] + ["-c:a", "aac", str(four)]
    subprocess.run(cmd, check=True)
    found = check.problems(four)
    assert any("manifest" in p for p in found) and any("5 audio streams" in p for p in found)
    mp4.add_stem_atom(four, mp4.manifest_bytes())
    assert [p for p in check.problems(four) if "manifest" in p] == []
    with pytest.raises(StemError, match="codec"):
        mp4.mux(wavs, tmp_path / "x.mp4", title="x", codec="mp3")


def test_place_never_overwrites(tmp_path):
    src = tmp_path / "made.mp4"
    src.write_bytes(b"new stem")
    dest = tmp_path / "music" / "Song.stem.mp4"
    place.place(src, dest)
    assert dest.read_bytes() == b"new stem" and sorted(p.name for p in dest.parent.iterdir()) == [dest.name]
    src.write_bytes(b"other")
    with pytest.raises(FileExistsError):
        place.place(src, dest)
    assert dest.read_bytes() == b"new stem"
    other = dest.with_name("Other.stem.mp4")
    part = dest.with_name(".Other.stem.mp4.part")
    part.write_bytes(b"someone's")
    with pytest.raises(FileExistsError):
        place.place(src, other)
    assert part.read_bytes() == b"someone's" and not other.exists()


@needs_ffmpeg
def test_tags_copied_from_ogg_keep_the_stem_file_valid(tmp_path):
    pytest.importorskip("mutagen")
    from mutagen.mp4 import MP4

    source = ogg_source(tmp_path / "Feira.ogg")
    out = tmp_path / "Feira.stem.mp4"
    mp4.mux(fake_wavs(tmp_path / "wavs"), out, title="Feira")
    atom = check.stem_atom(out)
    assert tags.copy_tags(source, out, model="htdemucs")
    m = MP4(out).tags
    assert m["\xa9nam"] == ["Feira (stems)"] and m["\xa9ART"] == ["Bruna Black"] and m["\xa9alb"] == ["Mangaio"]
    assert m["aART"] == ["Bruna Black"] and m["\xa9day"] == ["2019"] and m["trkn"] == [(3, 12)]
    assert m["\xa9gen"] == ["Forró"] and bytes(m["covr"][0]) == png_bytes()
    assert tags.read_model(out) == "htdemucs"
    assert check.stem_atom(out) == atom
    assert check.problems(out, allow_cover=True) == []
    assert any("5 audio streams" in p for p in check.problems(out))  # the cover is a sixth stream

    wav = tone(tmp_path / "plain.wav", 300)
    out2 = tmp_path / "plain.stem.mp4"
    mp4.mux(fake_wavs(tmp_path / "wavs2"), out2, title="plain")
    assert not tags.copy_tags(wav, out2, model="htdemucs") and tags.read_model(out2) == "htdemucs"


@pytest.fixture
def analyzer(tmp_path, monkeypatch):
    """A stems analyzer with a fake separator, temporary files under tmp_path/work, and tag copying stubbed
    where mutagen is missing."""
    monkeypatch.setattr(stems_analyzer, "work_root", lambda: tmp_path / "work")
    try:
        import mutagen  # noqa: F401
    except ImportError:
        monkeypatch.setattr(tags, "copy_tags", lambda src, dst, model=None: True)
        monkeypatch.setattr(tags, "read_model", lambda path: None)
    a = stems_analyzer.StemsAnalyzer({})
    a._separator = FakeSeparator()
    return a


@needs_ffmpeg
def test_analyze_places_reuses_and_never_overwrites(tmp_path, analyzer):
    (tmp_path / "music").mkdir()
    song = tone(tmp_path / "music" / "Song.wav", 330)
    ctx = run.file_context(song)
    facts = analyzer.analyze(song, ctx)
    dest = song.with_name("Song.stem.mp4")
    assert facts == {"stem": ({"model": "htdemucs", "codec": "aac", "streams": 5}, "measured")}
    assert check.problems(dest, allow_cover=True) == [] and analyzer._separator.calls == ["Song.wav"]
    assert list((tmp_path / "work").iterdir()) == []
    assert sorted(p.name for p in song.parent.iterdir()) == ["Song.stem.mp4", "Song.wav"]

    before = dest.read_bytes()
    ctx = run.file_context(song)
    again = analyzer.analyze(song, ctx)
    assert analyzer._separator.calls == ["Song.wav"] and ctx.notes == ["kept the stem file already there"]
    assert again["stem"][0]["codec"] == "aac" and again["stem"][0]["streams"] == 5
    assert dest.read_bytes() == before

    dest.unlink()
    dest.write_bytes(b"not a stem file")
    with pytest.raises(AnalysisError, match="not overwritten"):
        analyzer.analyze(song, run.file_context(song))
    assert dest.read_bytes() == b"not a stem file" and analyzer._separator.calls == ["Song.wav"]


@needs_ffmpeg
def test_analyze_into_out_dir_and_cleans_up_on_failure(tmp_path, analyzer):
    song = tone(tmp_path / "Song.wav", 330)
    analyzer.out_dir = tmp_path / "stems"
    analyzer.analyze(song, run.file_context(song))
    assert (tmp_path / "stems" / "Song.stem.mp4").is_file() and not (tmp_path / "Song.stem.mp4").exists()

    analyzer._separator = FakeSeparator(fail=True)
    other = tone(tmp_path / "Other.wav", 330)
    with pytest.raises(AnalysisError, match="separation failed"):
        analyzer.analyze(other, run.file_context(other))
    assert list((tmp_path / "work").iterdir()) == []
    assert not (tmp_path / "stems" / "Other.stem.mp4").exists()


def test_check_version_and_settings(monkeypatch):
    monkeypatch.setattr(stems_analyzer, "find_spec", lambda name: None)
    assert "install forro-beats[stems]" in stems_analyzer.StemsAnalyzer({}).check()
    monkeypatch.setattr(stems_analyzer, "find_spec", lambda name: object())
    monkeypatch.setattr(stems_analyzer.shutil, "which", lambda name: None)
    assert "ffmpeg and ffprobe on the PATH" in stems_analyzer.StemsAnalyzer({}).check()
    monkeypatch.setattr(stems_analyzer.shutil, "which", lambda name: f"/usr/bin/{name}")
    assert stems_analyzer.StemsAnalyzer({}).check() is None
    assert "codec" in stems_analyzer.StemsAnalyzer({"codec": "mp3"}).check()
    a = stems_analyzer.StemsAnalyzer({"model": "htdemucs_ft", "codec": "alac", "out_dir": "~/stems"})
    assert a.version == f"htdemucs_ft/alac/{__version__}" and stems_analyzer.StemsAnalyzer({}).version.startswith("htdemucs/aac/")
    assert a.out_dir.is_absolute() and a.destination(a.out_dir / "x" / "Song.ogg") == a.out_dir / "Song.stem.mp4"


def test_cli_without_the_extra_exits_2_with_hint(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(stems_analyzer, "find_spec", lambda name: None)
    assert cli.main(["analyze", "--with", "stems", "--catalog", str(tmp_path / "c.sqlite"), "x.ogg"]) == 2
    assert "install forro-beats[stems]" in capsys.readouterr().err
    assert not (tmp_path / "c.sqlite").exists()
