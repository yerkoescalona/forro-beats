"""Analyzer results on disk: one JSON per (analyzer name, version, audio digest)."""

import hashlib
import json
import os
from pathlib import Path

from forro_beats.inference import app_dir


def default_dir() -> Path:
    return app_dir() / "analyses"


def path_for(root: Path, name: str, version: str, digest: str) -> Path:
    h = hashlib.sha1(f"{name}\n{version}\n{digest}".encode("utf-8")).hexdigest()[:20]
    return Path(root) / name / f"{h}.json"


def read(path: Path, name: str, version: str, digest: str) -> tuple[dict, list[str]] | None:
    """(facts {field: (value, kind)}, notes) when the file holds this result, else None."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        if (record["analyzer"], record["version"], record["digest"]) != (name, version, digest):
            return None
        facts = {f: (v["value"], v["kind"]) for f, v in record["facts"].items()}
        return facts, list(record.get("notes", []))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def write(path: Path, name: str, version: str, digest: str, facts: dict, notes: list[str]) -> None:
    record = {"analyzer": name, "version": version, "digest": digest, "notes": notes,
              "facts": {f: {"value": v, "kind": k} for f, (v, k) in facts.items()}}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.part")
    partial.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    os.replace(partial, path)
