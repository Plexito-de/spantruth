"""Run subjects against scenarios and write one results document."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import __version__, checks, paths, scenarios, subjects
from .conventions import SEMCONV_GENAI_COMMIT
from .mockserver import MockServer
from .receiver import Receiver

CELL_TIMEOUT = 60
SCHEMA = 1
# A subject that tries to reach the internet through an HTTP client that honors the proxy
# variables fails fast. 127.0.0.1 stays reachable.
OFFLINE = {
    "HTTP_PROXY": "http://127.0.0.1:9",
    "HTTPS_PROXY": "http://127.0.0.1:9",
    "NO_PROXY": "127.0.0.1,localhost",
    "no_proxy": "127.0.0.1,localhost",
}


def driver_path(directory: Path) -> Path:
    """Make a directory that holds only the running spantruth package, for PYTHONPATH.

    A subject environment then runs the driver of this spantruth, from a clone or from a wheel,
    and imports nothing else from the host environment.
    """
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "spantruth").symlink_to(paths.PACKAGE, target_is_directory=True)
    return directory


def _env(
    subject: subjects.Subject, otlp: str, shim: Path, content: dict[str, str] | None = None
) -> dict[str, str]:
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TMPDIR")}
    # Node's fetch ignores the proxy variables unless this is set (Node 22.21 and later).
    node = {"NODE_USE_ENV_PROXY": "1"} if subject.driver == "node" else {}
    return (
        keep
        | OFFLINE
        | node
        | {
            "OTEL_EXPORTER_OTLP_ENDPOINT": otlp,
            "OTEL_EXPORTER_OTLP_PROTOCOL": "http/protobuf",
            "OTEL_SERVICE_NAME": "spantruth",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(shim),
        }
        | subjects.base().get("env", {})
        | subject.env
        | (content or {})
    )


def launcher(subject: subjects.Subject, env: Path, tmp: Path) -> tuple[list[str], Path]:
    """The command that starts the subject's driver, and the subject directory to give it.

    `env` is the subject's environment: a python for a Python subject, the directory with
    `node_modules` for a Node subject. Node resolves a bare `import` upward from the importing
    file, so the driver and the subject's files are copied next to a link to that `node_modules`.
    """
    if subject.driver != "node":
        return [str(env), "-P", "-m", "spantruth.driver"], subject.directory
    work = tmp / "node"
    work.mkdir(parents=True, exist_ok=True)
    (work / "node_modules").symlink_to(env / "node_modules", target_is_directory=True)
    skip = shutil.ignore_patterns("node_modules", "package*.json")
    shutil.copytree(subjects.NODE_DRIVER, work / "driver", ignore=skip)
    shutil.copytree(subject.directory, work / "subject", ignore=skip)
    return ["node", str(work / "driver" / "driver.mjs")], work / "subject"


def _driver(
    py: Path | list[str], args: list[str], env: dict[str, str], cwd: Path
) -> subprocess.CompletedProcess:
    """Run the driver: `py` is a python, or the whole command from `launcher`."""
    command = py if isinstance(py, list) else [str(py), "-P", "-m", "spantruth.driver"]
    # -P and a scratch working directory: nothing in the caller's directory can shadow a module.
    return subprocess.run(
        [*command, *args],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=CELL_TIMEOUT,
    )


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def run_subject(
    subject: subjects.Subject,
    ids: list[str],
    mock: MockServer,
    cache: Path,
    latest: bool,
    shim: Path,
    overrides: tuple[str, ...] = (),
) -> dict[str, Any]:
    ids = [i for i in ids if subject.supports(i)]
    out: dict[str, Any] = {
        "title": subject.title,
        "homepage": subject.homepage,
        "kind": subject.kind,
        "notes": subject.notes,
        "ref": subject.ref,
        "cells": {},
    }
    if subject.content:
        out["content"] = {k: subject.content[k] for k in ("switch", "docs", "default")}
    if subject.metrics_docs:
        out["metrics"] = {"docs": subject.metrics_docs}
    if not ids:
        return out
    try:
        # --with names Python packages. A Node subject's lock decides its versions.
        own = () if subject.driver == "node" else overrides
        env, versions = subjects.environment(subject, cache, latest, own)
    except (subprocess.CalledProcessError, subjects.SubjectError) as exc:
        out["error"] = f"environment build failed: {exc}"
        return out
    named = {subjects.package_name(r) for r in subjects.requirements(subject, False)}
    out["versions"] = {
        # A Node environment reports only the subject's own dependencies already.
        k: v
        for k, v in versions.items()
        if subject.driver == "node" or subjects.package_name(k) in named
    }
    # A tag in the URL keeps this run's requests apart from those of runs in parallel.
    tag = uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        base_file = Path(tmp) / "baseline.json"
        py, directory = launcher(subject, env, Path(tmp))
        try:
            proc = _driver(
                py,
                baseline_args(subject, ids, f"{mock.url}/t/{tag}", base_file, directory),
                _env(subject, "http://127.0.0.1:9", shim),
                Path(tmp),
            )
            if proc.returncode != 0:
                out["error"] = f"baseline failed: {proc.stderr[-2000:]}"
        except subprocess.TimeoutExpired:
            out["error"] = "baseline timed out"
        baselines = _read(base_file) or {}
        sent = {sid: mock.take(tag, scenarios.get(sid).key) for sid in ids}
        for sid in ids:
            out["cells"][sid] = _cell(
                subject, sid, py, directory, mock, Path(tmp), shim, baselines.get(sid), sent[sid]
            )
    _downgrade_unsupported_streams(out["cells"])
    return out


def baseline_args(
    subject: subjects.Subject, ids: list[str], mock: str, out: Path, directory: Path | None = None
) -> list[str]:
    """The driver's baseline command. Only a subject with an app names its directory.

    `directory` is where the driver finds the subject's files, when `launcher` copied them.
    """
    args = ["baseline", *ids, "--mock", mock, "--out", str(out)]
    return [*args, "--subject", str(directory or subject.directory)] if subject.app else args


def _cell(
    subject,
    sid,
    py,
    directory: Path,
    mock,
    tmp: Path,
    shim: Path,
    base: dict | None,
    base_sent: list[tuple[str, bytes]],
) -> dict[str, Any]:
    sc = scenarios.get(sid)
    tag = uuid.uuid4().hex
    obs_file = tmp / f"{sc.key}.json"
    stderr = ""
    # A content scenario sets the library's own switch. Without one, the scenario runs as is.
    content = subject.content_env(sc.content) if sc.content else None
    with Receiver() as rx:
        try:
            proc = _driver(
                py,
                [
                    "instrumented",
                    sid,
                    "--mock",
                    f"{mock.url}/t/{tag}",
                    "--otlp",
                    rx.url,
                    "--subject",
                    str(directory),
                    "--out",
                    str(obs_file),
                ],
                _env(subject, rx.url, shim, content),
                tmp,
            )
            stderr = proc.stderr[-2000:]
        except subprocess.TimeoutExpired:
            stderr = "the cell timed out"
        spans, logs, metrics = list(rx.spans), list(rx.logs), list(rx.metrics)
    obs = _read(obs_file)
    switch = subject.content.get("switch") if content is not None else None
    t = scenarios.truth(sc)
    documented = subject.metrics_docs or None
    requests = (base_sent, mock.take(tag, sc.key))
    result = checks.grade(
        sc,
        t,
        base,
        obs,
        spans,
        logs,
        switch,
        metrics=metrics,
        metrics_docs=documented,
        requests=requests,
    )
    return {
        "verdict": checks.cell_verdict(result),
        "checks": [c.as_dict() for c in result],
        "spans": [
            {"name": s.name, "scope": s.scope, "status": s.status, "attributes": s.attributes}
            for s in spans
        ],
        **({"logs": [asdict(rec) for rec in logs]} if logs else {}),
        **({"metrics": [asdict(p) for p in metrics]} if metrics else {}),
        "stderr": stderr if (obs is None or "instrument_error" in (obs or {})) else "",
    }


def _downgrade_unsupported_streams(cells: dict[str, dict]) -> None:
    """A library that records no span for a full stream does not support streaming.

    Its silence on an early exit is then the same gap, not a span lost by the exit, so the
    early-exit cell is `missing`, not `lost`.
    """
    for sid, cell in cells.items():
        stream = cells.get(scenarios.depends_on(sid) or "")
        if stream and any(
            c["id"] == "span.recorded" and c["verdict"] == "missing" for c in stream["checks"]
        ):
            for c in cell["checks"]:
                if c["verdict"] == "lost":
                    c["verdict"], c["detail"] = "missing", "streaming is not instrumented"
            cell["verdict"] = max((c["verdict"] for c in cell["checks"]), key=checks.SEVERITY.index)


def incomplete(doc: dict[str, Any]) -> list[str]:
    """What the harness could not run: an environment, a baseline, or a cell with no observation.

    A setup that raised (`subject.instrument`) is not in the list. It is a verdict on the subject.
    """
    gaps = []
    for name, result in doc["subjects"].items():
        if result.get("error"):
            gaps.append(f"{name}: {result['error'][:300]}")
        for sid, cell in result["cells"].items():
            if any(c["id"] == "harness" for c in cell["checks"]):
                gaps.append(f"{name} {sid}: no observation was written")
    return gaps


def run(
    selected: list[subjects.Subject],
    ids: list[str],
    cache: Path,
    latest: bool = False,
    jobs: int = 4,
    overrides: tuple[str, ...] = (),
) -> dict[str, Any]:
    cache.mkdir(parents=True, exist_ok=True)
    doc: dict[str, Any] = {
        # The version of this document's shape. Raise it when a field changes meaning or goes away.
        "schema": SCHEMA,
        "spantruth": __version__,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "mode": "latest" if latest else "pinned",
        "python": subjects.base()["python"],
        "semconv_genai": SEMCONV_GENAI_COMMIT,
        "scenarios": {
            sid: {
                "title": s.title,
                "catches": s.catches,
                "provider": s.provider,
                "truth": asdict(scenarios.truth(s)),
            }
            for sid, s in scenarios.SCENARIOS.items()
            if sid in ids
        },
        "subjects": {},
    }
    if overrides:
        doc["overrides"] = list(overrides)
    with (
        tempfile.TemporaryDirectory() as tmp,
        MockServer() as mock,
        ThreadPoolExecutor(max_workers=jobs) as pool,
    ):
        shim = driver_path(Path(tmp))
        futures = {
            s.name: pool.submit(run_subject, s, ids, mock, cache, latest, shim, overrides)
            for s in selected
        }
        doc["subjects"] = {n: f.result() for n, f in futures.items()}
    return doc
