"""`spantruth issue` turns one finding of a results document into an upstream issue body."""

import json
import re

import pytest

from spantruth import cli, history, issue, report, subjects

TRUTH = {"request_model": "claude-sonnet-5-5", "input_tokens": 100, "output_tokens": 10}
ANCHOR = "openllmetry--anthropic--stream--tokens.single-report"
# A fixture, not a credential: the tests prove that it never reaches a body.
SECRET = "opensesame"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
REPO = "github.com/traceloop/openllmetry"
PUBLIC = f"git+https://{REPO}"
OTHER = f"git+https://github.com/Arize-ai/openinference@{COMMIT}"


def check(id_, verdict, expected=None, got=None, detail="", where=None):
    return {
        "id": id_,
        "verdict": verdict,
        "expected": expected,
        "got": got,
        "where": where,
        "detail": detail,
        "rule": "Usage is reported once per call.",
        "rule_url": "https://example.com/rule",
    }


def doc(cells=None):
    """A doctor results document: the library `openllmetry` and a control, on one scenario."""
    double = check("tokens.single-report", "wrong", 1, 2, "usage on 2 spans")
    return {
        "spantruth": "0.8.0",
        "created": "2026-12-08T10:00:00+00:00",
        "mode": "pinned",
        "python": "3.12",
        "semconv_genai": "6fd0d763",
        "command": "doctor",
        "scenarios": {
            "anthropic/stream": {
                "title": "Anthropic stream",
                "catches": "",
                "provider": "anthropic",
                "truth": TRUTH,
            },
        },
        "subjects": {
            "openllmetry": {
                "title": "OpenLLMetry",
                "homepage": "https://github.com/traceloop/openllmetry",
                "kind": "library",
                "notes": "",
                "ref": "openllmetry",
                "versions": {"anthropic": "2.4.0", "traceloop-sdk": "0.62.4"},
                "env": {"ANTHROPIC_OPEN_TELEMETRY": "true"},
                "cells": cells or {"anthropic/stream": {"verdict": "wrong", "checks": [double]}},
            },
            "control-double": {
                "title": "Control",
                "homepage": "https://github.com/Plexito-de/spantruth",
                "kind": "control",
                "notes": "",
                "ref": "control-double",
                "versions": {},
                "cells": {"anthropic/stream": {"verdict": "wrong", "checks": [double]}},
            },
        },
    }


def one(verdict, *checks):
    return {"anthropic/stream": {"verdict": verdict, "checks": list(checks)}}


def write(tmp_path, document):
    path = tmp_path / "doctor.json"
    path.write_text(json.dumps(document))
    return str(path)


def run(capsys, *argv):
    code = cli.main(["issue", *argv])
    out, err = capsys.readouterr()
    return code, out, err


def prose(markdown):
    """The text outside fenced blocks and code spans: what GitHub renders as Markdown."""
    text = re.sub(r"(?ms)^(`{3,})[^\n]*\n.*?^\1[ \t]*$", "", markdown)
    return re.sub(r"(`+)(?!`).*?(?<!`)\1(?!`)", "", text, flags=re.S)


@pytest.fixture(autouse=True)
def no_known(monkeypatch):
    monkeypatch.setattr(report, "known_issues", lambda *a, **k: [])


def test_no_name_lists_the_findings_with_their_anchors(tmp_path, capsys):
    path = write(tmp_path, doc())
    code, out, _ = run(capsys, "--results", path)
    assert code == 0
    assert path in out and "2026-12-08" in out
    (line,) = [line for line in out.splitlines() if ANCHOR in line]
    assert "ST02" in line and "OpenLLMetry" in line
    # A control has no tracker, so it is left out and counted.
    assert "control-double" not in out
    assert "1 in a control subject" in out


