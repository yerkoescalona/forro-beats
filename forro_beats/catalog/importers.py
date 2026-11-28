"""Fill the catalog from playlist exports, measured values, Mixxx grids, theme guesses, by-ear labels,
Spotify play counts and facts CSVs. Each returns counts for the command to print."""

import csv
import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from forro_beats import playlist_csv
from forro_beats.audiohash import audio_digest
from forro_beats.catalog import facts_csv, grids
from forro_beats.catalog.fields import FactError
from forro_beats.catalog.store import Catalog, key_type, now, track_key
from forro_beats.mixxx.offsets import decoder_lag
from forro_beats.tags import file_ids
from forro_beats.tags import spotify_id as parse_spotify_id

VISIBLE = ("FROM library l JOIN track_locations tl ON l.location = tl.id "
           "WHERE l.mixxx_deleted = 0 AND tl.fs_deleted = 0")


def _count(stats: dict, outcome: str) -> None:
    stats[outcome] = stats.get(outcome, 0) + 1


def file_key(path: Path) -> tuple[str | None, str | None, str | None]:
    """(key, Spotify ID, ISRC) of an audio file: from its tags, else its audio digest; key None when
    the file cannot be read."""
    spotify, isrc = file_ids(Path(path))
    if spotify or isrc:
        return track_key(spotify, isrc), spotify, isrc
    try:
        return track_key(digest=audio_digest(Path(path))), None, None
    except OSError:
        return None, None, None


def import_playlists(catalog: Catalog, playlists: list[tuple[Path, str]]) -> list[dict]:
    """A playlist fact (label, source playlist:<tag>) per track of each CSV. A CSV is the whole
    playlist: tracks no longer in it lose that source's fact. The tag's facts under the old source
    name exportify:<tag> are removed."""
    stamp, out = now(), []
    for path, tag in playlists:
        source = f"playlist:{tag}"
        stats = {"tag": tag, "rows": 0, "keys": 0, "no id": 0}
        keys = set()
        for row in playlist_csv.read_rows(path):
            stats["rows"] += 1
            spotify, isrc = playlist_csv.track_id(row), playlist_csv.isrc(row) or None
            key = track_key(spotify, isrc)
            if key is None:
                stats["no id"] += 1
                continue
            catalog.add_track(key, spotify, isrc, row.get("Artist"), row.get("Song"))
            if key not in keys:
                keys.add(key)
                _count(stats, catalog.add_fact(key, "playlist", tag, "label", source, created_at=stamp))
        stats["keys"] = len(keys)
        stats["removed"] = catalog.remove_facts("playlist", source, keep=keys)
        stats["migrated"] = catalog.remove_facts("playlist", f"exportify:{tag}")
        out.append(stats)
    catalog.commit()
    return out


import_exportify = import_playlists  # old name


def _percent(text: str | None) -> int | None:
    try:
        number = round(float((text or "").strip()))
    except ValueError:
        return None
    return number if 0 <= number <= 100 else None


def import_values(catalog: Catalog, path: Path, source: str = "essentia-calibrated",
                  source_version: str | None = None) -> dict:
    """energy and valence (measured) from a CSV with columns path, energy, valence; the track is
    found by the file's tags, else its audio digest."""
    stamp = now()
    stats = {"rows": 0, "no values": 0, "file not found": 0, "keys": set()}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            row = {(k or "").strip().lower(): v for k, v in row.items()}
            stats["rows"] += 1
            energy, valence = _percent(row.get("energy")), _percent(row.get("valence"))
            location = (row.get("path") or "").strip()
            if not location or (energy is None and valence is None):
                stats["no values"] += 1
                continue
            key, spotify, isrc = file_key(Path(location))
            if key is None:
                stats["file not found"] += 1
                continue
            stats["keys"].add(key)
            catalog.add_track(key, spotify, isrc)
            for name, value in (("energy", energy), ("valence", valence)):
                if value is not None:
                    _count(stats, catalog.add_fact(key, name, value, "measured", source, source_version, stamp))
    catalog.commit()
    stats["keys"] = len(stats["keys"])
    return stats


def connect_read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)


