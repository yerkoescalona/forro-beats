"""How far Mixxx's decode of a file lags the libsndfile decode that Beat This! sees.

Convention: lag = libsndfile frame - Mixxx frame (forro_beats.grid.mixxx_frames applies it).
Mixxx 2.5 decodes MP3 with libmad, which skips the Xing/Info frame but keeps the encoder
delay and the 529-sample decoder delay; libsndfile (mpg123) removes both, reading the delay
from the LAME tag. Lossless formats decode sample-identically. Ogg Vorbis starts on the same
frame in both (libvorbisfile in Mixxx): 0 frames measured on 12 files.
"""

from pathlib import Path

DECODER_DELAY = 529  # mpg123/LAME decoder delay of the MP3 synthesis filterbank, in samples
LOSSLESS = {".flac", ".wav", ".aif", ".aiff"}
VORBIS = {".ogg"}

_BITRATES_KBPS = {  # Layer III
    1: [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320],
    2: [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160],
}
_SAMPLE_RATES = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


def _skip_id3v2(f) -> None:
    while True:
        start = f.tell()
        head = f.read(10)
        if len(head) < 10 or head[:3] != b"ID3":
            f.seek(start)
            return
        size = (head[6] & 0x7F) << 21 | (head[7] & 0x7F) << 14 | (head[8] & 0x7F) << 7 | (head[9] & 0x7F)
        footer = 10 if head[5] & 0x10 else 0
        f.seek(start + 10 + size + footer)


def _frame_header(data: bytes, i: int) -> tuple[int, int, int, bool, bool] | None:
    """(version bits, frame length, sample rate, mono, crc) of a Layer III header at i, or None."""
    if i + 4 > len(data) or data[i] != 0xFF or data[i + 1] & 0xE0 != 0xE0:
        return None
    version = (data[i + 1] >> 3) & 0x3  # 3 = MPEG1, 2 = MPEG2, 0 = MPEG2.5
    layer = (data[i + 1] >> 1) & 0x3
    crc = not data[i + 1] & 0x1
    bitrate_index = data[i + 2] >> 4
    sr_index = (data[i + 2] >> 2) & 0x3
    if version == 1 or layer != 1 or bitrate_index in (0, 15) or sr_index == 3:
        return None
    padding = (data[i + 2] >> 1) & 0x1
    mono = data[i + 3] >> 6 == 3
    sample_rate = _SAMPLE_RATES[version][sr_index]
    bitrate = _BITRATES_KBPS[1 if version == 3 else 2][bitrate_index] * 1000
    length = (144 if version == 3 else 72) * bitrate // sample_rate + padding
    return version, length, sample_rate, mono, crc


def lame_tag(path: str | Path) -> tuple[str, int] | None:
    """(encoder string, encoder delay) from the LAME extension of the first frame's Info tag."""
    with open(path, "rb") as f:
        _skip_id3v2(f)
        data = f.read(64 * 1024)
    for i in range(len(data) - 4):
        header = _frame_header(data, i)
        if header is None:
            continue
        version, length, _, mono, crc = header
        side_info = (17 if mono else 32) if version == 3 else (9 if mono else 17)
        x = i + 4 + (2 if crc else 0) + side_info
        if data[x:x + 4] not in (b"Xing", b"Info"):
            return None
        flags = int.from_bytes(data[x + 4:x + 8], "big")
        lame = x + 8 + 4 * bool(flags & 1) + 4 * bool(flags & 2) + 100 * bool(flags & 4) + 4 * bool(flags & 8)
        encoder = data[lame:lame + 9]
        if lame + 24 > i + length or len(encoder) < 9 or not all(32 <= b < 127 for b in encoder[:4]):
            return None
        b0, b1 = data[lame + 21], data[lame + 22]
        return encoder.decode("ascii", "replace").rstrip("\0 "), (b0 << 4) | (b1 >> 4)
    return None


def decoder_lag(path: str | Path) -> tuple[int | None, str]:
    """(lag in frames or None when unknown, where the value came from)."""
    suffix = Path(path).suffix.lower()
    if suffix in LOSSLESS:
        return 0, "lossless-assumed"
    if suffix in VORBIS:
        return 0, "vorbis-assumed"
    if suffix != ".mp3":
        return None, "unsupported format"
    tag = lame_tag(path)
    if tag is None:
        return None, "no LAME header"
    return -(tag[1] + DECODER_DELAY), "lame-header"
