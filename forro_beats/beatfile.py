"""Read and write .beats files.

Format: one beat per line, time in seconds, optionally followed by a tab and the beat's
position in the bar (1 = downbeat). This is the format Beat This! writes. Reading also
accepts comma or whitespace separators (Sonic Visualiser CSV exports) and skips blank
lines and lines starting with '#'.
"""

from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass
class Beats:
    times: np.ndarray
    numbers: np.ndarray | None = None  # int beat-in-bar, None when the file has no labels

    @property
    def downbeats(self) -> np.ndarray | None:
        if self.numbers is None:
            return None
        return self.times[self.numbers == 1]


def _parse_number(field: str) -> int | None:
    try:
        value = float(field.strip().strip('"'))
    except ValueError:
        return None
    return int(value) if value.is_integer() else None


def read_rows(path: str | Path) -> tuple[np.ndarray, list[int | None]]:
    """Times and per-beat numbers (None where a line has no integer label)."""
    times, numbers = [], []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        fields = line.replace(",", "\t").split()
        times.append(float(fields[0]))
        numbers.append(_parse_number(fields[1]) if len(fields) > 1 else None)
    return np.asarray(times, dtype=float), numbers


def read_beats(path: str | Path) -> Beats:
    times, numbers = read_rows(path)
    if numbers and all(n is not None for n in numbers):
        return Beats(times, np.asarray(numbers, dtype=int))
    return Beats(times, None)


def write_beats(path: str | Path, times, numbers=None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        if numbers is None:
            f.writelines(f"{t:.6f}\n" for t in times)
        else:
            f.writelines(
                f"{t:.6f}\n" if n is None else f"{t:.6f}\t{int(n)}\n"
                for t, n in zip(times, numbers)
            )
