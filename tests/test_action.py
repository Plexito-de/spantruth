"""The GitHub Action, run outside GitHub with the variables a runner sets."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

from spantruth import cli, doctor_base

REPO = Path(__file__).resolve().parents[1]
ACTION = yaml.safe_load((REPO / "action.yml").read_text())


def step(step_id: str) -> dict:
    (found,) = [s for s in ACTION["runs"]["steps"] if s.get("id") == step_id]
    return found


def test_inputs_reach_the_script_only_through_the_environment():
    script = step("run")["run"]
    assert "${{" not in script
    assert set(step("run")["env"]) >= {
        *("COMMAND", "SUBJECT", "PROJECT", "BASE", "BASE_SHA"),
        *("WITH", "SCENARIO", "EXPECT", "LATEST", "COMMENT", "ONLY_ON_DEPENDENCY_CHANGE"),
    }


def test_only_on_dependency_change_is_off_unless_the_workflow_turns_it_on():
    assert ACTION["inputs"]["only-on-dependency-change"]["default"] == "false"


def test_every_action_the_action_uses_is_pinned_to_a_commit():
    for s in ACTION["runs"]["steps"]:
        if "uses" in s:
            ref = s["uses"].split("@", 1)[1]
            assert len(ref) == 40 and int(ref, 16) >= 0, s["uses"]


def run_action(tmp_path: Path, runner_temp: Path, **inputs: str) -> tuple[int, dict[str, str], str]:
    """Run the action's script as a runner would. Return its status, outputs and step summary.

    Every step of a job shares one RUNNER_TEMP, so two runs in one job must not collide there.
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    runner_temp.mkdir(parents=True, exist_ok=True)
    script = tmp_path / "run.sh"
    script.write_text(step("run")["run"])
    output, summary = tmp_path / "output", tmp_path / "summary.md"
    output.touch()
    summary.touch()
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_ACTION_PATH": str(REPO),
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(summary),
        **{k.upper(): v for k, v in inputs.items()},
    }
    for name in (
        *("COMMAND", "SUBJECT", "PROJECT", "BASE", "BASE_SHA", "WITH", "SCENARIO", "EXPECT"),
        *("LATEST", "ARTIFACT_NAME", "COMMENT", "ONLY_ON_DEPENDENCY_CHANGE"),
    ):
        env.setdefault(name, "")
    proc = subprocess.run(["bash", str(script)], env=env, cwd=REPO, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    outputs = dict(line.split("=", 1) for line in output.read_text().splitlines())
    return int(outputs["exit-code"]), outputs, summary.read_text()


def fake_gh(tmp_path: Path, existing: str = "", fail_post: bool = False) -> tuple[Path, Path]:
    """A `gh` that records its arguments and answers the comment listing with `existing`."""
    calls = tmp_path / "calls"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    fail = "exit 1" if fail_post else ":"
    gh.write_text(
        f"""#!/bin/bash
echo "$*" >> {calls}
if [[ "$*" == *--paginate* ]]; then echo "{existing}"; exit 0; fi
if [[ "$*" == *"-X POST"* ]]; then {fail}; fi
exit 0
"""
    )
    gh.chmod(0o755)
    return bin_dir, calls


def run_comment(tmp_path: Path, bin_dir: Path) -> subprocess.CompletedProcess:
    body = tmp_path / "comment.md"
    body.write_text("<!-- spantruth:x -->\nhello")
    script = tmp_path / "comment.sh"
    script.write_text(step("comment")["run"])
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_TOKEN": "t",
        "PR_NUMBER": "7",
        "REPOSITORY": "o/r",
        "COMMENT_FILE": str(body),
        "MARKER": "<!-- spantruth:x -->",
    }
    return subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True)


def test_the_comment_step_creates_a_comment_when_there_is_none(tmp_path):
    bin_dir, calls = fake_gh(tmp_path)
    assert run_comment(tmp_path, bin_dir).returncode == 0
    assert "-X POST repos/o/r/issues/7/comments" in calls.read_text()


def test_the_comment_step_updates_its_own_comment(tmp_path):
    bin_dir, calls = fake_gh(tmp_path, existing="123")
    assert run_comment(tmp_path, bin_dir).returncode == 0
    text = calls.read_text()
    assert "-X PATCH repos/o/r/issues/comments/123" in text
    assert "-X POST" not in text


def test_a_read_only_token_warns_and_never_fails_the_job(tmp_path):
    bin_dir, _ = fake_gh(tmp_path, fail_post=True)
    proc = run_comment(tmp_path, bin_dir)
    assert proc.returncode == 0
    assert "::warning::" in proc.stdout


def test_the_comment_step_takes_its_values_from_the_environment_only():
    comment = step("comment")
    assert "${{" not in comment["run"]
    assert set(comment["env"]) >= {"GH_TOKEN", "PR_NUMBER", "REPOSITORY", "COMMENT_FILE", "MARKER"}