def test_the_list_leaves_out_inconclusive_cells_and_lists_a_subject_that_did_not_run(
    tmp_path, capsys
):
    stuck = check("span.ended", "inconclusive", detail="harness timeout")
    document = doc(one("inconclusive", stuck))
    document["subjects"]["openinference"] = {
        "title": "OpenInference",
        "homepage": "https://github.com/Arize-ai/openinference",
        "kind": "library",
        "notes": "",
        "error": "environment build failed: no wheel",
        "cells": {},
    }
    code, out, _ = run(capsys, "--results", write(tmp_path, document))
    assert code == 0
    assert "1 inconclusive" in out
    assert "openinference" in out and "environment build failed: no wheel" in out


def test_the_body_has_values_versions_rule_truth_and_provenance(tmp_path, capsys):
    code, out, err = run(capsys, "--results", write(tmp_path, doc()), ANCHOR)
    assert code == 0
    for part in (
        "`tokens.single-report`",
        "wrong",
        "`anthropic/stream`",
        "Anthropic stream",
        "Usage is reported once per call.",
        "https://example.com/rule",
        "`1`",
        "`2`",
        "usage on 2 spans",
        f"{report.BUGS_URL}#ST02",
        "anthropic==2.4.0",
        "traceloop-sdk==0.62.4",
        "ANTHROPIC_OPEN_TELEMETRY=true",
        "Python 3.12",
        "6fd0d763",
        '"input_tokens": 100',
        "spantruth 0.8.0",
        report.REPO_URL,
        "2026-12-08",
    ):
        assert part in out, part
    assert "https://github.com/traceloop/openllmetry/issues/new" in err
    assert "Title: tokens.single-report is wrong on anthropic/stream" in err


def test_an_absent_value_is_written_absent(tmp_path, capsys):
    missing = check("finish_reasons", "missing", expected="['end_turn']")
    _, out, _ = run(
        capsys, "--results", write(tmp_path, doc(one("missing", missing))), "openllmetry"
    )
    assert "- Expected: `['end_turn']`" in out
    assert "- Reported: absent" in out
    assert "—" not in out


def test_a_lost_span_has_no_values_to_compare(tmp_path, capsys):
    lost = check("span.ended", "lost", detail="never ended: anthropic.chat")
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", lost))), "openllmetry")
    assert "Expected" not in out and "Reported" not in out and "Read from" not in out
    assert "`never ended: anthropic.chat`" in out
    assert report.LEGEND["lost"] in out


def test_reproduce_of_a_doctor_result_runs_doctor_on_the_same_versions(tmp_path, capsys):
    _, out, _ = run(capsys, "--results", write(tmp_path, doc()), ANCHOR)
    # In a new directory: the maintainer's own requirements.txt stays as it is.
    assert (
        'cd "$(mktemp -d)"\n'
        "printf '%s\\n' anthropic==2.4.0 traceloop-sdk==0.62.4 > requirements.txt\n"
        "ANTHROPIC_OPEN_TELEMETRY=true uvx spantruth@0.8.0 doctor requirements.txt "
        "--scenario anthropic/stream\n"
    ) in out


def test_reproduce_installs_a_git_override_from_its_commit(tmp_path, capsys):
    document = doc()
    del document["command"]
    git = f"{PUBLIC}@{COMMIT}#subdirectory=packages/traceloop-sdk"
    document["subjects"]["openllmetry"]["versions"]["traceloop-sdk"] = git
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert f"--with anthropic==2.4.0 --with 'traceloop-sdk @ {git}'" in out
    assert f"`traceloop-sdk @ {git}`" in out
    assert "traceloop-sdk==git" not in out


