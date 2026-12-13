"""The workflows refer to things that exist, so a CI file cannot break without a test failing."""

from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((REPO / ".github" / "workflows").glob("*.yml"))


def local_actions() -> list[tuple[str, str]]:
    found = []
    for path in WORKFLOWS:
        for job in yaml.safe_load(path.read_text())["jobs"].values():
            for step in job.get("steps", []):
                uses = step.get("uses", "")
                if uses.startswith(("./", "$/")):
                    found.append((path.name, uses))
    return found


def test_the_workflows_parse_and_use_the_local_action():
    assert len(WORKFLOWS) >= 4
    assert ("ci.yml", "$/") in local_actions()


def test_every_local_action_a_workflow_uses_exists():
    # `$/` is GitHub's self-repository syntax (July 2026): this repository at the workflow commit.
    for workflow, uses in local_actions():
        directory = REPO / uses[2:]
        assert (directory / "action.yml").is_file(), f"{workflow}: {uses}"


def test_the_bluesky_job_runs_after_the_deploy_and_alone_holds_a_secret():
    # A Bluesky failure must never hold back the site, and no other job may see the token.
    jobs = yaml.safe_load((REPO / ".github" / "workflows" / "report.yml").read_text())["jobs"]
    bluesky = jobs["bluesky"]
    assert bluesky["needs"] == "deploy"
    assert bluesky["permissions"] == {"contents": "read"}
    assert "BLUESKY_POSTING" in bluesky["if"]
    # always() or !cancelled() would run the job after a failed or skipped deploy.
    assert "always" not in bluesky["if"] and "cancelled" not in bluesky["if"]
    holders = [name for name, job in jobs.items() if "secrets." in yaml.safe_dump(job)]
    assert holders == ["bluesky"]
    for step in bluesky["steps"]:
        uses = step.get("uses", "")
        assert not uses or ("@" in uses and len(uses.split("@")[1].split()[0]) == 40), uses
    runs = [step.get("run", "") for step in bluesky["steps"]]
    assert any("scripts/post_feed_to_bluesky.py" in run for run in runs)


def test_the_setup_review_runs_after_the_deploy_with_issue_rights_only():
    jobs = yaml.safe_load((REPO / ".github" / "workflows" / "report.yml").read_text())["jobs"]
    review = jobs["setup-review"]
    assert review["needs"] == "deploy"
    assert review["permissions"] == {"contents": "read", "issues": "write"}
    assert "if" not in review or "always" not in review["if"]
    runs = " ".join(step.get("run", "") for step in jobs["run"]["steps"])
    assert "run --review-setup --out site/pinned.json" in runs
    assert "run --latest --review-setup --out site/latest.json" in runs
    assert any("spantruth setup-review" in step.get("run", "") for step in review["steps"])
