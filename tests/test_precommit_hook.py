"""The pre-commit hook: it runs `doctor --fast` when a dependency file changes, and only then."""

import re
from pathlib import Path

import pytest
import yaml

from spantruth import doctor_base

HOOKS = Path(__file__).resolve().parents[1] / ".pre-commit-hooks.yaml"


def hook():
    (only,) = yaml.safe_load(HOOKS.read_text())
    return only


def test_the_hook_runs_doctor_fast_once_per_commit():
    h = hook()
    assert h["id"] == "spantruth-doctor"
    assert h["entry"] == "spantruth doctor --fast"
    assert h["language"] == "python"
    # doctor reads the project directory, not the file names that changed.
    assert h["pass_filenames"] is False


@pytest.mark.parametrize(
    "path",
    [
        "uv.lock",
        "poetry.lock",
        "pdm.lock",
        "Pipfile.lock",
        "pyproject.toml",
        "requirements.txt",
        "requirements-dev.txt",
        "services/api/uv.lock",
        "services/api/requirements.txt",
        "README.md",
        "docs/uv.lock.md",
        "notes/requirements.txt.bak",
        "src/pyproject.toml.j2",
        "myuv.lock",
        "requirements/base.txt",
    ],
)
def test_files_matches_the_dependency_files_that_doctor_reads(path):
    """The hook fires on the same files that `doctor --base` compares, and on no other."""
    matched = re.search(hook()["files"], path) is not None
    assert matched == doctor_base.is_dependency_file(path)


def test_files_skips_a_readme():
    assert re.search(hook()["files"], "README.md") is None
