"""forro-beats: beat grids for forró, written into a Mixxx 2.5 library."""

import argparse
import json
import shlex
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

from forro_beats import __version__, doctor
from forro_beats.beatfile import write_beats
from forro_beats.config import Config, ConfigError, load_config
from forro_beats.inference import (BeatsDir, DecodeError, InferenceUnavailable, LibsndfileTooOld, Tracker,
                                   app_dir)
from forro_beats.mixxx import events, gateway
from forro_beats.mixxx.gateway import GuardError, check_writable
from forro_beats.mixxx.library import (MixxxCheckError, connect_read_only, db_candidates, read_tracks,
                                       reanalyze_enabled, resolve_target, restore)
from forro_beats.mixxx.proto import BEAT_GRID
from forro_beats.mixxx.writer import Options, build_changeset, plan_library, stored_values, write_plan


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
                                   "Mixxx runs, backs the library up first, writes in one transaction and "
                                   "saves a change log that mixxx-undo reverts.")
    add_library(p)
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
    p.add_argument("--plan", type=Path, help="where to save the plan CSV (the change log goes next to it)")
    add_backup_dir(p)
    add_allow_schema(p)
    p.set_defaults(func=run_mixxx)


def add_restore(sub):
    p = sub.add_parser("mixxx-restore", help="put a whole backup made by forro-beats back (also undoes "
                                             "everything changed in Mixxx since)")
    p.add_argument("backup", type=Path)
    add_library(p)
    add_allow_schema(p)
    p.set_defaults(func=run_restore)


def add_undo(sub):
    p = sub.add_parser("mixxx-undo", help="revert the changes in a change log written by `forro-beats mixxx "
                                          "--apply`, where Mixxx did not change them since")
    p.add_argument("log", type=Path, help="the .jsonl change log")
    add_library(p)
    add_backup_dir(p)
    add_allow_schema(p)
    p.set_defaults(func=run_undo)


def add_triggers(sub):
    p = sub.add_parser("mixxx-triggers", help="install, remove or check the optional triggers that log "
                                              "Mixxx's own library changes into forro_events",
                       description="Remove the triggers before upgrading Mixxx: a schema migration may "
                                   "fail while they exist.")
    p.add_argument("action", choices=["install", "remove", "status"])
    p.add_argument("--drop-tables", action="store_true",
                   help="with remove: also drop forro_events and forro_meta (the logged events)")
    add_library(p)
    add_backup_dir(p)
    add_allow_schema(p)
    p.set_defaults(func=run_triggers)


def add_library(p):
    which = p.add_mutually_exclusive_group()
    which.add_argument("--db", type=Path, help="Mixxx library mixxxdb.sqlite (default: the config's "
                                               "default_target, else Mixxx's usual place)")
    which.add_argument("--target", help="a target name from the config file")


def add_backup_dir(p):
    p.add_argument("--backup-dir", type=Path, help="default: the config's backup_dir, else forro-beats-backups "
                                                   "next to the library")


def add_allow_schema(p):
    p.add_argument("--allow-schema", type=int, action="append", default=[], metavar="N",
                   help="also write to libraries with Mixxx schema version N (repeatable); check first "
                        "that the tables this tool writes did not change")


def add_doctor(sub):
    p = sub.add_parser("doctor", help="report this machine's setup and whether the Mixxx library can be "
                                      "written (reads only)",
                       description="Exit code 0: all fine; 1: warnings only; 2: a blocking problem.")
    which = p.add_mutually_exclusive_group()
    which.add_argument("--db", type=Path, help="the library to check as the default target")
    which.add_argument("--target", help="a target name from the config file")
    p.add_argument("--json", type=Path, metavar="PATH", help="also save the report as JSON")
    add_allow_schema(p)
    p.set_defaults(func=run_doctor)


def config_or_none() -> Config | None:
    try:
        return load_config()
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return None


def find_db(args, config: Config) -> Path | None:
    """The library named by --db or --target, else the default one; prints why when there is none."""
    if getattr(args, "target", None) is not None and args.target not in config.targets:
        known = ", ".join(sorted(config.targets)) or "none configured"
        print(f"no target {args.target!r} in the config ({known})", file=sys.stderr)
        return None
    try:
        db = resolve_target(args.target if getattr(args, "target", None) else args.db, config)
    except ValueError as e:
        print(f"error: config: {e}", file=sys.stderr)
        return None
    if db is None:
        tried = "\n  ".join(str(p) for p in db_candidates()) or "(no candidates on this platform)"
        print(f"no Mixxx library found; tried:\n  {tried}\ngive it with --db", file=sys.stderr)
        return None
    if not db.is_file():
        print(f"no Mixxx library at {db}", file=sys.stderr)
        return None
    return db.resolve()


def backup_dir(args, config: Config, db_path: Path) -> Path:
    return (args.backup_dir or config.backup_dir or db_path.parent / "forro-beats-backups").expanduser().resolve()


def allow(args, config: Config) -> tuple[int, ...]:
    return tuple(config.allow_schemas) + tuple(args.allow_schema)


def run_beats(args) -> int:
    tracker = Tracker(args.model, args.cache)
    failed = 0
    for path in args.audio:
        t0 = time.perf_counter()
        try:
            beats = tracker.beats_for(path)
        except InferenceUnavailable as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        except (DecodeError, FileNotFoundError) as e:
            print(f"error: {e}", file=sys.stderr)
            failed += 1
            continue
        out = args.out / f"{path.stem}.beats"
        write_beats(out, beats.times, beats.numbers)
        print(f"{time.perf_counter() - t0:6.2f} s  {len(beats.times):4d} beats  {out}")
    return 1 if failed else 0


