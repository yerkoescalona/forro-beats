# forro-beats

Tools that analyse forró recordings and write the results into DJ software.

Mixxx's own beat analysis often follows the triangle or the loud syncopated zabumba hit, which gives
grids at double tempo or off the beat. forro-beats runs [Beat This!](https://github.com/CPJKU/beat_this)
with forró-specific grid rules instead. In a 10-track pilot it put the beats on the right steps of the
bar on all 10 tracks; Mixxx 2.5 managed none.

## What it does

| | Command | Extra |
|---|---|---|
| Beat grids for a Mixxx library | `forro-beats mixxx`, or `forro analyze --with beats` + `forro sync` | `[beats]` |
| Stems that Mixxx 2.6 can play (`Song.stem.mp4` next to `Song.ogg`) | `forro analyze --with stems` | `[stems]` |
| A catalog of facts per track (grids, playlists, energy, ratings, …) keyed by Spotify ID | `forro catalog-*` | core |
| Safe writes into Mixxx: refuses while Mixxx is open, backs up, previews, undoes | every command that writes | core |
| A check of the machine and its Mixxx libraries | `forro doctor` | core |

## Quick start

```bash
pip install "forro-beats[beats] @ git+https://github.com/yerkoescalona/forro-beats"
forro doctor
forro-beats mixxx            # dry run: shows what would change
forro-beats mixxx --apply    # writes, with Mixxx closed
```

Start with [Install](install.md), then [Beat grids for Mixxx](grids.md).

## Model and citation

[![Model DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24629152.svg)](https://doi.org/10.5281/zenodo.24629152)

The fine-tuned model `forro-ft1` is published on Zenodo:
[10.5281/zenodo.24629152](https://doi.org/10.5281/zenodo.24629152). See [the model page](model.md)
for what it is, its results and how to download and check it.

To cite the software, use the "Cite this repository" button on
[GitHub](https://github.com/yerkoescalona/forro-beats) (from `CITATION.cff`). Releases of the
software will get their own Zenodo DOI.

Em português: veja [o site em português](pt/).

## Status

Version 0.1.0, MIT licence. Used and tested on Linux (Debian 13) only, with Mixxx 2.5 and 2.6. The
code has branches for Windows and macOS, but they are untested: nothing has been run on either (see
[Install](install.md)). Expect changes.
