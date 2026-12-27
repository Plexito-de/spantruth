"""A setup that raises only at the latest release is held for review, not shown as a failure."""

import json
import subprocess

from spantruth import cli, setupreview
from spantruth.checks import Check

TRACE = "Traceback (most recent call last):\nTypeError: Unknown option 'send_default_pii'"


def raised(detail: str = TRACE) -> dict:
    check = Check("subject.instrument", "inconclusive", detail=detail).as_dict()
    return {"verdict": "inconclusive", "checks": [check]}


def graded() -> dict:
    return {"verdict": "pass", "checks": [Check("span.ended", "pass").as_dict()]}


def doc(cells: dict, versions: dict | None = None) -> dict:
    return {"subjects": {"sentry": {"cells": cells, "versions": versions or {"sentry-sdk": "3"}}}}


def test_a_raised_setup_is_held_for_review():
    latest = doc({"a/one": raised(), "a/two": graded()})
    assert setupreview.mark(latest, known=[]) == [("sentry", "a/one")]
    cell = latest["subjects"]["sentry"]["cells"]["a/one"]
    (check,) = cell["checks"]
    assert check["id"] == "subject.instrument_review"
    assert cell["verdict"] == check["verdict"] == "inconclusive"
    assert check["detail"] == TRACE
    # The rule blames nobody: it names our own setup code beside the library's.
    assert "spantruth's own setup code" in check["rule"]
    assert latest["subjects"]["sentry"]["cells"]["a/two"] == graded()


def test_a_known_issue_for_the_setup_keeps_the_finding():
    known = [{"subject": "sentry", "scenarios": ["a/one"], "check": "subject.instrument"}]
    latest = doc({"a/one": raised()})
    assert setupreview.mark(latest, known=known) == []
    assert latest["subjects"]["sentry"]["cells"]["a/one"]["checks"][0]["id"] == "subject.instrument"
    other = [{"subject": "sentry", "scenarios": ["a/one"], "check": "span.ended"}]
    assert setupreview.mark(latest, known=other) == [("sentry", "a/one")]


def held(*sids: str, detail: str = TRACE, mode: str = "latest") -> dict:
    found = doc({sid: raised(detail) for sid in sids}, {"sentry-sdk": "3.1.0"})
    setupreview.mark(found, known=[])
    return found | {"mode": mode}


def both(latest: dict, pinned: dict | None = None) -> dict:
    return {"pinned": pinned or doc({"a/one": graded()}), "latest": latest}


def issue(number: int, body: str) -> dict:
    return {"number": number, "title": "Setup review: sentry", "body": body}


def test_the_plan_opens_one_issue_per_subject_with_the_cells_and_the_error():
    (action,) = setupreview.plan(both(held("a/two", "a/one")), [])
    assert action.kind == "open" and action.number is None
    assert action.title == "Setup review: sentry"
    body = action.body
    assert body.startswith("<!-- spantruth:setup-review:sentry -->")
    assert body.index("`a/one`, at the latest versions") < body.index("`a/two`")
    assert "`sentry-sdk 3.1.0`" in body
    assert "Unknown option 'send_default_pii'" in body
    assert "known_issues.toml" in body and "subject.instrument" in body


def test_the_plan_edits_a_changed_issue_and_leaves_an_unchanged_one():
    (opened,) = setupreview.plan(both(held("a/one")), [])
    assert setupreview.plan(both(held("a/one")), [issue(7, opened.body)]) == []
    (edit,) = setupreview.plan(both(held("a/one", "a/two")), [issue(7, opened.body)])
    assert (edit.kind, edit.number) == ("edit", 7)


def test_the_plan_closes_the_issue_when_the_setup_works_again():
    (opened,) = setupreview.plan(both(held("a/one")), [])
    unrelated = {"number": 9, "title": "Other", "body": "no marker"}
    (close,) = setupreview.plan(both(doc({"a/one": graded()})), [issue(7, opened.body), unrelated])
    assert (close.kind, close.number) == ("close", 7)
    assert "works again" not in close.body


