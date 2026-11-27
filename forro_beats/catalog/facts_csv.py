"""The facts CSV, the format other projects use to hand facts to the catalog and get them back.

UTF-8, a header row with the columns below, one fact per row. `value` is JSON (a string is quoted).
A row names its track by spotify_id, else isrc; rows with neither are rejected.
"""

import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from forro_beats.catalog import fields
from forro_beats.catalog.store import encode_value, normalize_time
from forro_beats.tags import spotify_id as parse_spotify_id

COLUMNS = ["spotify_id", "isrc", "field", "value", "kind", "source", "source_version", "created_at"]


@dataclass(frozen=True)
class FactRow:
    spotify_id: str | None
    isrc: str | None
    field: str
    value: Any
    kind: str
    source: str
    source_version: str | None
    created_at: str
    line: int = 0


def _row(raw: dict[str, str], line: int) -> FactRow:
    text = {k: (raw.get(k) or "").strip() for k in COLUMNS}
    spotify = None
    if text["spotify_id"]:
        spotify = parse_spotify_id(text["spotify_id"])
        if spotify is None:
            raise fields.FactError(f"not a Spotify track id: {text['spotify_id']!r}")
    isrc = text["isrc"].upper() or None
    if not spotify and not isrc:
        raise fields.FactError("no spotify_id and no isrc")
    if not text["source"]:
        raise fields.FactError("no source")
    if not text["created_at"]:
        raise fields.FactError("no created_at")
    try:
        value = json.loads(raw.get("value") or "")
    except ValueError:
        raise fields.FactError(f"value is not JSON: {raw.get('value')!r} (strings need double quotes)") from None
    value = fields.check(text["field"], value, text["kind"])
    return FactRow(spotify, isrc, text["field"], value, text["kind"], text["source"],
                   text["source_version"] or None, normalize_time(text["created_at"]), line)


def read_facts(path: Path) -> tuple[list[FactRow], list[str]]:
    """The valid rows, and one 'line N: problem' message per invalid row."""
    rows, errors = [], []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        header = [(h or "").strip() for h in (reader.fieldnames or [])]
        missing = [c for c in COLUMNS if c not in header]
        if missing:
            return [], [f"line 1: missing columns: {', '.join(missing)}"]
        reader.fieldnames = header
        for raw in reader:
            line = reader.line_num
            try:
                rows.append(_row(raw, line))
            except fields.FactError as e:
                errors.append(f"line {line}: {e}")
    return rows, errors


def write_facts(path: Path, rows: Iterable[FactRow]) -> int:
    """Write the rows with a header; returns how many."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(COLUMNS)
        for r in rows:
            w.writerow([r.spotify_id or "", r.isrc or "", r.field, encode_value(r.value), r.kind, r.source,
                        r.source_version or "", r.created_at])
            n += 1
    return n
