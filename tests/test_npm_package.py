"""The npm package `spantruth` is a thin bin that runs the Python CLI through uvx."""

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

import spantruth

NPM = Path(__file__).resolve().parents[1] / "npm"
BIN = NPM / "bin" / "spantruth.js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node not available")


def _run(args: list[str], path: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(NODE), str(BIN), *args],
        env={"PATH": path, "HOME": os.environ.get("HOME", "/tmp")},
        capture_output=True,
        text=True,
    )


def test_the_package_names_its_bin_and_the_python_version():
    package = json.loads((NPM / "package.json").read_text())
    assert package["name"] == "spantruth"
    assert package["bin"] == {"spantruth": "bin/spantruth.js"}
    assert package["version"] == spantruth.__version__
    assert "bin/" in package["files"]


def test_the_bin_forwards_every_argument_to_uvx(tmp_path):
    fake = tmp_path / "uvx"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 7\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    proc = _run(["doctor", "--fast", "a b"], str(tmp_path))
    assert proc.stdout.splitlines() == ["spantruth", "doctor", "--fast", "a b"]
    # The bin exits as uvx exits, so `npx spantruth doctor` fails a CI job as doctor does.
    assert proc.returncode == 7


def test_the_bin_explains_how_to_install_uv(tmp_path):
    proc = _run(["doctor"], str(tmp_path))
    assert proc.returncode == 127
    assert "uvx" in proc.stderr
    assert "https://docs.astral.sh/uv/getting-started/installation/" in proc.stderr
