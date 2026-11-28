"""NI-style stem files (.stem.mp4): mux, Mixxx's checks, tags and placement."""


class StemError(RuntimeError):
    """A stem file could not be made, checked or placed."""