def import_mixxx_grids(catalog: Catalog, db_path: Path) -> dict:
    """A grid fact (measured, source mixxx-grid) per forro-beats grid in the library, read-only."""
    stamp = now()
    stats = {"tracks": 0, "not forro-beats": 0, "file not found": 0, "not reproducible": 0, "conflicts": 0}
    conn = connect_read_only(db_path)
    try:
        rows = conn.execute("SELECT tl.location, l.samplerate, l.bpm, l.bpm_lock, COALESCE(l.beats_version, ''), "
                            "COALESCE(l.beats_sub_version, ''), l.beats, l.artist, l.title " + VISIBLE).fetchall()
    finally:
        conn.close()
    seen: dict[str, dict] = {}
    for location, rate, bpm, lock, version, sub_version, blob, artist, title in rows:
        stats["tracks"] += 1
        if grids.OURS not in sub_version or not blob:
            stats["not forro-beats"] += 1
            continue
        path = Path(location)
        if not path.is_file():
            stats["file not found"] += 1
            continue
        lag, _ = decoder_lag(path)
        try:
            value = grids.value_from_row(version, sub_version, blob, bpm, lock, rate, lag)
            exact = grids.blob(value) == bytes(blob)
        except (ValueError, KeyError, IndexError, TypeError):
            exact = False
        if not exact:
            stats["not reproducible"] += 1
            continue
        key, spotify, isrc = file_key(path)
        if key is None:
            stats["file not found"] += 1
            continue
        if key in seen and seen[key] != value:
            stats["conflicts"] += 1
        seen[key] = value
        catalog.add_track(key, spotify, isrc, artist, title)
        _count(stats, catalog.add_fact(key, "grid", value, "measured", "mixxx-grid", grids.model(sub_version), stamp))
    catalog.commit()
    stats["keys"] = len(seen)
    return stats


def theme_files(paths: Iterable[Path]) -> list[Path]:
    """The *_themes.csv files of each directory, and each file given."""
    out = []
    for p in paths:
        p = Path(p)
        out += sorted(p.glob("*_themes.csv")) if p.is_dir() else [p]
    return out


def import_themes(catalog: Catalog, paths: Iterable[Path], source: str = "forro-themes") -> dict:
    """theme and theme_secondary (guess) from forro-themes output: playlist CSV columns plus
    primary_theme and secondary_theme."""
    stamp = now()
    files = theme_files(paths)
    stats = {"files": len(files), "rows": 0, "no id": 0, "no theme": 0, "keys": set()}
    for path in files:
        for row in playlist_csv.read_rows(path):
            stats["rows"] += 1
            spotify, isrc = playlist_csv.track_id(row), playlist_csv.isrc(row) or None
            key = track_key(spotify, isrc)
            if key is None:
                stats["no id"] += 1
                continue
            primary, secondary = (row.get("primary_theme") or "").strip(), (row.get("secondary_theme") or "").strip()
            if not primary:
                stats["no theme"] += 1
                continue
            stats["keys"].add(key)
            catalog.add_track(key, spotify, isrc, row.get("Artist"), row.get("Song"))
            _count(stats, catalog.add_fact(key, "theme", primary, "guess", source, created_at=stamp))
            if secondary:
                _count(stats, catalog.add_fact(key, "theme_secondary", secondary, "guess", source, created_at=stamp))
    catalog.commit()
    stats["keys"] = len(stats["keys"])
    return stats


def _local_time(text: str) -> str:
    """A time from a local-clock column (no offset means this machine's zone) as UTC."""
    try:
        moment = datetime.fromisoformat(text.strip())
    except ValueError:
        return now()
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def import_rhythms(catalog: Catalog, path: Path, source: str = "by-ear") -> dict:
    """rhythm (label) from a CSV with columns track_id, rhythm, date, path; the track is found by the
    audio file's tags, else its audio digest. The newest row of a file wins."""
    stats = {"rows": 0, "no rhythm": 0, "file not found": 0}
    newest: dict[str, tuple[str, str, str]] = {}  # location -> (rhythm, time, "Artist - Title")
    for row in playlist_csv.read_rows(path):
        stats["rows"] += 1
        rhythm, location = (row.get("rhythm") or "").strip(), (row.get("path") or "").strip()
        if not rhythm or not location:
            stats["no rhythm"] += 1
            continue
        when = _local_time(row.get("date") or "")
        if location not in newest or when >= newest[location][1]:
            newest[location] = (rhythm, when, (row.get("track_id") or "").strip())
    keys = set()
    for location, (rhythm, when, label) in newest.items():
        key, spotify, isrc = file_key(Path(location))
        if key is None:
            stats["file not found"] += 1
            continue
        keys.add(key)
        artist, _, title = label.partition(" - ")
        catalog.add_track(key, spotify, isrc, artist if title else None, title or None)
        _count(stats, catalog.add_fact(key, "rhythm", rhythm, "label", source, created_at=when))
    catalog.commit()
    stats["keys"] = len(keys)
    stats["keys by type"] = {t: sum(key_type(k) == t for k in keys) for t in sorted({key_type(k) for k in keys})}
    return stats


