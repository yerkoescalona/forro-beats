"""The analyzers forro-beats knows: its own, and those other packages register under the entry point
group forro_beats.analyzers (name = "module:Factory")."""

from importlib.metadata import EntryPoint, entry_points

GROUP = "forro_beats.analyzers"
BUILTIN = {"beats": "forro_beats.analyzers.beats:BeatsAnalyzer",
           "stems": "forro_beats.analyzers.stems:StemsAnalyzer"}


class UnknownAnalyzer(KeyError):
    pass


def available() -> dict[str, EntryPoint]:
    """Name -> entry point; a built-in name is not overridden."""
    out = {name: EntryPoint(name, value, GROUP) for name, value in BUILTIN.items()}
    for ep in entry_points(group=GROUP):
        out.setdefault(ep.name, ep)
    return out


def load(name: str, settings: dict | None = None):
    """The analyzer named, made from its factory with the settings."""
    known = available()
    if name not in known:
        raise UnknownAnalyzer(name)
    return known[name].load()(dict(settings or {}))
