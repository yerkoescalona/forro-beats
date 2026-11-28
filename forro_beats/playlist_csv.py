"""Spotify playlist CSVs, as exported by Chosic's Spotify Playlist Analyzer: one row per track with
columns such as Song, Artist, Energy, Valence, Spotify Track Id and ISRC."""

import csv
from pathlib import Path

from forro_beats.tags import spotify_id


def read_rows(path: Path) -> list[dict[str, str]]:
    """Every row with every column, header names stripped of spaces and byte-order marks; missing
    values are ''."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        return [{key.strip().lstrip("﻿").strip(): (value or "") for key, value in row.items()
                 if key is not None}
                for row in csv.DictReader(f)]


def track_id(row: dict[str, str]) -> str | None:
    return spotify_id(row.get("Spotify Track Id"))


def isrc(row: dict[str, str]) -> str:
    return (row.get("ISRC") or "").strip().upper()


def label(row: dict[str, str]) -> str:
    return f"{row.get('Artist', '')} - {row.get('Song', '')}"
