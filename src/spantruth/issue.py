"""`spantruth issue`: one finding of a results document as an issue body for the library's tracker.

It reads what `doctor` or `run` wrote and prints Markdown that a user reads and files. It posts
nothing, and it runs nothing.
"""

from __future__ import annotations

import functools
import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any

from . import report, subjects
from .doctor import SELF_TRACING

# GitHub refuses an issue body over 65,536 characters. Each value from the library under test is
# cut at VALUE_LIMIT. Its code span or fenced block then stays under FIELD_LIMIT, so four values
# and the rest of the body stay below GitHub's limit.
VALUE_LIMIT = 8_000
FIELD_LIMIT = 12_000
RELEASE = re.compile(r"\d+\.\d+\.\d+")
# `uvx spantruth@X.Y.Z` needs the release on PyPI, and 0.3.0 was the first one there.
FIRST_ON_PYPI = (0, 3, 0)
# The one kind of package source that a body can name: a commit of a repository on github.com,
# with at most a subdirectory. `uv pip freeze` writes a git source with its full commit, so a
# branch or a tag never arrives here. `_public_source` decides whether the repository is public.
SOURCE = re.compile(
    r"git\+(?:https|ssh)://(?:[^/@?#\s]*@)?github\.com/"
    r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?@(?P<commit>[0-9a-f]{40}|[0-9a-f]{64})"
    r"(?:#subdirectory=(?P<subdirectory>[\w.-]+(?:/[\w.-]+)*))?",
    re.ASCII | re.IGNORECASE,
)
# A release version: it starts with a digit and has no colon (a URL has one) and no plus sign. A
# local label (`1.2.3+acme.7`) marks a private build, which no public index has.
PUBLIC_VERSION = re.compile(r"\d[^\s:+]*")
WITHHELD = "a local checkout or another source that this body leaves out"
GITHUB_REPO = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?")
# A homepage can point below the repository: `https://github.com/<owner>/<repository>/tree/...`.
HOMEPAGE = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?(?:/.*)?", re.ASCII)
# What stands between two paths of one text, and in front of a path.
SEPARATOR = re.compile(r"[\s=,;|:]")
# The directory that holds the packages of a Python or a Node.js environment, as a whole name.
PACKAGE_ROOT = re.compile(r"(?<![^/\\\s=,;|:])(?:site-packages|node_modules)(?![\w-]|\.\w)")
# How a path starts that is not relative: `/`, `\`, `~/` or a drive (`C:\`).
ABSOLUTE = r"(?:~|[A-Za-z]:)?[/\\]"
# Such a start counts at the start of the text or after a separator. The first slash of a URL
# (`https://host/`) is one, so the host of a URL goes with the directories.
PATH_START = re.compile(rf"(?:^|(?<=[\s=,;|:])){ABSOLUTE}")
# A path in quotes or in round brackets can hold a space. Any other path ends at white space,
# at a quote or at a bracket.
PATHS = re.compile(
    rf"""(?P<quote>["'`])(?P<quoted>{ABSOLUTE}[^"'`\n]*)(?P=quote)"""
    rf"|\((?P<bracketed>{ABSOLUTE}[^()\n]*)\)"
    r"""|(?P<word>[^\s"'`()\[\]{}<>]+)"""
)
OWN_TRACKER = f"{report.REPO_URL}/issues"


class IssueError(Exception):
    """No body for this name or file. The message says what to do instead."""


def load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise IssueError(
            f"no results at {path}. Run `spantruth doctor` first, or pass the file that "
            "`spantruth run` wrote with --results. `doctor --fast` writes results only for the "
            "libraries it runs, not for the ones it answers from its version table."
        )
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise IssueError(f"cannot read {path}: {exc}") from None