def run_mixxx(args) -> int:
    config = config_or_none()
    if config is None:
        return 2
    db_path = find_db(args, config)
    if db_path is None:
        return 2
    provider = BeatsDir(args.beats_dir) if args.beats_dir else Tracker(args.model, args.cache)
    db = connect_read_only(db_path)
    try:
        rows = read_tracks(db)
        stored = stored_values(db)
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
    except (LibsndfileTooOld, InferenceUnavailable) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    plan_path = (args.plan or app_dir() / "plans" / f"plan-{stamp}.csv").expanduser().resolve()
    write_plan(plan, plan_path)
    print_counts(p["action"] + (f": {p['reason']}" if p["reason"] else "") for p in plan)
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
    changeset = build_changeset(plan, rows, stored, args.lock, f"forro-beats mixxx: {len(writes)} grids")
    try:
        result = gateway.apply(db_path, changeset, backup_dir=backup_dir(args, config, db_path),
                               log_dir=plan_path.parent, allow_schemas=allow(args, config))
    except GuardError as e:
        print(f"refusing to write: {e}", file=sys.stderr)
        return 2
    report_result(result, "wrote", "grids")
    print(f"undo (Mixxx closed): forro-beats mixxx-undo {quote(result.log)} --db {quote(db_path)}")
    print(f"or restore the whole backup: forro-beats mixxx-restore {quote(result.backup)} --db {quote(db_path)}")
    return 0


def print_counts(keys) -> None:
    counts: dict[str, int] = {}
    for key in keys:
        counts[key] = counts.get(key, 0) + 1
    for key, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {n:4d}  {key}")


def report_result(result, verb: str, what: str) -> None:
    """Rows written and skipped (with reasons), backup and change log of a gateway result."""
    written = {c.key for c in result.written}
    skipped: dict = {}
    for c, reason in result.skipped:
        skipped.setdefault(c.key, reason)
    print(f"{verb} {len(written)} {what}, skipped {len(skipped)}")
    print_counts(f"skip: {reason}" for reason in skipped.values())
    print(f"backup: {result.backup}")
    print(f"change log: {result.log}")


def run_undo(args) -> int:
    config = config_or_none()
    if config is None:
        return 2
    db_path = find_db(args, config)
    if db_path is None:
        return 2
    if not args.log.is_file():
        print(f"no change log at {args.log}", file=sys.stderr)
        return 2
    try:
        result = gateway.undo(db_path, args.log, backup_dir=backup_dir(args, config, db_path),
                              log_dir=args.log.resolve().parent, allow_schemas=allow(args, config))
    except GuardError as e:
        print(f"refusing to undo: {e}", file=sys.stderr)
        return 2
    except (ValueError, KeyError) as e:
        print(f"cannot read {args.log}: {e}", file=sys.stderr)
        return 2
    report_result(result, "reverted", "rows")
    return 0


def run_triggers(args) -> int:
    config = config_or_none()
    if config is None:
        return 2
    db_path = find_db(args, config)
    if db_path is None:
        return 2
    if args.action == "status":
        conn = connect_read_only(db_path)
        try:
            status = events.trigger_status(conn)
        finally:
            conn.close()
        print(f"{db_path}: forro triggers: {doctor.trigger_summary(status)}")
        return 2 if status["broken"] else 0
    try:
        if args.action == "install":
            saved, changed = gateway.install_triggers(db_path, backup_dir=backup_dir(args, config, db_path),
                                                      allow_schemas=allow(args, config))
            print(f"triggers {'installed' if changed else 'already installed'} (version "
                  f"{events.TRIGGERS_VERSION}); remove them before upgrading Mixxx")
        else:
            saved, dropped = gateway.remove_triggers(db_path, backup_dir=backup_dir(args, config, db_path),
                                                     allow_schemas=allow(args, config),
                                                     drop_tables=args.drop_tables)
            print(f"removed {len(dropped)} triggers" + (" and the event tables" if args.drop_tables else ""))
    except GuardError as e:
        print(f"refusing to {args.action} triggers: {e}", file=sys.stderr)
        return 2
    if saved is not None:
        print(f"backup: {saved}")
    return 0


def writable(db_path: Path, args, config: Config, verb: str) -> bool:
    """Print why the library must not be written, if it must not."""
    try:
        check_writable(db_path, allow(args, config))
    except GuardError as e:
        print(f"refusing to {verb}: {e}", file=sys.stderr)
        return False
    return True


def run_doctor(args) -> int:
    config, error = None, None
    try:
        config = load_config()
    except ConfigError as e:
        error = str(e)
    report = doctor.diagnose(args.db if args.db is not None else args.target, config, error,
                             args.allow_schema)
    print(doctor.format_report(report))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report["exit_code"]


def run_restore(args) -> int:
    config = config_or_none()
    if config is None:
        return 2
    db_path = find_db(args, config)
    if db_path is None:
        return 2
    if not args.backup.is_file():
        print(f"no backup at {args.backup}", file=sys.stderr)
        return 2
    if not writable(db_path, args, config, "restore"):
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
    prog = Path(sys.argv[0]).stem if Path(sys.argv[0]).stem in ("forro", "forro-beats") else "forro-beats"
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    parser.add_argument("--version", action="version", version=f"forro-beats {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    add_beats(sub)
    add_mixxx(sub)
    add_restore(sub)
    add_undo(sub)
    add_triggers(sub)
    add_doctor(sub)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
