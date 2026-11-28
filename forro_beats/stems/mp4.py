"""Build a .stem.mp4: ffmpeg muxes the mix and four stems, then a moov/udta/stem JSON manifest atom is
appended (what MP4Box -udta 0:type=stem does)."""

import json
import struct
import subprocess
from pathlib import Path

from forro_beats.stems import StemError

ORDER = ("mix", "drums", "bass", "other", "vocals")
CODECS = ("aac", "alac")
MANIFEST = {
    "version": 1,
    "mastering_dsp": {
        "compressor": {"enabled": False, "input_gain": 0.5, "output_gain": 0.5, "threshold": 0,
                       "dry_wet": 50, "attack": 0.003, "release": 0.3, "ratio": 2,
                       "hp_cutoff": 300},
        "limiter": {"enabled": False, "threshold": 0, "ceiling": -0.35, "release": 0.05},
    },
    "stems": [
        {"name": "Drums", "color": "#009E73"},
        {"name": "Bass", "color": "#D55E00"},
        {"name": "Other", "color": "#CC79A7"},
        {"name": "Vocals", "color": "#56B4E9"},
    ],
}


def manifest_bytes() -> bytes:
    return json.dumps(MANIFEST, separators=(",", ":")).encode()


def boxes(data: bytes, start: int, end: int):
    """(position, size, header length, type) of each box between start and end."""
    pos = start
    while pos + 8 <= end:
        size, kind = struct.unpack(">I4s", data[pos : pos + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", data[pos + 8 : pos + 16])[0]
            header = 16
        elif size == 0:
            size = end - pos
        yield pos, size, header, kind.decode("latin1")
        pos += size


def add_stem_atom(path: Path, manifest: bytes) -> None:
    data = bytearray(Path(path).read_bytes())
    top = list(boxes(data, 0, len(data)))
    kinds = [k for _, _, _, k in top]
    if "moov" not in kinds or "mdat" not in kinds or kinds.index("moov") < kinds.index("mdat"):
        raise StemError(f"moov is not after mdat: {kinds}")
    if kinds[-1] != "moov":  # moov last: growing it shifts no chunk offsets
        raise StemError(f"moov is not the last box: {kinds}")
    mpos, msize, mhdr, _ = top[-1]
    if mhdr != 8:
        raise StemError("moov has a 64-bit size")
    stem = struct.pack(">I4s", 8 + len(manifest), b"stem") + manifest
    udta = [b for b in boxes(data, mpos + 8, mpos + msize) if b[3] == "udta"]
    if udta:
        upos, usize, uhdr, _ = udta[0]
        if uhdr != 8:
            raise StemError("udta has a 64-bit size")
        data[upos + usize : upos + usize] = stem
        struct.pack_into(">I", data, upos, usize + len(stem))
        grow = len(stem)
    else:
        new = struct.pack(">I4s", 8 + len(stem), b"udta") + stem
        data[mpos + msize : mpos + msize] = new
        grow = len(new)
    struct.pack_into(">I", data, mpos, msize + grow)
    Path(path).write_bytes(bytes(data))


def mux(wavs: dict[str, Path], out: Path, title: str, codec: str = "aac") -> None:
    """Mux the WAVs named in ORDER into out (overwritten) and append the stem manifest."""
    if codec not in CODECS:
        raise StemError(f"codec must be one of {', '.join(CODECS)}, got {codec!r}")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    for name in ORDER:
        cmd += ["-i", str(wavs[name])]
    for i in range(len(ORDER)):
        cmd += ["-map", f"{i}:a"]
    if codec == "aac":
        cmd += ["-c:a", "aac", "-b:a", "256k"]
    else:
        cmd += ["-c:a", "alac", "-sample_fmt", "s16p"]
    cmd += ["-map_metadata", "-1", "-metadata", f"title={title}"]
    for i in range(len(ORDER)):
        cmd += [f"-disposition:a:{i}", "default" if i == 0 else "0"]
    cmd += ["-brand", "M4A ", "-f", "mp4", str(out)]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    if r.returncode != 0:
        raise StemError(f"ffmpeg failed: {r.stderr.strip()[-500:]}")
    add_stem_atom(out, manifest_bytes())