def split(doc: dict, known: list[dict] | None = None) -> tuple[list, list, list, list]:
    """The findings of libraries, of controls, of directory subjects, and the inconclusive ones.

    A control has no upstream tracker. Neither has a directory subject: it is the user's own code,
    and its title, packages and homepage can name the user's project. An inconclusive cell is a
    failure of the harness or the setup, not of the library. None of these becomes an issue.
    """
    library: list[dict] = []
    control: list[dict] = []
    local: list[dict] = []
    inconclusive: list[dict] = []
    for finding in report.findings(doc, known):
        name = finding["subject"]
        subject = doc["subjects"][name]
        if subject["kind"] == "control":
            control.append(finding)
        elif (subject.get("ref") or name) != name:
            # A built-in subject's ref is its name; a directory subject's ref is the path typed.
            local.append(finding)
        elif finding["verdict"] == "inconclusive":
            inconclusive.append(finding)
        else:
            library.append(finding)
    return library, control, local, inconclusive


def select(doc: dict, name: str, known: list[dict] | None = None) -> dict[str, Any]:
    """The finding whose anchor is `name`, or the one finding whose anchor starts with it.

    An exact anchor wins in every group. A prefix looks at the library findings first, which are
    the ones that the list shows.
    """
    library, control, local, inconclusive = split(doc, known)
    tagged = [
        *(("library", f) for f in library),
        *(("control", f) for f in control),
        *(("local", f) for f in local),
        *(("inconclusive", f) for f in inconclusive),
    ]
    exact = [(kind, f) for kind, f in tagged if f["anchor"] == name]
    prefix = [(kind, f) for kind, f in tagged if f["anchor"].startswith(name)]
    hits = exact or [(kind, f) for kind, f in prefix if kind == "library"] or prefix
    if not hits:
        raise IssueError(f"no finding starts with {name}")
    kind, finding = hits[0]
    if kind == "control":
        raise IssueError(f"{name} is a finding of a control subject, which has no upstream tracker")
    if kind == "local":
        raise IssueError(
            f"{name} is a finding of a directory subject: your own code, with no upstream "
            "tracker, whose title and packages can name your project. `spantruth report` shows it"
        )
    if kind == "inconclusive":
        raise IssueError(
            f"{name} is inconclusive: spantruth could not grade it, so it is not a finding of "
            f"the library. If the detail in the results points at spantruth, report it at "
            f"{OWN_TRACKER}"
        )
    if len(hits) > 1:
        listed = "\n".join(f"  {f['anchor']}" for _, f in hits)
        raise IssueError(f"{len(hits)} findings start with {name}; name one:\n{listed}")
    return finding


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def listing(doc: dict, path: Path, known: list[dict] | None = None) -> str:
    """Every library finding with its anchor, and what the list leaves out."""
    library, control, local, inconclusive = split(doc, known)
    made = f"spantruth {doc.get('spantruth', 'unknown')} on {str(doc.get('created', ''))[:10]}"
    lines = [f"Findings in {path}, written by {made}:", ""]
    for f in library:
        bug = f["bug_class"]
        title = doc["subjects"][f["subject"]]["title"]
        lines.append(
            f"  {f['anchor']}  {bug.id if bug else 'unclassified'}  {title}  {f['verdict']}"
        )
    if not library:
        lines.append("  none of a library")
    left = [
        _count(len(control), "in a control subject", "in control subjects") if control else "",
        _count(len(local), "in a directory subject", "in directory subjects") if local else "",
        _count(len(inconclusive), "inconclusive", "inconclusive") if inconclusive else "",
    ]
    if left := [part for part in left if part]:
        lines += ["", f"Left out: {', '.join(left)}. They are no finding of a library."]
    for name, subject in sorted(doc["subjects"].items()):
        if subject.get("error") and not subject.get("cells"):
            lines.append(f"Did not run: {name}: {subject['error']}")
    lines += [
        "",
        f"Print one: spantruth issue --results {path} <anchor>. The start of an anchor is enough.",
    ]
    return "\n".join(lines)


