"""The fields a fact can have, and what a valid value of each looks like."""

import re

KINDS = ("label", "measured", "guess")

KNOWN_FIELDS = ("energy", "valence", "playlist", "grid", "rating", "plays", "theme", "theme_secondary", "rhythm")
_FIELD_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")

GRID_VERSIONS = ("BeatGrid-2.0", "BeatMap-1.0")


class FactError(ValueError):
    """A fact that cannot be stored."""


def _int(value, low: int, high: int | None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise FactError(f"expected an integer, got {value!r}")
    if value < low or (high is not None and value > high):
        raise FactError(f"{value} is outside {low}..{'' if high is None else high}")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise FactError(f"expected a non-empty string, got {value!r}")
    return value.strip()


def _playlist(value):
    tag = _text(value)
    if any(c.isspace() for c in tag):
        raise FactError(f"a playlist tag has no spaces: {tag!r}")
    return tag if tag.startswith("#") else f"#{tag}"


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FactError(f"grid {name} must be a number, got {value!r}")
    return value


def _grid(value):
    if not isinstance(value, dict):
        raise FactError(f"a grid is a JSON object, got {type(value).__name__}")
    version = value.get("version")
    if version not in GRID_VERSIONS:
        raise FactError(f"grid version must be one of {', '.join(GRID_VERSIONS)}, got {version!r}")
    _int(value.get("sample_rate"), 1, None)
    lag = value.get("lag_frames")
    if lag is not None:
        _int(lag, -(1 << 31), 1 << 31)
    if _number(value.get("bpm"), "bpm") <= 0:
        raise FactError("grid bpm must be positive")
    _int(value.get("bpm_lock"), 0, 1)
    if not isinstance(value.get("sub_version"), str):
        raise FactError("grid sub_version must be a string")
    if version == "BeatGrid-2.0":
        _int(value.get("first_frame"), -(1 << 31), (1 << 31) - 1)
    else:
        frames = value.get("frames")
        if not isinstance(frames, list) or not frames:
            raise FactError("a BeatMap grid needs a non-empty frames list")
        for f in frames:
            _int(f, -(1 << 31), (1 << 31) - 1)
    return value


VALIDATORS = {
    "energy": lambda v: _int(v, 0, 100),
    "valence": lambda v: _int(v, 0, 100),
    "rating": lambda v: _int(v, 1, 5),
    "plays": lambda v: _int(v, 0, None),
    "playlist": _playlist,
    "theme": _text,
    "theme_secondary": _text,
    "rhythm": _text,
    "grid": _grid,
}


def check(field: str, value, kind: str):
    """The value as stored; raises FactError for an invalid field name, kind or value. Fields not in
    KNOWN_FIELDS are kept as given, so other tools can add their own."""
    if not isinstance(field, str) or not _FIELD_NAME.fullmatch(field):
        raise FactError(f"invalid field name {field!r}")
    if kind not in KINDS:
        raise FactError(f"kind must be one of {', '.join(KINDS)}, got {kind!r}")
    validator = VALIDATORS.get(field)
    if validator is None:
        return value
    try:
        return validator(value)
    except FactError as e:
        raise FactError(f"{field}: {e}") from None
