"""Copy forro-beats grids from one Mixxx library to another that has the same files at the same paths.

The JSON file holds the grids as stored (base64 blobs). A grid is only copied onto the same file:
same path, same size, same sample rate. Grids locked on the receiving side that forro-beats did not
write are kept.
"""

import base64
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from forro_beats.mixxx.gateway import Change, Changeset
from forro_beats.mixxx.writer import GRID_COLUMNS

OURS = "beat_this="
QUERY = ("SELECT l.id, tl.location, l.samplerate, l.bpm_lock, COALESCE(l.beats_version, ''), "
         "COALESCE(l.beats_sub_version, ''), l.beats, l.bpm "
         "FROM library l JOIN track_locations tl ON l.location = tl.id "
         "WHERE l.mixxx_deleted = 0 AND tl.fs_deleted = 0")


def read_tracks(db: sqlite3.Connection) -> list[tuple]:
    return db.execute(QUERY).fetchall()


def file_size(location: str) -> int | None:
    try:
        return os.stat(location).st_size
    except OSError:
        return None


def export(rows: list[tuple], source: Path, under: Path | None = None) -> dict:
    """The forro-beats grids of the library rows (from read_tracks) whose files exist."""
    grids = []
    for _, location, sample_rate, lock, version, sub_version, beats, bpm in rows:
        if OURS not in sub_version or not beats:
            continue
        if under is not None and not Path(location).is_relative_to(under):
            continue
        size = file_size(location)
        if size is None:
            continue
        grids.append({"location": location, "size": size, "samplerate": sample_rate, "bpm": bpm,
                      "bpm_lock": int(lock), "beats_version": version, "beats_sub_version": sub_version,
                      "beats": base64.b64encode(beats).decode("ascii")})
    return {"source": str(source), "exported": datetime.now().isoformat(timespec="seconds"), "grids": grids}


def plan(grids: list[dict], rows: list[tuple]) -> list[tuple[str, str, dict, tuple | None]]:
    """(action, reason, grid, receiving row) per exported grid."""
    by_location = {r[1]: r for r in rows}
    out = []
    for g in grids:
        row = by_location.get(g["location"])
        if row is None:
            out.append(("skip", "not in this library", g, None))
            continue
        _, location, sample_rate, lock, version, sub_version, beats, _ = row
        size = file_size(location)
        blob = base64.b64decode(g["beats"])
        if size is None:
            reason = "file not found"
        elif size != g["size"]:
            reason = "different file (size differs)"
        elif sample_rate != g["samplerate"]:
            reason = "different sample rate"
        elif (version, sub_version, bytes(beats or b""), int(lock)) == (
                g["beats_version"], g["beats_sub_version"], blob, g["bpm_lock"]):
            reason = "already the same"
        elif lock and OURS not in sub_version:
            reason = "BPM locked here, not by forro-beats"
        else:
            out.append(("write", "", g, row))
            continue
        out.append(("skip", reason, g, row))
    return out


def _same(a, b) -> bool:
    norm = (lambda v: bytes(v) if isinstance(v, (bytearray, memoryview)) else v)
    return norm(a) == norm(b)


def changeset(steps: list[tuple], stored: dict[int, dict], description: str = "forro mixxx-grid-import") -> Changeset:
    """The plan's writes as library changes from the stored values (writer.stored_values)."""
    changes = []
    for action, _, g, row in steps:
        if action != "write":
            continue
        new = {"bpm": g["bpm"], "bpm_lock": g["bpm_lock"], "beats_version": g["beats_version"],
               "beats_sub_version": g["beats_sub_version"], "beats": base64.b64decode(g["beats"])}
        old = stored[row[0]]
        changes += [Change("library", "id", row[0], column, old[column], new[column])
                    for column in GRID_COLUMNS if not _same(old[column], new[column])]
    return Changeset(description, changes)
