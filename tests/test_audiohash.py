from conftest import mp3_bytes

from forro_beats.audiohash import audio_digest


def ogg_pages(packets: list[bytes], serial: bytes = b"\x01\x00\x00\x00", per_page: int = 255) -> bytes:
    """Ogg pages holding the packets, at most per_page lacing values each (CRC left zero)."""
    lacing, data = [], b""
    for p in packets:
        lacing += [255] * (len(p) // 255) + [len(p) % 255]
        data += p
    out, pos = b"", 0
    for i in range(0, len(lacing), per_page):
        chunk = lacing[i:i + per_page]
        out += b"OggS\x00\x00" + bytes(8) + serial + bytes(8) + bytes([len(chunk)]) + bytes(chunk)
        out += data[pos:pos + sum(chunk)]
        pos += sum(chunk)
    return out


AUDIO = [bytes([n % 251]) * (100 + 37 * n) for n in range(12)]


def vorbis(comment_text: str, audio=AUDIO, per_page=255) -> bytes:
    entry = f"TITLE={comment_text}".encode()
    comment = b"\x03vorbis" + (4).to_bytes(4, "little") + b"test" + (1).to_bytes(4, "little")
    comment += len(entry).to_bytes(4, "little") + entry
    return ogg_pages([b"\x01vorbis" + bytes(23), comment, b"\x05vorbis" + bytes(40)] + audio, per_page=per_page)


def test_ogg_retagged_and_repaged_keeps_its_digest(tmp_path):
    a, b = tmp_path / "a.ogg", tmp_path / "b.ogg"
    a.write_bytes(vorbis("short"))
    b.write_bytes(vorbis("a much longer title " * 40, per_page=7))  # pages fall on other packet boundaries
    assert a.read_bytes() != b.read_bytes()
    assert audio_digest(a) == audio_digest(b) and audio_digest(a).startswith("ogg-vorbis:")


def test_ogg_audio_byte_change_changes_the_digest(tmp_path):
    a, b = tmp_path / "a.ogg", tmp_path / "b.ogg"
    a.write_bytes(vorbis("x"))
    changed = list(AUDIO)
    changed[5] = changed[5][:-1] + b"\xff"
    b.write_bytes(vorbis("x", audio=changed))
    assert audio_digest(a) != audio_digest(b)


def test_opus_skips_two_header_packets(tmp_path):
    a, b = tmp_path / "a.opus", tmp_path / "b.opus"
    a.write_bytes(ogg_pages([b"OpusHead" + bytes(11), b"OpusTags" + bytes(8)] + AUDIO))
    b.write_bytes(ogg_pages([b"OpusHead" + bytes(11), b"OpusTags" + bytes(300)] + AUDIO, per_page=3))
    assert audio_digest(a) == audio_digest(b) and audio_digest(a).startswith("ogg-opus:")


def test_mp3_tag_changes_keep_the_digest_audio_changes_do_not(tmp_path):
    frames = mp3_bytes(id3=False)
    a, b, c, d = (tmp_path / f"{n}.mp3" for n in "abcd")
    a.write_bytes(mp3_bytes(id3=True))
    ape_body = b"x" * 40
    ape_footer = b"APETAGEX" + (2000).to_bytes(4, "little") + (len(ape_body) + 32).to_bytes(4, "little") + bytes(16)
    b.write_bytes(frames + ape_body + ape_footer + b"TAG" + bytes(125))
    c.write_bytes(frames)
    d.write_bytes(frames[:-1] + b"\x01")
    assert audio_digest(a) == audio_digest(b) == audio_digest(c)
    assert audio_digest(d) != audio_digest(c)


def test_flac_metadata_is_skipped(tmp_path):
    def flac(padding: int, audio: bytes) -> bytes:
        streaminfo = bytes([0]) + (34).to_bytes(3, "big") + bytes(34)
        pad = bytes([0x80 | 1]) + padding.to_bytes(3, "big") + bytes(padding)
        return b"fLaC" + streaminfo + pad + audio
    a, b, c = (tmp_path / f"{n}.flac" for n in "abc")
    a.write_bytes(flac(10, b"frames"))
    b.write_bytes(flac(500, b"frames"))
    c.write_bytes(flac(10, b"frameS"))
    assert audio_digest(a) == audio_digest(b) != audio_digest(c)


def test_other_files_hash_whole(tmp_path):
    a = tmp_path / "a.wav"
    a.write_bytes(b"RIFF....WAVE")
    assert audio_digest(a).startswith("file:")
    bad = tmp_path / "bad.ogg"
    bad.write_bytes(b"not ogg at all")
    assert audio_digest(bad).startswith("file:")
