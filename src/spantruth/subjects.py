"""Subjects: one directory per library, each with its own environment.

The built-in subjects are the directories in `subjects/`. A subject can also live anywhere, for
example in the repository of the library it tests, and be named by its path.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import paths, scenarios

SUBJECTS = paths.data("subjects")
# The Node driver speaks the same protocol as `spantruth.driver`. See docs/driver-protocol.md.
NODE_DRIVER = paths.data("drivers") / "node"
# The providers that drivers/node/calls.mjs can call. Another provider has no Node client yet.
NODE_PROVIDERS = ("openai", "anthropic")
# The ways into the SDK that it can take. The others are calls of the Python SDKs.
NODE_ENTRYPOINTS = ("create", "with_streaming_response")
DRIVERS = ("python", "node")
# Part of the environment cache key. Raise it when the content of an environment changes, so no
# environment built the old way is reused. 2: the driver comes from PYTHONPATH, not an install.
LAYOUT = 2


REQUIRED = ("title", "homepage", "providers")


class SubjectError(ValueError):
    """A subject that cannot be loaded, or a `--with` value that cannot be resolved."""


@dataclass(frozen=True)
class Subject:
    name: str
    title: str
    homepage: str
    providers: tuple[str, ...]
    packages: tuple[str, ...]
    directory: Path
    track: tuple[str, ...] = ()
    kind: str = "library"
    env: dict[str, str] = field(default_factory=dict)
    notes: str = ""
    # The packages that tell `spantruth doctor` a project uses this library. Default: `track`.
    detect: tuple[str, ...] = ()
    # A package from this list has to be there too, for a library with other uses. Default: none.
    detect_with: tuple[str, ...] = ()
    # How the subject was named: a built-in name, or the path that was given.
    ref: str = ""
    # The library's documented switch for recording prompt and completion text. See `_content`.
    content: dict = field(default_factory=dict)
    # A pinned link to where the library documents its token usage metrics. Only a subject with one
    # has its metrics graded. Empty: the library never claimed token metrics.
    metrics_docs: str = ""

    # A framework subject brings an `app.py` that makes each call through the framework, and lists
    # the scenarios it can express. Every other scenario is not run, so it has no cell.
    app: bool = False
    scenarios: tuple[str, ...] = ()
    # "python": instrument.py in a uv environment. "node": instrument.mjs in an npm environment.
    driver: str = "python"

    def content_env(self, mode: str) -> dict[str, str] | None:
        """The variables that set the content switch to `mode`, or None when it cannot be set."""
        if mode not in self.content:
            return None
        return dict(self.content[mode]) | {"SPANTRUTH_CONTENT": mode}

    def supports(self, scenario_id: str) -> bool:
        """True when this subject runs the scenario: its provider, and its list if it has one.

        A subject without a list runs the scenarios that its driver can call.
        """
        sc = scenarios.get(scenario_id)
        if sc.provider not in self.providers:
            return False
        if self.app:
            return scenario_id in self.scenarios
        return self.driver != "node" or sc.entrypoint in NODE_ENTRYPOINTS


def base() -> dict:
    return tomllib.loads((SUBJECTS / "_base.toml").read_text())


def _content(config: Path, data: dict) -> dict:
    """The `[content]` table: the library's own switch for recording prompt and completion text.

        [content]
        switch = "TRACELOOP_TRACE_CONTENT"   # the documented name, shown in each finding
        docs = "https://..."                 # a pinned link to the sentence that documents it
        default = "on"                       # what the library does when the switch is not set
        off = { TRACELOOP_TRACE_CONTENT = "false" }
        on = { TRACELOOP_TRACE_CONTENT = "true" }

    `off` and `on` hold the variables that set the switch that way. A library without a way to
    turn content off leaves out `off`. A switch that is an argument in code, not a variable, has an
    empty table: instrument.py then reads SPANTRUTH_CONTENT, which the runner sets to the mode.
    """
    table = data.get("content")
    if table is None:
        return {}
    if not isinstance(table, dict) or not {"switch", "docs", "default"} <= table.keys():
        raise SubjectError(f"{config}: [content] needs switch, docs and default")
    if not str(table["docs"]).startswith("https://"):
        raise SubjectError(f"{config}: [content] docs must be an https address")
    if table["default"] not in ("on", "off"):
        raise SubjectError(f'{config}: [content] default must be "on" or "off"')
    for mode in ("off", "on"):
        env = table.get(mode, {})
        if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
            raise SubjectError(f"{config}: [content] {mode} must be a table of strings")
    return table


def _metrics(config: Path, data: dict) -> str:
    """The `[metrics]` table: `docs`, a pinned link to where the library documents token metrics."""
    table = data.get("metrics")
    if table is None:
        return ""
    if not isinstance(table, dict) or not str(table.get("docs", "")).startswith("https://"):
        raise SubjectError(f"{config}: [metrics] needs docs, an https address")
    return table["docs"]


def is_path(ref: str) -> bool:
    """A reference with a slash, or `.` or `..`, is a directory. Anything else is a name."""
    return "/" in ref or ref in (".", "..")


def load(ref: str) -> Subject:
    """A built-in subject by name, or the subject in a directory, named after the directory."""
    directory = Path(ref).expanduser().resolve() if is_path(ref) else SUBJECTS / ref
    config = directory / "subject.toml"
    if not config.is_file():
        hint = "" if is_path(ref) else "; run `spantruth list` for the built-in subjects"
        raise SubjectError(f"no subject {ref!r}: {config} does not exist{hint}")
    try:
        data = tomllib.loads(config.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise SubjectError(f"{config}: {exc}") from None
    missing = [key for key in REQUIRED if key not in data]
    if missing:
        raise SubjectError(f"{config}: missing {', '.join(missing)}")
    known = {sc.provider for sc in scenarios.SCENARIOS.values()}
    unknown = sorted(set(data["providers"]) - known)
    if unknown:
        raise SubjectError(
            f"{config}: unknown provider {', '.join(unknown)}; known: {', '.join(sorted(known))}"
        )
    driver = data.get("driver", "python")
    if driver not in DRIVERS:
        raise SubjectError(f'{config}: unknown driver "{driver}"; known: {", ".join(DRIVERS)}')
    if driver == "node":
        _check_node(config, data)
    elif not (directory / "instrument.py").is_file():
        raise SubjectError(f"{directory}: no instrument.py")
    if not str(data["homepage"]).startswith(("https://", "http://")):
        raise SubjectError(f"{config}: homepage must be an http or https address")
    app = (directory / ("app.mjs" if driver == "node" else "app.py")).is_file()
    supported = _supported(config, data, app)
    kind = data.get("kind", "library")
    if kind == "control" and directory.parent != SUBJECTS:
        raise SubjectError(f'{config}: kind = "control" is reserved for the built-in controls')
    return Subject(
        name=directory.name,
        directory=directory,
        title=data["title"],
        homepage=data["homepage"],
        providers=tuple(data["providers"]),
        packages=tuple(data.get("packages", ())),
        track=tuple(data.get("track", ())),
        kind=kind,
        env=dict(data.get("env", {})),
        notes=data.get("notes", ""),
        # doctor reads Python manifests, so a Node subject is detected only where it says so.
        detect=tuple(data.get("detect", data.get("track", ()) if driver == "python" else ())),
        detect_with=tuple(data.get("detect_with", ())),
        ref=ref if is_path(ref) else directory.name,
        content=_content(config, data),
        metrics_docs=_metrics(config, data),
        app=app,
        scenarios=supported,
        driver=driver,
    )


def _check_node(config: Path, data: dict) -> None:
    """A Node subject pins every package in its own lock, the driver's packages included.

    One `npm ci` then builds the whole environment, and the lock names every version a cell ran
    with. Node resolves an `import` from the importing file upward and has no search path for ES
    modules, so a second tree for the driver could not be layered under the subject's.
    """
    directory = config.parent
    if not any((directory / f).is_file() for f in ("instrument.mjs", "app.mjs")):
        raise SubjectError(f"{directory}: no instrument.mjs or app.mjs")
    for name in ("package.json", "package-lock.json"):
        if not (directory / name).is_file():
            raise SubjectError(f"{directory}: no {name}; a Node subject pins its packages in it")
    if "packages" in data:
        raise SubjectError(f"{config}: a Node subject pins its packages in package.json")
    off = sorted(set(data["providers"]) - set(NODE_PROVIDERS))
    if off:
        raise SubjectError(
            f"{config}: provider {', '.join(off)}: the Node driver runs {', '.join(NODE_PROVIDERS)}"
        )
    try:
        deps = json.loads((directory / "package.json").read_text()).get("dependencies", {})
    except ValueError as exc:
        raise SubjectError(f"{directory / 'package.json'}: {exc}") from None
    missing = sorted(set(_node_driver_packages()) - set(deps))
    if missing:
        raise SubjectError(
            f"{directory / 'package.json'} needs the driver's packages too: {', '.join(missing)}. "
            f"Copy their versions from {NODE_DRIVER / 'package-lock.json'}"
        )


def _node_driver_packages() -> dict[str, str]:
    return json.loads((NODE_DRIVER / "package.json").read_text())["dependencies"]


def _supported(config: Path, data: dict, app: bool) -> tuple[str, ...]:
    """The scenarios a subject with an `app.py` supports. Only such a subject may list them.

    A library that instruments the SDK meets every call pattern the SDK has, so it may not leave a
    scenario out: that would hide a red cell. A framework decides which calls it can make.
    """
    listed = data.get("scenarios")
    if listed is None:
        if app:
            raise SubjectError(f"{config}: a subject with an app.py must list its scenarios")
        return ()
    if not app:
        raise SubjectError(f"{config}: scenarios is only for a subject with an app.py")
    if not isinstance(listed, list) or not listed or not all(isinstance(i, str) for i in listed):
        raise SubjectError(f"{config}: scenarios must be a non-empty list of scenario IDs")
    unknown = [sid for sid in listed if sid not in scenarios.SCENARIOS]
    if unknown:
        raise SubjectError(f"{config}: unknown scenario {', '.join(unknown)}")
    off = [sid for sid in listed if scenarios.get(sid).provider not in data["providers"]]
    if off:
        raise SubjectError(f"{config}: scenario {', '.join(off)} is for a provider not listed")
    # A scenario with several calls needs an app that records each call with seen.add() and sends
    # the message history as calls.py does. No app does that yet. `calls` is absent before it lands.
    several = [sid for sid in listed if getattr(scenarios.get(sid), "calls", ())]
    if several:
        raise SubjectError(
            f"{config}: scenario {', '.join(several)} makes several calls, "
            "which an app.py cannot run yet"
        )
    return tuple(listed)


def all_names() -> list[str]:
    return sorted(p.parent.name for p in SUBJECTS.glob("*/subject.toml"))


def resolve_override(spec: str) -> str:
    """A `--with` value as a requirement. A local checkout becomes `<name> @ file:///abs/path`.

    A value is a checkout when it is a directory and has a slash or starts with a dot, the rule
    pip uses, so a bare package name never turns into a path by accident.
    """
    path = Path(spec).expanduser()
    if not (("/" in spec or spec.startswith(".")) and path.is_dir()):
        return spec
    pyproject = path / "pyproject.toml"
    try:
        meta = tomllib.loads(pyproject.read_text()) if pyproject.is_file() else {}
    except tomllib.TOMLDecodeError as exc:
        raise SubjectError(f"--with {spec}: {pyproject}: {exc}") from None
    name = meta.get("project", {}).get("name") or meta.get("tool", {}).get("poetry", {}).get("name")
    if not name:
        raise SubjectError(
            f"--with {spec}: {pyproject} names no package ([project].name or [tool.poetry].name)"
        )
    return f"{name} @ {path.resolve().as_uri()}"


def package_name(spec: str) -> str:
    """The normalized distribution name a requirement installs: `Foo_Bar @ git+...` is foo-bar."""
    name = re.split(r"[\s<>=!~@\[;]", spec.strip(), maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", name).lower()


def requirements(subject: Subject, latest: bool, overrides: tuple[str, ...] = ()) -> list[str]:
    """Pinned requirements, or with the tracked packages unpinned for `--latest`.

    A subject package replaces the base package of the same name, for a library that cannot run
    the base SDK versions. `--latest` unpins the subject's `track` list and the base `track` list
    (the SDKs), except an SDK the subject pins itself: the library declared it cannot run newer
    versions, so the latest run keeps that pin as the pinned run does. An override replaces the
    requirement for the same package, for example with a pull request's head:
    `pkg @ git+https://github.com/org/repo@refs/pull/1/head#subdirectory=pkg`.
    """
    if subject.driver == "node":
        # A Node subject installs no Python package. Its versions are in its package-lock.json.
        return []
    common = base()
    own = {package_name(p) for p in subject.packages}
    reqs = [r for r in common["packages"] if package_name(r) not in own] + list(subject.packages)
    if latest:
        sdks = {package_name(t) for t in common.get("track", ())} - own
        track = sdks | {package_name(t) for t in subject.track}
        reqs = [package_name(r) if package_name(r) in track else r for r in reqs]
    by_name = {package_name(o): o for o in overrides}
    return [by_name.get(package_name(r), r) for r in reqs]


def check_overrides(selected: list[Subject], overrides: tuple[str, ...]) -> None:
    """Refuse `--with` for a Node subject: its lock file decides every version."""
    for subject in selected:
        if overrides and subject.driver == "node":
            raise SubjectError(
                f"--with does not work for {subject.name}, a Node subject: its versions are in "
                f"{subject.directory / 'package-lock.json'}. Edit the lock, or run with --latest"
            )


def _uv(args: list[str], cache: Path, **kwargs) -> subprocess.CompletedProcess:
    """Run uv without the caller's configuration files, from a directory inside the cache.

    A maintainer's `uv.toml` or `[tool.uv]` (another index, constraints) must not change what a
    subject environment contains.
    """
    return subprocess.run(["uv", *args, "--no-config"], cwd=cache, check=True, text=True, **kwargs)


def _build(venv: Path, python: str, reqs: list[str], cache: Path) -> None:
    _uv(["venv", "--quiet", "--clear", "--python", python, str(venv)], cache)
    _uv(["pip", "install", "--quiet", "--python", str(venv / "bin" / "python"), *reqs], cache)


def environment(
    subject: Subject, cache: Path, latest: bool = False, overrides: tuple[str, ...] = ()
) -> tuple[Path, dict[str, str]]:
    """Build (or reuse) the subject's virtual environment. Return its python and versions.

    For a Node subject, return the directory that holds its `node_modules` instead.
    """
    if subject.driver == "node":
        check_overrides([subject], overrides)
        return node_environment(subject, cache, latest)
    reqs = requirements(subject, latest, overrides)
    # A git ref such as a pull request head moves, and a checkout changes. A version does not.
    moving = any(" @ " in spec for spec in overrides)
    python = base()["python"]
    key = hashlib.sha256(json.dumps([LAYOUT, python, reqs, latest]).encode()).hexdigest()[:12]
    cache.mkdir(parents=True, exist_ok=True)
    venv = cache / f"{subject.name}-{key}"
    py = venv / "bin" / "python"
    ready = venv / ".ready"
    if not ready.exists() or latest or moving:
        try:
            _build(venv, python, reqs, cache)
        except subprocess.CalledProcessError:
            # Once more: a maintainer's CI must not fail on one PyPI hiccup.
            _build(venv, python, reqs, cache)
        ready.write_text("\n".join(reqs))
    freeze = _uv(["pip", "freeze", "--python", str(py)], cache, capture_output=True).stdout
    versions = {}
    for line in freeze.splitlines():
        # `name==1.2.3`, or `name @ git+https://...@<sha>` for an override from a git ref.
        sep = "==" if "==" in line else " @ " if " @ " in line else None
        if sep:
            name, version = line.split(sep, 1)
            versions[name] = version
    return py, versions


def _npm(args: list[str], cwd: Path) -> None:
    """Run npm without install scripts: no package needs one to be imported."""
    if shutil.which("npm") is None or shutil.which("node") is None:
        raise SubjectError("a Node subject needs node and npm on PATH: https://nodejs.org")
    subprocess.run(
        ["npm", *args, "--no-audit", "--no-fund", "--ignore-scripts", "--loglevel=error"],
        cwd=cwd,
        check=True,
        text=True,
    )


def _build_node(env: Path, subject: Subject, latest: bool) -> None:
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(subject.directory / name, env / name)
    _npm(["ci"], env)
    if latest and subject.track:
        _npm(["install", "--no-save", *(f"{name}@latest" for name in subject.track)], env)


def node_environment(subject: Subject, cache: Path, latest: bool) -> tuple[Path, dict[str, str]]:
    """`npm ci` the subject's lock into the cache, keyed by the lock. Return it and the versions.

    `--latest` installs each `track` package at its latest release on top, on every run, as the
    Python side rebuilds. The versions are the installed ones, read from each package.json.
    """
    manifest = (subject.directory / "package.json").read_bytes()
    lock = (subject.directory / "package-lock.json").read_bytes()
    key = hashlib.sha256(json.dumps([LAYOUT, "node", latest]).encode() + manifest + lock)
    env = cache / f"{subject.name}-node-{key.hexdigest()[:12]}"
    env.mkdir(parents=True, exist_ok=True)
    ready = env / ".ready"
    if not ready.exists() or latest:
        try:
            _build_node(env, subject, latest)
        except subprocess.CalledProcessError:
            # Once more: a maintainer's CI must not fail on one registry hiccup.
            _build_node(env, subject, latest)
        ready.write_bytes(lock)
    versions = {
        name: json.loads((env / "node_modules" / name / "package.json").read_text())["version"]
        for name in json.loads(manifest)["dependencies"]
    }
    return env, versions