@pytest.mark.parametrize(
    "source, shown",
    [
        # A user, a password or a token in front of the host goes. The repository is public.
        (f"git+https://someone:{SECRET}@{REPO}@{COMMIT}", f"{PUBLIC}@{COMMIT}"),
        (f"GIT+HTTPS://{SECRET}@GitHub.com/Traceloop/OpenLLMetry.git@{COMMIT.upper()}", ""),
        # An ssh source becomes the https form of the same commit, which anybody can install.
        (f"git+ssh://git@{REPO}.git@{COMMIT}#subdirectory=packages/x", "#subdirectory=packages/x"),
        (f"git+ssh://git:{SECRET}@{REPO}@{COMMIT}", ""),
        # The repository of another built-in subject.
        (f"git+https://github.com/arize-ai/openinference@{COMMIT}", OTHER),
    ],
)
def test_a_commit_of_a_built_in_repository_is_a_public_source(tmp_path, capsys, source, shown):
    # The body rebuilds the address from spantruth's own table: the commit is the user's only text.
    shown = shown if shown.startswith("git+") else f"{PUBLIC}@{COMMIT}{shown}"
    document = doc()
    del document["command"]
    document["subjects"]["openllmetry"]["versions"]["traceloop-sdk"] = source
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert f"--with 'traceloop-sdk @ {shown}'" in out
    assert f"`traceloop-sdk @ {shown}`" in out
    assert SECRET not in out and "ssh" not in out and "a local checkout" not in out


@pytest.mark.parametrize(
    "source, private",
    [
        # github.com hosts private repositories too: only a built-in subject's repository stays.
        (
            f"git+https://x-access-token:{SECRET}@github.com/acme-org/secret-fork.git@{COMMIT}",
            "acme",
        ),
        (f"git+https://github.com/acme-org/secret-fork@{COMMIT}", "secret-fork"),
        (f"git+ssh://git@github.com/acme-org/secret-fork.git@{COMMIT}", "acme"),
        (f"git+https://github.com/someone/openllmetry@{COMMIT}", "someone"),
        # A branch or a tag is the user's text. `uv pip freeze` writes the full commit.
        (f"{PUBLIC}@customer-acme-hotfix", "acme"),
        (f"{PUBLIC}@{COMMIT[:12]}", COMMIT[:12]),
        # A path that leaves the repository.
        (f"{PUBLIC}/../../acme-org/secret-fork@{COMMIT}", "acme"),
        (f"{PUBLIC}/tree/acme-branch@{COMMIT}", "acme"),
        (f"{PUBLIC}@{COMMIT}#subdirectory=../../acme-secret", "acme"),
        # A presigned or token link carries the secret in its query or its fragment.
        (f"https://{REPO}/archive/main.zip?token={SECRET}", SECRET),
        (f"{PUBLIC}@{COMMIT}?token={SECRET}", SECRET),
        (f"{PUBLIC}@{COMMIT}#subdirectory=p&k={SECRET}", SECRET),
        (f"{PUBLIC}@{COMMIT}#egg={SECRET}", SECRET),
        # Another host, a port, or a name that only starts or ends like github.com.
        (f"git+https://gitlab.acme-internal.corp/team/secret-fork.git@{COMMIT}", "acme"),
        (f"git+https://github.com:8443/traceloop/openllmetry@{COMMIT}", "8443"),
        (f"git+https://github.com.acme.example/traceloop/openllmetry@{COMMIT}", "acme"),
        (f"git+https://acme.example#@{REPO}@{COMMIT}", "acme"),
        (f"git+https://{SECRET}@acme.example@{REPO}@{COMMIT}", "acme"),
        # Any other kind of source.
        ("https://files.pythonhosted.org/packages/ab/cd/acme_build-1.0-py3-none-any.whl", "acme"),
        (f"https://{REPO}/archive/{COMMIT}.zip", "archive"),
        (f"git+http://{REPO}@{COMMIT}", "git+http:"),
        (f"git+file:///home/someone/src/r@{COMMIT}", "/home/someone"),
        ("file:///home/someone/src/r", "/home/someone"),
        (f"svn+svn://{SECRET}.example/r", SECRET),
        # A version with a local label is a private build: no public index has it.
        ("0.62.4+acme.7", "acme"),
    ],
)
def test_any_other_source_stays_off_the_issue(tmp_path, capsys, source, private):
    document = doc()
    del document["command"]
    document["subjects"]["openllmetry"]["versions"]["traceloop-sdk"] = source
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert private not in out
    assert "- `traceloop-sdk`, from a local checkout or another source" in out
    assert "traceloop-sdk came from a local checkout or another source" in out
    assert "--with anthropic==2.4.0\n" in out


