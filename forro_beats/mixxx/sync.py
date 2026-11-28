"""Bring a Mixxx library to the catalog's values: index its files by Spotify ID, ISRC or audio digest,
resolve their facts and turn them into gateway changes. A track without a rating fact gets stars from
its Spotify play count, by quintiles over the library's tracks that have plays."""

import sqlite3
from dataclasses import dataclass, field

from forro_beats.audiohash import audio_digest
from forro_beats.catalog import grids
from forro_beats.catalog.resolve import Resolved, resolve
from forro_beats.catalog.store import Catalog, Fact, Track, track_key
from forro_beats.mixxx import features
from forro_beats.mixxx.gateway import Change, Changeset, table_columns
from forro_beats.mixxx.library import TrackRow, read_tracks
from forro_beats.mixxx.offsets import decoder_lag
from forro_beats.mixxx.playlist_tags import add_tags
from forro_beats.mixxx.writer import GRID_COLUMNS, stored_values
from forro_beats.tags import file_ids

DEFAULT_FIELDS = ("energy", "valence", "playlist", "grid", "rating")
MAPPED_FIELDS = DEFAULT_FIELDS + ("rhythm",)
# What each mapped field needs in the library table beyond gateway.REQUIRED_COLUMNS.
EXTRA_COLUMNS = {"rating": "rating", "rhythm": "genre"}
SAME_GRID_COLUMNS = ("bpm_lock", "beats_version", "beats_sub_version", "beats")


@dataclass
class Options:
    fields: tuple[str, ...] = DEFAULT_FIELDS
    include_locked: bool = False


@dataclass
class Library:
    tracks: list[TrackRow]
    stored: dict[int, dict]  # library id -> grid columns, comment and the extra columns, as stored
    features: dict[int, tuple]  # forro_track_features (energy, valence) by library id


@dataclass
class Report:
    tracks: int = 0
    rating_cuts: tuple[int, ...] | None = None  # play-count cut-offs of 2-5 stars, when plays were used
    with_plays: int = 0  # library tracks with plays > 0, the population of the cut-offs
    by_key: dict[str, int] = field(default_factory=dict)  # how library files were identified
    with_facts: int = 0
    fields: dict[str, dict] = field(default_factory=dict)  # field -> counts (with value, changed, skip reasons)


def check_fields(names) -> list[str]:
    """The names, deduplicated; raises ValueError for one sync cannot map."""
    out = list(dict.fromkeys(names))
    unknown = [n for n in out if n not in MAPPED_FIELDS]
    if unknown:
        raise ValueError(f"cannot sync {', '.join(unknown)}: sync maps {', '.join(MAPPED_FIELDS)}")
    return out


def read_library(conn: sqlite3.Connection, fields_used) -> Library:
    tracks = list(read_tracks(conn).values())
    stored = stored_values(conn)
    have = table_columns(conn, "library")
    extra = ["comment"] + [EXTRA_COLUMNS[f] for f in fields_used if f in EXTRA_COLUMNS]
    missing = [c for c in extra if c not in have]
    if missing:
        raise ValueError(f"the library has no column {', '.join(missing)}")
    for row in conn.execute(f"SELECT id, {', '.join(extra)} FROM library"):
        if row[0] in stored:
            stored[row[0]].update(zip(extra, row[1:]))
    return Library(tracks, stored, features.existing_rows(conn))


def index(tracks: list[TrackRow], catalog_tracks: dict[str, Track], ids=file_ids,
          digest=audio_digest) -> tuple[dict[int, list[str]], dict[str, int]]:
    """Catalog keys per library id, and how the files were identified. A file is known by its Spotify
    ID and ISRC tags, else by its audio digest. Catalog tracks with the same ISRC count too, unless
    their Spotify ID is tagged on some library file (that file is the match, as in mixxx-tags)."""
    tagged = {t.id: ids(t.location) for t in tracks}
    library_ids = {s for s, _ in tagged.values() if s}
    by_isrc: dict[str, list[str]] = {}
    for t in catalog_tracks.values():
        if t.isrc and not (t.spotify_id and t.spotify_id in library_ids):
            by_isrc.setdefault(t.isrc, []).append(t.key)
    keys, counts = {}, {"spotify": 0, "isrc": 0, "audio": 0, "unreadable": 0}
    for t in tracks:
        spotify, isrc = tagged[t.id]
        found = []
        if spotify:
            found.append(track_key(spotify))
        if isrc:
            found += [track_key(isrc=isrc)] + by_isrc.get(isrc, [])
        if not found:
            try:
                found.append(track_key(digest=digest(t.location)))
            except OSError:
                counts["unreadable"] += 1
                continue
        counts["spotify" if spotify else "isrc" if isrc else "audio"] += 1
        keys[t.id] = list(dict.fromkeys(found))
    return keys, counts