@pytest.mark.slow
@pytest.mark.external
@pytest.mark.timeout(600)
def test_the_action_compares_with_an_expectation_file(tmp_path):
    empty = tmp_path / "empty.toml"
    empty.write_text("")
    common = {
        "subject": "control-faulty",
        "scenario": "openai/stream-no-usage\n\nanthropic/basic\n",
    }
    runner_temp = tmp_path / "runner"
    code, outputs, summary = run_action(
        tmp_path / "a", runner_temp, expect="subjects/control-faulty/expected.toml", **common
    )
    assert code == 0, summary
    assert outputs["artifact-name"] == "spantruth-control-faulty"
    assert Path(outputs["results"]).is_file()
    assert (Path(outputs["results"]).parent / "report.html").is_file()
    code, _, summary = run_action(
        tmp_path / "b", runner_temp, expect=str(empty), artifact_name="x", **common
    )
    assert code == 1
    assert "new failure" in summary and "openai/stream-no-usage" in summary


@pytest.mark.slow
@pytest.mark.timeout(300)
def test_a_failed_install_still_reports_exit_code_3(tmp_path):
    script = tmp_path / "run.sh"
    script.write_text(step("run")["run"])
    output = tmp_path / "output"
    output.touch()
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "RUNNER_TEMP": str(tmp_path),
        "GITHUB_ACTION_PATH": str(tmp_path / "no-such-checkout"),
        "GITHUB_OUTPUT": str(output),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"),
        "SUBJECT": "control-honest",
        "WITH": "",
        "SCENARIO": "",
        "EXPECT": "",
        "LATEST": "",
        "ARTIFACT_NAME": "",
        "COMMENT": "",
    }
    proc = subprocess.run(["bash", str(script)], env=env, cwd=REPO, capture_output=True, text=True)
    assert proc.returncode != 0
    assert "exit-code=3" in output.read_text()


@pytest.mark.slow
@pytest.mark.timeout(300)
@pytest.mark.parametrize("inputs", [{"command": "nope"}, {"command": "run"}])
def test_an_unknown_command_or_run_without_a_subject_is_a_usage_error(tmp_path, inputs):
    code, _, _ = run_action(tmp_path, tmp_path / "runner", **inputs)
    assert code == 2


@pytest.mark.slow
@pytest.mark.timeout(300)
def test_a_base_input_cannot_pass_an_option_to_git(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    commit(repo, "anthropic==2.5.0\nopeninference-instrumentation-anthropic==3.3.1\n", "base")
    planted = tmp_path / "planted"
    code, _, _ = run_action(
        tmp_path / "a",
        tmp_path / "runner",
        command="doctor",
        project=str(repo),
        base=f"--upload-pack=touch {planted};true",
    )
    assert code == 2
    assert not planted.exists()


def commit(repo: Path, text: str, message: str) -> str:
    """Commit the requirements file with this text, and return the commit."""
    (repo / "requirements.txt").write_text(text)
    for args in (
        ["add", "requirements.txt"],
        ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", message],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.mark.slow
@pytest.mark.timeout(600)
@pytest.mark.parametrize("how", ["base-sha", "base-main-in-a-shallow-clone"])
def test_doctor_in_an_application_repository_fails_on_a_finding_the_change_adds(tmp_path, how):
    """Two commits: the pull request swaps OpenInference for a library that doubles each span.

    A pull request gives the base commit. A `base: main` input in a shallow clone of the pull
    request's branch has no `main` until the step fetches it, and then only FETCH_HEAD has it.
    """
    origin = tmp_path / "origin"
    origin.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=origin, check=True)
    base = commit(
        origin,
        "anthropic==2.5.0\nopeninference-instrumentation-anthropic==3.3.1\n"
        "opentelemetry-sdk==1.45.2\n",
        "base",
    )
    subprocess.run(["git", "checkout", "-q", "-b", "pr"], cwd=origin, check=True)
    commit(origin, "anthropic==2.4.0\nopentelemetry-instrumentation-genai-anthropic==1.3b0\n", "pr")
    if how == "base-sha":
        repo, inputs = origin, {"base_sha": base}
    else:
        repo, inputs = tmp_path / "clone", {"base": "main"}
        subprocess.run(
            ["git", "clone", "-q", "--depth=1", "--branch", "pr", f"file://{origin}", str(repo)],
            check=True,
        )
        missing = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "main"], cwd=repo)
        assert missing.returncode != 0
    code, outputs, summary = run_action(
        tmp_path / "a",
        tmp_path / "runner",
        command="doctor",
        project=str(repo),
        scenario="anthropic/basic",
        comment="true",
        **inputs,
    )
    assert code == 1, summary
    assert outputs["artifact-name"].startswith("spantruth-doctor-")
    assert "/" not in outputs["artifact-name"]
    assert "1 new" in summary and "ST02 Double span" in summary
    assert outputs["comment-marker"].startswith("<!-- spantruth:doctor_")
    body = Path(outputs["comment-file"]).read_text()
    assert body.startswith(outputs["comment-marker"])
    assert "| `otel-official` | [ST02 Double span]" in body
    assert Path(outputs["results"]).with_name("results-base.json").is_file()