def test_the_table_of_public_repositories_holds_every_built_in_homepage():
    # A source stays in a body only when its repository is in this table.
    repos = issue._public_repos()
    assert repos[("traceloop", "openllmetry")] == "https://github.com/traceloop/openllmetry"
    assert repos[("arize-ai", "openinference")] == "https://github.com/Arize-ai/openinference"
    for name in subjects.all_names():
        homepage = subjects.load(name).homepage
        if match := issue.HOMEPAGE.fullmatch(homepage):
            assert (match[1].lower(), match[2].lower()) in repos, name
        else:
            assert "github.com" not in homepage, name


def test_a_local_checkout_stays_off_the_issue(tmp_path, capsys):
    document = doc()
    local = "file:///home/someone/src/openllmetry/packages/traceloop-sdk"
    document["subjects"]["openllmetry"]["versions"]["traceloop-sdk"] = local
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert "/home/someone" not in out
    assert "traceloop-sdk" in out and "a local checkout" in out
    # Named with no version: doctor still finds the library, and installs the subject's pin.
    assert "printf '%s\\n' anthropic==2.4.0 traceloop-sdk > requirements.txt" in out


def test_reproduce_of_a_latest_node_run_says_the_versions_can_differ(tmp_path, capsys):
    document = doc()
    del document["command"]
    document["mode"] = "latest"
    document["subjects"]["vercel-ai"] = document["subjects"].pop("openllmetry")
    document["subjects"]["vercel-ai"]["ref"] = "vercel-ai"
    _, out, _ = run(capsys, "--results", write(tmp_path, document), "vercel-ai")
    assert "run --subject vercel-ai --scenario anthropic/stream --latest\n" in out
    assert "today" in out


def test_reproduce_of_a_version_before_pypi_has_no_pin(tmp_path, capsys):
    document = doc()
    document["spantruth"] = "0.2.0"
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert "uvx spantruth doctor requirements.txt" in out
    assert "spantruth@" not in out
    assert "0.3.0" in out


def test_reproduce_of_a_run_result_pins_every_installed_package(tmp_path, capsys):
    document = doc()
    del document["command"]
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert (
        "uvx spantruth@0.8.0 run --subject openllmetry --scenario anthropic/stream "
        "--with anthropic==2.4.0 --with traceloop-sdk==0.62.4"
    ) in out
    assert "doctor requirements.txt" not in out


def test_reproduce_of_a_node_subject_takes_no_with(tmp_path, capsys):
    document = doc()
    del document["command"]
    document["subjects"]["vercel-ai"] = document["subjects"].pop("openllmetry")
    document["subjects"]["vercel-ai"]["ref"] = "vercel-ai"
    _, out, _ = run(capsys, "--results", write(tmp_path, document), "vercel-ai")
    assert "uvx spantruth@0.8.0 run --subject vercel-ai --scenario anthropic/stream\n" in out
    assert "--with" not in out


def test_reproduce_of_a_development_version_has_no_pin(tmp_path, capsys):
    document = doc()
    document["spantruth"] = "0.8.0.dev3+g1234"
    _, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert "uvx spantruth doctor requirements.txt" in out
    assert "0.8.0.dev3+g1234" in out and "not a release" in out


def test_a_finding_of_a_directory_subject_refuses(tmp_path, capsys):
    # The user's own code: no upstream tracker, and its title and packages can name the project.
    document = doc()
    document["subjects"]["openllmetry"]["ref"] = "/home/someone/secret-project/openllmetry"
    path = write(tmp_path, document)
    code, out, err = run(capsys, "--results", path, ANCHOR)
    assert code == 2 and "directory subject" in err
    assert out == ""
    _, listed, _ = run(capsys, "--results", path)
    assert ANCHOR not in listed and "1 in a directory subject" in listed


