"""`spantruth doctor`: what do the versions in this project get wrong?

It reads the project's versions, runs the built-in subjects it recognizes at those versions, and
explains the findings by bug class. It grades library versions against the fake provider. It never
imports or runs the project's own code, and it never reads anything but the dependency files.
"""

from __future__ import annotations

import difflib
import fnmatch
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import bugclasses, report, runner, scenarios, subjects

SELF_TRACING = "ANTHROPIC_OPEN_TELEMETRY"
EXPORTER = "opentelemetry-exporter-otlp-proto-http"
GUIDE = "https://github.com/Plexito-de/spantruth/blob/main/docs/test-your-wrapper.md"
UNCOVERED = Path(__file__).with_name("uncovered.toml")
UV_INSTALL = "https://docs.astral.sh/uv/getting-started/installation/"


class DoctorError(ValueError):
    """Nothing to check, or a dependency file that cannot be read. Never a clean result."""


class CannotRun(RuntimeError):
    """A tool that doctor needs is missing, so nothing was graded (exit 3)."""


@dataclass(frozen=True)
class Found:
    source: str  # The file or directory the versions come from.
    versions: dict[str, str | None]  # Normalized name to version. None: the file pins none.


def _toml_lock(path: Path) -> dict[str, str | None]:
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise DoctorError(f"cannot read {_line(path)}: {_line(exc)}") from None
    return {
        subjects.package_name(p["name"]): p.get("version")
        for p in data.get("package", ())
        if "name" in p
    }


def _pipfile_lock(path: Path) -> dict[str, str | None]:
    try:
        data = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise DoctorError(f"cannot read {_line(path)}: {_line(exc)}") from None
    out: dict[str, str | None] = {}
    for section in ("default", "develop"):
        for name, row in data.get(section, {}).items():
            version = row.get("version", "") if isinstance(row, dict) else ""
            out[subjects.package_name(name)] = version.removeprefix("==") or None
    return out


def _requirement(line: str) -> tuple[str, str | None] | None:
    """One requirement line as a name and its pinned version. None for anything else."""
    line = line.split(" #", 1)[0].split(";", 1)[0].strip()
    if not line or line.startswith(("#", "-")):
        return None
    pinned = re.fullmatch(r"([A-Za-z0-9._-]+)(?:\[[^\]]*\])?\s*==\s*([^\s,]+)", line)
    if pinned:
        return subjects.package_name(pinned[1]), pinned[2]
    return subjects.package_name(line), None


def _requirements(paths: list[Path]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for path in paths:
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError) as exc:
            raise DoctorError(f"cannot read {_line(path)}: {_line(exc)}") from None
        # A line ending in a backslash continues on the next, as `--generate-hashes` writes them,
        # and the `--hash` options after a pin are not part of it.
        text = re.sub(r"\\\r?\n", " ", text)
        for line in text.splitlines():
            line = re.sub(r"\s--hash[=\s]\S+", "", line)
            if parsed := _requirement(line):
                out.setdefault(*parsed)
    return out


