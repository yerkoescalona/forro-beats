"""forro-beats: beat grids for forró, written into a Mixxx 2.5 library."""

import argparse
import shlex
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

from forro_beats import __version__
from forro_beats.beatfile import write_beats
from forro_beats.inference import BeatsDir, DecodeError, LibsndfileTooOld, Tracker, app_dir
from forro_beats.mixxx.library import (MixxxCheckError, backup, connect_read_only, db_candidates,
                                       default_db_path, mixxx_running, read_tracks, reanalyze_enabled,
                                       restore)
from forro_beats.mixxx.proto import BEAT_GRID
from forro_beats.mixxx.writer import LibraryChanged, Options, apply, plan_library, write_plan


def quote(path: Path) -> str:
    return f'"{path}"' if sys.platform == "win32" else shlex.quote(str(path))


def add_beats(sub):
    p = sub.add_parser("beats", help="write <stem>.beats (time, beat-in-bar) for audio files")
    p.add_argument("audio", nargs="+", type=Path)
    p.add_argument("-o", "--out", type=Path, default=Path("."), help="output directory (default: here)")
    p.add_argument("--model", default="final0", help="Beat This! checkpoint file or name (default: final0)")
    p.add_argument("--cache", type=Path, help="cache directory for computed beats")
    p.set_defaults(func=run_beats)


def add_mixxx(sub):
    p = sub.add_parser("mixxx", help="plan (and with --apply, write) beat grids in a Mixxx library",
                       description="Dry run by default: prints and saves the plan. --apply refuses while "
                                   "Mixxx runs, backs the library up first and writes in one transaction.")
    p.add_argument("--db", type=Path, help="Mixxx library mixxxdb.sqlite (default: Mixxx's usual place)")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--model", default="final0", help="Beat This! checkpoint file or name (default: final0)")
    source.add_argument("--beats-dir", type=Path, help="use DIR/<stem>.beats instead of running a model")
    p.add_argument("--apply", action="store_true", help="write; without it, only plan")
    p.add_argument("--only", nargs="+", metavar="TEXT",
                   help="only tracks whose file name contains one of these (ignores case and accents)")
    p.add_argument("--under", type=Path, metavar="DIR", help="only tracks inside this folder")
    p.add_argument("--limit", type=int, metavar="N", help="only the first N tracks left after the filters")
    p.add_argument("--halve-above", type=float, default=130.0,
                   help="halve tracks whose Beat This! tempo is above this BPM: a xote counted double "
                        "(default: 130)")
    p.add_argument("--max-agreement", type=float, default=0.9,
                   help="skip tracks whose current grid already agrees this well (F-measure, default: 0.9)")
    p.add_argument("--include-locked", action="store_true", help="also replace BPM-locked tracks")
    p.add_argument("--include-edited", action="store_true",
                   help="also replace grids forro-beats wrote with the same model and you then edited "
                        "in Mixxx (or moved half a beat)")
    p.add_argument("--replace-other-models", action="store_true",
                   help="also replace grids forro-beats wrote with another model; hand edits of those "
                        "grids cannot be detected, so they are replaced too")
    p.add_argument("--lock", action="store_true", help="lock the BPM of written tracks")
    p.add_argument("--mp3-lag-frames", type=int, metavar="N",
                   help="decoder offset for MP3s without a LAME header (normally they are skipped)")
    p.add_argument("--cache", type=Path, help="cache directory for computed beats")
    p.add_argument("--plan", type=Path, help="where to save the plan CSV")
    p.add_argument("--backup-dir", type=Path, help="default: forro-beats-backups next to the library")
    p.set_defaults(func=run_mixxx)


def add_restore(sub):
    p = sub.add_parser("mixxx-restore", help="put a backup made by `forro-beats mixxx --apply` back")
    p.add_argument("backup", type=Path)
    p.add_argument("--db", type=Path, help="Mixxx library mixxxdb.sqlite (default: Mixxx's usual place)")
    p.set_defaults(func=run_restore)


def find_db(arg: Path | None) -> Path | None:
    if arg is not None:
        db = arg.expanduser()
        if not db.is_file():
            print(f"no Mixxx library at {db}", file=sys.stderr)
            return None
        return db.resolve()
    db = default_db_path()
    if db is None:
        tried = "\n  ".join(str(p) for p in db_candidates()) or "(no candidates on this platform)"
        print(f"no Mixxx library found; tried:\n  {tried}\ngive it with --db", file=sys.stderr)
    return db.resolve() if db else None


