"""Mixxx's checks of a stem file (soundsourcestem.cpp tryOpen, steminfoimporter.cpp
seekTillAtom/importStemInfos), re-implemented."""

import json
import struct
import subprocess
from pathlib import Path

from forro_beats.stems import StemError


def seek_till_atom(f, path, box_size=0, idx=0):
    # Port of steminfoimporter.cpp seekTillAtom, including its byte accounting.
    if idx == len(path):
        return box_size
    read = 0
    while not box_size or read < box_size:
        head = f.read(8)
        if len(head) < 8:
            return 0
        size, kind = struct.unpack(">I4s", head)
        eff = size - 8
        if size == 1:
            eff = struct.unpack(">Q", f.read(8))[0] - 16
        read += eff
        if kind.decode("latin1") == path[idx]:
            return seek_till_atom(f, path, eff, idx + 1)
        f.seek(eff, 1)
    return 0


def stem_atom(path: Path) -> bytes:
    """The payload of the moov/udta/stem atom, empty when there is none."""
    with open(path, "rb") as f:
        n = seek_till_atom(f, ["moov", "udta", "stem"])
        return f.read(n)


def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode != 0:
        raise StemError(f"ffprobe cannot read {path}: {r.stderr.strip()[-300:]}")
    return json.loads(r.stdout)


def problems(path: Path, allow_cover: bool = False, info: dict | None = None) -> list[str]:
    """Why Mixxx would not open the file as a stem file; empty when it would. allow_cover accepts cover-art
    (attached_pic) streams after the five audio streams, which Mixxx's stream loop skips."""
    out = []
    raw = stem_atom(path).rstrip(b"\0")
    try:
        manifest = json.loads(raw) if raw else None
    except ValueError:
        manifest = None
    if not isinstance(manifest, dict):
        out.append("no readable moov/udta/stem manifest")
    elif manifest.get("version") != 1 or len(manifest.get("stems") or []) != 4:
        out.append("the manifest is not version 1 with 4 stems")
    try:
        info = info if info is not None else probe(path)
    except StemError as e:
        return out + [str(e)]
    streams = info.get("streams", [])
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    other = [s for s in streams if s.get("codec_type") != "audio"]
    if allow_cover:
        if len(audio) != 5 or [s["index"] for s in audio] != list(range(5)):
            out.append(f"expected audio streams 0-4, got {[s['index'] for s in audio]}")
        if not all(s.get("disposition", {}).get("attached_pic") == 1 for s in other):
            out.append("a non-audio stream that is not cover art")
    elif not len(streams) == len(audio) == 5:
        out.append(f"expected exactly 5 audio streams, got {len(audio)} of {len(streams)}")
    if not all(s.get("channels") == 2 for s in audio):
        out.append("an audio stream that is not stereo")
    if len({s.get("codec_name") for s in audio[1:]}) > 1:
        out.append("stems with different codecs")
    if len({s.get("sample_rate") for s in audio[1:]}) > 1:
        out.append("stems with different sample rates")
    return out
