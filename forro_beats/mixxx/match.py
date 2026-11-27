"""Match library tracks to outside track lists by the Spotify ID and ISRC tagged in their files."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from forro_beats.tags import file_ids


@dataclass
class LibraryIndex:
    ids: dict[int, tuple[str | None, str | None]] = field(default_factory=dict)  # library id -> (Spotify ID, ISRC)
    by_spotify: dict[str, list[int]] = field(default_factory=dict)
    by_isrc: dict[str, list[int]] = field(default_factory=dict)

    def tracks_for(self, spotify: str | None, isrc: str | None) -> tuple[list[int], str]:
        """Library ids of an outside track, by Spotify ID, else by ISRC, and which one matched
        ('spotify', 'isrc' or '' for none)."""
        if spotify and (tracks := self.by_spotify.get(spotify)):
            return tracks, "spotify"
        if isrc and (tracks := self.by_isrc.get(isrc)):
            return tracks, "isrc"
        return [], ""

    def lookup(self, track: int, by_spotify: Mapping[str, Any], by_isrc: Mapping[str, Any]) -> tuple[Any, str]:
        """The value for a library track from tables keyed by Spotify ID and by ISRC, Spotify ID first,
        and which one matched ('spotify', 'isrc' or '' with None)."""
        spotify, isrc = self.ids.get(track, (None, None))
        if spotify and spotify in by_spotify:
            return by_spotify[spotify], "spotify"
        if isrc and isrc in by_isrc:
            return by_isrc[isrc], "isrc"
        return None, ""


def index_library(tracks: Iterable[tuple[int, str | Path]]) -> LibraryIndex:
    """Read the tags of each (library id, file location)."""
    index = LibraryIndex()
    for track, location in tracks:
        spotify, isrc = file_ids(Path(location))
        index.ids[track] = (spotify, isrc)
        if spotify:
            index.by_spotify.setdefault(spotify, []).append(track)
        if isrc:
            index.by_isrc.setdefault(isrc, []).append(track)
    return index