@pytest.mark.parametrize(
    "path",
    [
        "uv.lock",
        "app/poetry.lock",
        "pdm.lock",
        "Pipfile.lock",
        "pyproject.toml",
        "requirements.txt",
        "requirements-dev.txt",
        "requirements/test.txt",
    ],
)
def test_a_dependency_file_is_one_that_doctor_reads(path):
    assert doctor_base.is_dependency_file(path)


@pytest.mark.parametrize("path", ["README.md", "notes.txt", "src/app.py", "uv.lock.bak"])
def test_another_file_is_no_dependency_file(path):
    assert not doctor_base.is_dependency_file(path)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def change(repo: Path, name: str, text: str) -> str:
    """Commit one file with this text, and return the commit."""
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def app(tmp_path: Path) -> tuple[Path, str]:
    """A repository with a requirements file and a README, and the commit that has both."""
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    change(repo, "README.md", "hello\n")
    return repo, change(repo, "requirements.txt", "requests==2.32.0\n")


def test_changed_since_exits_1_when_no_dependency_file_changed(app, capsys):
    repo, base = app
    change(repo, "README.md", "hello again\n")
    assert cli.main(["doctor", str(repo), "--changed-since", base]) == 1
    assert "no dependency file changed" in capsys.readouterr().out


def test_changed_since_exits_0_and_names_each_dependency_file_that_changed(app, capsys):
    repo, base = app
    change(repo, "requirements.txt", "requests==2.33.0\n")
    change(repo, "services/api/uv.lock", "version = 1\n")
    assert cli.main(["doctor", str(repo), "--changed-since", base]) == 0
    out = capsys.readouterr().out
    assert "requirements.txt" in out and "services/api/uv.lock" in out


def test_changed_since_looks_only_below_the_project_path(app):
    repo, base = app
    change(repo, "other/uv.lock", "version = 1\n")
    change(repo, "api/README.md", "api\n")
    assert cli.main(["doctor", str(repo / "api"), "--changed-since", base]) == 1
    assert cli.main(["doctor", str(repo / "requirements.txt"), "--changed-since", base]) == 1
    assert cli.main(["doctor", str(repo), "--changed-since", base]) == 0


def test_changed_since_refuses_an_option_as_ref(app, capsys):
    repo, _ = app
    assert cli.main(["doctor", str(repo), "--changed-since=--upload-pack=x"]) == 2
    assert "not an option" in capsys.readouterr().err


def test_changed_since_in_a_shallow_clone_asks_for_the_full_history(app, tmp_path, capsys):
    """A shallow clone has no base commit. That is an error, never "nothing changed"."""
    repo, base = app
    change(repo, "README.md", "hello again\n")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth=1", f"file://{repo}", str(clone))
    assert cli.main(["doctor", str(clone), "--changed-since", base]) == 2
    assert "fetch-depth: 0" in capsys.readouterr().err


def bump(tmp_path: Path, deps_change: bool) -> tuple[Path, str]:
    """A pull request in an application with no library that spantruth knows, and its base.

    doctor exits 2 there ("nothing to check") with no download, so a test tells "doctor ran"
    from "the step skipped doctor" (exit 0) quickly.
    """
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    base = change(repo, "requirements.txt", "requests==2.32.0\n")
    if deps_change:
        change(repo, "requirements.txt", "requests==2.33.0\n")
    else:
        change(repo, "README.md", "hello\n")
    return repo, base


@pytest.mark.slow
@pytest.mark.timeout(300)
def test_only_on_dependency_change_skips_doctor_when_no_dependency_file_changed(tmp_path):
    repo, base = bump(tmp_path, deps_change=False)
    code, outputs, _ = run_action(
        tmp_path / "a",
        tmp_path / "runner",
        command="doctor",
        project=str(repo),
        base_sha=base,
        only_on_dependency_change="true",
    )
    assert code == 0
    assert "results" not in outputs and "artifact-name" not in outputs


@pytest.mark.slow
@pytest.mark.timeout(300)
@pytest.mark.parametrize(("deps_change", "only"), [(True, "true"), (False, "false"), (False, "")])
def test_doctor_runs_when_a_dependency_file_changed_or_the_input_is_off(
    tmp_path, deps_change, only
):
    repo, base = bump(tmp_path, deps_change=deps_change)
    code, outputs, _ = run_action(
        tmp_path / "a",
        tmp_path / "runner",
        command="doctor",
        project=str(repo),
        base_sha=base,
        only_on_dependency_change=only,
    )
    assert code == 2  # doctor ran, and found nothing to check
    assert outputs["artifact-name"].startswith("spantruth-doctor")


@pytest.mark.slow
@pytest.mark.timeout(300)
def test_only_on_dependency_change_in_a_shallow_checkout_fails_and_asks_for_the_history(
    tmp_path,
):
    """The base commit is not in the clone, and the step cannot fetch it: an error, not a skip."""
    origin, base = bump(tmp_path, deps_change=False)
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth=1", f"file://{origin}", str(clone))
    git(clone, "remote", "remove", "origin")
    code, outputs, _ = run_action(
        tmp_path / "a",
        tmp_path / "runner",
        command="doctor",
        project=str(clone),
        base_sha=base,
        only_on_dependency_change="true",
    )
    assert code == 2
    assert "artifact-name" not in outputs
