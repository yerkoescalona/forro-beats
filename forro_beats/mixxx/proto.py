"""Mixxx beats blobs (src/proto/beats.proto), encoded and decoded by hand.

Only the fields Mixxx writes are used: BeatGrid{bpm{bpm}, first_beat{frame_position}} and
BeatMap{repeated beat{frame_position}}. Positions are frames at the track's sample rate.
"""

import struct

BEAT_GRID = "BeatGrid-2.0"
BEAT_MAP = "BeatMap-1.0"


def _varint(value: int) -> bytes:
    value &= (1 << 64) - 1  # negative int32 is sign-extended to 64 bits on the wire
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _field(number: int, wire_type: int, payload: bytes) -> bytes:
    return _varint(number << 3 | wire_type) + payload


def _message(number: int, body: bytes) -> bytes:
    return _field(number, 2, _varint(len(body)) + body)


def _beat(frame: int) -> bytes:
    return _field(1, 0, _varint(int(frame)))


def encode_beat_grid(bpm: float, first_frame: int) -> bytes:
    return _message(1, _field(1, 1, struct.pack("<d", bpm))) + _message(2, _beat(first_frame))


def encode_beat_map(frames) -> bytes:
    return b"".join(_message(1, _beat(f)) for f in frames)


def _read_varint(data: bytes, i: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        byte = data[i]
        i += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return value, i


def _fields(data: bytes):
    i = 0
    while i < len(data):
        key, i = _read_varint(data, i)
        number, wire_type = key >> 3, key & 7
        if wire_type == 0:
            value, i = _read_varint(data, i)
        elif wire_type == 1:
            value, i = data[i:i + 8], i + 8
        elif wire_type == 2:
            length, i = _read_varint(data, i)
            value, i = data[i:i + length], i + length
        elif wire_type == 5:
            value, i = data[i:i + 4], i + 4
        else:
            raise ValueError(f"unsupported wire type {wire_type}")
        yield number, wire_type, value


def _int32(value: int) -> int:
    value &= (1 << 32) - 1
    return value - (1 << 32) if value >= 1 << 31 else value


def _beat_frame(body: bytes) -> int | None:
    for number, wire_type, value in _fields(body):
        if number == 1 and wire_type == 0:
            return _int32(value)
    return None


def decode(version: str, blob: bytes) -> dict:
    if version == BEAT_GRID:
        out = {"bpm": None, "first_frame": None}
        for number, _, value in _fields(blob):
            if number == 1:
                out["bpm"] = next(struct.unpack("<d", v)[0] for n, t, v in _fields(value) if n == 1 and t == 1)
            elif number == 2:
                out["first_frame"] = _beat_frame(value)
        return out
    if version == BEAT_MAP:
        return {"frames": [_beat_frame(value) for number, _, value in _fields(blob) if number == 1]}
    raise ValueError(f"unknown beats version {version!r}")