MIN_MS_PLAYED = 30000  # shorter plays are mostly skips
PLAYS_SOURCE = "spotify-streaming-history"


def history_files(paths: Iterable[Path]) -> list[Path]:
    """The Streaming_History_Audio_*.json files of each directory, and each file given."""
    out = []
    for p in paths:
        p = Path(p)
        out += sorted(p.glob("Streaming_History_Audio_*.json")) if p.is_dir() else [p]
    return out


def import_plays(catalog: Catalog, paths: Iterable[Path], source: str = PLAYS_SOURCE) -> dict:
    """plays (measured) per Spotify track id from a Spotify Extended Streaming History: entries of at
    least MIN_MS_PLAYED ms with a spotify_track_uri. The history is the whole snapshot: the source's
    plays facts of tracks no longer in it are removed. Only counts, artist and title are kept."""
    stamp = now()
    files = history_files(paths)
    stats = {"files": len(files), "entries": 0, "plays": 0, "short": 0, "no track id": 0}
    counts: dict[str, int] = {}
    names: dict[str, tuple[str | None, str | None]] = {}
    for path in files:
        with open(path, encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            raise ValueError(f"{path}: not a streaming history (expected a JSON list)")
        for e in entries:
            stats["entries"] += 1
            spotify = parse_spotify_id(e.get("spotify_track_uri"))
            if spotify is None:
                stats["no track id"] += 1
                continue
            if (e.get("ms_played") or 0) < MIN_MS_PLAYED:
                stats["short"] += 1
                continue
            stats["plays"] += 1
            counts[spotify] = counts.get(spotify, 0) + 1
            names[spotify] = (e.get("master_metadata_album_artist_name"), e.get("master_metadata_track_name"))
    keys = set()
    for spotify, n in counts.items():
        key = track_key(spotify)
        keys.add(key)
        catalog.add_track(key, spotify, None, *names[spotify])
        _count(stats, catalog.add_fact(key, "plays", n, "measured", source, created_at=stamp))
    stats["keys"] = len(keys)
    stats["removed"] = catalog.remove_facts("plays", source, keep=keys)
    catalog.commit()
    return stats


def import_facts(catalog: Catalog, paths: Iterable[Path]) -> tuple[dict, list[str]]:
    """Every row of the facts CSVs, or nothing when any row is invalid (then the errors)."""
    rows, errors = [], []
    for path in paths:
        got, bad = facts_csv.read_facts(path)
        rows += got
        errors += [f"{path}: {e}" for e in bad]
    if errors:
        return {}, errors
    stats = {"rows": len(rows)}
    try:
        for r in rows:
            key = track_key(r.spotify_id, r.isrc)
            catalog.add_track(key, r.spotify_id, r.isrc)
            _count(stats, catalog.add_fact(key, r.field, r.value, r.kind, r.source, r.source_version, r.created_at))
    except FactError as e:
        catalog.conn.rollback()
        return {}, [str(e)]
    catalog.commit()
    return stats, []


def export_facts(catalog: Catalog, out: Path, field_names=None) -> dict:
    """Write the facts with a Spotify ID or ISRC as a facts CSV; facts known only by audio digest
    cannot be named there and are counted as left out."""
    tracks = catalog.tracks()
    rows, left_out = [], 0
    for f in catalog.facts(field_names):
        t = tracks.get(f.key)
        spotify = t.spotify_id if t else None
        isrc = t.isrc if t else None
        kind, _, ident = f.key.partition(":")
        if kind == "spotify":
            spotify = ident
        elif kind == "isrc":
            isrc = ident
        if not spotify and not isrc:
            left_out += 1
            continue
        rows.append(facts_csv.FactRow(spotify, isrc, f.field, f.value, f.kind, f.source, f.source_version,
                                      f.created_at))
    return {"written": facts_csv.write_facts(out, rows), "left out": left_out}
