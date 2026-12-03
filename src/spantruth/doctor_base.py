"""`spantruth doctor --base REF`: what a change of the lock file changes in the findings.

It reads the dependency files at REF with `git show`, runs doctor at both versions, and names each
finding that the change fixes or adds, per library and bug class. The usual case is a Dependabot
pull request that bumps an instrumentation package. Like doctor, it never runs the project's code.
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from . import doctor, report, runner, scenarios, subjects
from .doctor import CannotRun, DoctorError, Found

MARKER = "doctor"


def _git(args: list[str], cwd: Path) -> str:
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    except FileNotFoundError:
        raise CannotRun("comparing with a git ref needs git, and git is not on PATH") from None
    if proc.returncode != 0:
        raise DoctorError(f"git {' '.join(args)}: {doctor._line(proc.stderr)[:300]}")
    return proc.stdout


def is_dependency_file(path: str) -> bool:
    """True for a file that doctor reads versions from, by its name, as `doctor._read_file` does.

    `path` is relative and uses `/`, as git prints it. A .venv is never in git, so it is not one.
    """
    p = PurePosixPath(path)
    return (
        p.name in doctor.LOCKS
        or p.name == "pyproject.toml"
        or fnmatch.fnmatch(p.name, "requirements*.txt")
        or (p.suffix == ".txt" and p.parent.name == "requirements")
    )


def changed_since(path: Path, ref: str) -> list[str]:
    """The dependency files below `path` that differ between `ref` and HEAD.

    A dependency bump pull request changes one of them, so the action skips doctor when the list
    is empty. A missing ref is an error, never an empty list: a shallow checkout has no base
    commit, and "nothing changed" would then skip doctor on every pull request.
    """
    path = Path(path)
    where = path.parent if path.is_file() else path
    if not where.is_dir():
        raise DoctorError(f"no such file or directory: {doctor._line(where)}")
    _commit(ref, where)
    names = _git(
        ["diff", "--name-only", "--no-renames", "--relative", "-z", ref, "HEAD", "--", "."],
        where,
    ).split("\0")
    if path.is_file():
        return [n for n in names if n == path.name]
    return sorted(n for n in names if n and is_dependency_file(n))


def report_changed_since(path: Path, ref: str) -> int:
    """`doctor --changed-since REF`: print the changed dependency files. Exit 0 when there is
    one, else 1, so that a script runs doctor on 0. An error exits 2, never 1.
    """
    changed = changed_since(path, ref)
    for name in changed:
        print(doctor._line(name))
    if not changed:
        print(f"no dependency file changed since {doctor._line(ref)}")
    return 0 if changed else 1


def _commit(ref: str, where: Path) -> None:
    """Refuse a ref that is an option or that names no commit in the repository of `where`."""
    if ref.startswith("-"):
        # A ref is never an option, so `--upload-pack=...` and the like cannot reach git.
        raise DoctorError(f"a git ref, not an option: {doctor._line(ref)}")
    check = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}"],
        cwd=where,
        capture_output=True,
        text=True,
    )
    if check.returncode == 0:
        return
    shallow = subprocess.run(
        ["git", "rev-parse", "--is-shallow-repository"],
        cwd=where,
        capture_output=True,
        text=True,
    )
    message = f"no commit {doctor._line(ref)} in the git repository of {doctor._line(where)}. "
    if shallow.stdout.strip() == "true":
        raise DoctorError(
            message + "The checkout is shallow. Fetch the full history: in GitHub Actions, set "
            "fetch-depth: 0 on actions/checkout, or run git fetch --unshallow"
        )
    raise DoctorError(message + f"Fetch it first, such as: git fetch origin {doctor._line(ref)}")


def read_at(path: Path, ref: str, tmp: Path) -> Found:
    """The project's versions at a git ref: its dependency files copied out with `git show`.

    A ref with none of them, such as the commit before the project had a lock file, has no
    versions, so every finding of today is new.
    """
    path = Path(path)
    where = path.parent if path.is_file() else path
    if not where.is_dir():
        raise DoctorError(f"no such file or directory: {doctor._line(where)}")
    _commit(ref, where)
    names = _git(["ls-tree", "--name-only", ref, "--", "."], where).splitlines()
    names = [n for n in names if (n == path.name if path.is_file() else is_dependency_file(n))]
    if not names:
        return Found(doctor._line(f"nothing at {ref}"), {})
    # A file keeps its directory's name, so `requirements/dev.txt` is still a requirements file.
    into = tmp / where.resolve().name if path.is_file() else tmp
    into.mkdir(parents=True, exist_ok=True)
    for name in names:
        (into / name).write_text(_git(["show", f"{ref}:./{name}"], where))
    return doctor.read_versions(into / names[0] if path.is_file() else into)


def changes(base: list[dict[str, Any]], head: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each bug class that the change fixed or added, per library, in library and class order."""

    def classes(summary: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(s["name"], c["id"]): c for s in summary for c in s["classes"]}

    before, after = classes(base), classes(head)
    out = []
    for key in sorted(before.keys() | after.keys()):
        if (key in before) == (key in after):
            continue
        c = after.get(key) or before[key]
        out.append(
            {
                "subject": key[0],
                "class": key[1],
                "name": c["name"],
                "change": "added" if key in after else "fixed",
                "base_scenarios": before[key]["scenarios"] if key in before else 0,
                "head_scenarios": after[key]["scenarios"] if key in after else 0,
            }
        )
    return out


