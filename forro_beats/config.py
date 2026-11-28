"""User settings from a TOML file: $FORRO_CONFIG, else ~/.config/forro/config.toml (%APPDATA%\\forro on Windows)."""

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class ConfigError(ValueError):
    """The config file exists but cannot be used."""


@dataclass
class Config:
    path: Path | None = None  # the file read; None when none exists
    default_target: str | None = None
    targets: dict[str, Path] = field(default_factory=dict)
    allow_schemas: tuple[int, ...] = ()
    verified_builds: tuple[str, ...] = ()
    mixxx_binaries: tuple[Path, ...] = ()  # extra Mixxx executables for the doctor to report
    music_roots: tuple[Path, ...] = ()
    backup_dir: Path | None = None
    catalog: Path | None = None
    sync_fields: tuple[str, ...] | None = None  # [sync] fields; None: sync's defaults
    analyze: dict[str, dict] = field(default_factory=dict)  # [analyze.<name>] settings per analyzer


def config_path() -> Path:
    if env := os.environ.get("FORRO_CONFIG"):
        return Path(env).expanduser()
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "forro" / "config.toml"
    return Path.home() / ".config" / "forro" / "config.toml"


def _strings(value, name: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{name} must be a list of strings")
    return value


def load_config(path: Path | None = None) -> Config:
    """Settings from `path` (default: config_path()); defaults when the file does not exist."""
    path = Path(path).expanduser() if path is not None else config_path()
    if not path.is_file():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError(f"{path}: {e}") from e
    mixxx = data.get("mixxx", {})
    if not isinstance(mixxx, dict):
        raise ConfigError(f"{path}: [mixxx] must be a table")
    try:
        targets = mixxx.get("targets", {})
        if not isinstance(targets, dict) or not all(isinstance(v, str) for v in targets.values()):
            raise ConfigError("[mixxx.targets] must map names to paths")
        default = mixxx.get("default_target")
        if default is not None and not isinstance(default, str):
            raise ConfigError("mixxx.default_target must be a string")
        schemas = mixxx.get("allow_schemas", [])
        if not isinstance(schemas, list) or not all(isinstance(v, int) and not isinstance(v, bool)
                                                    for v in schemas):
            raise ConfigError("mixxx.allow_schemas must be a list of integers")
        backup_dir = data.get("backup_dir")
        if backup_dir is not None and not isinstance(backup_dir, str):
            raise ConfigError("backup_dir must be a path")
        catalog = data.get("catalog")
        if catalog is not None and not isinstance(catalog, str):
            raise ConfigError("catalog must be a path")
        sync = data.get("sync", {})
        if not isinstance(sync, dict):
            raise ConfigError("[sync] must be a table")
        sync_fields = sync.get("fields")
        analyze = data.get("analyze", {})
        if not isinstance(analyze, dict) or not all(isinstance(v, dict) for v in analyze.values()):
            raise ConfigError("[analyze] must hold one table per analyzer, e.g. [analyze.beats]")
        return Config(
            path=path,
            default_target=default,
            targets={name: Path(p).expanduser() for name, p in targets.items()},
            allow_schemas=tuple(schemas),
            verified_builds=tuple(_strings(mixxx.get("verified_builds", []), "mixxx.verified_builds")),
            mixxx_binaries=tuple(Path(p).expanduser() for p in _strings(mixxx.get("binaries", []), "mixxx.binaries")),
            music_roots=tuple(Path(p).expanduser() for p in _strings(data.get("music_roots", []), "music_roots")),
            backup_dir=Path(backup_dir).expanduser() if backup_dir else None,
            catalog=Path(catalog).expanduser() if catalog else None,
            sync_fields=None if sync_fields is None else tuple(_strings(sync_fields, "sync.fields")),
            analyze={name: dict(settings) for name, settings in analyze.items()},
        )
    except ConfigError as e:
        raise ConfigError(f"{path}: {e}") from None
