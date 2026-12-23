"""Hold every setup that raises for review, and keep one issue per subject.

The run cannot tell whose code raised: the library's documented setup, or spantruth's own setup
code in `subjects/`, which a new release can leave behind. So the report does not show the failure
as the library's until a maintainer checks it. The maintainer's verdict is an entry in
`known_issues.toml` with the check `subject.instrument`: then the finding shows again.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from typing import Any

from .rules import RULES

RAISED = "subject.instrument"
REVIEW = "subject.instrument_review"
ERROR_CHARS = 1500
FENCE = "~~~~"
REPORT = "https://plexito-de.github.io/spantruth/"


def _raised(cell: dict[str, Any]) -> bool:
    return any(c["id"] == RAISED for c in cell["checks"])


def _known(known: list[dict[str, Any]], subject: str, sid: str) -> bool:
    return any(
        k["subject"] == subject and sid in k["scenarios"] and k["check"] == RAISED for k in known
    )


def mark(doc: dict[str, Any], known: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Turn `subject.instrument` into `subject.instrument_review`, unless a known issue confirms it.

    Changes `doc` in place, and returns the (subject, scenario) pairs it changed.
    """
    rule, url = RULES[REVIEW]
    changed = []
    for name, result in doc["subjects"].items():
        for sid, cell in result["cells"].items():
            if not _raised(cell) or _known(known, name, sid):
                continue
            for check in cell["checks"]:
                if check["id"] == RAISED:
                    check.update(id=REVIEW, rule=rule, rule_url=url)
            changed.append((name, sid))
    return changed


@dataclass(frozen=True)
class Action:
    kind: str  # open, edit or close
    number: int | None
    title: str
    body: str


def marker(subject: str) -> str:
    return f"<!-- spantruth:setup-review:{subject} -->"


def _error(detail: str) -> str:
    """The end of the error, where the exception is. It goes inside a fence, so a mention or a
    link in the library's text notifies and renders nothing."""
    # Space out every whole run: replacing FENCE alone left a fence in a run of seven.
    return re.sub(r"~{3,}", lambda m: " ".join(m[0]), detail.rstrip())[-ERROR_CHARS:]


def _held(result: dict[str, Any]) -> list[str]:
    return sorted(
        sid
        for sid, cell in result["cells"].items()
        if any(c["id"] == REVIEW for c in cell["checks"])
    )


def _body(subject: str, results: dict[str, dict[str, Any]]) -> str:
    held = {mode: _held(r) for mode, r in results.items()}
    sids = sorted({sid for found in held.values() for sid in found})
    modes = {sid: " and ".join(m for m in results if sid in held[m]) for sid in sids}
    first_mode, first = next((m, found[0]) for m, found in held.items() if found)
    detail = next(
        c["detail"] for c in results[first_mode]["cells"][first]["checks"] if c["id"] == REVIEW
    )
    versions = "\n".join(
        f"- {mode}: " + ", ".join(f"`{k} {v}`" for k, v in sorted(r.get("versions", {}).items()))
        for mode, r in results.items()
    )
    cells = "\n".join(f"- `{sid}`, at the {modes[sid]} versions" for sid in sids)
    latest = " --latest" if first_mode == "latest" else ""
    return f"""{marker(subject)}
The setup of `{subject}` raises, so the [report]({REPORT}) does not grade these cells until a \
maintainer checks whose code fails:

{cells}

Versions:

{versions}

The error of `{first}` at the {first_mode} versions:

{FENCE}text
{_error(detail)}
{FENCE}

What to do:

1. Run `spantruth run{latest} --subject {subject} --scenario {first}`.
2. If spantruth's setup code in `subjects/{subject}/` is out of date, fix it. This issue closes \
after the next report run.
3. If the library broke its own documented setup, report that upstream. Then add the report to \
`known_issues.toml` with the check `subject.instrument`, and the report shows the finding again.
"""


def plan(docs: dict[str, dict[str, Any]], open_issues: list[dict[str, Any]]) -> list[Action]:
    """The issues to open, edit and close, so each subject with held cells has exactly one.

    `docs` maps a mode, such as pinned or latest, to its results document. A subject whose
    environment did not build in any of them keeps its issue as it is: its cells are unknown.
    """
    names = sorted({name for d in docs.values() for name in d["subjects"]})
    mine = {}
    for issue in open_issues:
        for name in names:
            if issue.get("body", "").startswith(marker(name)):
                mine[name] = issue
    actions = []
    for name in names:
        results = {mode: d["subjects"][name] for mode, d in docs.items() if name in d["subjects"]}
        if any(r.get("error") for r in results.values()):
            continue
        issue = mine.get(name)
        title = f"Setup review: {name}"
        if any(_held(r) for r in results.values()):
            body = _body(name, results)
            if issue is None:
                actions.append(Action("open", None, title, body))
            elif issue["body"].strip() != body.strip():
                actions.append(Action("edit", issue["number"], title, body))
        elif issue is not None:
            text = f"No cell of `{name}` is held for review any more."
            actions.append(Action("close", issue["number"], title, text))
    return actions


def _gh(args: list[str], stdin: str | None = None) -> str:
    proc = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])} failed: {proc.stderr.strip()[-500:]}")
    return proc.stdout


def _load(results: str) -> dict[str, Any]:
    if results.startswith("https://"):
        with urllib.request.urlopen(results, timeout=60) as response:
            return json.loads(response.read())
    with open(results, encoding="utf-8") as f:
        return json.load(f)


def main(results: list[str], repo: str, assignee: str = "", dry_run: bool = False) -> int:
    docs = {}
    for source in results:
        try:
            doc = _load(source)
        except (OSError, ValueError) as exc:  # URLError is an OSError
            print(f"spantruth: cannot read {source}: {exc}", file=sys.stderr)
            return 1
        docs[doc.get("mode", source)] = doc
    # Only the workflow's own issues: a person cannot close one by pasting the marker. The filter
    # takes the bot's login; `app/github-actions`, which the JSON shows, matches nothing.
    listing = [
        "issue", "list", "--repo", repo, "--state", "open", "--author", "github-actions[bot]",
        "--limit", "200", "--json", "number,title,body",
    ]  # fmt: skip
    # An assignee gets a mail for a new issue, whatever their watch setting is.
    assign = ["--assignee", assignee] if assignee else []
    try:
        actions = plan(docs, json.loads(_gh(listing) or "[]"))
        for action in actions:
            print(f"{action.kind} {action.title} {action.number or ''}".rstrip())
            if dry_run:
                print(action.body)
            elif action.kind == "open":
                _gh(["issue", "create", "--repo", repo, "--title", action.title, *assign,
                     "--body-file", "-"], action.body)  # fmt: skip
            elif action.kind == "edit":
                _gh(["issue", "edit", str(action.number), "--repo", repo, "--body-file", "-"],
                    action.body)  # fmt: skip
            else:
                _gh(["issue", "close", str(action.number), "--repo", repo, "--comment",
                     action.body])  # fmt: skip
    except RuntimeError as exc:
        print(f"spantruth: {exc}", file=sys.stderr)
        return 1
    if not actions:
        print("setup review: nothing to change")
    return 0
