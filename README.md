# forro-beats

Tools that analyse forró recordings and write the results into DJ software: Beat This! beat grids
with forró-specific rules, Demucs stems that Mixxx 2.6 plays, and a catalog of per-track facts
synced into Mixxx libraries through a writer that refuses while Mixxx is open, backs up and can undo.

**Documentation: https://yerkoescalona.github.io/forro-beats/**

```bash
pip install "forro-beats[beats] @ git+https://github.com/yerkoescalona/forro-beats"
forro doctor
forro-beats mixxx            # dry run: shows what would change
forro-beats mixxx --apply    # writes, with Mixxx closed
```

The documentation sources are in `docs/` (MkDocs); preview them with
`uvx --with mkdocs-material mkdocs serve`.

Version 0.1.0, [MIT licence](LICENSE). Optional extras install third-party software under their own
terms; see the [licence page](https://yerkoescalona.github.io/forro-beats/licence/).
