"""Grid facts: a Mixxx grid as JSON, independent of the library it came from.

{"version", "sample_rate", "lag_frames", "bpm", "bpm_lock", "sub_version"} plus "first_frame" (BeatGrid)
or "frames" (BeatMap). Frames are in Mixxx's decode of the source file at its sample rate; lag_frames
is that decode's lag behind libsndfile's (forro_beats.mixxx.offsets), None when unknown.
"""

import hashlib
import re

from forro_beats.mixxx.proto import BEAT_GRID, BEAT_MAP, decode, encode_beat_grid, encode_beat_map

OURS = "beat_this="
_MODEL = re.compile(r"beat_this=([^|]*)")
_SHA = re.compile(r"\|sha=([0-9a-f]+)")


def blob_sha(blob: bytes) -> str:
    """First 12 hex digits of the blob's sha1, as forro-beats writes into the sub_version."""
    return hashlib.sha1(bytes(blob)).hexdigest()[:12]


def model(sub_version: str) -> str | None:
    found = _MODEL.search(sub_version or "")
    return found.group(1) if found else None


def edited(sub_version: str, blob: bytes) -> bool:
    """Whether a forro-beats grid no longer matches the blob fingerprint written with it."""
    found = _SHA.search(sub_version or "")
    return bool(found) and found.group(1) != blob_sha(blob)


def value_from_row(version: str, sub_version: str, blob: bytes, bpm: float, lock, sample_rate: int,
                   lag: int | None) -> dict:
    d = decode(version, bytes(blob))
    value = {"version": version, "sample_rate": int(sample_rate), "lag_frames": lag, "bpm": float(bpm),
             "bpm_lock": int(bool(lock)), "sub_version": sub_version}
    if version == BEAT_GRID:
        value["first_frame"] = d["first_frame"]
    else:
        value["frames"] = d["frames"]
    return value


def blob(value: dict) -> bytes:
    if value["version"] == BEAT_GRID:
        return encode_beat_grid(value["bpm"], value["first_frame"])
    if value["version"] == BEAT_MAP:
        return encode_beat_map(value["frames"])
    raise ValueError(f"unknown beats version {value['version']!r}")


def convert(value: dict, sample_rate: int, lag: int, duration: float | None = None) -> dict:
    """The grid for a decode at another sample rate or lag: frames go through seconds of the
    libsndfile timeline. A sub_version fingerprint that matched the old blob is rewritten to the new one."""
    if value["sample_rate"] == sample_rate and value["lag_frames"] == lag:
        return value
    if value["lag_frames"] is None:
        raise ValueError("the grid's decoder offset is unknown")
    src_rate, src_lag = value["sample_rate"], value["lag_frames"]

    def move(frame):
        return round((frame + src_lag) * sample_rate / src_rate - lag)

    out = {**value, "sample_rate": int(sample_rate), "lag_frames": lag}
    if value["version"] == BEAT_GRID:
        out["first_frame"] = move(value["first_frame"])
    else:
        frames = [move(f) for f in value["frames"]]
        end = duration * sample_rate if duration else None
        out["frames"] = [f for f in frames if f >= 0 and (end is None or f < end)]
        if not out["frames"]:
            raise ValueError("no beats left inside the track")
    if (found := _SHA.search(value["sub_version"])) and found.group(1) == blob_sha(blob(value)):
        out["sub_version"] = value["sub_version"].replace(f"|sha={found.group(1)}", f"|sha={blob_sha(blob(out))}")
    return out
