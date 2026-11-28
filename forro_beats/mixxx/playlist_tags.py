"""Add a #tag per Spotify playlist to the Comment of each library track in it. Tags are only added."""

import sqlite3
from pathlib import Path

from forro_beats import playlist_csv
from forro_beats.mixxx.gateway import Change, Changeset
from forro_beats.mixxx.match import LibraryIndex

QUERY = ("SELECT l.id, tl.location, l.comment FROM library l "
         "JOIN track_locations tl ON l.location = tl.id WHERE l.mixxx_deleted = 0 AND tl.fs_deleted = 0")


def read_tracks(db: sqlite3.Connection) -> list[tuple[int, str, str | None]]:
    """(library id, location, comment as stored) of every visible track."""
    return db.execute(QUERY).fetchall()


def read_playlist(path: Path) -> list[dict]:
    """One dict per distinct track: Spotify id, ISRC and an "Artist - Song" label."""
    seen, out = set(), []
    for row in playlist_csv.read_rows(path):
        track = playlist_csv.track_id(row)
        if not track or track in seen:
            continue
        seen.add(track)
        out.append({"id": track, "isrc": playlist_csv.isrc(row), "label": playlist_csv.label(row)})
    return out


def add_tags(comment: str, tags: list[str]) -> str:
    missing = [t for t in tags if t not in comment.split()]
    return f"{comment.rstrip()} {' '.join(missing)}".strip() if missing else comment


def plan(playlists: list[tuple[str, list[dict]]], tracks: list[tuple], index: LibraryIndex,
         description: str = "forro mixxx-tags") -> tuple[Changeset, list[dict]]:
    """The comment changes, and per playlist: rows, matches by Spotify ID and by ISRC, and labels
    of the tracks not in the library."""
    tags_of: dict[int, list[str]] = {}
    stats = []
    for tag, entries in playlists:
        s = {"tag": tag, "rows": len(entries), "id": 0, "isrc": 0, "missing": []}
        for e in entries:
            found, how = index.tracks_for(e["id"], e["isrc"])
            if not found:
                s["missing"].append(e["label"])
                continue
            s["id" if how == "spotify" else "isrc"] += 1
            for t in found:
                if tag not in tags_of.setdefault(t, []):
                    tags_of[t].append(tag)
        stats.append(s)
    stored = {track: comment for track, _, comment in tracks}
    changes = []
    for track, tags in tags_of.items():
        new = add_tags(stored[track] or "", tags)
        if new != (stored[track] or ""):
            changes.append(Change("library", "id", track, "comment", stored[track], new))
    return Changeset(description, changes), stats