def _field(label: str, value: Any, items: list[str], blocks: list[str]) -> None:
    """A list item for a short value, a fenced block for a value with a line break.

    The value is text from the library under test. A blank line ends a code span, so a value with
    a line break goes into a fenced block, which nothing in the text can close.
    """
    if value is None:
        items.append(f"- {label}: absent")
        return
    if value == "":
        items.append(f"- {label}: an empty string")
        return
    text = _without_local_paths(str(value))
    shown = _cut(text, VALUE_LIMIT)
    # The fence is one backtick longer than the longest run in the text, on each side, so a run
    # of backticks can make the block three times as long as the text.
    if len(report._fence(shown)) > FIELD_LIMIT:
        shown = _cut(text, VALUE_LIMIT // 4)
    if "\n" in shown or "\r" in shown:
        items.append(f"- {label}: see below")
        blocks += [f"{label}:", "", report._fence(shown), ""]
    else:
        items.append(f"- {label}: {report._code(shown)}")


def _cut(text: str, keep: int) -> str:
    if len(text) <= keep:
        return text
    return f"{text[:keep]}\n(cut: {len(text) - keep} more characters are in the results file)"


def _homes() -> list[str]:
    """The home directory as the system names it and as it resolves, the longer one first."""
    home = Path.home()
    found = {str(home), str(home.resolve())} - {"", "/", "~"}
    return sorted(found, key=len, reverse=True)


def _from_package_root(paths: str) -> str:
    """One path, or a list of paths, without the directories in front of each environment.

    The text between two package directories is one of two things. With a path start or a
    separator in it, a new path starts there, and its directories go. With neither, the second
    directory is inside the first (`node_modules/a/node_modules/b`), and all of it stays.
    """
    out: list[str] = []
    done = 0  # The end of the last package directory, and 0 in front of the first one.
    for root in PACKAGE_ROOT.finditer(paths):
        absolute = PATH_START.search(paths, done, root.start())
        separators = [found.end() for found in SEPARATOR.finditer(paths, done, root.start())]
        if absolute:
            start = absolute.start()
        elif separators:  # A relative path after `key=` or in a list.
            start = separators[-1]
        else:  # A relative path from the start of the text, or a directory inside the last one.
            start = 0 if done == 0 else root.start()
        out += [paths[done:start], root[0]]
        done = root.end()
    return "".join([*out, paths[done:]])


def _from_package_roots(found: re.Match[str]) -> str:
    """What `PATHS` found, with the paths in it cut and its quotes or brackets as they were."""
    name = next(name for name in ("quoted", "bracketed", "word") if found[name] is not None)
    start, end = found.start(name) - found.start(), found.end(name) - found.start()
    return found[0][:start] + _from_package_root(found[name]) + found[0][end:]


def _without_local_paths(text: str) -> str:
    """Text from the library with no home directory and no place of an environment in it.

    A traceback names files in spantruth's cache, which is in the home directory unless the user
    moved it. The user name is part of such a path. The home directory becomes `~`, and a path
    into an environment starts at `site-packages` or `node_modules`.
    """
    for home in _homes():
        # A letter, a digit or an underscore after it makes it another name: /home/ann is not
        # in /home/anna. Any other character ends it, a dot at the end of a sentence included.
        text = re.sub(rf"{re.escape(home)}(?!\w)", "~", text)
    return PATHS.sub(_from_package_roots, text)


@functools.cache
def _public_repos() -> dict[tuple[str, str], str]:
    """Owner and repository in lower case, to the address of that repository on github.com.

    The repositories are the homepages of the built-in subjects, so each one is public.
    """
    repos: dict[tuple[str, str], str] = {}
    for name in subjects.all_names():
        if match := HOMEPAGE.fullmatch(subjects.load(name).homepage):
            repos[(match[1].lower(), match[2].lower())] = (
                f"https://github.com/{match[1]}/{match[2]}"
            )
    return repos


def _public_source(version: str) -> str | None:
    """The source as `git+https://github.com/<owner>/<repository>@<commit>`, or None.

    The address is built again from spantruth's own table, never copied. So the only text of the
    user in it is a commit hash and a directory of a public repository: no user, no password, no
    token, no host and no repository of the user's own. An ssh source becomes the https form of
    the same commit, which anybody can install.
    """
    match = SOURCE.fullmatch(version)
    if not match:
        return None
    repo = _public_repos().get((match["owner"].lower(), match["repo"].lower()))
    directory = match["subdirectory"]
    if repo is None or (directory and any(set(part) == {"."} for part in directory.split("/"))):
        return None
    return f"git+{repo}@{match['commit'].lower()}" + (
        f"#subdirectory={directory}" if directory else ""
    )


def _requirements(subject: dict) -> tuple[list[str], list[str]]:
    """One requirement per installed package, and the packages whose source the body leaves out.

    A release version stays. A version with a colon is a URL, and it stays only as a commit of a
    public repository that spantruth knows (`_public_source`). Every other source is left out: a
    fork, another host, a link with a query (a presigned link holds a token), a local checkout (a
    path on the user's machine), a build with a local label. github.com hosts private
    repositories too, so the host alone says nothing. A package left out is named alone, so
    `doctor` still finds the library, and it installs the version that the subject pins.
    """
    reqs: list[str] = []
    withheld: list[str] = []
    for name, version in sorted(subject.get("versions", {}).items()):
        if PUBLIC_VERSION.fullmatch(version):
            reqs.append(f"{name}=={version}")
        elif source := _public_source(version):
            reqs.append(f"{name} @ {source}")
        else:
            reqs.append(name)
            withheld.append(name)
    return reqs, withheld


def _on_pypi(version: str) -> bool:
    """Whether `uvx spantruth@<version>` can install it."""
    return bool(RELEASE.fullmatch(version)) and (
        tuple(int(part) for part in version.split(".")) >= FIRST_ON_PYPI
    )


def _node(name: str) -> bool:
    """Whether the built-in subject runs on Node.js, whose versions come from its lock file."""
    try:
        return subjects.load(name).driver == "node"
    except subjects.SubjectError:
        return False


def reproduce(doc: dict, finding: dict) -> list[str]:
    """Markdown lines with the command that makes this cell again, at the same versions."""
    name, sid = finding["subject"], finding["scenario"]
    subject = doc["subjects"][name]
    version = str(doc.get("spantruth", ""))
    pinned = _on_pypi(version)
    uvx = f"uvx spantruth@{version}" if pinned else "uvx spantruth"
    reqs, withheld = _requirements(subject)
    notes: list[str] = []
    if doc.get("command") == "doctor" and reqs:
        tracing = subject.get("env", {}).get(SELF_TRACING)
        prefix = f"{SELF_TRACING}={shlex.quote(tracing)} " if tracing is not None else ""
        commands = [
            # A new directory, so the maintainer's own requirements.txt stays as it is.
            'cd "$(mktemp -d)"',
            f"printf '%s\\n' {' '.join(shlex.quote(r) for r in reqs)} > requirements.txt",
            f"{prefix}{uvx} doctor requirements.txt --scenario {shlex.quote(sid)}",
        ]
    else:
        command = f"{uvx} run --subject {shlex.quote(name)} --scenario {shlex.quote(sid)}"
        if not _node(name):
            command += "".join(f" --with {shlex.quote(r)}" for r in reqs if r not in withheld)
        elif doc.get("mode") == "latest":
            # A Node subject takes its versions from its lock file, or the latest with --latest.
            command += " --latest"
            notes.append(
                "These results ran the latest releases of their day, the versions above. "
                "`--latest` runs the latest releases of today, which can be newer."
            )
        commands = [command]
    if withheld:
        notes.append(
            f"{', '.join(withheld)} came from {WITHHELD}, so the command installs the version "
            "that the subject pins instead."
        )
    if not pinned:
        why = (
            f"older than the first release on PyPI ({'.'.join(map(str, FIRST_ON_PYPI))})"
            if RELEASE.fullmatch(version)
            else "not a release"
        )
        notes.append(
            f"These results came from spantruth {report._code(version or 'unknown')}, which is "
            f"{why}, so the command runs the latest release."
        )
    lines = [
        "spantruth runs the library against a local fake provider. It needs no API key and "
        "calls no provider.",
        "",
        "```sh",
        *commands,
        "```",
    ]
    for note in notes:
        lines += ["", note]
    return lines


def tracker(subject: dict) -> str:
    homepage = str(subject.get("homepage", ""))
    if match := GITHUB_REPO.fullmatch(homepage):
        return f"https://github.com/{match[1]}/{match[2]}/issues/new"
    return homepage or "the library's issue tracker"


def title(finding: dict) -> str:
    bug = finding["bug_class"]
    named = f" ({bug.name.lower()})" if bug else ""
    return f"{finding['id']} is {finding['verdict']} on {finding['scenario']}{named}"


def body(doc: dict, finding: dict) -> str:
    """The issue body: what spantruth saw, what the provider sent, the versions, the command."""
    subject = doc["subjects"][finding["subject"]]
    scenario = doc["scenarios"].get(finding["scenario"], {})
    bug = finding["bug_class"]
    items: list[str] = []
    blocks: list[str] = []
    bug_text = report.bug_link(bug) if bug else "none of the ten classes"
    items.append(f"- Check: {report._code(finding['id'])}, bug class: {bug_text}")
    items.append(f"- Verdict: {finding['verdict']}")
    # A lost span has no value to compare: the detail says what happened instead.
    if finding.get("expected") is not None or finding.get("got") is not None:
        _field("Expected", finding.get("expected"), items, blocks)
        _field("Reported", finding.get("got"), items, blocks)
    for label, key in (("Read from", "where"), ("Detail", "detail")):
        if finding.get(key):
            _field(label, finding[key], items, blocks)
    if rule := finding.get("rule"):
        source = f" ([source]({finding['rule_url']}))" if finding.get("rule_url") else ""
        items.append(f"- The rule: {rule}{source}")
    provider = scenario.get("provider")
    fake = f"a local fake of the {provider} API" if provider else "a local fake provider"
    on = f": {scenario['title']}" if scenario.get("title") else ""
    meaning = report.LEGEND.get(finding["verdict"])
    lines = [
        f"spantruth ran {subject['title']} against {fake}, in the scenario "
        f"{report._code(finding['scenario'])}{on}. The check {report._code(finding['id'])} is "
        f"{finding['verdict']}{f': {meaning}' if meaning else ''}.",
        "",
        "## What spantruth saw",
        "",
        *items,
        "",
        *blocks,
    ]
    if truth := scenario.get("truth"):
        text = json.dumps(truth, indent=1, sort_keys=True)
        lines += ["## What the provider sent", "", "```json", text, "```", ""]
    reqs, withheld = _requirements(subject)
    versions = [
        f"- {report._code(r)}, from {WITHHELD}" if r in withheld else f"- {report._code(r)}"
        for r in reqs
    ] or ["- Package versions: not in these results"]
    if python := doc.get("python"):
        versions.append(f"- Python {python}")
    if semconv := doc.get("semconv_genai"):
        versions.append(
            f"- OpenTelemetry GenAI semantic conventions at commit {report._code(semconv)}"
        )
    versions += [f"- {report._code(f'{k}={v}')}" for k, v in sorted(subject.get("env", {}).items())]
    lines += ["## Versions", "", *versions, "", "## Reproduce", "", *reproduce(doc, finding), ""]
    if issue := finding.get("issue"):
        lines += [f"Related upstream issue: [{issue['status']}]({issue['url']})", ""]
    created = str(doc.get("created", ""))[:10]
    lines += [
        "---",
        "",
        f"Found with spantruth {doc.get('spantruth', 'unknown')} ({report.REPO_URL}) on {created}.",
    ]
    return "\n".join(lines) + "\n"


def notes(doc: dict, finding: dict) -> list[str]:
    """What stderr tells the user: the title, where to file it, and an upstream issue it has."""
    out = [
        f"Title: {title(finding)}",
        f"File it at: {tracker(doc['subjects'][finding['subject']])}",
    ]
    if issue := finding.get("issue"):
        fixed = issue.get("fixed_in")
        upgrade = f" Fixed in {', '.join(fixed)}: upgrade instead." if fixed else ""
        out.append(
            f"Already tracked upstream: {issue['url']} ({issue['status']}).{upgrade} Add to that "
            "issue rather than open a new one."
        )
    return out


def main(path: Path, name: str | None) -> int:
    """List the findings, or print one as an issue body. Exit 0, or raise IssueError."""
    doc = load(path)
    if name is None:
        print(listing(doc, path))
        return 0
    try:
        finding = select(doc, name)
    except IssueError as exc:
        raise IssueError(f"{exc}\nList them: spantruth issue --results {path}") from None
    print(body(doc, finding), end="")
    for line in notes(doc, finding):
        print(line, file=sys.stderr)
    return 0
