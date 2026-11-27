"""Track identifiers from audio file tags: Ogg Vorbis and Opus comments, Spotify IDs, ISRCs."""

import re
from pathlib import Path

_SPOTIFY_ID = re.compile(r"[0-9A-Za-z]{22}")


def vorbis_comments(path: Path) -> dict[str, list[str]]:
    """Comment fields of an Ogg Vorbis or Opus file, keys upper-cased; {} for anything else."""
    packets, packet, serial = [], b"", None
    try:
        with open(path, "rb") as f:
            while len(packets) < 2:
                header = f.read(27)
                if len(header) < 27 or header[:4] != b"OggS":
                    return {}
                lacing = f.read(header[26])
                data = f.read(sum(lacing))
                if serial is None:
                    serial = header[14:18]
                elif header[14:18] != serial:
                    continue
                pos = 0
                for n in lacing:
                    packet += data[pos:pos + n]
                    pos += n
                    if n < 255:
                        packets.append(packet)
                        packet = b""
    except OSError:
        return {}
    body = packets[1]
    magic = next((m for m in (b"\x03vorbis", b"OpusTags") if body.startswith(m)), None)
    if magic is None:
        return {}
    pos = len(magic)
    pos += 4 + int.from_bytes(body[pos:pos + 4], "little")  # vendor string
    count = int.from_bytes(body[pos:pos + 4], "little")
    pos += 4
    fields: dict[str, list[str]] = {}
    for _ in range(count):
        if pos + 4 > len(body):
            break
        n = int.from_bytes(body[pos:pos + 4], "little")
        key, _, value = body[pos + 4:pos + 4 + n].decode("utf-8", "replace").partition("=")
        fields.setdefault(key.upper(), []).append(value)
        pos += 4 + n
    return fields


def spotify_id(value: str | None) -> str | None:
    """The bare track id of "spotify:track:<id>", "https://open.spotify.com/track/<id>?..." or a bare
    22-character id; None for anything else."""
    if not value:
        return None
    text = value.strip()
    if "open.spotify.com" in text:
        path = text.split("?", 1)[0].split("#", 1)[0].rstrip("/")
        parts = path.split("/")
        if len(parts) < 2 or parts[-2] != "track":
            return None
        text = parts[-1]
    elif text.startswith("spotify:"):
        parts = text.split(":")
        if len(parts) != 3 or parts[1] != "track":
            return None
        text = parts[2]
    return text if _SPOTIFY_ID.fullmatch(text) else None


def file_ids(path: Path) -> tuple[str | None, str | None]:
    """(Spotify track id, ISRC) from a file's SPOTIFY_URI and ISRC tags; the first valid value of each."""
    tags = vorbis_comments(Path(path))
    spotify = next((i for i in map(spotify_id, tags.get("SPOTIFY_URI", [])) if i), None)
    isrc = next((v.strip().upper() for v in tags.get("ISRC", []) if v.strip()), None)
    return spotify, isrc
