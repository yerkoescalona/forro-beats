"""Energy and Valence (0-100) for the patched Mixxx 2.6 build, in the side table forro_track_features.

The table is keyed by library.id; official Mixxx ignores it. Its stem column is computed by the
patched build and never written here. Values come from Spotify playlist CSVs (matched by the files'
Spotify ID, then ISRC) or from one CSV with columns path, energy, valence (matched by exact location).
Tracks the input says nothing about keep their stored values.
"""

import csv
import sqlite3
from pathlib import Path

from forro_beats import playlist_csv
from forro_beats.mixxx.gateway import Change, Changeset
from forro_beats.mixxx.match import LibraryIndex

TABLE = "forro_track_features"
QUERY = ("SELECT l.id, tl.location, COALESCE(l.artist, ''), COALESCE(l.title, '') FROM library l "
         "JOIN track_locations tl ON l.location = tl.id WHERE l.mixxx_deleted = 0 AND tl.fs_deleted = 0")

Features = tuple[int, int]


def read_tracks(db: sqlite3.Connection) -> list[tuple[int, str, str, str]]:
    """(library id, location, artist, title) of every visible track."""
    return db.execute(QUERY).fetchall()


def existing_rows(db: sqlite3.Connection) -> dict[int, tuple]:
    """(energy, valence) by track id as stored; {} when the table does not exist yet."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)).fetchone():
        return {}
    return {r[0]: r[1:] for r in db.execute(f"SELECT track_id, energy, valence FROM {TABLE}")}


def parse_percent(value: str | None) -> int | None:
    try:
        number = round(float((value or "").strip()))
    except ValueError:
        return None
    return number if 0 <= number <= 100 else None


def read_features(paths: list[Path]) -> tuple[dict[str, Features], dict[str, Features], int]:
    """(energy, valence) by Spotify track id and by ISRC; the first CSV row of a track wins.

    Also returns how many repeated tracks disagree with that first row."""
    by_id: dict[str, Features] = {}
    by_isrc: dict[str, Features] = {}
    conflicts = 0
    for path in paths:
        for row in playlist_csv.read_rows(path):
            track = playlist_csv.track_id(row)
            energy, valence = parse_percent(row.get("Energy")), parse_percent(row.get("Valence"))
            if not track or energy is None or valence is None:
                continue
            if track in by_id:
                conflicts += by_id[track] != (energy, valence)
                continue
            by_id[track] = (energy, valence)
            if isrc := playlist_csv.isrc(row):
                by_isrc.setdefault(isrc, (energy, valence))
    return by_id, by_isrc, conflicts


def read_values(path: Path) -> tuple[dict[str, Features], int]:
    """(energy, valence) by file path from a CSV with columns path, energy, valence.

    The first row of a path wins; also returns how many repeated paths disagree with it."""
    by_path: dict[str, Features] = {}
    conflicts = 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            row = {(k or "").strip().lower(): v for k, v in row.items()}
            location = row.get("path") or ""
            energy, valence = parse_percent(row.get("energy")), parse_percent(row.get("valence"))
            if not location or energy is None or valence is None:
                continue
            if location in by_path:
                conflicts += by_path[location] != (energy, valence)
                continue
            by_path[location] = (energy, valence)
    return by_path, conflicts


def match(tracks: list[tuple], index: LibraryIndex | None, by_id: dict[str, Features],
          by_isrc: dict[str, Features], by_path: dict[str, Features] | None = None) -> tuple[list[tuple], dict]:
    """One (track_id, energy, valence) per library track, and match counts.

    With by_path, values come from it by exact location and the index is not used."""
    out = []
    stats = {"tracks": len(tracks), "by_id": 0, "by_isrc": 0, "by_path": 0,
             "matched_ids": set(), "matched_paths": set()}
    for track, location, *_ in tracks:
        if by_path is not None:
            features = by_path.get(location)
            if features is not None:
                stats["by_path"] += 1
                stats["matched_paths"].add(location)
        else:
            features, how = index.lookup(track, by_id, by_isrc)
            if how == "spotify":
                stats["by_id"] += 1
                stats["matched_ids"].add(index.ids[track][0])
            elif how == "isrc":
                stats["by_isrc"] += 1
        energy, valence = features if features else (None, None)
        out.append((track, energy, valence))
    return out, stats


def changeset(rows: list[tuple], old: dict[int, tuple], description: str = "forro mixxx-features") -> Changeset:
    """The table changes: a None value keeps what is stored, a missing row is inserted."""
    changes = []
    for track, energy, valence in rows:
        before = old.get(track, (None, None))
        for column, value, stored in (("energy", energy, before[0]), ("valence", valence, before[1])):
            if value is not None and value != stored:
                changes.append(Change(TABLE, "track_id", track, column, stored, value))
    return Changeset(description, changes)
