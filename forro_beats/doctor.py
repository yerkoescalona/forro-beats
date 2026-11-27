"""A read-only report of this machine: OS, Python, SQLite, Mixxx installs and Mixxx libraries."""

import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from forro_beats import __version__
from forro_beats.config import Config, config_path
from forro_beats.mixxx import events, gateway, library

MIN_PYTHON = (3, 11)
MIN_SQLITE = (3, 24, 0)
# Mixxx versions whose grid timing (decoder offsets) this package was checked against.
VERIFIED_BUILDS = ("2.5.0",)
# A library Mixxx has open is fine to inspect; it only has to be closed before writing.
TRANSIENT = {"open"}


def os_info() -> dict:
    info = {"platform": platform.platform(), "system": platform.system(), "pretty_name": None}
    if sys.platform.startswith("linux"):
        try:
            for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
                if line.startswith("PRETTY_NAME="):
                    info["pretty_name"] = line.split("=", 1)[1].strip().strip('"')
        except OSError:
            pass
    return info


def _output(command: list[str], timeout: float = 15) -> tuple[str | None, str | None]:
    """(stdout + stderr, None) or (None, error)."""
    try:
        r = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)
    if r.returncode != 0:
        return None, f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[:200]}"
    return r.stdout + r.stderr, None


def _version_of(path: str) -> tuple[str | None, str | None]:
    """(version, error) of a Mixxx executable."""
    if sys.platform == "win32":
        # Running a Windows GUI app with --version opens a dialog; read the file version instead.
        text, error = _output(["powershell", "-NoProfile", "-Command",
                               f"(Get-Item -LiteralPath '{path}').VersionInfo.ProductVersion"])
        return (text.strip() if text and text.strip() else None), error
    text, error = _output([path, "--version"])
    found = re.search(r"Mixxx\s+(\d+\.\d+\S*)", text or "")
    return (found.group(1) if found else None), error


def mixxx_installs() -> list[dict]:
    installs = []
    if path := shutil.which("mixxx"):
        version, error = _version_of(path)
        installs.append({"kind": "path", "path": path, "version": version, "error": error})
    if flatpak := shutil.which("flatpak"):
        text, error = _output([flatpak, "info", "org.mixxx.Mixxx"])
        if text is not None:
            found = re.search(r"^\s*Version:\s*(\S+)", text, re.MULTILINE)
            installs.append({"kind": "flatpak", "path": "org.mixxx.Mixxx",
                             "version": found.group(1) if found else None, "error": None})
    if sys.platform == "win32":
        seen = set()
        for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            if not os.environ.get(var):
                continue
            exe = Path(os.environ[var]) / "Mixxx" / "mixxx.exe"
            if exe.is_file() and str(exe).lower() not in seen:
                seen.add(str(exe).lower())
                version, error = _version_of(str(exe))
                installs.append({"kind": "windows", "path": str(exe), "version": version, "error": error})
    return installs


def binary_installs(binaries, known=()) -> list[dict]:
    """The Mixxx executables named in the config ([mixxx] binaries), skipping those in `known`."""
    seen = {os.path.normcase(os.path.realpath(p)) for p in known}
    installs = []
    for binary in binaries:
        key = os.path.normcase(os.path.realpath(binary))
        if key in seen:
            continue
        seen.add(key)
        if not Path(binary).is_file():
            installs.append({"kind": "config", "path": str(binary), "version": None, "error": "not found"})
            continue
        version, error = _version_of(str(binary))
        installs.append({"kind": "config", "path": str(binary), "version": version, "error": error})
    return installs


