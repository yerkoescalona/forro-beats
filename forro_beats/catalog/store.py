"""The catalog file: one SQLite database of tracks and their facts. It stores no file paths, so the
same file serves every machine and every library."""

import json
import os
import socket
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forro_beats.catalog import fields

FORMAT_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS track (key TEXT PRIMARY KEY, spotify_id TEXT, isrc TEXT, artist TEXT, title TEXT);
CREATE TABLE IF NOT EXISTS fact (
    key TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('label', 'measured', 'guess')),
    source TEXT NOT NULL,
    source_version TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (key, field, source)
);
CREATE INDEX IF NOT EXISTS fact_field ON fact (field);
CREATE INDEX IF NOT EXISTS track_isrc ON track (isrc);
"""


class CatalogError(RuntimeError):
    """The catalog file cannot be used."""


@dataclass(frozen=True)
class Fact:
    key: str
    field: str
    value: Any
    kind: str
    source: str
    source_version: str | None
    created_at: str


@dataclass(frozen=True)
class Track:
    key: str
    spotify_id: str | None
    isrc: str | None
    artist: str | None
    title: str | None


def default_path(configured: Path | None = None) -> Path:
    """The configured catalog, else %LOCALAPPDATA%\\forro\\catalog.sqlite on Windows and
    ~/.local/share/forro/catalog.sqlite elsewhere."""
    if configured is not None:
        return Path(configured).expanduser()
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "forro" / "catalog.sqlite"
    return Path.home() / ".local" / "share" / "forro" / "catalog.sqlite"


def track_key(spotify_id: str | None = None, isrc: str | None = None, digest: str | None = None) -> str | None:
    """spotify:<id>, else isrc:<code>, else audio:<digest>; None without any."""
    if spotify_id:
        return f"spotify:{spotify_id}"
    if isrc:
        return f"isrc:{isrc.strip().upper()}"
    if digest:
        return f"audio:{digest}"
    return None


def key_type(key: str) -> str:
    return key.split(":", 1)[0]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_time(text: str) -> str:
    """An ISO 8601 time as UTC with seconds; a time without an offset is taken as UTC."""
    try:
        moment = datetime.fromisoformat(str(text).strip())
    except ValueError:
        raise fields.FactError(f"created_at is not an ISO 8601 time: {text!r}") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def encode_value(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Catalog:
    """An open catalog; writes become visible on commit()."""

    def __init__(self, conn: sqlite3.Connection, path: Path):
        self.conn, self.path, self._dirty = conn, path, False

    @classmethod
    def open(cls, path: Path, create: bool = False) -> "Catalog":
        path = Path(path).expanduser()
        if not path.is_file():
            if not create:
                raise CatalogError(f"no catalog at {path}")
            path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if not tables:
                conn.executescript(SCHEMA)
                stamp = now()
                conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)",
                                 [("format_version", str(FORMAT_VERSION)), ("created", stamp),
                                  ("updated", stamp), ("host", socket.gethostname())])
                conn.commit()
            elif not {"meta", "track", "fact"} <= tables:
                raise CatalogError(f"{path} is not a forro catalog")
            row = conn.execute("SELECT value FROM meta WHERE key = 'format_version'").fetchone()
            try:
                version = int(row[0]) if row else None
            except ValueError:
                version = None
            if version is None:
                raise CatalogError(f"{path} has no format_version")
            if version > FORMAT_VERSION:
                raise CatalogError(f"{path} has catalog format {version}; this forro-beats reads up to "
                                   f"{FORMAT_VERSION}: update forro-beats")
        except sqlite3.DatabaseError as e:
            conn.close()
            raise CatalogError(f"cannot read {path}: {e}") from e
        except CatalogError:
            conn.close()
            raise
        return cls(conn, path)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def commit(self) -> None:
        """Commit; when anything changed, also record when and on which host."""
        if self._dirty:
            self.conn.executemany("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                                  [("updated", now()), ("host", socket.gethostname())])
            self._dirty = False
        self.conn.commit()

    def meta(self) -> dict[str, str]:
        return dict(self.conn.execute("SELECT key, value FROM meta"))

    def add_track(self, key: str, spotify_id: str | None = None, isrc: str | None = None,
                  artist: str | None = None, title: str | None = None) -> None:
        """Insert or complete a track row; a non-empty value given replaces the stored one."""
        values = [v.strip() if isinstance(v, str) and v.strip() else None for v in (spotify_id, isrc, artist, title)]
        if values[1]:
            values[1] = values[1].upper()
        before = self.conn.execute("SELECT spotify_id, isrc, artist, title FROM track WHERE key = ?",
                                   (key,)).fetchone()
        after = tuple(new if new is not None else (before[i] if before else None) for i, new in enumerate(values))
        if before is not None and tuple(before) == after:
            return
        self.conn.execute("INSERT OR REPLACE INTO track (key, spotify_id, isrc, artist, title) "
                          "VALUES (?, ?, ?, ?, ?)", (key, *after))
        self._dirty = True

    def add_fact(self, key: str, field: str, value, kind: str, source: str, source_version: str | None = None,
                 created_at: str | None = None) -> str:
        """Store a fact, replacing the one with the same key, field and source. Returns 'added',
        'updated' or 'same'; a fact that is the same keeps its created_at."""
        if not source or not isinstance(source, str):
            raise fields.FactError("a fact needs a source")
        value = fields.check(field, value, kind)
        text = encode_value(value)
        stamp = normalize_time(created_at) if created_at else now()
        version = source_version or None
        old = self.conn.execute("SELECT value, kind, source_version FROM fact WHERE key = ? AND field = ? "
                                "AND source = ?", (key, field, source)).fetchone()
        if old is not None and tuple(old) == (text, kind, version):
            return "same"
        self.conn.execute("INSERT OR REPLACE INTO fact (key, field, value, kind, source, source_version, "
                          "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (key, field, text, kind, source, version, stamp))
        self._dirty = True
        return "added" if old is None else "updated"

    def remove_facts(self, field: str, source: str, keep=()) -> int:
        """Delete the source's facts of the field except those of the keys in `keep`; returns how many."""
        keep = set(keep)
        stale = [k for (k,) in self.conn.execute("SELECT key FROM fact WHERE field = ? AND source = ?",
                                                 (field, source)) if k not in keep]
        self.conn.executemany("DELETE FROM fact WHERE key = ? AND field = ? AND source = ?",
                              [(k, field, source) for k in stale])
        self._dirty = self._dirty or bool(stale)
        return len(stale)

    def facts(self, field_names=None) -> list[Fact]:
        """Every fact, or those of the given fields."""
        sql = "SELECT key, field, value, kind, source, source_version, created_at FROM fact"
        args: tuple = ()
        if field_names is not None:
            names = list(field_names)
            sql += f" WHERE field IN ({', '.join('?' * len(names))})"
            args = tuple(names)
        return [Fact(k, f, json.loads(v), kind, s, sv, t)
                for k, f, v, kind, s, sv, t in self.conn.execute(sql + " ORDER BY key, field, source", args)]

    def tracks(self) -> dict[str, Track]:
        return {r[0]: Track(*r) for r in self.conn.execute(
            "SELECT key, spotify_id, isrc, artist, title FROM track")}

    def status(self) -> dict:
        """Format, times, track and key counts, and fact counts per (field, kind, source)."""
        keys = [r[0] for r in self.conn.execute("SELECT key FROM track UNION SELECT key FROM fact")]
        by_type: dict[str, int] = {}
        for key in keys:
            by_type[key_type(key)] = by_type.get(key_type(key), 0) + 1
        counts = self.conn.execute("SELECT field, kind, source, COUNT(*), COUNT(DISTINCT key) FROM fact "
                                   "GROUP BY field, kind, source ORDER BY field, kind, source").fetchall()
        with_facts = self.conn.execute("SELECT COUNT(DISTINCT key) FROM fact").fetchone()[0]
        tracks = self.conn.execute("SELECT COUNT(*) FROM track").fetchone()[0]
        return {"path": str(self.path), "meta": self.meta(), "tracks": tracks, "keys": len(keys),
                "keys_with_facts": with_facts,
                "keys_by_type": by_type, "facts": counts}
