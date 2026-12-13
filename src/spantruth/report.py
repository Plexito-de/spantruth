"""Render a results document as Markdown or as one static HTML page."""

from __future__ import annotations

import re
import shlex
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

from . import bugclasses, impact, paths

KNOWN = paths.data("known_issues.toml")

MARK = {
    "pass": "✅ pass",
    "missing": "🟡 missing",
    "wrong": "❌ wrong",
    "lost": "🕳️ lost",
    "broken": "💥 broken",
    "inconclusive": "❔ inconclusive",
    "n/a": "·",
}
LEGEND = {
    "pass": "every graded value matches the wire",
    "missing": "the span ended without a value the wire carried",
    "wrong": "a reported value does not match the wire",
    "lost": "the span never ended, so no backend ever receives it",
    "broken": "the application saw something different from an uninstrumented run",
    "inconclusive": "the cell could not be graded: the harness could not run it, the "
    "library's setup raised, or a setup raised and waits for a maintainer's review",
}

NOT_GRADED = ("inconclusive", "n/a")
# The people behind an upstream issue, as the key in known_issues.toml and the words before the
# login. Credit goes to people, never to a vendor.
CREDIT = (("reported_by", "reported by"), ("fixed_by", "fixed by"))

# An absolute address: the action's HTML report is an artifact, with no page beside it.
REPO_URL = "https://github.com/Plexito-de/spantruth"
SITE_URL = "https://plexito-de.github.io/spantruth/"
BUGS_URL = SITE_URL + "bugs.html"
# A subject name that is safe as it is in a file name and in an address.
SITE_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")


def _subjects(doc: dict) -> list[str]:
    # Libraries first, controls last, each group in name order. No ranking.
    return sorted(doc["subjects"], key=lambda n: (doc["subjects"][n]["kind"] == "control", n))


STATUSES = ("reported", "disputed", "fixed-upstream")
# The first release that has the fix: a package name and `>=` or `==` that version.
FIXED_IN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\s*(>=|==)\s*[0-9][A-Za-z0-9.+!-]*")
# The keys a fixed-upstream entry has, and any other entry has not.
FIX_KEYS = ("fixed_on", "fixed_in", "fix_url", "fixed_by")
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
# A GitHub login: letters, digits and single hyphens, at most 39 characters.
LOGIN = re.compile(r"[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}")


def _check_issue(issue: dict[str, Any]) -> None:
    """Refuse an entry that a reader of `fixed_in` or of the dates would misread."""
    where = issue.get("url", "an entry")
    if not str(issue.get("url", "")).startswith("https://"):
        raise ValueError(f"known issue {where}: url must be an https address")
    if issue.get("status") not in STATUSES:
        raise ValueError(f"known issue {where}: status must be one of {', '.join(STATUSES)}")
    fixed = issue["status"] == "fixed-upstream"
    for key in FIX_KEYS:
        if (key in issue) != fixed:
            need = "needs" if fixed else "cannot have"
            raise ValueError(f"known issue {where}: a {issue['status']} entry {need} {key}")
    fixed_in = issue.get("fixed_in", [])
    if not isinstance(fixed_in, list) or not all(
        isinstance(s, str) and FIXED_IN.fullmatch(s) for s in fixed_in
    ):
        raise ValueError(f"known issue {where}: fixed_in must be a list such as ['pkg>=1.2.0']")
    for key in ("reported_by", "fixed_by"):
        if key in issue and not (isinstance(issue[key], str) and LOGIN.fullmatch(issue[key])):
            raise ValueError(f"known issue {where}: {key} must be a GitHub login")
    if "fix_url" in issue and not str(issue["fix_url"]).startswith("https://"):
        raise ValueError(f"known issue {where}: fix_url must be an https address")
    dates = {}
    for key in ("reported_on", "fixed_on"):
        if key not in issue:
            continue
        value = issue[key]
        try:
            if not (isinstance(value, str) and ISO_DATE.fullmatch(value)):
                raise ValueError
            dates[key] = date.fromisoformat(value)
        except ValueError:
            raise ValueError(
                f"known issue {where}: {key} must be a quoted date, YYYY-MM-DD"
            ) from None
    if len(dates) == 2 and dates["fixed_on"] < dates["reported_on"]:
        raise ValueError(f"known issue {where}: fixed_on is before reported_on")


