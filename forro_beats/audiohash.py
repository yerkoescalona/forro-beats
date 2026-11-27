"""A digest of a file's audio that ignores its tags, so re-tagging keeps cached analyses valid."""

import hashlib
from pathlib import Path

CHUNK = 1 << 20


def _sha1_range(f, start: int, end: int) -> str:
    h = hashlib.sha1()
    f.seek(start)
    left = max(end - start, 0)
    while left:
        data = f.read(min(CHUNK, left))
        if not data:
            break
        h.update(data)
        left -= len(data)
    return h.hexdigest()


def _id3v2_end(f) -> int:
    """Offset after the leading ID3v2 tags (there may be several), 0 without one."""
    pos = 0
    while True:
        f.seek(pos)
        head = f.read(10)
        if len(head) < 10 or head[:3] != b"ID3":
            return pos
        size = (head[6] & 0x7F) << 21 | (head[7] & 0x7F) << 14 | (head[8] & 0x7F) << 7 | (head[9] & 0x7F)
        pos += 10 + size + (10 if head[5] & 0x10 else 0)


def _mp3_digest(f, size: int) -> str:
    start, end = _id3v2_end(f), size
    if end - start >= 128:
        f.seek(end - 128)
        if f.read(3) == b"TAG":  # ID3v1
            end -= 128
    if end - start >= 32:
        f.seek(end - 32)
        footer = f.read(32)
        if footer[:8] == b"APETAGEX":  # APEv2 footer; its size covers items and footer, not the header
            tag = int.from_bytes(footer[12:16], "little")
            has_header = int.from_bytes(footer[20:24], "little") & 0x80000000
            end -= tag + (32 if has_header else 0)
    return "mp3:" + _sha1_range(f, start, max(end, start))


def _flac_digest(f, size: int) -> str | None:
    pos = _id3v2_end(f)
    f.seek(pos)
    if f.read(4) != b"fLaC":
        return None
    pos += 4
    while True:
        f.seek(pos)
        head = f.read(4)
        if len(head) < 4:
            return None
        pos += 4 + int.from_bytes(head[1:4], "big")
        if head[0] & 0x80:  # last metadata block
            return "flac:" + _sha1_range(f, pos, size)


def _ogg_packets(f):
    """The packets of the file's first logical stream, in order."""
    serial, packet = None, b""
    while True:
        head = f.read(27)
        if len(head) < 27:
            return
        if head[:4] != b"OggS":
            raise ValueError("not an Ogg page")
        segments = f.read(head[26])
        body = f.read(sum(segments))
        if len(segments) < head[26] or len(body) < sum(segments):
            raise ValueError("truncated Ogg page")
        page_serial = head[14:18]
        if serial is None:
            serial = page_serial
        if page_serial != serial:
            continue
        pos = 0
        for lacing in segments:
            packet += body[pos:pos + lacing]
            pos += lacing
            if lacing < 255:
                yield packet
                packet = b""


def _ogg_digest(f) -> str | None:
    packets = _ogg_packets(f)
    first = next(packets, None)
    if first is None:
        return None
    if first.startswith(b"\x01vorbis"):
        kind, headers = "ogg-vorbis", 3  # identification, comment, setup
    elif first.startswith(b"OpusHead"):
        kind, headers = "ogg-opus", 2  # OpusHead, OpusTags
    else:
        return None
    h = hashlib.sha1()
    for i, packet in enumerate(packets, start=1):
        if i >= headers:
            h.update(len(packet).to_bytes(4, "little"))
            h.update(packet)
    return f"{kind}:{h.hexdigest()}"


def audio_digest(path: Path) -> str:
    """'<kind>:<sha1>' of the audio: Ogg Vorbis/Opus audio packets (after the header packets), MP3
    bytes between ID3v2 and APEv2/ID3v1 tags, FLAC bytes after the metadata blocks, else the file."""
    path = Path(path)
    size = path.stat().st_size
    suffix = path.suffix.lower()
    with path.open("rb") as f:
        digest = None
        try:
            if suffix in (".ogg", ".oga", ".opus"):
                digest = _ogg_digest(f)
            elif suffix == ".mp3":
                digest = _mp3_digest(f, size)
            elif suffix == ".flac":
                digest = _flac_digest(f, size)
        except ValueError:
            digest = None
        return digest or "file:" + _sha1_range(f, 0, size)
