"""Read and write beat grids in a Mixxx library database (tables library, track_locations)."""

import csv
import os
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, decode


@dataclass
class TrackRow:
    id: int
    location: Path
    sample_rate: int
    duration: float
    bpm: float
    bpm_lock: bool
    beats_version: str
    beats_sub_version: str
    beats: bytes

    def beat_times(self, lag_frames: int) -> np.ndarray:
        """Stored beats in seconds, Beat This! timeline, over the track's duration."""
        if not self.beats_version:
            return np.array([])
        d = decode(self.beats_version, self.beats)
        if self.beats_version == BEAT_GRID:
            period = self.sample_rate * 60.0 / d["bpm"]
            frames = d["first_frame"] + period * np.arange(int(self.duration * self.sample_rate / period) + 1)
        else:
            frames = np.array(d["frames"], dtype=float)
        return (frames + lag_frames) / self.sample_rate


class MixxxCheckError(RuntimeError):
    """Whether Mixxx is running could not be determined."""


def connect_read_only(path: Path) -> sqlite3.Connection:
    # A file: URI keeps drive letters, spaces and accents intact on every platform.
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)


def db_candidates() -> list[Path]:
    """Where Mixxx 2.5 keeps its library by default on this platform, in search order."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        return [Path(local) / "Mixxx" / "mixxxdb.sqlite"] if local else []
    if sys.platform == "darwin":
        support = Path.home() / "Library"
        return [support / "Containers" / "org.mixxx.mixxx" / "Data" / "Library" / "Application Support"
                / "Mixxx" / "mixxxdb.sqlite",
                support / "Application Support" / "Mixxx" / "mixxxdb.sqlite"]
    return [Path.home() / ".mixxx" / "mixxxdb.sqlite",
            Path.home() / ".var" / "app" / "org.mixxx.Mixxx" / ".mixxx" / "mixxxdb.sqlite"]


def default_db_path() -> Path | None:
    return next((p for p in db_candidates() if p.is_file()), None)


def resolve_target(arg: str | Path | None, config=None) -> Path | None:
    """A library path from a path or a configured target name; without one, the configured
    default target, else the first existing candidate. None when nothing is found."""
    targets = config.targets if config is not None else {}
    if arg is not None:
        text = str(arg)
        return targets[text] if text in targets else Path(text).expanduser()
    default = config.default_target if config is not None else None
    if default is not None:
        if default not in targets:
            raise ValueError(f"default_target {default!r} is not in [mixxx.targets]")
        return targets[default]
    return default_db_path()


def _run(command: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise MixxxCheckError(f"could not run {command[0]} to check whether Mixxx is running: {e}") from e


def mixxx_running(db_path: Path) -> list[str]:
    """Running Mixxx processes; raises MixxxCheckError when that cannot be checked."""
    if sys.platform == "win32":
        result = _run(["tasklist", "/FI", "IMAGENAME eq mixxx.exe", "/FO", "CSV", "/NH"])
        if result.returncode != 0:
            raise MixxxCheckError(f"tasklist failed (exit {result.returncode}): {result.stderr.strip()}")
        # Only matching rows count: the "no tasks" message is localized.
        rows = [r for r in csv.reader(result.stdout.splitlines())
                if r and r[0].strip().lower() == "mixxx.exe"]
        return [f"{r[0]} (pid {r[1]})" if len(r) > 1 else r[0] for r in rows]
    if sys.platform == "darwin":
        result = _run(["pgrep", "-x", "mixxx"])
        if result.returncode == 1:
            return []
        if result.returncode != 0:
            raise MixxxCheckError(f"pgrep failed (exit {result.returncode}): {result.stderr.strip()}")
        return [f"mixxx (pid {pid})" for pid in result.stdout.split()]
    if not Path("/proc").is_dir():
        raise MixxxCheckError("no /proc to check which processes have the library open")
    return processes_using(Path(db_path))


def restore(backup_path: Path, db_path: Path) -> None:
    """Copy a backup's content into the library file, which keeps its own permissions."""
    if users := mixxx_running(db_path):
        raise MixxxCheckError(f"Mixxx is running ({', '.join(users)}): close it first")
    src = connect_read_only(backup_path)
    dst = sqlite3.connect(db_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def reanalyze_enabled(db_path: Path) -> bool | None:
    """[BPM] ReanalyzeWhenSettingsChange from mixxx.cfg next to the library; None without a cfg."""
    cfg = Path(db_path).with_name("mixxx.cfg")
    if not cfg.is_file():
        return None
    group = None
    for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            group = line
        elif line and group == "[BPM]":
            key, *value = line.split(maxsplit=1)
            if key == "ReanalyzeWhenSettingsChange":
                try:
                    return int(value[0] if value else "") != 0
                except ValueError:
                    return False
    return False  # Mixxx's default


def processes_using(path: Path) -> list[str]:
    """Commands of running processes that hold the file open (Linux /proc)."""
    target, users = path.resolve(), []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                if Path(os.readlink(fd)) == target:
                    users.append((proc / "comm").read_text().strip() + f" (pid {proc.name})")
                    break
        except OSError:
            continue
    return users


def backup(path: Path, backup_dir: Path) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{path.stem}-{datetime.now():%Y%m%d-%H%M%S}"
    dest, n = backup_dir / f"{stem}{path.suffix}", 1
    while dest.exists():  # two backups in the same second
        dest, n = backup_dir / f"{stem}-{n}{path.suffix}", n + 1
    src = connect_read_only(path)
    dst = sqlite3.connect(dest)
    src.backup(dst)
    dst.close()
    src.close()
    dest.chmod(0o444)
    return dest


def read_tracks(db: sqlite3.Connection) -> dict[Path, TrackRow]:
    rows = db.execute(
        "SELECT l.id, tl.location, l.samplerate, l.duration, l.bpm, l.bpm_lock, "
        "COALESCE(l.beats_version, ''), COALESCE(l.beats_sub_version, ''), l.beats "
        "FROM library l JOIN track_locations tl ON l.location = tl.id "
        "WHERE l.mixxx_deleted = 0 AND tl.fs_deleted = 0")
    return {Path(r[1]): TrackRow(r[0], Path(r[1]), r[2], r[3], r[4], bool(r[5]), r[6], r[7], r[8] or b"")
            for r in rows}


def write_beats(db: sqlite3.Connection, track_id: int, bpm: float, version: str, sub_version: str,
                blob: bytes, lock: bool | None) -> None:
    assert version in (BEAT_GRID, BEAT_MAP)
    db.execute("UPDATE library SET bpm = ?, beats_version = ?, beats_sub_version = ?, beats = ? WHERE id = ?",
               (bpm, version, sub_version, blob, track_id))
    if lock is not None:
        db.execute("UPDATE library SET bpm_lock = ? WHERE id = ?", (int(lock), track_id))



def read_hotcues(db: sqlite3.Connection) -> dict[int, list[float]]:
    """Hotcue positions per library id, in frames (the cues table stores stereo sample positions)."""
    cues: dict[int, list[float]] = {}
    for track_id, position in db.execute(
            "SELECT track_id, position FROM cues WHERE hotcue >= 0 AND position >= 0 ORDER BY position"):
        cues.setdefault(track_id, []).append(position / 2)
    return cues
