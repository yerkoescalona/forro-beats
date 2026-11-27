"""The guarded way to write to a Mixxx library: checks, backup, one transaction, a change log, undo."""

import csv
import hashlib
import json
import os
import platform
import socket
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from forro_beats import __version__
from forro_beats.mixxx import events, library

KNOWN_SCHEMAS = frozenset({39})

# Every column the package reads or writes in Mixxx's own tables.
REQUIRED_COLUMNS = {
    "library": ("id", "location", "samplerate", "duration", "bpm", "bpm_lock", "beats_version",
                "beats_sub_version", "beats", "mixxx_deleted", "comment", "artist", "title"),
    "track_locations": ("id", "location", "fs_deleted"),
    "cues": ("track_id", "position", "hotcue"),
}

SIDE_TABLE_PREFIX = "forro_"

# Side tables apply() creates, inside its transaction, when a change needs one that is missing. The
# definition is the patched Mixxx 2.6 build's own, so either may create it first.
SIDE_TABLES = {
    "forro_track_features": "CREATE TABLE IF NOT EXISTS forro_track_features (track_id INTEGER PRIMARY KEY, "
                            "energy INTEGER, valence INTEGER, stem INTEGER)",
}


class GuardError(RuntimeError):
    """The library must not be written now; `problems` says why."""

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


def schema_version(conn: sqlite3.Connection) -> int | None:
    """mixxx.schema.version from the settings table; None if absent or not a number."""
    try:
        row = conn.execute("SELECT value FROM settings WHERE name = 'mixxx.schema.version'").fetchone()
    except sqlite3.Error:
        return None
    try:
        return int(row[0]) if row else None
    except (TypeError, ValueError):
        return None


def table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM pragma_table_info(?)", (table,))}


def missing_columns(conn: sqlite3.Connection) -> list[str]:
    """Required columns absent from the library, as 'table.column'."""
    missing = []
    for table, columns in REQUIRED_COLUMNS.items():
        have = table_columns(conn, table)
        missing += [f"{table}.{c}" for c in columns if c not in have]
    return missing


def writable_problems(db_path: Path, allow_schemas=()) -> list[tuple[str, str]]:
    """Why the library must not be written now, as (code, message) pairs; empty when it may be.

    Codes: missing, open, open-unknown, unreadable, schema, columns, readonly. On Linux every
    process holding the file counts, this one included, so close own connections first.
    """
    path = Path(db_path)
    if not path.is_file():
        return [("missing", f"no database at {path}")]
    problems = []
    try:
        if users := library.mixxx_running(path):
            problems.append(("open", f"Mixxx is running or has the library open ({', '.join(users)}): "
                                     "close it first"))
    except library.MixxxCheckError as e:
        problems.append(("open-unknown", f"cannot tell whether Mixxx has the library open: {e}"))
    try:
        conn = library.connect_read_only(path)
        try:
            version, missing = schema_version(conn), missing_columns(conn)
        finally:
            conn.close()
    except sqlite3.Error as e:
        problems.append(("unreadable", f"cannot read {path}: {e}"))
    else:
        known = KNOWN_SCHEMAS | set(allow_schemas)
        if version not in known:
            shown = "unknown" if version is None else str(version)
            problems.append(("schema", f"schema version {shown} is not a known one "
                                       f"({', '.join(map(str, sorted(known)))}); after checking that it is "
                                       "compatible, allow it with allow_schemas (--allow-schema)"))
        if missing:
            problems.append(("columns", f"missing columns: {', '.join(missing)}"))
    if not os.access(path, os.W_OK):
        problems.append(("readonly", f"{path} is not writable"))
    elif not os.access(path.parent, os.W_OK):
        problems.append(("readonly", f"cannot create files in {path.parent} (SQLite's journal goes there)"))
    return problems


def check_writable(db_path: Path, allow_schemas=()) -> None:
    """Raise GuardError unless the library may be written now."""
    if problems := writable_problems(db_path, allow_schemas):
        raise GuardError([message for _, message in problems])


@dataclass(frozen=True)
class Change:
    """Set table.column from old to new in the row where key_column = key."""
    table: str
    key_column: str
    key: Any
    column: str
    old: Any
    new: Any


@dataclass
class Changeset:
    description: str
    changes: list[Change] = field(default_factory=list)


@dataclass
class ApplyResult:
    written: list[Change]
    skipped: list[tuple[Change, str]]
    backup: Path
    log: Path


PREVIEW_COLUMNS = ["table", "key_column", "key", "column", "old", "new"]


