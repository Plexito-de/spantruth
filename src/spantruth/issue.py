"""`spantruth issue`: one finding of a results document as an issue body for the library's tracker.

It reads what `doctor` or `run` wrote and prints Markdown that a user reads and files. It posts
nothing, and it runs nothing.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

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
# Anybody can install from a URL with one of these schemes on one of these public hosts, once it
# has no user or password. Any other host can be a company's own server.
SHARED_SCHEMES = {"http", "https", "ssh", "git"}
PUBLIC_HOSTS = {
    "github.com",
    "gitlab.com",
    "bitbucket.org",
    "codeberg.org",
    "files.pythonhosted.org",
}
# The fragment keys that pip and uv read from a direct URL.
FRAGMENT_KEYS = {"subdirectory", "egg"}
WITHHELD = "a local checkout or another source that this body leaves out"
GITHUB_REPO = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?")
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
    # A traceback names files in the user's home directory, for example in spantruth's cache.
    text = str(value)
    home = str(Path.home())
    if home not in ("", "/", "~"):
        # The whole directory only: /home/ann must not turn /home/anna into ~a.
        text = re.sub(rf"{re.escape(home)}(?![\w.-])", "~", text)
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


def _requirements(subject: dict) -> tuple[list[str], list[str]]:
    """One requirement per installed package, and the packages whose source the body leaves out.

    A version with a colon is a URL, since a release version has none. A URL that anybody can
    install from keeps its commit and loses its user and password, where a token can sit
    (`https://x-access-token:<token>@github.com/...`). A query, or a fragment with more than the
    keys pip reads, can hold a token too (a presigned link), so such a URL is left out. Any other
    source, a local checkout above all, is a path on the user's machine. A package left out is
    named alone, so `doctor` still finds the library, and it installs the version that the subject
    pins.
    """
    reqs: list[str] = []
    withheld: list[str] = []
    for name, version in sorted(subject.get("versions", {}).items()):
        if ":" not in version:
            reqs.append(f"{name}=={version}")
            continue
        try:
            url = urlsplit(version)
        except ValueError:
            url = None
        if url is not None and _shareable(url):
            host = url.netloc.rpartition("@")[2]
            reqs.append(f"{name} @ {urlunsplit(url._replace(netloc=host))}")
        else:
            reqs.append(name)
            withheld.append(name)
    return reqs, withheld


def _shareable(url: SplitResult) -> bool:
    """Whether anybody can install from the URL once its user and password are gone."""
    keys = {part.partition("=")[0] for part in url.fragment.split("&") if part}
    return (
        url.scheme.rpartition("+")[2] in SHARED_SCHEMES
        and url.hostname in PUBLIC_HOSTS
        and not url.query
        and keys <= FRAGMENT_KEYS
    )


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
