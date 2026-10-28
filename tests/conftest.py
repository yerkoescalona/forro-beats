import sqlite3
from pathlib import Path

import numpy as np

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


def make_db(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE track_locations (id INTEGER PRIMARY KEY, location TEXT, fs_deleted INTEGER DEFAULT 0);
        CREATE TABLE library (id INTEGER PRIMARY KEY, location INTEGER, samplerate INTEGER, duration REAL,
            bpm REAL, bpm_lock INTEGER DEFAULT 0, beats_version TEXT, beats_sub_version TEXT, beats BLOB,
            mixxx_deleted INTEGER DEFAULT 0);
    """)
    return db


def add_track(db, location: Path, bpm=0.0, lock=0, version=None, sub_version=None, beats=None,
              sample_rate=44100, duration=200.0) -> int:
    cur = db.execute("INSERT INTO track_locations (location) VALUES (?)", (location.as_posix(),))
    cur = db.execute("INSERT INTO library (location, samplerate, duration, bpm, bpm_lock, beats_version, "
                     "beats_sub_version, beats) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (cur.lastrowid, sample_rate, duration, bpm, lock, version, sub_version, beats))
    db.commit()
    return cur.lastrowid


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