def _norm(value):
    return bytes(value) if isinstance(value, (bytearray, memoryview)) else value


def _show(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        return f"<{len(data)} bytes sha1 {hashlib.sha1(data).hexdigest()[:10]}>"
    return value


def preview_rows(changeset: Changeset) -> list[dict]:
    """One dict per change; blobs shown as their length and a sha1 prefix."""
    return [{"table": c.table, "key_column": c.key_column, "key": _show(c.key), "column": c.column,
             "old": _show(c.old), "new": _show(c.new)} for c in changeset.changes]


def write_preview(changeset: Changeset, path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: Excel on Windows shows accents only with the byte-order mark
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=PREVIEW_COLUMNS)
        w.writeheader()
        w.writerows(preview_rows(changeset))


def _encode(value):
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"hex": bytes(value).hex()}
    return value


def _decode(value):
    if isinstance(value, dict) and set(value) == {"hex"}:
        return bytes.fromhex(value["hex"])
    return value


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _validate(conn: sqlite3.Connection, changes: list[Change]) -> None:
    """Every table and column named must exist in this library before it goes into SQL text."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    columns: dict[str, set[str]] = {}
    for c in changes:
        if c.table not in tables or c.table.startswith("sqlite_"):
            raise GuardError([f"no table {c.table!r} in the library"])
        have = columns.setdefault(c.table, table_columns(conn, c.table))
        for name in (c.key_column, c.column):
            if name not in have:
                raise GuardError([f"no column {name!r} in table {c.table!r}"])
        if c.column == c.key_column:
            raise GuardError([f"{c.table}.{c.column}: a change cannot rewrite its own key"])


def _create_side_tables(conn: sqlite3.Connection, changes: list[Change]) -> list[str]:
    """Create the missing SIDE_TABLES the changes name; returns their names."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    created = []
    for name in dict.fromkeys(c.table for c in changes):
        if name in SIDE_TABLES and name not in tables:
            conn.execute(SIDE_TABLES[name])
            created.append(name)
    return created


def _units(changes: list[Change]) -> list[list[Change]]:
    """Changes grouped by row (table, key_column, key), in order of first appearance."""
    units: dict[tuple, list[Change]] = {}
    for c in changes:
        units.setdefault((c.table, c.key_column, _norm(c.key)), []).append(c)
    return list(units.values())


def _write(conn: sqlite3.Connection, changes: list[Change]):
    """Write each row's changes together, or none of them: a row is skipped whole when any of its
    columns no longer holds `old`. Returns (written with inserted flag, skipped with reason)."""
    written, skipped = [], []
    for unit in _units(changes):
        first = unit[0]
        t, k = _quote(first.table), _quote(first.key_column)
        names = list(dict.fromkeys(c.column for c in unit))
        rows = conn.execute(f"SELECT {', '.join(map(_quote, names))} FROM {t} WHERE {k} = ?",
                            (first.key,)).fetchall()
        inserted = False
        reason = ""
        if not rows:
            if first.table.startswith(SIDE_TABLE_PREFIX) and all(c.old is None for c in unit):
                inserted = True
            else:
                reason = "row not found"
        elif len(rows) > 1:
            reason = f"{len(rows)} rows have {first.key_column} = {first.key!r}"
        else:
            current = {name: _norm(value) for name, value in zip(names, rows[0])}
            for c in unit:
                if _norm(c.old) != current[c.column]:
                    reason = (f"{c.column} is {_show(current[c.column])!r}, expected {_show(c.old)!r}")
                    break
                current[c.column] = _norm(c.new)
        if reason:
            skipped += [(c, reason) for c in unit]
            continue
        if inserted:
            conn.execute(f"INSERT INTO {t} ({k}) VALUES (?)", (first.key,))
        for i, c in enumerate(unit):
            conn.execute(f"UPDATE {t} SET {_quote(c.column)} = ? WHERE {k} = ?", (c.new, c.key))
            written.append((c, inserted and i == 0))
    return written, skipped


