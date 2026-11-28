"""Run analyzers over audio files and record their results as catalog facts."""

import dataclasses
import os
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from forro_beats.analyzers import cache, registry
from forro_beats.analyzers.base import AnalysisError, Context
from forro_beats.audiohash import audio_digest
from forro_beats.catalog.fields import FactError
from forro_beats.catalog.store import Catalog, now, track_key
from forro_beats.mixxx.offsets import decoder_lag
from forro_beats.tags import file_ids


def source(analyzer) -> str:
    return f"{analyzer.name}:{analyzer.version}"


def file_context(path: Path) -> Context:
    """The file's catalog key (Spotify ID, else ISRC, else audio digest), digest, decoder lag and
    format; raises OSError when the file cannot be read."""
    import soundfile as sf

    digest = audio_digest(path)
    spotify, isrc = file_ids(path)
    lag, lag_source = decoder_lag(path)
    try:
        info = sf.info(str(path))
        sample_rate, duration = int(info.samplerate), float(info.frames) / info.samplerate
    except Exception:
        sample_rate, duration = None, None
    return Context(digest, track_key(spotify, isrc, digest), spotify, isrc, lag, lag_source, sample_rate, duration)


@dataclass
class Outcome:
    """One analyzer's result for one audio content."""
    status: str                  # 'analyzed', 'cached' or 'failed'
    facts: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    error: str = ""


def analyze_one(analyzer, path: Path, ctx: Context, force: bool, cache_root: Path) -> Outcome:
    version = analyzer.version
    where = cache.path_for(cache_root, analyzer.name, version, ctx.digest)
    if not force and (hit := cache.read(where, analyzer.name, version, ctx.digest)) is not None:
        return Outcome("cached", *hit)
    own = dataclasses.replace(ctx, notes=[])
    try:
        facts = analyzer.analyze(path, own)
    except (AnalysisError, OSError) as e:
        return Outcome("failed", error=str(e))
    extra = set(facts) - set(analyzer.fields)
    if extra:
        return Outcome("failed", error=f"{analyzer.name} returned undeclared fields {', '.join(sorted(extra))}")
    cache.write(where, analyzer.name, version, ctx.digest, facts, own.notes)
    return Outcome("analyzed", facts, own.notes)


def analyze_all(analyzers, path: Path, ctx: Context, force: bool, cache_root: Path) -> list[Outcome]:
    return [analyze_one(a, path, ctx, force, cache_root) for a in analyzers]


_worker: dict = {}


def _init_worker(specs: list[tuple[str, dict]], force: bool, cache_root: Path, jobs: int) -> None:
    # Share the cores between workers; numeric libraries read these when first imported.
    threads = str(max(1, (os.cpu_count() or 1) // jobs))
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ.setdefault(name, threads)
    _worker.update(analyzers=[registry.load(name, settings) for name, settings in specs], force=force,
                   cache_root=cache_root)


def _work(path: Path, ctx: Context) -> list[Outcome]:
    return analyze_all(_worker["analyzers"], path, ctx, _worker["force"], _worker["cache_root"])


@dataclass
class Report:
    files: int = 0
    unreadable: int = 0
    status: dict = field(default_factory=dict)    # (analyzer, status) -> count of files
    facts: dict = field(default_factory=dict)     # 'added'/'updated'/'same' -> count
    notes: dict = field(default_factory=dict)     # (analyzer, note) -> count of files
    errors: list = field(default_factory=list)    # (path, analyzer, message)


def _count(d: dict, key, n: int = 1) -> None:
    d[key] = d.get(key, 0) + n


def run(catalog: Catalog, paths: Iterable[Path], analyzers, specs: list[tuple[str, dict]], force: bool = False,
        jobs: int = 1, cache_root: Path | None = None, progress: Callable | None = None) -> Report:
    """Analyse each audio content once (files with the same digest share the result), then store the
    facts of every file's key with source <name>:<version>. specs (name, settings) rebuild the
    analyzers in worker processes when jobs > 1."""
    cache_root = Path(cache_root) if cache_root is not None else cache.default_dir()
    report = Report()
    by_digest: dict[str, list[tuple[Path, Context]]] = {}
    for path in paths:
        report.files += 1
        path = Path(path)
        try:
            ctx = file_context(path)
        except OSError as e:
            report.unreadable += 1
            report.errors.append((path, "", str(e)))
            continue
        by_digest.setdefault(ctx.digest, []).append((path, ctx))

    stamp = now()
    done = 0

    def record(group: list[tuple[Path, Context]], outcomes: list[Outcome]) -> None:
        nonlocal done
        for analyzer, outcome in zip(analyzers, outcomes):
            _count(report.status, (analyzer.name, outcome.status), len(group))
            for note in outcome.notes:
                _count(report.notes, (analyzer.name, note), len(group))
            if outcome.status == "failed":
                report.errors += [(p, analyzer.name, outcome.error) for p, _ in group]
                continue
            for path, ctx in {c.key: (p, c) for p, c in group}.values():
                catalog.add_track(ctx.key, ctx.spotify_id, ctx.isrc)
                for name, (value, kind) in outcome.facts.items():
                    try:
                        _count(report.facts, catalog.add_fact(ctx.key, name, value, kind, source(analyzer),
                                                              analyzer.version, stamp))
                    except FactError as e:
                        report.errors.append((path, analyzer.name, str(e)))
        catalog.commit()
        for path, ctx in group:
            done += 1
            if progress:
                progress(done, report.files - report.unreadable, path, ctx, outcomes)

    groups = list(by_digest.values())
    if jobs <= 1:
        for group in groups:
            path, ctx = group[0]
            record(group, analyze_all(analyzers, path, ctx, force, cache_root))
    else:
        with ProcessPoolExecutor(max_workers=jobs, initializer=_init_worker,
                                 initargs=(specs, force, cache_root, jobs)) as pool:
            futures = [pool.submit(_work, *group[0]) for group in groups]
            for group, future in zip(groups, futures):
                record(group, future.result())
    return report
