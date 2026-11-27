"""Opt-in SQLite triggers that log Mixxx's own library changes into forro_events.

The triggers run inside Mixxx's writes, so they use only core SQL that any SQLite Mixxx ships
with can parse, and a failing trigger would fail Mixxx's write: remove them before upgrading
Mixxx (SQLite refuses to drop a column a trigger names).
"""

import sqlite3

TRIGGERS_VERSION = "1"
EVENTS_TABLE = "forro_events"
META_TABLE = "forro_meta"
PREFIX = "forro_"

TABLES = {
    EVENTS_TABLE: f"""CREATE TABLE IF NOT EXISTS {EVENTS_TABLE} (
        id INTEGER PRIMARY KEY,
        time TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        track_id INTEGER,
        location_id INTEGER,
        kind TEXT NOT NULL,
        detail TEXT)""",
    META_TABLE: f"CREATE TABLE IF NOT EXISTS {META_TABLE} (key TEXT PRIMARY KEY, value TEXT)",
}

_LOG = f"INSERT INTO {EVENTS_TABLE} (track_id, location_id, kind, detail) VALUES"

# Mixxx's TrackDAO::updateTrack rewrites every column on each save, so every UPDATE trigger
# compares OLD and NEW.
TRIGGERS = {
    "forro_track_added": f"""CREATE TRIGGER forro_track_added AFTER INSERT ON library
        BEGIN {_LOG} (NEW.id, NEW.location, 'added', NULL); END""",
    "forro_grid_changed": f"""CREATE TRIGGER forro_grid_changed
        AFTER UPDATE OF beats, beats_version, beats_sub_version ON library
        WHEN NEW.beats IS NOT OLD.beats OR NEW.beats_version IS NOT OLD.beats_version
          OR NEW.beats_sub_version IS NOT OLD.beats_sub_version
        BEGIN {_LOG} (NEW.id, NEW.location, 'grid', NEW.beats_sub_version); END""",
    "forro_track_hidden": f"""CREATE TRIGGER forro_track_hidden AFTER UPDATE OF mixxx_deleted ON library
        WHEN NEW.mixxx_deleted IS NOT OLD.mixxx_deleted
        BEGIN {_LOG} (NEW.id, NEW.location,
            CASE WHEN COALESCE(NEW.mixxx_deleted, 0) != 0 THEN 'hidden' ELSE 'unhidden' END, NULL); END""",
    "forro_track_removed": f"""CREATE TRIGGER forro_track_removed AFTER DELETE ON library
        BEGIN {_LOG} (OLD.id, OLD.location, 'removed', NULL); END""",
    "forro_track_moved": f"""CREATE TRIGGER forro_track_moved AFTER UPDATE OF location ON track_locations
        WHEN NEW.location IS NOT OLD.location
        BEGIN {_LOG} ((SELECT id FROM library WHERE location = NEW.id), NEW.id, 'moved', NEW.location); END""",
}


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _our_triggers(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'forro\\_%' ESCAPE '\\' "
        "ORDER BY name")]


def _version(conn: sqlite3.Connection) -> str | None:
    if META_TABLE not in _tables(conn):
        return None
    row = conn.execute(f"SELECT value FROM {META_TABLE} WHERE key = 'triggers_version'").fetchone()
    return row[0] if row else None


class _Savepoint:
    """A savepoint: its own transaction outside one, nested inside one."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("SAVEPOINT forro_events")

    def __exit__(self, kind, value, tb):
        if kind is not None:
            self.conn.execute("ROLLBACK TO forro_events")
        self.conn.execute("RELEASE forro_events")
        return False


def install_triggers(conn: sqlite3.Connection) -> bool:
    """Create the tables and triggers; recreate the triggers when their version differs or one is
    missing. Returns whether anything changed."""
    with _Savepoint(conn):
        for sql in TABLES.values():
            conn.execute(sql)
        present = set(_our_triggers(conn))
        if _version(conn) == TRIGGERS_VERSION and present == set(TRIGGERS):
            return False
        for name in present:
            conn.execute(f'DROP TRIGGER IF EXISTS "{name}"')
        for sql in TRIGGERS.values():
            conn.execute(sql)
        conn.execute(f"INSERT OR REPLACE INTO {META_TABLE} (key, value) VALUES ('triggers_version', ?)",
                     (TRIGGERS_VERSION,))
    return True


def remove_triggers(conn: sqlite3.Connection, drop_tables: bool = False) -> list[str]:
    """Drop every forro_ trigger first, then the tables if asked (else only the version entry).
    Returns the triggers dropped."""
    with _Savepoint(conn):
        names = _our_triggers(conn)
        for name in names:
            conn.execute(f'DROP TRIGGER IF EXISTS "{name}"')
        tables = _tables(conn)
        if drop_tables:
            for table in (EVENTS_TABLE, META_TABLE):
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        elif META_TABLE in tables:
            conn.execute(f"DELETE FROM {META_TABLE} WHERE key = 'triggers_version'")
    return names


def trigger_status(conn: sqlite3.Connection) -> dict:
    """version, triggers present, events table present, event count, broken (triggers present
    but forro_events missing: every Mixxx write they fire on fails) and current (all of this
    version's triggers present)."""
    names = _our_triggers(conn)
    has_events = EVENTS_TABLE in _tables(conn)
    version = _version(conn)
    return {
        "version": version,
        "triggers": names,
        "events_table": has_events,
        "events": conn.execute(f"SELECT COUNT(*) FROM {EVENTS_TABLE}").fetchone()[0] if has_events else None,
        "broken": bool(names) and not has_events,
        "current": has_events and version == TRIGGERS_VERSION and set(names) == set(TRIGGERS),
    }


def max_event_id(conn: sqlite3.Connection) -> int | None:
    """The highest event id (0 when empty); None without the events table."""
    if EVENTS_TABLE not in _tables(conn):
        return None
    return conn.execute(f"SELECT COALESCE(MAX(id), 0) FROM {EVENTS_TABLE}").fetchone()[0]


def read_events(conn: sqlite3.Connection, since_id: int = 0) -> list[dict]:
    """Events with id above since_id, oldest first; empty without the events table."""
    if EVENTS_TABLE not in _tables(conn):
        return []
    rows = conn.execute(f"SELECT id, time, track_id, location_id, kind, detail FROM {EVENTS_TABLE} "
                        "WHERE id > ? ORDER BY id", (since_id,))
    return [dict(zip(("id", "time", "track_id", "location_id", "kind", "detail"), r)) for r in rows]
