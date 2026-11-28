# forro-beats

Beat and downbeat tracking for forró, and beat grids for DJ software. It runs
[Beat This!](https://github.com/CPJKU/beat_this) on your tracks and writes the beat grids into a
Mixxx 2.5 library. Mixxx's own analysis often follows the triangle and the loud syncopated zabumba hit,
which gives grids at double tempo or off the beat. In a 10-track pilot, Beat This! put the beats on the
right steps of the bar on all 10 tracks; Mixxx 2.5 with the author's analyser settings on none.

**Status: pre-release, not on PyPI.** Install it from a wheel file you were given. Expect changes.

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
uv tool install --python 3.13 "C:\path\to\forro_beats-0.1.0.dev0-py3-none-any.whl[beats]"
forro-beats --help
```

Leave out `[beats]` for the core install. In a notebook or any other Python environment,
`pip install forro_beats-0.1.0.dev0-py3-none-any.whl` gives the core install. A command that needs a model
without the extra stops with a message that says which extra to install.

If PowerShell does not find `forro-beats`, run `uv tool update-shell` and open a new terminal. Python
3.13 is the version it was tested with. The package installs two names for the same command:
`forro-beats` and the shorter `forro`.

To use a fine-tuned checkpoint (for example `forro-ft1.ckpt`), copy it anywhere and pass it with
`--model`. Without `--model`, the standard Beat This! model `final0` is downloaded on first use.

## Check the setup: `forro doctor`

```powershell
forro doctor
```

It only reads. It reports the OS, Python and SQLite versions, the Mixxx installs it finds and their
versions, and each Mixxx library it finds: schema version, journal mode, track count, which programs
have it open, and whether forro-beats may write to it, with the reasons if not. `--db PATH` or
`--target NAME` picks the library to check; `--json report.json` also saves the report. Exit code 0 means
all fine, 1 warnings only (for example: Mixxx is open, or a Mixxx version whose grid timing was not
checked), 2 a problem that blocks writing to the default library.

Writes are refused while Mixxx (or any program, on Linux) has the library open, and for a library
whose Mixxx schema version forro-beats does not know (it knows 39, Mixxx 2.5). After checking that a
newer schema did not change the tables it writes, allow it with `--allow-schema N`.

## Config file (optional)

forro-beats reads `%APPDATA%\forro\config.toml` on Windows, `~/.config/forro/config.toml` elsewhere,
or the file named by the `FORRO_CONFIG` environment variable. Without one, it uses the defaults. Every
field is optional:

```toml
music_roots = ["~/Music"]
backup_dir = "~/forro-backups"
catalog = "~/forro/catalog.sqlite"   # default for every catalog command and sync

[sync]
fields = ["energy", "valence", "playlist", "grid", "rating"]   # what sync writes by default

[mixxx]
default_target = "main"        # which of the targets below to use when none is given
allow_schemas = []             # extra Mixxx schema versions to accept for writing
verified_builds = ["2.5.0"]    # Mixxx versions whose grid timing you checked
binaries = ["~/.local/opt/mixxx-2.6/bin/mixxx"]   # more Mixxx executables for doctor to report

[mixxx.targets]
main = "~/.mixxx/mixxxdb.sqlite"
copy = "~/lab/mixxxdb-copy.sqlite"
```

`forro doctor --target copy` checks a named library. `--target NAME` works the same way for
`forro-beats mixxx`, `mixxx-undo`, `mixxx-restore` and `mixxx-triggers`. `doctor` reports each of
`binaries` like the Mixxx it finds on the PATH, with its version and whether that build is verified.

## First run: a dry run

Mixxx can stay open: a dry run only reads the library.

```powershell
forro-beats mixxx --model C:\path\to\forro-ft1.ckpt --limit 5
```

It finds the library in `%LOCALAPPDATA%\Mixxx\mixxxdb.sqlite`. If yours is somewhere else (Mixxx's
`--settings-path`), add `--db C:\path\to\mixxxdb.sqlite`. Each track is analysed once, which takes a few
seconds per track on a CPU. The results are cached in `%LOCALAPPDATA%\forro-beats\beats`, so later runs
are fast.

The run prints what it would do per track, a summary, and the path of a plan CSV in
`%LOCALAPPDATA%\forro-beats\plans` (it opens in Excel). Nothing is written.

To narrow it down:

- `--only "feira de mangaio" "sao joao"`: tracks whose file name contains one of these. Case and accents
  are ignored.
- `--under D:\Music\forro`: tracks inside one folder.
- `--limit N`: the first N tracks left after the other filters.

## Apply

Close Mixxx, then run the same command with `--apply`:

```powershell
forro-beats mixxx --model C:\path\to\forro-ft1.ckpt --only "feira de mangaio" --apply
```

It refuses to write while Mixxx is running, or when it cannot check that. Before writing, it makes a
read-only backup in a `forro-beats-backups` folder next to the library (or in `backup_dir` from the
config, or `--backup-dir`). Then it writes all grids in one transaction and saves a change log (a
`.jsonl` file with every old and new value) next to the plan. A track whose grid changed between the
plan and the write (you edited it in Mixxx meanwhile, say) is skipped and its reason printed; the
others are written. Add `--lock` to lock the BPM of the written tracks, so Mixxx does not replace them.
If Mixxx is set to re-analyse tracks when analyser settings change, you get a warning that suggests
`--lock`.

Each grid written carries a fingerprint of itself in Mixxx's `beats_sub_version`
(`beat_this=MODEL|forro_beats=VERSION|sha=...`). A later run compares it with the stored grid: when they
match, the grid is still exactly what forro-beats wrote, and it is replaced with the new one; when they
do not, you edited it in Mixxx, and it is kept.

## Undo

The apply step prints the exact commands. With Mixxx closed:

```powershell
forro-beats mixxx-undo "C:\Users\you\AppData\Local\forro-beats\plans\mixxxdb-20261029-210000-123456-apply.jsonl"
```

This puts back the old values from the change log, track by track, where the grid is still the one
forro-beats wrote; tracks you changed in Mixxx since are skipped and listed. It makes a backup first and
writes its own change log.

To put the whole library back as it was at the backup, including anything else you changed in Mixxx
after it:

```powershell
forro-beats mixxx-restore "C:\Users\you\AppData\Local\Mixxx\forro-beats-backups\mixxxdb-20261029-210000.sqlite"
```

## Logging Mixxx's own changes (optional)

```powershell
forro-beats mixxx-triggers install
forro-beats mixxx-triggers status
forro-beats mixxx-triggers remove
```

`install` adds SQLite triggers to the library that record what Mixxx itself changes: tracks added,
removed, hidden or unhidden, files moved, and grids changed (by analysis or by hand). Each change becomes
a row in a `forro_events` table (time, track, kind). forro-beats' own writes are not recorded there; they
have their change logs. Like every write, `install` and `remove` refuse while Mixxx is running and make
a backup first. `remove --drop-tables` also deletes the recorded events.

**Remove the triggers before upgrading Mixxx.** A new Mixxx version may change its tables on first start,
and SQLite refuses some of those changes while a trigger refers to the columns involved, so the upgrade
could fail. Install them again after the upgrade. `forro doctor` warns while they are installed, and
reports a blocking problem if the triggers are there but their `forro_events` table is not (then every
Mixxx change they fire on fails): run `mixxx-triggers remove` at once.

## What it skips, and why

| Reason | Why |
|---|---|
| file not found | the library points at a file that is not there |
| unsupported format | only MP3, FLAC, WAV and AIFF: for other formats the offset between Mixxx's decoder and the one Beat This! sees is unknown |
| decoder offset unknown | an MP3 without a LAME header (see below); `--mp3-lag-frames N` sets the offset by hand |
| BPM locked | you locked the track in Mixxx; `--include-locked` replaces it anyway |
| unchanged | the stored grid is exactly what forro-beats would write |
| written by forro-beats with model M, kept | forro-beats wrote this grid before with another model; `--replace-other-models` replaces it. Hand edits of such grids cannot be detected, so the flag replaces those too |
| moved half a beat after forro-beats wrote it, kept | the grid forro-beats wrote (same model) now sits half a beat away, so you moved it on purpose; `--include-edited` replaces it anyway |
| edited in Mixxx after forro-beats wrote it | forro-beats wrote this track before with the same model and the grid is no longer what it wrote, so you probably fixed it by hand; `--include-edited` replaces it anyway |
| current grid already agrees | a grid forro-beats did not write (or one you edited) already matches the new one (F-measure ≥ 0.9 within 70 ms); `--max-agreement` changes the limit |
| halving gave an irregular grid | see below |

A grid forro-beats wrote with the same model and that nobody changed since is replaced whenever the new
one differs, however well they agree ("replacing an older forro-beats grid"). Grids written before the
fingerprint existed are recognised by rebuilding them: one that differs only because the halving rule now
decides otherwise ("replacing a forro-beats grid: halving changed"), or only by beats before the first or
after the last new beat ("replacing an older forro-beats grid (edges only)"), is replaced too.

Beat This! results are cached per model and per audio content, not per file: re-tagging or moving a
file keeps its cached beats.

**Tempo:** if Beat This! counts more than 130 BPM, the track is treated as a xote counted double and
written at half tempo: the author's rule of thumb is that nobody dances forró above 130 BPM.
`--halve-above` changes the limit. If every
other beat does not give a steady grid at half tempo (a waltz, say), the track is skipped.

## The MP3 offset

Mixxx 2.5 decodes MP3 with libmad, on Windows as on Linux. libmad keeps the encoder delay and the
decoder delay at the start of the file. Beat This! reads audio with libsndfile, which removes both. So
the same beat sits about 23 to 25 ms later in Mixxx. forro-beats reads the encoder delay from each file's
LAME header and shifts the grid by that delay plus 529 samples. FLAC, WAV and AIFF need no shift.
This was checked against offsets measured by cross-correlating both decodes on 394 MP3s, all
encoded by ffmpeg (`Lavc61.19`) with a delay of 576: every one matched. Files encoded by LAME itself
are untested.

## Other commands

```powershell
forro-beats beats track.mp3 -o beats\ --model C:\path\to\forro-ft1.ckpt
```

This writes `beats\track.beats`: one beat per line, the time in seconds, a tab, and the beat number in
the bar (1 = downbeat).

The commands below change other parts of the library. Like `mixxx`, each one is a dry run by default
that saves a preview CSV of every change (`--plan PATH`, else in the plans folder). With `--apply` it
refuses while Mixxx runs, makes a backup, writes in one transaction and saves a change log that
`mixxx-undo` reverts. All of them take `--db`/`--target`, `--backup-dir` and `--allow-schema`.

```powershell
forro mixxx-tags "Forró em Vinil.csv=#vinil" "Forró em BH.csv=#bh" --apply
```

Adds a `#tag` per Spotify playlist to the Comment of every library track in it, so that Mixxx's search
finds `#vinil`, `#vinil #bh` (both) or `#vinil -#bh` (one without the other). The CSVs are playlist
exports from [Exportify](https://exportify.net). A file is in a playlist when its `SPOTIFY_URI` tag names
the same track, else when its `ISRC` tag is the same (Ogg Vorbis and Opus files). Tags are only added;
nothing already in a comment is removed.

```powershell
forro mixxx-features "Forró em Vinil.csv" "Forró em BH.csv" --apply
forro mixxx-features --values values.csv --apply
```

Fills the Energy and Valence columns (0 to 100) of a patched Mixxx 2.6 build. The values go into a table
of their own, `forro_track_features`, created on first use; official Mixxx ignores it. They come from
the Energy and Valence columns of Exportify CSVs, matched like `mixxx-tags`, or with `--values` from one
CSV with columns `path`, `energy`, `valence`, matched by the exact file path. Tracks the input says
nothing about keep their values.

```powershell
forro mixxx-grid-export grids.json
forro mixxx-grid-import grids.json --db D:\other\mixxxdb.sqlite --apply
```

Copies the grids forro-beats wrote from one library to another that has the same files at the same
paths, as stored (no re-analysis). A grid is only copied onto the same file: same path, size and sample
rate. Grids locked in the receiving library that forro-beats did not write are kept.

## The catalog: facts that follow the track

The catalog is one SQLite file of facts about tracks: Energy, Valence, playlists, grids, ratings,
themes, rhythms. A track is named by its Spotify ID (`spotify:<id>`), else its ISRC (`isrc:<code>`),
else a digest of its audio that ignores tags (`audio:<kind>:<sha1>`). The catalog stores no file paths
and no library ids, so the same file brings any Mixxx library, on any machine, to the same values.
Tools that compute something write it into the catalog; only `sync` touches Mixxx.

Every fact has a kind, `label` (a person said so), `measured` (a tool computed it) or `guess`, and a
source. When sources disagree, a label wins over a measurement, a measurement over a guess, and within
a kind the newest fact wins. Playlists are the exception: a track is in every playlist any source puts
it in.

The default catalog is `%LOCALAPPDATA%\forro\catalog.sqlite` on Windows,
`~/.local/share/forro/catalog.sqlite` elsewhere, or `catalog` in the config file. Every command takes
`--catalog PATH`. A catalog written by a newer forro-beats with a newer format is refused.

```bash
forro catalog-import-exportify "Forró em Vinil.csv=#vinil" "Forró em BH.csv=#bh"
forro catalog-import-values essentia_values.csv --source essentia-calibrated
forro catalog-import-mixxx-grids --db ~/.mixxx/mixxxdb.sqlite
forro catalog-import-themes ../forro-themes/out
forro catalog-import-rhythms annotations/rhythms.csv
forro catalog-import-plays "Spotify Extended Streaming History"
forro catalog-import-facts from-forro-dj.csv
forro catalog-export-facts all.csv --field energy valence
forro catalog-status
```

| Command | Facts | Kind, source |
|---|---|---|
| `catalog-import-exportify CSV=TAG...` | `playlist` (`#tag`) per track; a CSV is the whole playlist, so tracks no longer in it lose that tag in the catalog | label, `exportify:<tag>` |
| `catalog-import-values CSV` | `energy`, `valence` from columns `path, energy, valence` (0 to 100); the file is named by its tags, else its audio digest | measured, `--source` (default `essentia-calibrated`) |
| `catalog-import-mixxx-grids` | `grid`: the forro-beats grids stored in a library (read only) | measured, `mixxx-grid` |
| `catalog-import-themes DIR_OR_CSV...` | `theme`, `theme_secondary` from forro-themes `*_themes.csv` | guess, `forro-themes` |
| `catalog-import-rhythms CSV` | `rhythm` from columns `track_id, rhythm, date, path` | label, `by-ear` |
| `catalog-import-plays DIR_OR_JSON...` | `plays` per Spotify track id: the plays of at least 30 s in the `Streaming_History_Audio_*.json` files of a Spotify Extended Streaming History (request it in Spotify's privacy settings). The history is the whole snapshot, so importing a newer one replaces the counts. Only counts, artist and title are stored: no times, devices or IP addresses | measured, `spotify-streaming-history` |
| `catalog-import-facts CSV...` | any field, from the facts CSV below | as in the file |

### The facts CSV

The format other programs (forro-dj, say) use to hand facts to the catalog, and what
`catalog-export-facts` writes. UTF-8, comma-separated, quoted as RFC 4180, with this header:

```
spotify_id,isrc,field,value,kind,source,source_version,created_at
4pM0pt6j9F1qBQjGsU3Y2X,BRR120500146,energy,46,measured,essentia-calibrated,,2026-11-27T21:00:00Z
4pM0pt6j9F1qBQjGsU3Y2X,,playlist,"""#bh""",label,exportify:#bh,,2026-11-27T21:00:00Z
,BRUM72003960,rating,4,label,forro-dj,0.3.0,2026-11-27T21:00:00+01:00
```

- `spotify_id`: the 22-character track id (a `spotify:track:` URI or `open.spotify.com` link also
  works). `isrc`: the ISRC. A row needs at least one of them; the track is keyed by the Spotify ID when
  there is one.
- `field`: one of the fields below, or a name of your own (lower case, digits, `_`), which is stored
  but not synced.
- `value`: JSON. Numbers bare (`46`), strings in double quotes (`"#bh"`, which CSV quoting turns into
  `"""#bh"""`), objects for grids.
- `kind`: `label`, `measured` or `guess`. `source`: who made the fact; a source has one fact per track
  and field, so importing again replaces it. `source_version`: optional, e.g. a model name.
- `created_at`: ISO 8601; without an offset it is UTC. Within a kind, the newest wins.

A file with any invalid row is not imported at all; the errors give the line numbers. Facts known only
by an audio digest have no Spotify ID or ISRC and are left out of an export.

| Field | Value |
|---|---|
| `energy`, `valence` | integer 0 to 100, the scale `mixxx-features` writes |
| `playlist` | a tag such as `"#bh"`; one per source |
| `rating` | integer 1 to 5 |
| `plays` | integer, 0 or more |
| `theme`, `theme_secondary`, `rhythm` | string |
| `grid` | `{"version": "BeatMap-1.0" or "BeatGrid-2.0", "sample_rate", "lag_frames", "bpm", "bpm_lock" (0/1), "sub_version", "frames": [...]}` for a BeatMap or `"first_frame"` for a BeatGrid; frames as Mixxx stores them, `lag_frames` the decoder offset of the file they were measured on (see The MP3 offset), `null` when unknown |

### Analyzers: `forro analyze`

An analyzer turns an audio file into facts. `forro analyze` runs analyzers on files, or on every file
of a library, and records the results in the catalog:

```bash
forro analyze --with beats track1.ogg track2.ogg
forro analyze --with beats --model ~/models/forro-ft1.ckpt --db ~/.mixxx/mixxxdb.sqlite
forro analyze --with beats --target main --jobs 2
```

Each file is named as the importers name it: by its `SPOTIFY_URI` tag, else its `ISRC` tag, else its
audio digest. Results are cached per analyzer, analyzer version and audio digest (in `analyses` next to
the beats cache), so re-tagged, moved or duplicate files are not analysed again; `--force` analyses
again. A fact gets the source `<analyzer>:<version>`, where the version names the analyzer's code and its
model, so results of another model or forro-beats version are kept apart. `--jobs N` analyses N files in
parallel processes. Settings per analyzer go into the config file:

```toml
[analyze.beats]
model = "~/models/forro-ft1.ckpt"   # --model overrides it
```

| Analyzer | Extra | Facts (measured) |
|---|---|---|
| `beats` | `[beats]` | `beats`: `{"times": [...], "numbers": [...] or null}`, Beat This!'s beats in seconds and their numbers in the bar; `grid`: the grid `forro-beats mixxx` would write for a track that has none (same halving and skips, same blob and sub_version), measured on this file, so `sync` writes it byte for byte into a library with the same file |
| `stems` | `[stems]` + ffmpeg | `stem`: `{"model": ..., "codec": ..., "streams": 5}`, written once the file's `Song.stem.mp4` is in place (see below) |

An analyzer whose extra is missing stops with the install hint (exit code 2) before anything is read.
A track without a grid (too few beats, irregular halving, unknown MP3 offset) still gets its `beats`;
the summary counts why.

**Stems.** `forro analyze --with stems Song.ogg` separates the track with Demucs into drums, bass, other
and vocals and writes `Song.stem.mp4` next to `Song.ogg`: an NI-style stem file (the original mix plus the
four stems, AAC 256 kbit/s or ALAC, with the `moov/udta/stem` manifest) that a stem-aware Mixxx plays in
place of the original. The audio is decoded with libsndfile, so the stems stay on the source's timeline.
Tags and cover art are copied from Ogg Vorbis, Opus and FLAC sources, the title gets " (stems)", and the
model is recorded in a `STEM_MODEL` tag. Before it is put in place, the file must pass Mixxx's own stem
checks (re-implemented here). It is written as a hidden `.Song.stem.mp4.part` in the target folder,
compared byte for byte, then linked into place: an existing file is **never overwritten**. A valid
`Song.stem.mp4` already there is kept and not made again; any other file under that name makes the track
fail. The temporary WAVs go to `tmp` in the forro-beats cache folder (`~/.cache/forro-beats`, on Windows
`%LOCALAPPDATA%\forro-beats`) and are deleted afterwards, also when a step fails. A separation takes
minutes per track on a CPU; Demucs downloads its weights from Hugging Face on first use. The catalog
holds no paths: a cached result is reused without looking for the file, so after deleting a stem file run
again with `--force`.

```toml
[analyze.stems]
model = "htdemucs"     # a Demucs model with the sources drums, bass, other, vocals; --model overrides it
codec = "aac"          # or "alac"
# out_dir = "~/stems"  # default: next to each audio file
```

**Analyzers from other packages.** A Python package can add analyzers through the entry point group
`forro_beats.analyzers`:

```toml
# the other package's pyproject.toml
[project.entry-points."forro_beats.analyzers"]
loudness = "forro_loudness.analyzer:LoudnessAnalyzer"
```

The entry point names a factory (usually a class) that takes the settings dict (`[analyze.<name>]` plus
`--model`) and returns an object with `name`, `version`, `fields` (the fact fields it may return),
`extra`, `check()` (None when it can run, else what to install) and `analyze(path, ctx)` returning
`{field: (value, kind)}`. Subclass `forro_beats.analyzers.Analyzer` for the defaults; `ctx` carries
the file's catalog key, audio digest, decoder offset, sample rate and duration. Then `forro analyze
--with loudness` runs it. A built-in name cannot be taken.

**Programs in other languages or under other licences** need no plug-in: let them write a facts CSV
(above) and import it with `forro catalog-import-facts`. The catalog keeps their facts apart by
`source`.

### `forro sync`

```bash
forro sync --target main                 # dry run: counts and a preview CSV
forro sync --target main --apply
forro sync --target main --fields rhythm --apply
```

Matches the library's files to catalog tracks by their `SPOTIFY_URI` and `ISRC` tags (Ogg Vorbis and
Opus), else by their audio digest, which is computed only for files with neither tag. As in
`mixxx-tags`, a catalog track with the same ISRC counts unless its Spotify ID is tagged on another file.
Then it writes, through the same guarded path as the other commands (refuses while Mixxx runs, backup,
one transaction, change log for `mixxx-undo`):

- `energy`, `valence`: `forro_track_features`, created when missing; tracks without a value keep theirs.
- `playlist`: the tags are added to the Comment, as `mixxx-tags` does; nothing is removed.
- `grid`: the grid columns. A grid locked here that forro-beats did not write is kept (unless
  `--include-locked`), and a forro-beats grid edited in Mixxx since it was written is never replaced.
  When this library's file has another sample rate or decoder offset than the one the grid was measured
  on, the beats are moved through seconds; otherwise the stored blob is written byte for byte.
- `rating`: only where the track has no rating (0 stars) in Mixxx. The value is the track's rating
  fact when it has one (of any kind). Otherwise it comes from its `plays`: the library's tracks with at
  least one play are sorted by play count, the counts at positions n/5, 2n/5, 3n/5 and 4n/5 (rounded
  down) are the cut-offs, and a track gets 1 star plus one per cut-off its count exceeds, so each star
  holds about a fifth of the played tracks. The population includes tracks that already have a rating.
  The preview prints the play-count range of each star. Plays are matched by Spotify ID only: a file
  without a `SPOTIFY_URI` tag, or tagged with another Spotify ID of the same song (another album),
  gets no stars from plays.
- `rhythm` (only with `--fields`): the Genre, with a trailing `?` when the winning fact is a guess.

`theme` and `theme_secondary` are kept in the catalog but not written to Mixxx; `plays` only through
`rating`. `--fields`
replaces the default list (`[sync] fields` in the config file, else energy, valence, playlist, grid and
rating).

### First run on another machine

Build and update the catalog where the analysis runs (run the importers, or let other tools write
facts CSVs and import them, then `forro catalog-status` to check). Then, on the machine with the Mixxx
library:

1. Install the core package, without `[beats]`: sync needs no PyTorch.
   `uv tool install --python 3.13 C:\path\to\forro_beats-0.1.0.dev0-py3-none-any.whl`
2. `forro doctor`: it should find Mixxx and the library, and say whether it may write to it.
3. Copy `catalog.sqlite` over (a USB stick will do; it holds no paths). On Windows its default place is
   `%LOCALAPPDATA%\forro\catalog.sqlite`; put it there, or anywhere and pass `--catalog`.
4. Preview, Mixxx may stay open: `forro sync --catalog D:\catalog.sqlite`. It finds the library as
   `doctor` does (on Windows `%LOCALAPPDATA%\Mixxx\mixxxdb.sqlite`); `--db PATH` or `--target NAME`
   picks another. Read the counts and the preview CSV.
5. Close Mixxx and run the same command with `--apply`. It prints the backup and the change log;
   `forro mixxx-undo LOG` reverts it.

Music folders can differ between the machines: files are found by their tags or audio, not their path.
Two systems on one computer (a dual boot) that cannot read each other's disks are two machines: copy the
catalog across by hand, on a stick or through a cloud folder, after each update. The copy is a snapshot;
importing on one side does not change the other, so import in one place only.

## Licence

forro-beats is released under the [MIT licence](LICENSE).

The optional extras install third-party software under their own terms: Beat This! (MIT) and its
pretrained models; Demucs (MIT code; its authors describe the licence of the pretrained weights as
unclear); mutagen (GPL-2.0-or-later), used by the stems analyzer to copy tags. None of them is
bundled with this package.
