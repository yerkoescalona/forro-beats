"""Put a finished file into place without ever replacing one."""

import filecmp
import os
import shutil
from pathlib import Path

from forro_beats.stems import StemError


def place(src: Path, dest: Path) -> None:
    """Copy src to dest through a hidden .part file in dest's folder, compared byte for byte, then linked
    into place. Raises FileExistsError when dest (or the .part file) exists already."""
    src, dest = Path(src), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(f"{dest} exists")
    part = dest.with_name(f".{dest.name}.part")
    with open(src, "rb") as s, open(part, "xb") as d:  # x: a .part left by someone else is kept
        try:
            shutil.copyfileobj(s, d)
        except BaseException:
            d.close()
            part.unlink(missing_ok=True)
            raise
    try:
        if not filecmp.cmp(src, part, shallow=False):
            raise StemError(f"{part} differs from what was written")
        try:
            os.link(part, dest)  # fails when dest exists, unlike a rename on POSIX
        except FileExistsError:
            raise FileExistsError(f"{dest} exists") from None
        except OSError:  # a file system without hard links
            if dest.exists():
                raise FileExistsError(f"{dest} exists") from None
            os.rename(part, dest)
    finally:
        part.unlink(missing_ok=True)
    if not filecmp.cmp(src, dest, shallow=False):
        raise StemError(f"{dest} differs from what was written")
