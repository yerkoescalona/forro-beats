"""Which fact wins: a label beats a measurement, a measurement beats a guess, and within a kind the
newest created_at wins. Playlists are the union of every source's tag."""

from dataclasses import dataclass
from typing import Any

from forro_beats.catalog.fields import KINDS
from forro_beats.catalog.store import Fact

RANK = {kind: i for i, kind in enumerate(KINDS)}
UNION_FIELDS = frozenset({"playlist"})


@dataclass(frozen=True)
class Resolved:
    value: Any  # for a union field, the sorted list of distinct values
    kind: str  # the winning fact's kind; for a union field, the strongest kind among its facts
    source: str  # the winning fact's source; for a union field, the sources joined by ","
    created_at: str


def winner(facts: list[Fact]) -> Fact:
    """Strongest kind first, then newest created_at; ties go to the greater source name."""
    return max(facts, key=lambda f: (-RANK[f.kind], f.created_at, f.source))


def resolve(facts: list[Fact]) -> dict[str, Resolved]:
    """The value of each field among the facts of one track (possibly under several keys)."""
    by_field: dict[str, list[Fact]] = {}
    for f in facts:
        by_field.setdefault(f.field, []).append(f)
    out = {}
    for name, group in by_field.items():
        best = winner(group)
        if name in UNION_FIELDS:
            values = sorted({f.value for f in group})
            sources = ",".join(sorted({f.source for f in group}))
            out[name] = Resolved(values, best.kind, sources, max(f.created_at for f in group))
        else:
            out[name] = Resolved(best.value, best.kind, best.source, best.created_at)
    return out