def quintile_cuts(values: list[int]) -> list[int]:
    """The play counts that separate 1-5 stars so that each gets about a fifth of the values."""
    if not values:
        return [0, 0, 0, 0]
    ordered = sorted(values)
    return [ordered[max((i + 1) * len(ordered) // 5 - 1, 0)] for i in range(4)]


def stars_for(plays: int, cuts: list[int]) -> int:
    """1 plus the number of cut-offs the play count exceeds."""
    return 1 + sum(plays > c for c in cuts)


def _same(a, b) -> bool:
    norm = (lambda v: bytes(v) if isinstance(v, (bytearray, memoryview)) else v)
    return norm(a) == norm(b)


def plan_grid(row: TrackRow, old: dict, value: dict, include_locked: bool) -> tuple[dict | None, str]:
    """The new grid columns, or None and why not. Same rules as mixxx-grid-import, and a forro-beats
    grid edited in Mixxx since it was written is never replaced."""
    try:
        lag, _ = decoder_lag(row.location)
    except OSError:
        return None, "file not found"
    if lag is None:
        return None, "decoder offset unknown"
    try:
        new_value = grids.convert(value, row.sample_rate, lag, row.duration)
    except ValueError as e:
        return None, str(e)
    new = {"bpm": new_value["bpm"], "bpm_lock": new_value["bpm_lock"], "beats_version": new_value["version"],
           "beats_sub_version": new_value["sub_version"], "beats": grids.blob(new_value)}
    # The bpm column is left out, as in mixxx-grid-import: Mixxx may store it rounded for the same grid.
    if all(_same(old[c], new[c]) for c in SAME_GRID_COLUMNS):
        return None, "already the same"
    sub_version = old["beats_sub_version"] or ""
    if old["bpm_lock"] and grids.OURS not in sub_version and not include_locked:
        return None, "BPM locked here, not by forro-beats"
    if grids.OURS in sub_version and grids.edited(sub_version, old["beats"] or b""):
        return None, "edited in Mixxx after forro-beats wrote it"
    return new, ""


def plan(library: Library, keys: dict[int, list[str]], facts_by_key: dict[str, list[Fact]],
         options: Options, description: str = "forro sync") -> tuple[Changeset, Report]:
    report = Report(tracks=len(library.tracks))
    stats = {f: {"with value": 0, "changed": 0} for f in options.fields}
    library_changes, feature_rows = [], []
    resolved: dict[int, dict[str, Resolved]] = {}
    for row in library.tracks:
        resolved[row.id] = resolve([f for k in keys.get(row.id, []) for f in facts_by_key.get(k, [])])
    stars: dict[int, int] = {}
    if "rating" in options.fields:
        plays = {i: v["plays"].value for i, v in resolved.items()
                 if "plays" in v and isinstance(v["plays"].value, int) and v["plays"].value > 0}
        if plays:
            cuts = quintile_cuts(list(plays.values()))
            report.rating_cuts, report.with_plays = tuple(cuts), len(plays)
            stars = {i: stars_for(n, cuts) for i, n in plays.items()}
    for row in library.tracks:
        values = {name: v for name, v in resolved[row.id].items() if name in options.fields}
        if "rating" not in values and row.id in stars:
            values["rating"] = Resolved(stars[row.id], "measured", "plays", "")
            stats["rating"]["from plays"] = stats["rating"].get("from plays", 0) + 1
        if not values:
            continue
        report.with_facts += 1
        old = library.stored[row.id]
        for name in values:
            stats[name]["with value"] += 1

        def note(name: str, reason: str = "", changed: bool = False):
            if changed:
                stats[name]["changed"] += 1
            elif reason:
                stats[name][reason] = stats[name].get(reason, 0) + 1

        if "energy" in values or "valence" in values:
            energy, valence = values.get("energy"), values.get("valence")
            feature_rows.append((row.id, energy.value if energy else None, valence.value if valence else None))
        if (tags := values.get("playlist")) is not None:
            comment = add_tags(old["comment"] or "", list(tags.value))
            if comment != (old["comment"] or ""):
                library_changes.append(Change("library", "id", row.id, "comment", old["comment"], comment))
                note("playlist", changed=True)
            else:
                note("playlist", "already tagged")
        if (grid := values.get("grid")) is not None:
            new, reason = plan_grid(row, old, grid.value, options.include_locked)
            if new is None:
                note("grid", reason)
            else:
                library_changes += [Change("library", "id", row.id, c, old[c], new[c])
                                    for c in GRID_COLUMNS if not _same(old[c], new[c])]
                note("grid", changed=True)
        if (rating := values.get("rating")) is not None:
            if old["rating"]:
                note("rating", "rated in Mixxx" if old["rating"] != rating.value else "already the same")
            else:
                library_changes.append(Change("library", "id", row.id, "rating", old["rating"], rating.value))
                note("rating", changed=True)
        if (rhythm := values.get("rhythm")) is not None:
            genre = rhythm.value + ("?" if rhythm.kind == "guess" else "")
            stats["rhythm"][f"kind {rhythm.kind}"] = stats["rhythm"].get(f"kind {rhythm.kind}", 0) + 1
            if genre != old["genre"]:
                library_changes.append(Change("library", "id", row.id, "genre", old["genre"], genre))
                note("rhythm", changed=True)
            else:
                note("rhythm", "already the same")
    feature_changes = features.changeset(feature_rows, library.features).changes
    for c in feature_changes:
        stats[c.column]["changed"] += 1
    for name in ("energy", "valence"):
        if name in stats:
            stats[name]["unchanged"] = stats[name]["with value"] - stats[name]["changed"]
    report.fields = stats
    return Changeset(description, library_changes + feature_changes), report


def facts_by_key(catalog: Catalog, field_names) -> dict[str, list[Fact]]:
    """The facts of the fields, by key; plays come along with rating, which is derived from them."""
    names = list(field_names) + (["plays"] if "rating" in field_names else [])
    out: dict[str, list[Fact]] = {}
    for f in catalog.facts(names):
        out.setdefault(f.key, []).append(f)
    return out


def sync_plan(conn: sqlite3.Connection, catalog: Catalog, options: Options) -> tuple[Changeset, Report]:
    """Read the library and the catalog, and plan the changes."""
    library = read_library(conn, options.fields)
    keys, counts = index(library.tracks, catalog.tracks())
    changeset, report = plan(library, keys, facts_by_key(catalog, options.fields), options)
    report.by_key = counts
    return changeset, report
