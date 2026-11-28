# Install

## Install on Windows

You need [uv](https://docs.astral.sh/uv/). There are two installs:

- **with `[beats]`**: everything, including Beat This! and PyTorch (CPU), so the download is large.
  Needed to analyse audio (`forro-beats beats`, `forro analyze --with beats`, and `forro-beats mixxx`
  without `--beats-dir`). `[inference]` is the older name of the same extra and still works.
- **core** (no extra): reading and writing Mixxx libraries, `forro doctor`, and `forro-beats mixxx
  --beats-dir` with beats computed elsewhere. No PyTorch. Use this in a notebook or on a machine that
  only applies grids.
- **with `[stems]`**: Demucs, PyTorch (CPU) and mutagen, for `forro analyze --with stems`. Combine
  extras as `[beats,stems]`. Also needs ffmpeg (with ffprobe) on the PATH.

In PowerShell:

```powershell
uv tool install --python 3.13 "C:\path\to\forro_beats-0.1.0-py3-none-any.whl[beats]"
forro-beats --help
```

Leave out `[beats]` for the core install. In a notebook or any other Python environment,
`pip install forro_beats-0.1.0-py3-none-any.whl` gives the core install. A command that needs a model
without the extra stops with a message that says which extra to install.

If PowerShell does not find `forro-beats`, run `uv tool update-shell` and open a new terminal. Python
3.13 is the version it was tested with. The package installs two names for the same command:
`forro-beats` and the shorter `forro`.

To use a fine-tuned checkpoint (for example `forro-ft1.ckpt`), copy it anywhere and pass it with
`--model`. Without `--model`, the standard Beat This! model `final0` is downloaded on first use.