def test_the_home_directory_in_a_library_value_becomes_a_tilde(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", "/home/someone")
    trace = "Traceback:\n  File /home/someone/.cache/spantruth/envs/x/site.py, line 3"
    where = "/home/someone/.cache/spantruth/a.py, then /home/someoneelse/b.py"
    bad = check("span.ended", "lost", detail=trace, where=where)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", bad))), "openllmetry")
    assert "/home/someone/" not in out
    assert "~/.cache/spantruth/envs/x/site.py" in out and "~/.cache/spantruth/a.py" in out
    # Only the whole directory: another user's home that starts with the same name stays.
    assert "/home/someoneelse/b.py" in out and "~else" not in out


@pytest.mark.parametrize(
    "text, shown",
    [
        ("could not write to /home/someone.", "could not write to ~."),
        ("cwd is /home/someone", "cwd is ~"),
        ("in /home/someone, /home/someone-old/x and /home/someone.d/y", "in ~, ~-old/x and ~.d/y"),
        ("(/home/someone)", "(~)"),
    ],
)
def test_the_home_directory_is_replaced_wherever_it_ends(
    tmp_path, capsys, monkeypatch, text, shown
):
    # Only a letter, a digit or an underscore after it makes it another name.
    monkeypatch.setenv("HOME", "/home/someone")
    bad = check("span.ended", "lost", detail=text)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", bad))), "openllmetry")
    assert "someone" not in out
    assert shown in out


def test_a_home_directory_behind_a_link_is_replaced_in_both_forms(tmp_path, capsys, monkeypatch):
    real = tmp_path / "volumes" / "someone"
    real.mkdir(parents=True)
    link = tmp_path / "home"
    link.symlink_to(real)
    monkeypatch.setenv("HOME", str(link))
    bad = check("span.ended", "lost", detail=f"File {real}/a.py, then {link}/b.py")
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", bad))), "openllmetry")
    assert "File ~/a.py, then ~/b.py" in out


def test_the_directories_in_front_of_an_environment_stay_off_the_issue(
    tmp_path, capsys, monkeypatch
):
    # The cache can be outside the home directory (--cache, XDG_CACHE_HOME).
    monkeypatch.setenv("HOME", "/home/someone")
    trace = (
        'Traceback:\n  File "/srv/acme-team/cache/openllmetry-1a2b/lib/python3.12/site-packages/'
        'opentelemetry/a.py", line 3\n'
        "  File /home/someone/.cache/spantruth/x/lib/python3.12/site-packages/b.py, line 4\n"
        "  at run (/srv/acme-team/app/node_modules/ai/dist/index.js:10:5)\n"
        "  at file:///srv/acme-team/app/node_modules/x/node_modules/y/z.js:1:1\n"
        "  see /srv/mysite-packages/c.py and site-packages/d.py"
    )
    bad = check("span.ended", "lost", detail=trace)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", bad))), "openllmetry")
    assert "acme-team" not in out and "someone" not in out
    assert 'File "site-packages/opentelemetry/a.py", line 3' in out
    assert "File site-packages/b.py, line 4" in out
    assert "at run (node_modules/ai/dist/index.js:10:5)" in out
    assert "at file:node_modules/x/node_modules/y/z.js:1:1" in out
    # Only a whole directory name marks an environment.
    assert "see /srv/mysite-packages/c.py and site-packages/d.py" in out


def test_an_environment_path_with_a_space_or_in_a_list_stays_off_the_issue(tmp_path, capsys):
    trace = (
        'File "/opt/Acme Corp/venv/lib/python3.12/site-packages/x.py", line 1\n'
        "it's at '/opt/Acme Corp/app/node_modules/y/z.js'\n"
        "path: /srv/acme-a/lib/python3.12/site-packages:/srv/acme-b/node_modules/w"
    )
    bad = check("span.ended", "lost", detail=trace)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", bad))), "openllmetry")
    assert "Acme" not in out and "acme" not in out
    assert 'File "site-packages/x.py", line 1' in out
    assert "it's at 'node_modules/y/z.js'" in out
    assert "path: site-packages:node_modules/w" in out


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        # A relative path loses its directories too, and nothing is joined to the name.
        ('File "venv/lib/python3.12/site-packages/x.py"', 'File "site-packages/x.py"'),
        (
            "PYTHONPATH=venv/lib/site-packages:b/site-packages",
            "PYTHONPATH=site-packages:site-packages",
        ),
        ("see ./node_modules/x and ../../node_modules/y", "see node_modules/x and node_modules/y"),
        # A frame of Node.js is in round brackets, and its path can hold a space.
        ("at f (/opt/Acme Corp/app/node_modules/y/z.js:10:5)", "at f (node_modules/y/z.js:10:5)"),
        # The host and the port of a URL go with the directories, a query does not bring them back.
        ("https://dev.acme.internal:8443/static/node_modules/x.js", "https:node_modules/x.js"),
        ("https://acme.internal/go?to=/s/node_modules/x.js", "https:node_modules/x.js"),
        (r"C:\Users\acme\venv\Lib\site-packages\x.py", r"site-packages\x.py"),
        (r"C:\acme\a\site-packages;D:\acme\b\node_modules\w", r"site-packages;node_modules\w"),
        # A package directory inside an environment stays, in quotes and outside them.
        (
            "'/srv/acme/app/node_modules/a/node_modules/b/i.js'",
            "'node_modules/a/node_modules/b/i.js'",
        ),
        (
            "/srv/acme/node_modules/.pnpm/a@1.0.0/node_modules/a",
            "node_modules/.pnpm/a@1.0.0/node_modules/a",
        ),
        # A path in another word stays as it is. In quotes, the second path is cut like the first.
        (
            "POST /v1/messages failed in vendor/node_modules/x.js",
            "POST /v1/messages failed in node_modules/x.js",
        ),
        (
            '"/srv/acme/a/site-packages/x.py /srv/acme/b/node_modules/y.js"',
            '"site-packages/x.py node_modules/y.js"',
        ),
    ],
)
def test_a_path_into_an_environment_starts_at_the_package_directory(text, shown):
    assert issue._without_local_paths(text) == shown


