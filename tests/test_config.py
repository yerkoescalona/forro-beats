import sys
from pathlib import Path

import pytest

from forro_beats.config import Config, ConfigError, config_path, load_config
from forro_beats.mixxx.library import resolve_target

EXAMPLE = """
music_roots = ["~/Music", "/music"]
backup_dir = "~/forro-backups"

[mixxx]
default_target = "main"
allow_schemas = [43]
verified_builds = ["2.5.0", "2.5.1"]
binaries = ["~/.local/opt/mixxx-2.6/bin/mixxx"]

[mixxx.targets]
main = "~/.mixxx/mixxxdb.sqlite"
lab = "/tmp/copy.sqlite"
"""


def test_missing_file_gives_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("FORRO_CONFIG", str(tmp_path / "absent.toml"))
    assert load_config() == Config()


def test_parses_every_field_and_expands_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / "config.toml"
    path.write_text(EXAMPLE, encoding="utf-8")
    monkeypatch.setenv("FORRO_CONFIG", str(path))
    c = load_config()
    assert c.path == path and c.default_target == "main"
    assert c.targets == {"main": tmp_path / ".mixxx" / "mixxxdb.sqlite", "lab": Path("/tmp/copy.sqlite")}
    assert c.allow_schemas == (43,) and c.verified_builds == ("2.5.0", "2.5.1")
    assert c.music_roots == (tmp_path / "Music", Path("/music"))
    assert c.backup_dir == tmp_path / "forro-backups"
    assert c.mixxx_binaries == (tmp_path / ".local" / "opt" / "mixxx-2.6" / "bin" / "mixxx",)


@pytest.mark.parametrize("text", ["[mixxx\n", "[mixxx]\nallow_schemas = ['39']\n",
                                  "[mixxx]\nverified_builds = '2.5.0'\n", "[mixxx.targets]\nmain = 3\n",
                                  "[mixxx]\nbinaries = '/opt/mixxx'\n"])
def test_bad_config_is_an_error(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match="config.toml"):
        load_config(path)


def test_config_path_defaults(tmp_path, monkeypatch):
    monkeypatch.delenv("FORRO_CONFIG")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert config_path() == tmp_path / ".config" / "forro" / "config.toml"
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert config_path() == tmp_path / "Roaming" / "forro" / "config.toml"


def test_resolve_target(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("HOME", str(tmp_path))
    config = Config(targets={"lab": tmp_path / "lab.sqlite"}, default_target="lab")
    assert resolve_target("lab", config) == tmp_path / "lab.sqlite"
    assert resolve_target(tmp_path / "other.sqlite", config) == tmp_path / "other.sqlite"
    assert resolve_target(None, config) == tmp_path / "lab.sqlite"
    assert resolve_target(None, Config()) is None
    found = tmp_path / ".mixxx" / "mixxxdb.sqlite"
    found.parent.mkdir()
    found.write_bytes(b"")
    assert resolve_target(None, None) == found
    with pytest.raises(ValueError, match="nope"):
        resolve_target(None, Config(default_target="nope"))