def _log_path(log_dir: Path, db_path: Path, operation: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    return log_dir / f"{db_path.stem}-{stamp}-{operation}.jsonl"


def _run(db_path, changeset: Changeset, operation: str, backup_dir, log_dir, allow_schemas) -> ApplyResult:
    db_path = Path(db_path)
    check_writable(db_path, allow_schemas)
    saved = library.backup(db_path, Path(backup_dir))
    log = _log_path(Path(log_dir), db_path, operation)
    part = log.with_name(log.name + ".part")
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            raise GuardError([f"cannot lock {db_path} for writing: {e}"]) from e
        try:
            created = _create_side_tables(conn, changeset.changes)
            _validate(conn, changeset.changes)
            events_before = events.max_event_id(conn)
            header = {"kind": "header", "operation": operation, "db": str(db_path.resolve()),
                      "schema_version": schema_version(conn), "hostname": socket.gethostname(),
                      "platform": platform.platform(), "package_version": __version__,
                      "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                      "description": changeset.description, "backup": str(saved),
                      "created_tables": created}
            written, skipped = _write(conn, changeset.changes)
            if events_before is not None:
                # Our own writes fired the triggers; the event log is for everyone else's changes.
                conn.execute(f"DELETE FROM {events.EVENTS_TABLE} WHERE id > ?", (events_before,))
            # The log is complete on disk before the commit, so a committed write always has one.
            with part.open("w", encoding="utf-8") as f:
                f.write(json.dumps(header, ensure_ascii=False) + "\n")
                for c, inserted in written:
                    f.write(json.dumps({"kind": "change", "table": c.table, "key_column": c.key_column,
                                        "key": _encode(c.key), "column": c.column, "old": _encode(c.old),
                                        "new": _encode(c.new), "inserted": inserted},
                                       ensure_ascii=False) + "\n")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            part.unlink(missing_ok=True)
            raise
    finally:
        conn.close()
    os.replace(part, log)
    return ApplyResult([c for c, _ in written], skipped, saved, log)


def apply(db_path: Path, changeset: Changeset, *, backup_dir: Path, log_dir: Path,
          allow_schemas=()) -> ApplyResult:
    """Check, back up, then write in one transaction and log as JSON lines. The changes to one row
    (same table, key_column and key) are one unit: written whole when every column still holds
    its `old`, else skipped whole with the reason. Events our triggers logged for these writes
    are deleted in the same transaction."""
    return _run(db_path, changeset, "apply", backup_dir, log_dir, allow_schemas)


def read_log(log_path: Path) -> tuple[dict, list[Change]]:
    """The header and the written changes of a change log."""
    lines = [json.loads(line) for line in Path(log_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines or lines[0].get("kind") != "header":
        raise ValueError(f"{log_path} is not a forro-beats change log")
    changes = [Change(e["table"], e["key_column"], _decode(e["key"]), e["column"], _decode(e["old"]),
                      _decode(e["new"])) for e in lines[1:] if e.get("kind") == "change"]
    return lines[0], changes


def undo(db_path: Path, log_path: Path, *, backup_dir: Path, log_dir: Path, allow_schemas=()) -> ApplyResult:
    """Revert a logged apply, newest change first, where the value is still the logged `new`.
    Rows inserted into side tables stay, with the column set back to NULL."""
    header, changes = read_log(log_path)
    reverse = [Change(c.table, c.key_column, c.key, c.column, old=c.new, new=c.old) for c in reversed(changes)]
    description = f"undo of {Path(log_path).name}: {header.get('description', '')}"
    return _run(db_path, Changeset(description, reverse), "undo", backup_dir, log_dir, allow_schemas)


def _guarded(db_path: Path, backup_dir: Path, allow_schemas, action):
    """Check, back up, then run action(conn) in one write transaction; returns (backup, result)."""
    db_path = Path(db_path)
    check_writable(db_path, allow_schemas)
    saved = library.backup(db_path, Path(backup_dir))
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        try:
            conn.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as e:
            raise GuardError([f"cannot lock {db_path} for writing: {e}"]) from e
        try:
            result = action(conn)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
    finally:
        conn.close()
    return saved, result


def install_triggers(db_path: Path, *, backup_dir: Path, allow_schemas=()) -> tuple[Path | None, bool]:
    """Guarded events.install_triggers: (backup, whether anything changed); no backup and no write
    when the current triggers are already there."""
    conn = library.connect_read_only(Path(db_path))
    try:
        current = events.trigger_status(conn)["current"]
    finally:
        conn.close()
    if current:
        return None, False
    return _guarded(db_path, backup_dir, allow_schemas, events.install_triggers)


def remove_triggers(db_path: Path, *, backup_dir: Path, allow_schemas=(), drop_tables=False) -> tuple[Path, list[str]]:
    """Guarded events.remove_triggers: (backup, triggers dropped)."""
    return _guarded(db_path, backup_dir, allow_schemas, lambda conn: events.remove_triggers(conn, drop_tables))