def test_a_cell_held_at_both_versions_says_so():
    (action,) = setupreview.plan(both(held("a/one"), held("a/one", mode="pinned")), [])
    assert "`a/one`, at the pinned and latest versions" in action.body
    assert "spantruth run --subject sentry" in action.body


def test_a_subject_whose_environment_failed_keeps_its_issue():
    (opened,) = setupreview.plan(both(held("a/one")), [])
    failed = {"subjects": {"sentry": {"cells": {}, "error": "environment build failed"}}}
    assert setupreview.plan(both(failed), [issue(7, opened.body)]) == []


def test_the_error_stays_inside_its_fence_and_is_cut():
    found = held("a/one", detail="x" * 5000 + "~~~~\n@someone")
    body = setupreview.plan(both(found), [])[0].body
    fenced = body.split("~~~~text\n", 1)[1].split("\n~~~~", 1)[0]
    assert "@someone" in fenced and "~~~~" not in fenced
    assert len(fenced) <= setupreview.ERROR_CHARS


def test_a_longer_tilde_run_does_not_leave_a_fence():
    found = held("a/one", detail="~~~~~~~\n@someone")
    body = setupreview.plan(both(found), [])[0].body
    fenced = body.split("~~~~text\n", 1)[1].split("\n~~~~", 1)[0]
    assert "@someone" in fenced and "~~~~" not in fenced


def test_the_command_runs_the_plan_with_gh(tmp_path, monkeypatch):
    results = tmp_path / "latest.json"
    results.write_text(json.dumps(held("a/one")))
    calls: list[list[str]] = []

    def fake(args, **kwargs):
        calls.append(args)
        out = "[]" if args[1:3] == ["issue", "list"] else ""
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(setupreview.subprocess, "run", fake)
    args = ["setup-review", "--results", str(results), "--repo", "o/r", "--assignee", "me"]
    assert cli.main(args) == 0
    assert calls[0][:3] == ["gh", "issue", "list"]
    assert calls[0][calls[0].index("--author") + 1] == "github-actions[bot]"
    assert calls[1][:3] == ["gh", "issue", "create"] and "o/r" in calls[1]
    assert calls[1][calls[1].index("--assignee") + 1] == "me"


def test_the_command_fails_when_gh_fails(tmp_path, monkeypatch):
    results = tmp_path / "latest.json"
    results.write_text(json.dumps(held("a/one")))

    def fake(args, **kwargs):
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="HTTP 403")

    monkeypatch.setattr(setupreview.subprocess, "run", fake)
    assert cli.main(["setup-review", "--results", str(results), "--repo", "o/r"]) == 1


def test_run_review_setup_holds_the_cell_in_the_written_results(tmp_path, monkeypatch, capsys):
    latest = doc({"anthropic/basic": raised()})
    latest |= {"scenarios": {}, "mode": "latest"}
    monkeypatch.setattr(cli.runner, "run", lambda *a, **k: latest)
    out = tmp_path / "latest.json"
    args = ["run", "--latest", "--review-setup", "--subject", "sentry"]
    cli.main([*args, "--scenario", "anthropic/basic", "--out", str(out)])
    written = json.loads(out.read_text())["subjects"]["sentry"]["cells"]["anthropic/basic"]
    assert written["checks"][0]["id"] == "subject.instrument_review"
    assert "held for review: sentry anthropic/basic" in capsys.readouterr().err


def test_an_unreadable_results_file_fails_with_one_line(tmp_path, capsys):
    args = ["setup-review", "--results", str(tmp_path / "gone.json"), "--repo", "o/r"]
    assert cli.main(args) == 1
    assert "cannot read" in capsys.readouterr().err


def test_review_setup_does_not_mix_with_expectation_files(capsys):
    args = ["run", "--review-setup", "--subject", "sentry", "--write-expect", "x.toml"]
    assert cli.main(args) == 2
    assert "--review-setup" in capsys.readouterr().err