def test_untrusted_library_text_stays_in_code(tmp_path, capsys):
    nasty = "``` @maintainer\n\n@everyone `x` <b>"
    bad = check("finish_reasons", "wrong", expected="stop", got=nasty, detail=nasty, where=nasty)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("wrong", bad))), "openllmetry")
    assert out.count("@maintainer") == 3
    rendered = prose(out)
    assert "@" not in rendered and "<b>" not in rendered
    # A fence that the text opened would swallow the rest of the body into one code block.
    for heading in ("## What the provider sent", "## Versions", "## Reproduce"):
        assert heading in rendered, heading


def test_a_long_detail_is_cut_and_the_body_stays_under_the_github_limit(tmp_path, capsys):
    long = check("span.ended", "lost", detail="trace line\n" * 20_000)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("lost", long))), "openllmetry")
    assert len(out) < 65_536
    assert "cut" in out


def test_a_run_of_backticks_cannot_grow_the_body_past_the_limit(tmp_path, capsys):
    # The fence around a value is one backtick longer than the longest run in it.
    ticks = "`" * 9_000
    bad = check("finish_reasons", "wrong", expected=ticks, got=ticks, detail=ticks, where=ticks)
    _, out, _ = run(capsys, "--results", write(tmp_path, doc(one("wrong", bad))), "openllmetry")
    assert len(out) < 65_536
    assert "## Reproduce" in prose(out)


def test_unknown_name_exits_2(tmp_path, capsys):
    path = write(tmp_path, doc())
    code, _, err = run(capsys, "--results", path, "nothing-like-this")
    assert code == 2
    assert f"spantruth issue --results {path}" in err


