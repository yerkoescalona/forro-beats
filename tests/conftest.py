import os
import shutil
import sqlite3
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

from forro_beats.beatfile import Beats

IBI = 60.0 / 107


def mp3_bytes(delay: int | None = 576, id3: bool = True) -> bytes:
    """MPEG1 Layer III, 128 kbit/s, 44.1 kHz stereo frames; the first one an Info frame with a LAME tag."""
    header = bytes([0xFF, 0xFB, 0x90, 0x00])
    length = 144 * 128000 // 44100
    first = bytearray(header + bytes(32))
    if delay is not None:
        first += b"Info" + (0x0F).to_bytes(4, "big") + bytes(4 + 4 + 100 + 4)
        first += b"LAME3.100" + bytes(12) + bytes([delay >> 4, (delay & 0xF) << 4 | 0x03, 0xE8])
    first += bytes(length - len(first))
    frames = bytes(first) + (header + bytes(length - 4)) * 3
    if not id3:
        return frames
    tag_body = b"TIT2" + (6).to_bytes(4, "big") + b"\0\0" + b"\0title"
    size = len(tag_body) + 20  # with some padding
    syncsafe = bytes([(size >> 21) & 0x7F, (size >> 14) & 0x7F, (size >> 7) & 0x7F, size & 0x7F])
    return b"ID3\x04\x00\x00" + syncsafe + tag_body + bytes(20) + frames


@pytest.fixture(autouse=True)
def no_user_config(tmp_path, monkeypatch):
    """Tests never read the user's own config file."""
    monkeypatch.setenv("FORRO_CONFIG", str(tmp_path / "no-config.toml"))


def write_schema_settings(db: sqlite3.Connection, version: int) -> None:
    db.executemany("INSERT OR REPLACE INTO settings (name, value) VALUES (?, ?)",
                   [("mixxx.schema.version", str(version)), ("mixxx.schema.last_used_version", str(version)),
                    ("mixxx.schema.min_compatible_version", "3")])
    db.commit()


def make_db(path: Path) -> sqlite3.Connection:
    """The few Mixxx tables and columns this package uses, at schema version 39."""
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE settings (name TEXT UNIQUE NOT NULL, value TEXT, locked INTEGER DEFAULT 0,
            hidden INTEGER DEFAULT 0);
        CREATE TABLE track_locations (id INTEGER PRIMARY KEY, location TEXT, fs_deleted INTEGER DEFAULT 0);
        CREATE TABLE library (id INTEGER PRIMARY KEY, location INTEGER, samplerate INTEGER, duration REAL,
            bpm REAL, bpm_lock INTEGER DEFAULT 0, beats_version TEXT, beats_sub_version TEXT, beats BLOB,
            mixxx_deleted INTEGER DEFAULT 0, comment TEXT, artist TEXT, title TEXT);
        CREATE TABLE cues (id INTEGER PRIMARY KEY, track_id INTEGER, type INTEGER, position INTEGER,
            length INTEGER, hotcue INTEGER, label TEXT, color INTEGER);
    """)
    write_schema_settings(db, 39)
    return db


def add_track(db, location: Path, bpm=0.0, lock=0, version=None, sub_version=None, beats=None,
              sample_rate=44100, duration=200.0) -> int:
    cur = db.execute("INSERT INTO track_locations (location, fs_deleted) VALUES (?, 0)", (location.as_posix(),))
    cur = db.execute("INSERT INTO library (location, samplerate, duration, bpm, bpm_lock, beats_version, "
                     "beats_sub_version, beats, mixxx_deleted) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)",
                     (cur.lastrowid, sample_rate, duration, bpm, lock, version, sub_version, beats))
    db.commit()
    return cur.lastrowid


def schema_xml() -> Path:
    """Mixxx's res/schema.xml (GPL, not copied here): $MIXXX_SCHEMA_XML or the lab's Mixxx 2.5.0 checkout."""
    env = os.environ.get("MIXXX_SCHEMA_XML")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[1].parent / "external" / "mixxx-2.5.0" / "res" / "schema.xml"


def build_mixxx_db(path: Path, xml: Path, version: int = 39) -> None:
    """A library as Mixxx creates it: every schema.xml revision up to `version`, in order."""
    revisions = {int(r.get("version")): r for r in ET.parse(xml).getroot().findall("revision")}
    db = sqlite3.connect(path)
    try:
        for v in range(1, version + 1):
            sql = revisions[v].findtext("sql")
            if sql and sql.strip():
                db.executescript(sql)
        write_schema_settings(db, version)
    finally:
        db.close()


@pytest.fixture(scope="session")
def mixxx_template(tmp_path_factory) -> Path:
    xml = schema_xml()
    if not xml.is_file():
        pytest.skip(f"Mixxx schema.xml not found at {xml} (set MIXXX_SCHEMA_XML)")
    path = tmp_path_factory.mktemp("schema") / "mixxxdb.sqlite"
    build_mixxx_db(path, xml)
    return path


@pytest.fixture
def mixxx_db(mixxx_template, tmp_path) -> Path:
    """A fresh real-schema (version 39) Mixxx library, empty."""
    path = tmp_path / "Mixxx" / "mixxxdb.sqlite"
    path.parent.mkdir()
    shutil.copyfile(mixxx_template, path)
    return path


def steady_beats(bpm=107.0, n=300, start=2.0) -> Beats:
    times = start + 60.0 / bpm * np.arange(n)
    return Beats(np.round(times, 6), np.arange(n) % 2 + 1)


class FakeProvider:
    model_stem = "fake"

    def __init__(self, beats: dict[str, Beats] | None = None, default: Beats | None = None):
        self.beats, self.default, self.calls = beats or {}, default, []

    def beats_for(self, path):
        self.calls.append(Path(path))
        return self.beats.get(Path(path).stem, self.default)


def ogg_tagged(path: Path, fields: dict[str, str], per_page: int = 255) -> Path:
    """Ogg Vorbis header pages (CRC left zero) carrying the given comment fields."""
    entries = [f"{k}={v}".encode() for k, v in fields.items()]
    comment = b"\x03vorbis" + (4).to_bytes(4, "little") + b"test" + len(entries).to_bytes(4, "little")
    comment += b"".join(len(e).to_bytes(4, "little") + e for e in entries)
    lacing, data = [], b""
    for p in (b"\x01vorbis" + bytes(23), comment, b"\x05vorbis"):
        lacing += [255] * (len(p) // 255) + [len(p) % 255]
        data += p
    out, pos = b"", 0
    for i in range(0, len(lacing), per_page):
        chunk = lacing[i:i + per_page]
        out += b"OggS\x00\x00" + bytes(8) + b"\x01\x00\x00\x00" + bytes(8) + bytes([len(chunk)]) + bytes(chunk)
        out += data[pos:pos + sum(chunk)]
        pos += sum(chunk)
    path.write_bytes(out)
    return path
