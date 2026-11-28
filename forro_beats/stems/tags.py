"""Tags and cover art for a .stem.mp4, copied from its source file (mutagen). Only ilst items are
written; other moov atoms (udta/stem) are kept."""

import base64
from pathlib import Path

MODEL_KEY = "----:com.apple.iTunes:STEM_MODEL"


def _first(tags, *keys):
    for k in keys:
        if tags.get(k):
            return tags[k]
    return None


def copy_tags(src: Path, dst: Path, model: str | None = None) -> bool:
    """Copy title (with " (stems)"), artist, album, genre, album artist, date, track number and the front
    cover from a Vorbis-comment source (Ogg Vorbis, Opus, FLAC) into dst, and record the separation
    model. False when the source has no Vorbis comments (only the model is recorded then)."""
    import mutagen
    from mutagen.flac import FLAC, Picture
    from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
    from mutagen._vorbis import VComment

    source = mutagen.File(src)
    t = source.tags if source is not None and isinstance(source.tags, VComment) else None
    mp4 = MP4(dst)
    if mp4.tags is None:
        mp4.add_tags()
    m = mp4.tags
    if model:
        m[MODEL_KEY] = [MP4FreeForm(model.encode("utf-8"))]
    if t is None:
        mp4.save()
        return False
    if title := _first(t, "title"):
        m["\xa9nam"] = [title[0] + " (stems)"]
    for key, mkey in (("artist", "\xa9ART"), ("album", "\xa9alb"), ("genre", "\xa9gen")):
        if v := _first(t, key):
            m[mkey] = v
    if v := _first(t, "albumartist", "album artist", "album_artist"):
        m["aART"] = v
    if v := _first(t, "date", "year"):
        m["\xa9day"] = [v[0]]
    if v := _first(t, "tracknumber"):
        num, _, tot = v[0].partition("/")
        total = tot or (_first(t, "tracktotal", "totaltracks") or ["0"])[0]
        if num.strip().isdigit():
            m["trkn"] = [(int(num), int(total) if total.isdigit() else 0)]
    pictures = list(source.pictures) if isinstance(source, FLAC) else []
    for b64 in t.get("metadata_block_picture", []):
        pictures.append(Picture(base64.b64decode(b64)))
    if pictures:
        pictures.sort(key=lambda p: p.type != 3)  # front cover first
        pic = pictures[0]
        fmt = MP4Cover.FORMAT_PNG if pic.mime == "image/png" else MP4Cover.FORMAT_JPEG
        m["covr"] = [MP4Cover(pic.data, imageformat=fmt)]
    mp4.save()
    return True


def read_model(path: Path) -> str | None:
    """The separation model recorded by copy_tags, None when there is none."""
    from mutagen.mp4 import MP4

    tags = MP4(path).tags
    value = tags.get(MODEL_KEY) if tags is not None else None
    return bytes(value[0]).decode("utf-8", "replace") if value else None