def test_ambiguous_prefix_lists_the_candidates(tmp_path, capsys):
    a = check("tokens.single-report", "wrong", 1, 2)
    b = check("finish_reasons", "wrong", "stop", None)
    document = doc(one("wrong", a, b))
    code, _, err = run(capsys, "--results", write(tmp_path, document), "openllmetry")
    assert code == 2
    assert ANCHOR in err and "openllmetry--anthropic--stream--finish_reasons" in err


def test_an_exact_anchor_wins_over_a_longer_one(tmp_path, capsys):
    a = check("tokens", "wrong", 1, 2)
    b = check("tokens.single-report", "wrong", 1, 2)
    document = doc(one("wrong", a, b))
    code, out, _ = run(
        capsys, "--results", write(tmp_path, document), "openllmetry--anthropic--stream--tokens"
    )
    assert code == 0
    assert "`tokens`" in out and "`tokens.single-report`" not in out


def test_an_exact_anchor_of_an_inconclusive_check_refuses(tmp_path, capsys):
    stuck = check("tokens", "inconclusive", detail="harness timeout")
    wrong = check("tokens.single-report", "wrong", 1, 2)
    document = doc(one("wrong", stuck, wrong))
    code, _, err = run(
        capsys, "--results", write(tmp_path, document), "openllmetry--anthropic--stream--tokens"
    )
    assert code == 2 and "inconclusive" in err


def test_naming_a_control_or_an_inconclusive_finding_refuses(tmp_path, capsys):
    code, _, err = run(capsys, "--results", write(tmp_path, doc()), "control-double")
    assert code == 2 and "control" in err
    stuck = check("span.ended", "inconclusive", detail="harness timeout")
    path = write(tmp_path, doc(one("inconclusive", stuck)))
    code, _, err = run(capsys, "--results", path, "openllmetry")
    assert code == 2
    assert "inconclusive" in err and f"{report.REPO_URL}/issues" in err


def test_missing_results_file_says_to_run_doctor(tmp_path, capsys):
    code, _, err = run(capsys, "--results", str(tmp_path / "none.json"))
    assert code == 2
    assert "spantruth doctor" in err and "--fast" in err


def test_known_issue_is_named_on_stderr_and_in_the_body(tmp_path, capsys, monkeypatch):
    tracked = {
        "subject": "openllmetry",
        "scenarios": ["anthropic/stream"],
        "check": "tokens.single-report",
        "url": "https://github.com/traceloop/openllmetry/issues/4362",
        "status": "fixed-upstream",
        "reported_on": "2026-11-20",
        "reported_by": "someone",
        "fixed_on": "2026-11-28",
        "fixed_in": ["traceloop-sdk>=0.63.0"],
        "fix_url": "https://github.com/traceloop/openllmetry/pull/4400",
        "fixed_by": "someone-else",
    }
    monkeypatch.setattr(report, "known_issues", lambda *a, **k: [tracked])
    _, out, err = run(capsys, "--results", write(tmp_path, doc()), ANCHOR)
    assert tracked["url"] in err and "traceloop-sdk>=0.63.0" in err
    assert tracked["url"] in out


def test_an_older_results_file_still_gives_a_body(tmp_path, capsys):
    document = doc()
    del document["command"], document["semconv_genai"], document["python"]
    for key in ("env", "ref", "versions"):
        del document["subjects"]["openllmetry"][key]
    code, out, _ = run(capsys, "--results", write(tmp_path, document), ANCHOR)
    assert code == 0
    assert "uvx spantruth@0.8.0 run --subject openllmetry --scenario anthropic/stream" in out


def test_the_command_does_not_change_what_grades_a_library():
    # It reads results and prints text. As grading code, it would change the fingerprint of every
    # library, so every entry of the shipped version table would read as stale, and
    # `doctor --fast` would run every library again.
    assert "issue" in history.PRESENTATION