def version_changes(
    base: Found, head: Found, selected: list[subjects.Subject]
) -> list[tuple[str, str | None, str | None]]:
    """The packages of the libraries in either run whose version the change moved."""
    names = {
        subjects.package_name(p)
        for s in selected
        for p in (*s.detect, *subjects.requirements(s, False))
    }
    return [
        (n, base.versions.get(n), head.versions.get(n))
        for n in sorted(names)
        if base.versions.get(n) != head.versions.get(n)
    ]


def render(
    ref: str,
    base: Found,
    head: Found,
    moved: list[tuple[str, str | None, str | None]],
    found: list[dict[str, Any]],
    incomplete: bool,
) -> str:
    line = doctor._line
    lines = [f"Compared with {line(ref)}: {line(base.source)} there, {line(head.source)} now."]
    for name, old, new in moved:
        lines.append(f"  {line(name)} {line(old or 'none')} -> {line(new or 'none')}")
    if incomplete:
        lines.append("The run is incomplete, so it was not compared.")
    elif not found:
        lines.append("No finding changed.")
    for c in found if not incomplete else ():
        fixed = c["change"] == "fixed"
        n = c["base_scenarios"] if fixed else c["head_scenarios"]
        where = f"{n} scenario{'s' * (n != 1)}"
        lines.append(
            f"Fixed in {c['subject']}: {c['class']} {c['name']} (was in {where})"
            if fixed
            else f"New in {c['subject']}: {c['class']} {c['name']} (in {where})"
        )
    return "\n".join(lines)


def project_label(project: str | Path) -> str:
    """The project path as the user gave it, without `./` or a trailing slash. Empty for the root.

    A monorepo runs a step per subproject, so each one needs its own comment.
    """
    text = str(project).strip().removeprefix("./").rstrip("/")
    return "" if text in ("", ".") else text


def comment(
    head: list[dict[str, Any]],
    ref: str | None,
    moved: list[tuple[str, str | None, str | None]],
    found: list[dict[str, Any]],
    incomplete: bool,
    link: str,
    project: str = ".",
) -> str:
    """A pull request comment, which the action keeps up to date, one per project path.

    Library names and class IDs are spantruth's own. Refs, package names and versions come from the
    repository, so each is on one line, in a code span that no backtick in it can close.
    """

    def code(value: Any) -> str:
        return report._code(doctor._line(value))

    where = project_label(project)
    title = "### spantruth doctor" + (f": {code(where)}" if where else "")
    lines = [report.comment_marker(f"{MARKER}-{where}" if where else MARKER), title, ""]
    if incomplete:
        lines += ["⚠️ spantruth could not run every library, so the result is incomplete.", ""]
    if ref is not None and not incomplete:
        fixed = sum(c["change"] == "fixed" for c in found)
        added = len(found) - fixed
        noun = "finding" if fixed == 1 else "findings"
        lines.append(
            f"Compared with {code(ref)}: {fixed} {noun} fixed, {added} new."
            if found
            else f"Compared with {code(ref)}: no finding changed."
        )
        if found:
            lines += ["", "| Library | Bug | Change |", "| --- | --- | --- |"]
            for c in found:
                n = c["head_scenarios"]
                change = (
                    "fixed" if c["change"] == "fixed" else f"new, {n} scenario" + "s" * (n != 1)
                )
                bug = report.bug_link(doctor.bugclasses.BY_ID.get(c["class"]))
                lines.append(f"| {code(c['subject'])} | {bug} | {change} |")
    if moved:
        pairs = ", ".join(
            f"{code(n)} {code(old or 'none')} → {code(new or 'none')}" for n, old, new in moved
        )
        lines += ["", f"Versions that changed: {pairs}."]
    now = [
        f"{report.bug_link(doctor.bugclasses.BY_ID[c['id']])} in {code(s['name'])}"
        for s in head
        for c in s["classes"]
    ]
    if now:
        lines += ["", f"Bug classes now: {', '.join(now)}."]
    elif head and not incomplete:
        lines += ["", f"No problem found in {', '.join(code(s['name']) for s in head)}."]
    lines += ["", report.comment_footer(link)]
    return "\n".join(lines) + "\n"