def _venv(site_packages: list[Path]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for packages in site_packages:
        for info in packages.glob("*.dist-info"):
            meta = info / "METADATA"
            if not meta.is_file():
                continue
            headers = dict(
                line.split(": ", 1)
                for line in meta.read_text(errors="replace").split("\n\n", 1)[0].splitlines()
                if ": " in line
            )
            if "Name" in headers:
                out[subjects.package_name(headers["Name"])] = headers.get("Version")
    return out


def _pyproject(path: Path) -> dict[str, str | None]:
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise DoctorError(f"cannot read {_line(path)}: {_line(exc)}") from None
    parsed = map(_requirement, data.get("project", {}).get("dependencies", ()))
    return dict(p for p in parsed if p)


LOCKS = {
    "uv.lock": _toml_lock,
    "poetry.lock": _toml_lock,
    "pdm.lock": _toml_lock,
    "Pipfile.lock": _pipfile_lock,
}
# Directories whose lock files belong to something other than a subproject of this one.
NOT_SUBPROJECTS = {"node_modules", "site-packages", "__pypackages__"}


def _read_file(path: Path) -> Found:
    """The versions in one dependency file that the caller named.

    A requirements file is one by its name, or by a directory named `requirements`, so that a
    README or a notes file is never read as one.
    """
    name = _line(path.name)
    if path.name in LOCKS:
        return Found(name, LOCKS[path.name](path))
    if path.name == "pyproject.toml":
        return Found(name, _pyproject(path))
    if fnmatch.fnmatch(path.name, "requirements*.txt") or (
        path.suffix == ".txt" and path.parent.name == "requirements"
    ):
        return Found(name, _requirements([path]))
    raise DoctorError(
        f"cannot read versions from {name}: give a lock file, a requirements*.txt file, a "
        "pyproject.toml or a project directory"
    )


def subprojects(directory: Path, depth: int = 3) -> list[tuple[Path, str]]:
    """The directories below this one with a lock file, and its name. A monorepo has several.

    A hidden directory, a virtual environment or installed packages are not a subproject, and
    the search stops at the first lock file on each path.
    """
    out: list[tuple[Path, str]] = []
    try:
        children = sorted(p for p in directory.iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return out
    for child in children:
        if child.name.startswith(".") or child.name in NOT_SUBPROJECTS:
            continue
        if (child / "pyvenv.cfg").is_file():
            continue
        lock = next((n for n in LOCKS if (child / n).is_file()), None)
        if lock:
            out.append((child, lock))
        elif depth > 1:
            out += subprojects(child, depth - 1)
    return out


def _monorepo_error(directory: Path, found: list[tuple[Path, str]]) -> DoctorError:
    # A directory name is anybody's text: no control sequence of it reaches the terminal.
    lines = [
        f"  spantruth doctor {shlex.quote(_line(path))}  ({_line(lock)})" for path, lock in found
    ]
    some = "1 subproject has one" if len(found) == 1 else f"{len(found)} subprojects have one"
    return DoctorError(
        f"no lock file in {_line(directory.resolve())}, but {some}. "
        "Run doctor in each:\n" + "\n".join(lines)
    )


def _is_workspace_root(directory: Path) -> bool:
    """True when the root pyproject.toml grades nothing alone, so its subprojects are the answer.

    That is no pyproject.toml, a uv workspace, or one with no [project] table. A project with a
    [project] table is one project, even with lock files in its test fixtures, so it is read as
    before.
    """
    path = directory / "pyproject.toml"
    if not path.is_file():
        return True
    try:
        data = tomllib.loads(path.read_text())
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return False  # Read it as before, and say that it cannot be read.
    if "workspace" in data.get("tool", {}).get("uv", {}):
        return True
    return "project" not in data


def read_versions(directory: Path) -> Found:
    """The project's versions, from the most exact source it has: a lock file first.

    `directory` can also be one dependency file. A directory with no lock file, no requirements
    file and no .venv, whose subdirectories have lock files, is a monorepo: its pyproject.toml
    pins nothing, so doctor names the subprojects instead of grading nothing.
    """
    directory = Path(directory)
    if directory.is_file():
        return _read_file(directory)
    if not directory.is_dir():
        raise DoctorError(f"no such file or directory: {_line(directory)}")
    for name, reader in LOCKS.items():
        if (directory / name).is_file():
            return Found(name, reader(directory / name))
    wanted = sorted(directory.glob("requirements*.txt"))
    if wanted:
        return Found(
            _line(wanted[0].name) if len(wanted) == 1 else "requirements*.txt",
            _requirements(wanted),
        )
    packages = sorted(directory.glob(".venv/lib/python*/site-packages"))
    if packages:
        return Found(".venv", _venv(packages))
    if _is_workspace_root(directory) and (found := subprojects(directory)):
        raise _monorepo_error(directory, found)
    if (directory / "pyproject.toml").is_file():
        return Found("pyproject.toml", _pyproject(directory / "pyproject.toml"))
    raise DoctorError(
        f"no lock file, requirements file, .venv or pyproject.toml in {_line(directory.resolve())}"
    )


def _covers_anthropic(subject: subjects.Subject, versions: Mapping[str, str | None]) -> bool:
    if "anthropic" not in subject.providers:
        return False
    named = [
        subjects.package_name(p) for p in subject.detect if subjects.package_name(p) in versions
    ]
    return len(subject.detect) == 1 or any("anthropic" in p for p in named)


def match(versions: Mapping[str, str | None]) -> list[subjects.Subject]:
    """The built-in subjects this project uses. The SDK alone counts if the app has an OTel SDK."""
    every = [subjects.load(n) for n in subjects.all_names()]

    def uses(subject: subjects.Subject) -> bool:
        named = any(subjects.package_name(p) in versions for p in subject.detect)
        needed = not subject.detect_with or any(
            subjects.package_name(p) in versions for p in subject.detect_with
        )
        return subject.kind == "library" and named and needed

    found = [s for s in every if uses(s)]
    if (
        "anthropic" in versions
        and "opentelemetry-sdk" in versions
        and not any(_covers_anthropic(s, versions) for s in found)
    ):
        found.append(subjects.load("anthropic-sdk"))
    return found


def uncovered_table() -> dict[str, dict[str, str]]:
    """Package name to the title of the library and the issue where a user can ask for it."""
    return tomllib.loads(UNCOVERED.read_text())


def uncovered(versions: Mapping[str, str | None]) -> list[dict[str, Any]]:
    """The LLM libraries in this project that no subject covers yet, one row per library.

    A package that a library subject detects is covered, so a new subject needs no edit here.
    """
    covered = {
        subjects.package_name(p)
        for s in map(subjects.load, subjects.all_names())
        if s.kind == "library"
        for p in s.detect
    }
    rows: dict[str, dict[str, Any]] = {}
    for name, row in sorted(uncovered_table().items()):
        if name in versions and name not in covered:
            entry = rows.setdefault(
                row["issue"], {"title": row["title"], "packages": [], "issue": row["issue"]}
            )
            entry["packages"].append(name)
    return sorted(rows.values(), key=lambda r: r["title"])


def _uncovered_lines(versions: Mapping[str, str | None]) -> list[str]:
    rows = uncovered(versions)
    lines = [
        f"Not covered yet: {_line(r['title'])} ({', '.join(r['packages'])}). "
        f"Ask for it at {r['issue']}"
        for r in rows
    ]
    return [*lines, f"For a wrapper of your own, see {GUIDE}"] if lines else []


def overrides(
    selected: list[subjects.Subject], versions: Mapping[str, str | None]
) -> tuple[str, ...]:
    """A `--with` value per package that a selected subject installs and the project pins."""
    installed = {
        subjects.package_name(r) for s in selected for r in subjects.requirements(s, False)
    }
    pins = {n: versions[n] for n in installed if versions.get(n)}
    # The harness exports over OTLP, and that exporter requires the SDK of its own version. A
    # project can pin the SDK alone, or use the gRPC exporter, so the HTTP exporter follows the SDK.
    if "opentelemetry-sdk" in pins and EXPORTER in installed:
        pins.setdefault(EXPORTER, pins["opentelemetry-sdk"])
    return tuple(sorted(f"{name}=={version}" for name, version in pins.items()))


def as_the_app_runs(
    subject: subjects.Subject,
    versions: Mapping[str, str | None],
    environ: Mapping[str, str] = os.environ,
) -> subjects.Subject:
    """The subject with the SDK's own tracing as the app has it: on, unless the caller said off.

    The base file turns it off so that libraries are graded alone. An app does not. The project
    need not name `anthropic`, because a dependency can bring it. What counts is that Anthropic
    scenarios run.
    """
    if not any(scenarios.get(i).provider == "anthropic" for i in scenario_ids(versions)):
        return subject
    return replace(subject, env={**subject.env, SELF_TRACING: environ.get(SELF_TRACING, "true")})


# The SDK package that says a project calls a provider, when its name is not the provider's.
# Azure OpenAI is called through the OpenAI SDK.
PROVIDER_PACKAGES = {"gemini": ("google-genai",), "azure": ("openai",)}


def scenario_ids(versions: Mapping[str, str | None]) -> list[str]:
    """The scenarios of the providers the project uses, or all of them when it names neither."""
    every = list(scenarios.SCENARIOS)
    used = {
        sc.provider
        for sc in scenarios.SCENARIOS.values()
        if any(p in versions for p in PROVIDER_PACKAGES.get(sc.provider, (sc.provider,)))
    }
    return [i for i in every if scenarios.get(i).provider in used] if used else every


def _line(value: Any) -> str:
    """A library's value on one terminal line: no newline and no control sequence gets through."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", str(value)).strip()


def _short(value: Any) -> str:
    if value is None:
        return "nothing"
    return ", ".join(map(str, value)) if isinstance(value, (list, tuple)) else str(value)


def _example(f: dict[str, Any]) -> str:
    parts = []
    if f.get("expected") is not None or f.get("got") is not None:
        parts.append(f"expected {_short(f.get('expected'))}, reported {_short(f.get('got'))}")
    if f.get("detail"):
        parts.append(f["detail"])
    text = _line(": ".join(parts))
    return f"{f['scenario']}: {text[:160]}" if text else f["scenario"]


# The command that installs a requirement, per file that doctor reads the versions from.
INSTALL = {
    "uv.lock": "uv add",
    "poetry.lock": "poetry add",
    "pdm.lock": "pdm add",
    "Pipfile.lock": "pipenv install",
}


# doctor reads the pins from these files, so the fix is an edit of the file. An install alone
# would be undone by the next `pip install -r`, and the next doctor run would read the old pin.
EDIT = {
    "requirements*.txt": "your requirements files",
    "pyproject.toml": "pyproject.toml",
}


def _release(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version.split("+")[0])[:4])


def _needed(specs: list[str], installed: Mapping[str, str]) -> list[str]:
    """One spec per package: the highest lower bound, and none that the installed version meets."""
    have = {subjects.package_name(k): v for k, v in installed.items()}
    # In the order of first appearance: a package's lower bound, or a spec of another form as is.
    bounds: dict[str, str | None] = {}
    for spec in specs:
        m = re.fullmatch(r"\s*([A-Za-z0-9._-]+)\s*>=\s*([0-9][^\s,;]*)\s*", spec)
        if not m:
            bounds.setdefault(spec, None)
            continue
        name, low = subjects.package_name(m[1]), m[2]
        if not bounds.get(name) or _release(low) > _release(bounds[name] or ""):
            bounds[name] = low
    return [
        key if low is None else f"{key}>={low}"
        for key, low in bounds.items()
        if low is None or key not in have or _release(have[key]) < _release(low)
    ]


def upgrade_command(
    source: str | None, specs: list[str], installed: Mapping[str, str] | None = None
) -> str | None:
    """What moves the project to the fixed versions, with the project's own tool or file.

    A lock file has its tool. A requirements file or a bare pyproject.toml holds the pin itself,
    so the fix is an edit of that file. A .venv names no tool, so pip it is.
    """
    specs = _needed(specs, installed or {})
    if not specs:
        return None
    quoted = " ".join(map(shlex.quote, specs))
    if source in EDIT or (source or "").endswith(".txt"):
        return f"require {quoted} in {EDIT.get(source or '', source)}"
    return f"{INSTALL.get(source or '', 'pip install')} {quoted}"


# `doctor --fix`. The fix for an upgrade is an edit of the one requirement in the file the user
# writes. A lock file is the tool's output, so the tool updates it, and doctor names the command.
LOCK_COMMAND = {
    "uv.lock": "uv lock",
    "poetry.lock": "poetry lock",
    "pdm.lock": "pdm lock",
    "Pipfile.lock": "pipenv lock",
}
_REQUIREMENT = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?P<extras>\s*\[[^\]]*\])?(?P<spec>[^;]*)(?P<rest>;.*)?",
    re.DOTALL,
)


def _keeps(clause: str, low: str) -> bool | None:
    """Whether a clause stays beside `>=low`. None when it shuts out `low` and cannot be dropped.

    An upper bound or an exclusion that shuts out the fixed release is dropped. A compatible
    release (`~=`), a wildcard (`==1.*`) or an arbitrary equality (`===`) also bounds the version
    from above, so dropping it would widen the range silently: then there is no safe edit.
    """
    want = _release(low)
    for op in ("<=", "!=", "<"):
        if clause.startswith(op):
            have = _release(clause[len(op) :])
            return {"<=": have >= want, "!=": have != want, "<": have > want}[op]
    if clause.startswith("~="):
        base = _release(clause[2:])
        return (want >= base and want[: len(base) - 1] == base[:-1]) or None
    if clause.startswith("==="):
        return clause[3:] == low or None
    if clause.startswith("==") and clause.endswith(".*"):
        prefix = _release(clause[2:-2])
        return want[: len(prefix)] == prefix or None
    return False


def require_at_least(requirement: str, name: str, low: str) -> str | None:
    """The requirement with its lower bound at `low`. None when it names another package.

    An exact pin stays an exact pin, at the fixed release. Any other lower bound becomes `>=low`.
    An upper bound or an exclusion stays, unless it shuts out the fixed release. The extras, the
    marker and the spacing stay as they are. A direct reference (`pkg @ url`) has no version to
    move, so it is left alone.
    """
    m = _REQUIREMENT.fullmatch(requirement)
    if not m or subjects.package_name(m["name"]) != subjects.package_name(name):
        return None
    spec = m["spec"]
    if "@" in spec:
        return None
    lead = spec[: len(spec) - len(spec.lstrip())]
    trail = spec[len(spec.rstrip()) :]
    clauses = [c.strip() for c in spec.split(",") if c.strip()]
    if any(c.startswith("==") and not c.startswith("===") and "*" not in c for c in clauses):
        new = [f"=={low}"]
    else:
        kept = {c: _keeps(c.replace(" ", ""), low) for c in clauses}
        if None in kept.values():
            return None
        new = [f">={low}", *(c for c, keep in kept.items() if keep)]
    joined = (", " if ", " in spec else ",").join(new)
    return f"{m['name']}{m['extras'] or ''}{lead}{joined}{trail}{m['rest'] or ''}"


def _edit_requirements(text: str, name: str, low: str) -> str:
    """The requirements file with the package's line moved to `low`. A hashed line stays as it is:
    new hashes need the tool that wrote them."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        cut = re.search(r"\s#", body)
        code, comment = (body[: cut.start()], body[cut.start() :]) if cut else (body, "")
        if not code.strip() or code.lstrip().startswith(("#", "-")):
            continue
        if code.rstrip().endswith("\\") or "--hash" in code:
            continue
        indent = code[: len(code) - len(code.lstrip())]
        new = require_at_least(code.lstrip(), name, low)
        if new is not None:
            lines[i] = indent + new + comment + line[len(body) :]
    return "".join(lines)


def _dependency_strings(data: dict[str, Any]) -> list[str]:
    """Every requirement in [project] dependencies, its optional groups and [dependency-groups]."""
    project = data.get("project", {})
    groups = [project.get("dependencies", []), *project.get("optional-dependencies", {}).values()]
    groups += data.get("dependency-groups", {}).values()
    return [r for group in groups if isinstance(group, list) for r in group if isinstance(r, str)]


def _edit_pyproject(text: str, name: str, low: str) -> str:
    """pyproject.toml with the package's requirement strings moved to `low`.

    It replaces the quoted string where it stands, so comments, order and layout stay. A string
    written with escapes is not found as it reads, so it stays, and doctor prints a command.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return text
    for requirement in _dependency_strings(data):
        new = require_at_least(requirement, name, low)
        if new is None or new == requirement:
            continue
        for quote in ('"', "'"):
            text = text.replace(f"{quote}{requirement}{quote}", f"{quote}{new}{quote}")
    return text


def _fix_targets(path: Path) -> list[Path]:
    """The files a user writes requirements in: never a lock file."""
    if path.is_file():
        if path.name in LOCKS:
            path = path.parent
        else:
            return [] if path.is_symlink() else [path]
    found = [path / "pyproject.toml", *sorted(path.glob("requirements*.txt"))]
    found += sorted(path.glob("requirements/*.txt"))
    # --write rewrites these files, so a symbolic link, which could point anywhere, is never one.
    home = path.resolve()
    return [
        p for p in found if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(home)
    ]


def _replace(target: Path, text: str) -> None:
    """Write through a new file in the same directory, renamed over the target, so a link that
    appears between the check and the write is replaced, never followed."""
    with tempfile.NamedTemporaryFile(
        "w", dir=target.parent, prefix=f".{target.name}.", delete=False, newline=""
    ) as tmp:
        tmp.write(text)
    shutil.copymode(target, tmp.name)
    Path(tmp.name).replace(target)


def _read(target: Path) -> str:
    """The file as it is on disk, line endings included, so --write keeps a CRLF file CRLF."""
    with target.open(newline="") as f:
        return f.read()


def _terminal(text: str) -> str:
    """A diff of the user's file on the terminal: each line kept, control characters shown as ?."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "?", text)


def _edit(path: Path, text: str, name: str, low: str) -> str:
    if path.name == "pyproject.toml":
        return _edit_pyproject(text, name, low)
    return _edit_requirements(text, name, low)


def _diff(old: str, new: str, label: str) -> str:
    lines = difflib.unified_diff(
        old.splitlines(keepends=True),
        new.splitlines(keepends=True),
        fromfile=f"a/{label}",
        tofile=f"b/{label}",
    )
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


def _lock_command(path: Path) -> str | None:
    home = path.parent if path.is_file() else path
    return next((c for name, c in LOCK_COMMAND.items() if (home / name).is_file()), None)


def _upgrade_fixes(path: Path, found: Found, spec: str) -> list[dict[str, Any]]:
    """The edits for one needed requirement: one per file that names the package, or a command."""
    m = re.fullmatch(r"\s*([A-Za-z0-9._-]+)\s*>=\s*([0-9][^\s,;]*)\s*", spec)
    out: list[dict[str, Any]] = []
    if m:
        home = path.parent if path.is_file() else path
        for target in _fix_targets(path):
            old = _read(target)
            new = _edit(target, old, m[1], m[2])
            if new != old:
                label = _line(target.relative_to(home).as_posix())
                out.append(
                    {
                        "kind": "upgrade",
                        "requirement": spec,
                        "file": label,
                        "diff": _diff(old, new, label),
                        "lock": _lock_command(path),
                        "package": m[1],
                        "version": m[2],
                    }
                )
    # No file of the user's names the package, as with one that only the lock file holds because
    # another package brings it. Then the package manager adds it as a direct requirement.
    return out or [
        {"kind": "command", "requirement": spec, "command": upgrade_command(found.source, [spec])}
    ]


def fixes(path: Path, found: Found, summary: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The concrete change for each finding whose class has a structured remedy.

    An upgrade goes only to a release that known_issues.toml names in `fixed_in`. An environment
    variable is a setting for the app, so it is printed and never written. A class with neither
    gets no entry.
    """
    out: list[dict[str, Any]] = []
    for s in summary:
        for c in s["classes"]:
            head = {"subject": s["name"], "class": c["id"]}
            specs = [
                spec
                for issue in c["upstream_issues"]
                if issue["status"] == "fixed-upstream"
                for spec in issue["fixed_in"]
            ]
            for spec in _needed(specs, s["versions"]):
                out += [{**head, **fix} for fix in _upgrade_fixes(path, found, spec)]
            if env := bugclasses.BY_ID[c["id"]].env:
                out.append({**head, "kind": "env", "env": dict(env)})
    return out


def write_fixes(path: Path, fixes: list[dict[str, Any]]) -> list[str]:
    """Apply every upgrade edit and return the files that changed. The highest bound wins."""
    home = path.parent if path.is_file() else path
    targets = {_line(t.relative_to(home).as_posix()): t for t in _fix_targets(path)}
    texts: dict[str, str] = {}
    edits = sorted(
        (f for f in fixes if f["kind"] == "upgrade"), key=lambda f: _release(f["version"])
    )
    for f in edits:
        target = targets[f["file"]]
        old = texts.get(f["file"], _read(target))
        texts[f["file"]] = _edit(target, old, f["package"], f["version"])
    changed = []
    for label, text in texts.items():
        if text != _read(targets[label]):
            _replace(targets[label], text)
            changed.append(label)
    return changed


def render_fixes(fixes: list[dict[str, Any]], written: list[str] | None) -> str:
    """The fixes as text: a diff per edit, a command, or a setting. Nothing when there is none.

    `written` is the files `--write` changed, or None when nothing was to be written.
    """
    if not fixes:
        return ""
    lines = ["Fixes:"]
    for f in fixes:
        title = f"{f['subject']} {f['class']} {bugclasses.BY_ID[f['class']].name}"
        if f["kind"] == "upgrade":
            lines += [
                f"{title}: require {_line(f['requirement'])} in {f['file']}",
                _terminal(f["diff"].rstrip("\n")),
            ]
        elif f["kind"] == "command":
            lines += [
                f"{title}: no requirement in your files to edit for {f['requirement']}. Instead:",
                f"    {_line(f['command'])}",
            ]
        else:
            lines.append(f"{title}: set this where the app runs, before the client is created:")
            lines += [f"{k}={v}" for k, v in f["env"].items()]
        lines.append("")
    upgrades = [f for f in fixes if f["kind"] == "upgrade"]
    if upgrades:
        files = ", ".join(dict.fromkeys(f["file"] for f in upgrades))
        if written is None:
            lines.append(f"Nothing written. Add --write to change {files}.")
        elif written:
            lines.append(f"Changed {', '.join(written)}.")
        if lock := next((f["lock"] for f in upgrades if f["lock"]), None):
            lines.append(f"Then update the lock file: {lock}")
    return "\n".join(lines).rstrip("\n") + "\n"


def _cost_order(c: dict[str, Any]) -> tuple[bool, float, int]:
    """Largest cost error first, either sign. A class with no figure comes after. Within the same
    figure, the class that more scenarios show comes first. After that the sort is stable, so the
    classes keep their ID order. A severity per class would be a weight, which is opinion. The
    scenario count is measured in this stack."""
    cost = c["largest_cost_error"]
    return (cost is None, -abs(cost or 0), -c["scenarios"])


def summarize(doc: dict, source: str | None = None) -> list[dict[str, Any]]:
    """Per subject: its versions, and its findings grouped by bug class, largest cost first.

    `source` is the file the versions came from, which picks the upgrade command.
    """
    out = []
    all_found = report.findings(doc)
    for name, result in doc["subjects"].items():
        found = [f for f in all_found if f["subject"] == name]
        classes = []
        for c in bugclasses.CLASSES:
            mine = [f for f in found if f["bug_class"] is c]
            if not mine:
                continue
            costs = [
                f["class_cost"].percent for f in mine if f["class_cost"] and f["class_cost"].percent
            ]
            issues = {f["issue"]["url"]: f["issue"] for f in mine if f["issue"]}
            links = sorted(issues)
            # `fixed_in` is optional in known_issues.toml, and only a fixed issue has a fix to get.
            fixed_in = {u: list(issues[u].get("fixed_in", ())) for u in links}
            specs = [
                s for u in links if issues[u].get("status") == "fixed-upstream" for s in fixed_in[u]
            ]
            classes.append(
                {
                    "id": c.id,
                    "name": c.name,
                    "summary": c.summary,
                    "remedy": c.remedy,
                    "scenarios": len({f["scenario"] for f in mine}),
                    "largest_cost_error": max(costs, key=abs) if costs else None,
                    "example": _example(mine[0]),
                    # The skill reads `upstream` as a list of URLs, so it stays one.
                    "upstream": links,
                    "upstream_issues": [
                        {
                            "url": u,
                            "status": issues[u].get("status", "reported"),
                            "note": issues[u].get("note", ""),
                            "fixed_in": fixed_in[u],
                            "reported_by": issues[u].get("reported_by"),
                            "fixed_by": issues[u].get("fixed_by"),
                            "fix_url": issues[u].get("fix_url"),
                        }
                        for u in links
                    ],
                    "upgrade": upgrade_command(source, specs, result.get("versions", {})),
                }
            )
        classes.sort(key=_cost_order)
        stuck = [f for f in found if f["verdict"] == "inconclusive"]
        out.append(
            {
                "name": name,
                "title": result["title"],
                "versions": result.get("versions", {}),
                "scenarios": len(result["cells"]),
                "failing": len({f["scenario"] for f in found}),
                "classes": classes,
                "other": sorted({f["id"] for f in found if f["bug_class"] is None}),
                "inconclusive": len({f["scenario"] for f in stuck}),
                "reason": _last_line(stuck[0]["detail"]) if stuck else None,
                "error": result.get("error"),
            }
        )
    return out


def _percent(value: float) -> str:
    return f"{value:+.1f}%".replace(".0%", "%")


def render_text(found: Found, summary: list[dict[str, Any]], results: str) -> str:
    pins = ", ".join(f"{s['name']}" for s in summary)
    lines = [f"Read {found.source}. Checking: {pins}.", ""]
    for s in summary:
        versions = ", ".join(f"{k} {v}" for k, v in sorted(s["versions"].items()))
        lines.append(f"{_line(s['title'])}  ({_line(versions)})")
        if unread := _unread(s["name"], found):
            lines.append(
                f"  {found.source} has no version to apply for {', '.join(unread)}, so this "
                "checks spantruth's own pin."
            )
        if s["error"]:
            lines.append(f"  could not run: {_line(s['error'])[:300]}")
            if s["error"].startswith("environment build failed"):
                python = subjects.base()["python"]
                lines.append(
                    f"    spantruth installs each library in Python {python}, with your pins. "
                    "uv printed the reason above: a pin that has no build for that Python, or "
                    "two pins that do not fit together."
                )
        elif not s["failing"]:
            lines.append(f"  No problem in {s['scenarios']} scenarios.")
        for c in s["classes"]:
            lines.append(f"  {c['id']} {c['name']}: {c['scenarios']} of {s['scenarios']} scenarios")
            if c["upgrade"]:
                # A released fix beats every workaround, so it comes before the explanation.
                lines.append(f"    Fix first: {_line(c['upgrade'])}")
            lines.append(f"    {c['summary']}")
            if c["largest_cost_error"] is not None:
                note = " in a backend that sums across spans" if c["id"] == "ST02" else ""
                lines.append(
                    f"    Cost figure for one call: {_percent(c['largest_cost_error'])}{note}, "
                    "at list price"
                )
            lines.append(f"    For example, {c['example']}")
            if c["remedy"]:
                lines.append(f"    Today: {c['remedy']}")
            lines += [_upstream_line(i) for i in c["upstream_issues"]]
            lines.append(f"    More: {report.BUGS_URL}#{c['id']}")
        if s["other"]:
            lines.append(f"  Other failing checks: {_line(', '.join(s['other']))}")
        if s["inconclusive"]:
            lines.append(
                f"  Could not run {s['inconclusive']} of {s['scenarios']} scenarios: "
                f"{_line(s['reason'])[:200]}"
            )
            if added := _added(s, found):
                lines.append(
                    "    Your project pins no version of these, so they are at spantruth's own "
                    f"versions: {_line(added)}. One of them may need newer pins than yours."
                )
        lines.append("")
    if extra := _uncovered_lines(found.versions):
        lines += [*extra, ""]
    if len(summary) > 1:
        lines += [
            "Each library was checked alone. If two of them trace the same calls in one app, "
            "each call also reports usage twice.",
            "",
        ]
    lines += [
        "This checks your library versions against a local fake provider. It does not run your "
        "application, so it cannot see settings in your code, such as open_telemetry=False, and it "
        "knows nothing about your backend.",
        f"Results: {results}",
        f"Open a report: spantruth report {results} --html report.html",
        *(
            [f"Write the upstream issue for a finding: spantruth issue --results {results}"]
            if any(s["classes"] for s in summary)
            else []
        ),
        "",
        f"Did this find something? A star helps other people find spantruth: {report.REPO_URL}",
    ]
    return "\n".join(lines)


def _upstream_line(issue: dict[str, Any]) -> str:
    """A fixed-upstream issue says how it was fixed, so the reader knows to upgrade. Both kinds
    name the people who reported and fixed the bug: credit goes to people, never to a vendor."""
    if issue["status"] == "fixed-upstream":
        parts = ["    Fixed upstream:", _line(issue["note"]), _line(issue["url"])]
        line = " ".join(p for p in parts if p)
    else:
        line = f"    Tracked at {_line(issue['url'])}"
    credit = [f"{verb} @{_line(issue[key])}" for key, verb in report.CREDIT if issue.get(key)]
    return ", ".join([line, *credit])


def _last_line(text: str | None) -> str:
    """The last line of a traceback is the exception, which is what a reader needs."""
    rows = [r for r in (text or "").splitlines() if r.strip()]
    return rows[-1].strip() if rows else "no reason given"


def _added(summary: dict[str, Any], found: Found) -> str:
    """The packages a subject installed at spantruth's pin, because the project gave no version."""
    applied = {
        subjects.package_name(spec)
        for spec in overrides([subjects.load(summary["name"])], found.versions)
    }
    return ", ".join(
        f"{name} {version}"
        for name, version in sorted(summary["versions"].items())
        if subjects.package_name(name) not in applied
    )


def _unread(subject_name: str, found: Found) -> list[str]:
    """Packages that say this project uses the library, with no version spantruth could apply."""
    subject = subjects.load(subject_name)
    installed = {subjects.package_name(r) for r in subjects.requirements(subject, False)}
    return sorted(
        name
        for name in map(subjects.package_name, subject.detect)
        if name in found.versions and (name not in installed or not found.versions[name])
    )


def exit_code(doc: dict, summary: list[dict[str, Any]]) -> int:
    if runner.incomplete(doc):
        return 3
    return 1 if any(s["failing"] for s in summary) else 0


def _known_packages() -> str:
    names = [subjects.load(n) for n in subjects.all_names()]
    return ", ".join(sorted(p for s in names if s.kind == "library" for p in s.detect))


def json_doc(
    found: Found,
    summary: list[dict[str, Any]],
    results: str | None,
    code: int,
    fixes: list[dict[str, Any]] | None = None,
    changed: list[str] | None = None,
) -> dict[str, Any]:
    """What `--json` prints. `results` is None when nothing ran. `fixes` and `changed` are there
    only with `--fix` and `--write`, so a reader without them sees the document it knows."""
    out: dict[str, Any] = {
        "source": found.source,
        "results": results,
        "exit_code": code,
        "subjects": summary,
        "uncovered": uncovered(found.versions),
    }
    if fixes is not None:
        out["fixes"] = fixes
    if changed is not None:
        out["changed"] = changed
    return out


def nothing_to_check(found: Found, as_json: bool) -> None:
    """Raise the exit-2 error for a project with no library to run, after its JSON document."""
    if as_json:
        print(json.dumps(json_doc(found, [], None, 2), indent=1))
    if extra := _uncovered_lines(found.versions):
        raise DoctorError(
            f"no library in {found.source} that spantruth covers yet.\n" + "\n".join(extra)
        )
    raise DoctorError(
        f"no instrumentation library in {found.source}. spantruth recognizes "
        f"{_known_packages()}. For a wrapper of your own, see {GUIDE}"
    )


def checked_ids(ids: list[str]) -> list[str]:
    for sid in ids:
        if sid not in scenarios.SCENARIOS:
            raise DoctorError(f"unknown scenario {sid}; run `spantruth list`")
    return ids


def plan(found: Found, selected: list[subjects.Subject]) -> tuple:
    """What a run depends on. Two plans that are equal give the same results document."""
    ran = [as_the_app_runs(s, found.versions) for s in selected]
    return (ran, overrides(selected, found.versions))


def grade(
    found: Found, selected: list[subjects.Subject], ids: list[str], cache: Path, jobs: int
) -> dict:
    """Run the selected libraries at the project's versions. Nothing selected: an empty run."""
    if not selected:
        return {"scenarios": {}, "subjects": {}}
    if shutil.which("uv") is None:
        raise CannotRun(
            f"doctor needs uv to build an environment per library, and uv is not on PATH. "
            f"Install it: {UV_INSTALL}"
        )
    print(
        f"Read {found.source}. Running {', '.join(s.name for s in selected)}. The first run "
        "builds an environment per library, which takes about a minute.",
        file=sys.stderr,
    )
    ran, pins = plan(found, selected)
    doc = runner.run(ran, scenarios.with_dependencies(ids), cache, jobs=jobs, overrides=pins)
    # `spantruth issue` reproduces a finding from these: a doctor run on the same versions, with
    # the SDK's own tracing as this run had it. That comes from the shell and from whether the
    # project calls Anthropic, and a repeat run sees neither.
    doc["command"] = "doctor"
    if any(scenarios.get(i).provider == "anthropic" for i in ids):
        default = subjects.base().get("env", {}).get(SELF_TRACING)
        for subject in ran:
            value = subject.env.get(SELF_TRACING, default)
            if value is not None and subject.name in doc["subjects"]:
                doc["subjects"][subject.name]["env"] = {SELF_TRACING: value}
    return doc


def run(
    directory: Path,
    out: Path,
    cache: Path,
    jobs: int = 4,
    scenario: list[str] | None = None,
    as_json: bool = False,
    only: list[str] | None = None,
    fix: bool = False,
    write: bool = False,
) -> int:
    """Grade the project. With `fix`, show the change for each finding; `write` applies it."""
    found = read_versions(directory)
    selected = match(found.versions)
    if only is not None:  # `--fast` runs only the libraries the version table lacks.
        selected = [s for s in selected if s.name in only]
    if not selected:
        nothing_to_check(found, as_json)
    ids = checked_ids(scenario or scenario_ids(found.versions))
    doc = grade(found, selected, ids, cache, jobs)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    summary = summarize(doc, found.source)
    code = exit_code(doc, summary)
    changes = fixes(Path(directory), found, summary) if fix else None
    written = write_fixes(Path(directory), changes) if changes is not None and write else None
    if as_json:
        print(json.dumps(json_doc(found, summary, str(out), code, changes, written), indent=1))
    else:
        print(render_text(found, summary, str(out)))
        if changes:
            print("\n" + render_fixes(changes, written), end="")
    return code