def run_beats(args) -> int:
    tracker = Tracker(args.model, args.cache)
    failed = 0
    for path in args.audio:
        t0 = time.perf_counter()
        try:
            beats = tracker.beats_for(path)
        except (DecodeError, FileNotFoundError) as e:
            print(f"error: {e}", file=sys.stderr)
            failed += 1
            continue
        out = args.out / f"{path.stem}.beats"
        write_beats(out, beats.times, beats.numbers)
        print(f"{time.perf_counter() - t0:6.2f} s  {len(beats.times):4d} beats  {out}")
    return 1 if failed else 0


def run_mixxx(args) -> int:
    db_path = find_db(args.db)
    if db_path is None:
        return 2
    provider = BeatsDir(args.beats_dir) if args.beats_dir else Tracker(args.model, args.cache)
    db = connect_read_only(db_path)
    try:
        rows = read_tracks(db)
    finally:
        db.close()
    options = Options(only=args.only, under=args.under, limit=args.limit, halve_above=args.halve_above,
                      max_agreement=args.max_agreement, include_locked=args.include_locked,
                      include_edited=args.include_edited, replace_other_models=args.replace_other_models,
                      mp3_lag_frames=args.mp3_lag_frames)

    def progress(i, n, p):
        print(f"[{i}/{n}] {p['action']}{': ' + p['reason'] if p['reason'] else ''}  {p['track']}", flush=True)

    print(f"library: {db_path} ({len(rows)} tracks)")
    try:
        plan = plan_library(list(rows.values()), provider, options, progress)
    except LibsndfileTooOld as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    plan_path = (args.plan or app_dir() / "plans" / f"plan-{stamp}.csv").expanduser().resolve()
    write_plan(plan, plan_path)
    counts: dict[str, int] = {}
    for p in plan:
        key = p["action"] + (f": {p['reason']}" if p["reason"] else "")
        counts[key] = counts.get(key, 0) + 1
    for key, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {n:4d}  {key}")
    writes = [p for p in plan if p["action"] == "write"]
    if writes:
        n_const = sum(p["new_version"] == BEAT_GRID for p in writes)
        print(f"  to write: {n_const} constant grids, {len(writes) - n_const} tempo-following grids, "
              f"{sum(p['halved'] for p in writes)} halved")
    print(f"plan: {plan_path}")
    if writes and not args.lock and reanalyze_enabled(db_path):
        print("warning: Mixxx is set to re-analyse tracks when analyser settings change "
              "([BPM] ReanalyzeWhenSettingsChange) and may replace these grids; add --lock to keep them",
              file=sys.stderr)

    if not args.apply:
        print("dry run: nothing written (add --apply to write)")
        return 0
    if not writes:
        print("nothing to write")
        return 0
    try:
        if users := mixxx_running(db_path):
            print(f"refusing to write: Mixxx is running ({', '.join(users)}). Close Mixxx first.",
                  file=sys.stderr)
            return 2
    except MixxxCheckError as e:
        print(f"refusing to write: {e}", file=sys.stderr)
        return 2
    saved = backup(db_path, (args.backup_dir or db_path.parent / "forro-beats-backups").expanduser().resolve())
    print(f"backup: {saved}")
    log_path = plan_path.with_name(plan_path.stem + "-applied.csv")
    try:
        n = apply(db_path, plan, rows, args.lock, log_path)
    except LibraryChanged as e:
        print(f"refusing to write: {e}", file=sys.stderr)
        return 2
    print(f"wrote {n} grids; old values in {log_path}")
    print(f"undo (Mixxx closed): forro-beats mixxx-restore {quote(saved)} --db {quote(db_path)}")
    return 0


def run_restore(args) -> int:
    db_path = find_db(args.db)
    if db_path is None:
        return 2
    if not args.backup.is_file():
        print(f"no backup at {args.backup}", file=sys.stderr)
        return 2
    try:
        restore(args.backup, db_path)
    except (MixxxCheckError, sqlite3.Error) as e:
        print(f"refusing to restore: {e}", file=sys.stderr)
        return 2
    print(f"restored {db_path} from {args.backup}")
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(prog="forro-beats", description=__doc__)
    parser.add_argument("--version", action="version", version=f"forro-beats {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    add_beats(sub)
    add_mixxx(sub)
    add_restore(sub)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