def run(
    directory: Path,
    out: Path,
    cache: Path,
    base: str | None,
    jobs: int = 4,
    scenario: list[str] | None = None,
    as_json: bool = False,
    comment_file: Path | None = None,
    summary_file: Path | None = None,
    link: str = "",
) -> int:
    """doctor, compared with the project at `base` when given, with a comment and a summary."""
    head = doctor.read_versions(directory)
    old = None
    if base:
        with tempfile.TemporaryDirectory() as tmp:
            old = read_at(Path(directory), base, Path(tmp))
    head_sel = doctor.match(head.versions)
    old_sel = doctor.match(old.versions) if old else []
    if not head_sel and not old_sel:
        doctor.nothing_to_check(head, as_json)
    wanted = set(doctor.scenario_ids(head.versions))
    if old:
        wanted |= set(doctor.scenario_ids(old.versions))
    # The same scenarios on both sides, so a change is the versions' and not the selection's.
    ids = doctor.checked_ids(scenario or [i for i in scenarios.SCENARIOS if i in wanted])
    head_doc = doctor.grade(head, head_sel, ids, cache, jobs)
    old_doc = None
    if old is not None:
        same = doctor.plan(old, old_sel) == doctor.plan(head, head_sel)
        old_doc = head_doc if same else doctor.grade(old, old_sel, ids, cache, jobs)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(head_doc, indent=1, sort_keys=True) + "\n")
    head_sum = doctor.summarize(head_doc, head.source)
    incomplete = bool(runner.incomplete(head_doc))
    found: list[dict[str, Any]] = []
    moved: list[tuple[str, str | None, str | None]] = []
    base_out = out.with_name(f"{out.stem}-base{out.suffix}")
    if old is not None and old_doc is not None:
        base_out.write_text(json.dumps(old_doc, indent=1, sort_keys=True) + "\n")
        old_sum = doctor.summarize(old_doc, old.source)
        incomplete = incomplete or bool(runner.incomplete(old_doc))
        found = changes(old_sum, head_sum)
        moved = version_changes(old, head, [*head_sel, *old_sel])
    if incomplete:
        code = 3
    elif old is not None:
        code = 1 if any(c["change"] == "added" for c in found) else 0
    else:
        code = doctor.exit_code(head_doc, head_sum)
    body = comment(head_sum, base, moved, found, incomplete, link, project=str(directory))
    if comment_file:
        comment_file.write_text(body)
    if summary_file:
        with summary_file.open("a") as f:
            f.write(body + "\n")
    if as_json:
        doc = doctor.json_doc(head, head_sum, str(out), code)
        if old is not None:
            doc["base"] = {"ref": base, "source": old.source, "results": str(base_out)}
            doc["changes"] = found
            doc["versions_changed"] = [{"package": n, "base": a, "head": b} for n, a, b in moved]
        print(json.dumps(doc, indent=1))
    else:
        text = doctor.render_text(head, head_sum, str(out))
        if old is not None:
            text = render(base or "", old, head, moved, found, incomplete) + "\n\n" + text
        print(text)
    return code