def known_issues(path: Path = KNOWN) -> list[dict[str, Any]]:
    """The entries of known_issues.toml. Its header lists the optional keys."""
    issues = tomllib.loads(path.read_text()).get("issue", []) if path.exists() else []
    for issue in issues:
        _check_issue(issue)
    return issues


def _value(value: Any) -> str:
    """A list of words reads as words, and a list of records keeps its brackets."""
    if value is None:
        return "nothing"
    if isinstance(value, (list, tuple)):
        if not value:
            return "an empty list"
        if all(isinstance(v, (str, int, float)) for v in value):
            return ", ".join(map(str, value))
        return str(list(value))
    return str(value)


def finding_text(f: dict[str, Any]) -> str:
    """A finding in one line: what the wire said, what the telemetry said, and the detail."""
    parts = []
    if f.get("expected") is not None or f.get("got") is not None:
        parts.append(f"expected {_value(f.get('expected'))}, reported {_value(f.get('got'))}")
    if f.get("detail"):
        parts.append(f["detail"])
    return ": ".join(parts)


def finding_id(subject: str, scenario: str, check: str) -> str:
    """The anchor of one finding on the report. The same three values give the same anchor."""
    raw = f"{subject}--{scenario.replace('/', '--')}--{check}"
    return re.sub(r"[^A-Za-z0-9._-]", "-", raw)


def reproduce(subject: str, scenario: str) -> str:
    """The command that runs one cell again. `subject` is a built-in name or a directory path."""
    return f"spantruth run --subject {shlex.quote(subject)} --scenario {shlex.quote(scenario)}"