def database_info(path: Path, allow_schemas=()) -> dict:
    """What a library holds and whether it may be written; never writes, never raises."""
    path = Path(path)
    info = {"path": str(path), "exists": path.is_file(), "schema_version": None, "journal_mode": None,
            "tracks": None, "forro_track_features": None, "forro_triggers": [], "triggers": None, "open_by": None,
            "open_check_error": None, "writable": False, "problems": [], "error": None}
    # Process checks first: on Linux this process's own connection would count as a user.
    if info["exists"]:
        try:
            info["open_by"] = library.mixxx_running(path)
        except library.MixxxCheckError as e:
            info["open_check_error"] = str(e)
    problems = gateway.writable_problems(path, allow_schemas)
    info["problems"] = [{"code": code, "message": message} for code, message in problems]
    info["writable"] = not problems
    if not info["exists"]:
        return info
    try:
        conn = library.connect_read_only(path)
        try:
            info["schema_version"] = gateway.schema_version(conn)
            info["journal_mode"] = conn.execute("PRAGMA journal_mode").fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if "library" in tables:
                info["tracks"] = conn.execute(
                    "SELECT COUNT(*) FROM library WHERE COALESCE(mixxx_deleted, 0) = 0").fetchone()[0]
            info["forro_track_features"] = "forro_track_features" in tables
            info["triggers"] = events.trigger_status(conn)
            info["forro_triggers"] = info["triggers"]["triggers"]
        finally:
            conn.close()
    except sqlite3.Error as e:
        info["error"] = str(e)
    return info


def _version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text)[:3])


def diagnose(target: str | Path | None = None, config: Config | None = None, config_error: str | None = None,
             allow_schemas=()) -> dict:
    """The full report; 'exit_code' is 0 ok, 1 warnings only, 2 a blocking problem."""
    config = config or Config()
    allow = tuple(config.allow_schemas) + tuple(allow_schemas)
    problems: list[dict] = []

    def problem(level, message):
        problems.append({"level": level, "message": message})

    py = sys.version_info[:3]
    python = {"version": ".".join(map(str, py)), "ok": py[:2] >= MIN_PYTHON}
    if not python["ok"]:
        problem("blocking", f"Python {python['version']} is older than {'.'.join(map(str, MIN_PYTHON))}")
    sqlite = {"version": sqlite3.sqlite_version, "ok": _version_tuple(sqlite3.sqlite_version) >= MIN_SQLITE}
    if not sqlite["ok"]:
        problem("blocking", f"SQLite {sqlite3.sqlite_version} is older than {'.'.join(map(str, MIN_SQLITE))}")

    cfg = {"path": str(config.path or config_path()), "loaded": config.path is not None, "error": config_error,
           "targets": {k: str(v) for k, v in config.targets.items()}, "default_target": config.default_target}
    if config_error:
        problem("blocking", f"config: {config_error}")

    verified = set(VERIFIED_BUILDS) | set(config.verified_builds)
    installs = mixxx_installs()
    installs += binary_installs(config.mixxx_binaries, [i["path"] for i in installs if i["kind"] != "flatpak"])
    for inst in installs:
        inst["verified"] = inst["version"] in verified if inst["version"] else None
        if inst["version"] is None:
            problem("warning", f"Mixxx at {inst['path']}: version unknown ({inst['error'] or 'no version found'})")
        elif not inst["verified"]:
            problem("warning", f"Mixxx {inst['version']} at {inst['path']} is not a verified build "
                               f"({', '.join(sorted(verified))}); check grid timing before trusting written grids")
    if not installs:
        problem("warning", "no Mixxx install found")

    try:
        default = library.resolve_target(target, config)
        if default is None:
            problem("blocking", "no Mixxx library found; give one with --db or a default_target in the config")
    except ValueError as e:
        default = None
        problem("blocking", f"config: {e}")
    paths: list[tuple[Path, str | None]] = [(p, None) for p in library.db_candidates()]
    paths += [(p, name) for name, p in config.targets.items()]
    if default is not None:
        paths.append((default, None))
    databases, seen = [], {}
    for p, name in paths:
        key = os.path.normcase(os.path.abspath(p))
        if key in seen:
            if name and not databases[seen[key]]["name"]:
                databases[seen[key]]["name"] = name
            continue
        is_default = default is not None and key == os.path.normcase(os.path.abspath(default))
        if not p.is_file() and not is_default:
            continue
        info = database_info(p, allow)
        info.update(name=name, default=is_default)
        seen[key] = len(databases)
        databases.append(info)

    for db in databases:
        for p in db["problems"]:
            blocking = db["default"] and p["code"] not in TRANSIENT
            problem("blocking" if blocking else "warning", f"{db['path']}: {p['message']}")
        triggers = db.get("triggers")
        if triggers and triggers["broken"]:
            problem("blocking", f"{db['path']}: forro triggers without the forro_events table make every "
                                "Mixxx write they fire on fail; run `forro-beats mixxx-triggers remove "
                                f"--db \"{db['path']}\"` now")
        elif triggers and triggers["triggers"]:
            problem("warning", f"{db['path']}: forro triggers are installed; run `forro-beats mixxx-triggers "
                               f"remove --db \"{db['path']}\"` before upgrading Mixxx (a schema migration "
                               "may fail while they exist)")

    levels = {p["level"] for p in problems}
    return {
        "package_version": __version__,
        "os": os_info(),
        "python": python,
        "sqlite": sqlite,
        "config": cfg,
        "mixxx_installs": installs,
        "verified_builds": sorted(verified),
        "default_target": str(default) if default is not None else None,
        "databases": databases,
        "problems": problems,
        "exit_code": 2 if "blocking" in levels else 1 if levels else 0,
    }


def trigger_summary(status: dict | None) -> str:
    if not status or not status["triggers"]:
        return "none" + (f" ({status['events']} events kept)" if status and status["events_table"] else "")
    if status["broken"]:
        return f"BROKEN: {', '.join(status['triggers'])} present without forro_events"
    state = "current" if status["current"] else f"not current (expected version {events.TRIGGERS_VERSION})"
    return (f"version {status['version'] or '?'}, {len(status['triggers'])} triggers, {state}, "
            f"{status['events']} events")


def format_report(report: dict) -> str:
    os_ = report["os"]
    lines = [f"forro-beats {report['package_version']} doctor",
             f"OS       {os_['pretty_name'] or os_['system']} ({os_['platform']})",
             f"Python   {report['python']['version']}{'' if report['python']['ok'] else '  TOO OLD'}",
             f"SQLite   {report['sqlite']['version']}{'' if report['sqlite']['ok'] else '  TOO OLD'}"]
    cfg = report["config"]
    state = "error" if cfg["error"] else "loaded" if cfg["loaded"] else "not found, using defaults"
    lines.append(f"Config   {cfg['path']} ({state})")
    if not report["mixxx_installs"]:
        lines.append("Mixxx    none found")
    for inst in report["mixxx_installs"]:
        verdict = {True: "verified", False: "not verified", None: "version unknown"}[inst["verified"]]
        lines.append(f"Mixxx    {inst['path']}: {inst['version'] or '?'} ({verdict})")
    lines.append("Libraries")
    if not report["databases"]:
        lines.append("  none found")
    for db in report["databases"]:
        tags = [t for t in ("default" if db["default"] else "", f"target {db['name']}" if db["name"] else "") if t]
        lines.append(f"  {db['path']}" + (f"  [{', '.join(tags)}]" if tags else ""))
        if not db["exists"]:
            lines.append("    does not exist")
            continue
        if db["error"]:
            lines.append(f"    cannot read: {db['error']}")
        else:
            lines.append(f"    schema {db['schema_version']}, journal {db['journal_mode']}, {db['tracks']} tracks, "
                         f"forro_track_features {'yes' if db['forro_track_features'] else 'no'}")
            lines.append(f"    forro triggers: {trigger_summary(db['triggers'])}")
        if db["open_check_error"]:
            lines.append(f"    open by: cannot tell ({db['open_check_error']})")
        else:
            lines.append(f"    open by: {', '.join(db['open_by']) or 'nobody'}")
        lines.append("    writable: yes" if db["writable"] else
                     "    writable: no (" + "; ".join(p["code"] for p in db["problems"]) + ")")
    for level in ("blocking", "warning"):
        found = [p["message"] for p in report["problems"] if p["level"] == level]
        if found:
            lines.append(f"{'Blocking' if level == 'blocking' else 'Warnings'}:")
            lines += [f"  - {m}" for m in found]
    lines.append({0: "OK", 1: "OK with warnings", 2: "BLOCKED"}[report["exit_code"]])
    return "\n".join(lines)