def findings(doc: dict, known: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Every check that did not pass, with its anchor, the command that reproduces it, the upstream
    issue that tracks it, if any, its bug class, and what the cell does to a cost figure."""
    known = known_issues() if known is None else known
    out = []
    for name in _subjects(doc):
        ref = doc["subjects"][name].get("ref") or name
        # Known issues describe the built-in subjects. A directory subject only shares a name.
        relevant = known if ref == name else []
        for sid, cell in doc["subjects"][name]["cells"].items():
            truth = doc["scenarios"].get(sid, {}).get("truth")
            cost = impact.cell_cost(truth, cell["checks"])
            for c in cell["checks"]:
                if c["verdict"] in ("pass", "n/a"):
                    continue
                issue = next(
                    (
                        k
                        for k in relevant
                        if k["subject"] == name and sid in k["scenarios"] and k["check"] == c["id"]
                    ),
                    None,
                )
                out.append(
                    {
                        "subject": name,
                        "scenario": sid,
                        **c,
                        "issue": issue,
                        "anchor": finding_id(name, sid, c["id"]),
                        "reproduce": reproduce(ref, sid),
                        "bug_class": (bug := bugclasses.classify(c)),
                        "cost": cost,
                        "class_cost": impact.class_cost(truth, cell["checks"], bug.id)
                        if bug
                        else None,
                    }
                )
    return out


def badges(doc: dict) -> dict[str, dict[str, Any]]:
    """A shields.io endpoint document per library: graded cells that pass, out of all graded.

    A cell the harness could not run (`inconclusive`) or that does not apply (`n/a`) is not graded.
    """
    out = {}
    for name in _subjects(doc):
        subject = doc["subjects"][name]
        if subject["kind"] == "control":
            continue
        graded = [c["verdict"] for c in subject["cells"].values() if c["verdict"] not in NOT_GRADED]
        passed = graded.count("pass")
        out[name] = {
            "schemaVersion": 1,
            "label": "spantruth",
            "message": f"{passed}/{len(graded)} pass",
            "color": "brightgreen" if graded and passed == len(graded) else "orange",
        }
    return out


def site_libraries(*docs: dict) -> list[str]:
    """The libraries with a page on the site: built-in subjects that are not controls.

    A directory subject only shares a name with a built-in one, so it gets no page.
    """
    names = set()
    for doc in docs:
        for name, subject in doc["subjects"].items():
            built_in = (subject.get("ref") or name) == name
            if subject["kind"] != "control" and built_in and SITE_NAME.fullmatch(name):
                names.add(name)
    return sorted(names)


def library_url(name: str) -> str:
    return f"{SITE_URL}libraries/{name}.html"


def badge_image(name: str) -> str:
    """The shields.io image for the endpoint document that the nightly run publishes."""
    return f"https://img.shields.io/endpoint?url={SITE_URL}badges/{name}.json"


def badge_markdown(name: str) -> str:
    """The Markdown a maintainer pastes into a README: the badge, linked to the library's page."""
    return f"[![spantruth]({badge_image(name)})]({library_url(name)})"


def _link(issue: dict | None) -> str:
    return f"[{issue['status']}]({issue['url']})" if issue else "—"


def _cell(text: Any) -> str:
    """Text for one Markdown table cell: a pipe or a newline from a library cannot end the cell."""
    return str(text).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _code(text: str) -> str:
    """A Markdown code span that no backtick in `text` can close, so the text stays text."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if longest else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _fence(text: str) -> str:
    """A fenced block that no backtick run in `text` can close, for multi-line text."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def bug_link(bug: bugclasses.BugClass | None) -> str:
    """A Markdown link to the class on the page of bug classes, or a dash for no class."""
    return f"[{bug.id} {bug.name}]({BUGS_URL}#{bug.id})" if bug else "—"


def _bug(finding: dict[str, Any]) -> str:
    return bug_link(finding["bug_class"])


def _fmt(value: Any) -> str:
    return "—" if value is None else _cell(_code(str(value)))


def markdown(doc: dict) -> str:
    names = _subjects(doc)
    lines = [
        f"spantruth {doc['spantruth']}, {doc['mode']} versions, {doc['created']}",
        *(f"with {spec}" for spec in doc.get("overrides", [])),
        "",
        "| Scenario | " + " | ".join(_cell(n) for n in names) + " |",
        "| --- | " + " | ".join("---" for _ in names) + " |",
    ]
    for sid in doc["scenarios"]:
        row = [
            MARK.get(doc["subjects"][n]["cells"].get(sid, {}).get("verdict", "n/a"), "?")
            for n in names
        ]
        lines.append(f"| `{sid}` | " + " | ".join(row) + " |")
    lines += ["", *(f"- {MARK[k]}: {v}" for k, v in LEGEND.items())]
    found = findings(doc)
    if found:
        lines += [
            "",
            "| Subject | Scenario | Check | Bug | Verdict | Expected | Reported | Read from | Note "
            "| Upstream |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for f in found:
            lines.append(
                f"| {_cell(f['subject'])} | `{f['scenario']}` | {f['id']} | {_bug(f)} | "
                f"{f['verdict']} | "
                f"{_fmt(f['expected'])} | {_fmt(f['got'])} | {_fmt(f['where'])} | "
                f"{_cell(_code(f['detail'][:160])) if f['detail'] else ''} | "
                f"{_link(f['issue'])} |"
            )
    errors = {n: s["error"] for n, s in doc["subjects"].items() if s.get("error")}
    lines += [f"\n{_cell(n)}:\n\n{_fence(e)}" for n, e in errors.items()]
    return "\n".join(lines)


def comment_marker(subject: str) -> str:
    """The first line of a comment, so that a later run finds and updates the same comment."""
    return f"<!-- spantruth:{re.sub(r'[^A-Za-z0-9._]', '_', subject)} -->"


def _difference_rows(result: dict, differences: list) -> list[str]:
    """One table row per changed check, with the bug class that the check belongs to."""
    rows = []
    for d in differences:
        cell = result["cells"].get(d.scenario, {})
        record = next((c for c in cell.get("checks", ()) if c["id"] == d.check), None)
        bug = bugclasses.classify(record or {"id": d.check})
        name = bug_link(bug)
        if d.expected is None:
            change = f"newly failing: {d.got}"
        elif d.got is None:
            change = f"now passes, was {d.expected}"
        else:
            change = f"{d.got}, was {d.expected}"
        rows.append(f"| `{d.scenario}` | `{d.check}` | {name} | {change} |")
    return rows


def comment(doc: dict, subject: str, differences: list | None = None, link: str = "") -> str:
    """A short pull request comment for one subject. `differences` is None with no expectation file.

    Titles, values and details come from the library under test, so they stay out of the comment.
    Scenario IDs, check IDs and verdicts come from spantruth's own lists.
    """
    result = doc["subjects"][subject]
    graded = [c["verdict"] for c in result["cells"].values() if c["verdict"] not in NOT_GRADED]
    passed = graded.count("pass")
    lines = [comment_marker(subject), f"### spantruth: {_code(subject)}", ""]
    if result.get("error") or any(c["verdict"] == "inconclusive" for c in result["cells"].values()):
        lines += ["⚠️ spantruth could not run every cell, so this result is incomplete.", ""]
    if differences is None:
        lines.append(f"{passed} of {len(graded)} cells pass.")
    elif not differences:
        lines.append(f"No change from the expectation file. {passed} of {len(graded)} cells pass.")
    else:
        count = len(differences)
        lines += [
            f"{count} check{'' if count == 1 else 's'} changed from the expectation file. "
            f"{passed} of {len(graded)} cells pass.",
            "",
            "| Scenario | Check | Bug | Change |",
            "| --- | --- | --- | --- |",
            *_difference_rows(result, differences),
        ]
    found = [f for f in findings(doc) if f["subject"] == subject and f["bug_class"]]
    seen = sorted({f["bug_class"].id for f in found})
    if seen and not differences:
        names = ", ".join(bug_link(bugclasses.BY_ID[i]) for i in seen)
        lines += ["", f"Bug classes in this run: {names}."]
    lines += ["", comment_footer(link)]
    return "\n".join(lines) + "\n"


def comment_footer(link: str) -> str:
    """The last line of every pull request comment. Only a web address becomes a link."""
    details = f"[Details]({link}). " if link.startswith(("https://", "http://")) else ""
    return (
        f"{details}Checked by [spantruth](https://github.com/Plexito-de/spantruth), which compares "
        "what a library reports with what the provider sent."
    )


def html(doc: dict) -> str:
    from .site import render

    return render(doc)


def bugs_html(doc: dict, findings_page: str = "index.html") -> str:
    from .site import render_bugs

    return render_bugs(doc, findings_page)


def bug_pages(doc: dict) -> dict[str, str]:
    """The pages that `--bugs` writes beside the bug page, by path from its directory."""
    from .site import render_choose, render_class, render_fixes, render_method, sitemap

    known = known_issues()
    return {
        "fixes.html": render_fixes(known),
        "choose.html": render_choose(doc),
        "method.html": render_method(doc, known),
        **{
            f"bugs/{bugclasses.slug(c)}.html": render_class(doc, c, known)
            for c in bugclasses.CLASSES
        },
        "sitemap.xml": sitemap(site_libraries(doc)),
    }


def library_pages(pinned: dict, latest: dict | None = None) -> dict[str, str]:
    """One page per library, by path from the site's root, from the pinned and the latest run."""
    from .site import render_library

    known = known_issues()
    docs = [d for d in (pinned, latest) if d is not None]
    return {
        f"libraries/{name}.html": render_library(name, pinned, latest, known, node=_on_node(name))
        for name in site_libraries(*docs)
    }


def _on_node(name: str) -> bool:
    """Whether a built-in subject of this name runs on Node.js, where `doctor` cannot see it."""
    from . import subjects

    try:
        return subjects.load(name).driver == "node"
    except subjects.SubjectError:
        return False
