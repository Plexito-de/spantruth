"""A subject with `driver = "node"` runs through the Node driver, in an environment npm builds."""

import argparse
import json
import os
import shutil
import stat
from pathlib import Path

import pytest

from spantruth import checks, cli, history, runner, subjects

NODE = shutil.which("node") is not None and shutil.which("npm") is not None
DRIVER_DEPS = json.loads((subjects.NODE_DRIVER / "package.json").read_text())["dependencies"]


def _node_subject(tmp_path, toml="", deps=None, files=("app.mjs",)):
    directory = tmp_path / "my-node-lib"
    directory.mkdir(parents=True)
    (directory / "subject.toml").write_text(
        'title = "t"\nhomepage = "https://example.org"\nproviders = ["openai"]\n'
        'driver = "node"\n' + toml
    )
    package = {"name": "x", "private": True, "dependencies": DRIVER_DEPS if deps is None else deps}
    (directory / "package.json").write_text(json.dumps(package))
    (directory / "package-lock.json").write_text('{"lockfileVersion": 3}')
    for name in files:
        (directory / name).write_text("export function run() {}\n")
    return directory


def test_vercel_ai_loads_as_a_node_framework():
    lib = subjects.load("vercel-ai")
    assert lib.driver == "node"
    assert lib.app
    assert set(lib.providers) == {"openai", "anthropic"}
    assert {"openai/basic", "anthropic/stream"} <= set(lib.scenarios)
    assert lib.supports("openai/stream")
    assert not lib.supports("openai/responses-stream-missing-finish-abort")
    # doctor reads Python manifests, so a Node subject is never matched to a Python project.
    assert lib.detect == ()
    assert subjects.requirements(lib, latest=False) == []


@pytest.mark.parametrize("name", ["vercel-ai", "openinference-js", "openllmetry-js"])
def test_node_subjects_pin_every_package_exactly(name):
    package = json.loads((subjects.SUBJECTS / name / "package.json").read_text())
    lock = json.loads((subjects.SUBJECTS / name / "package-lock.json").read_text())
    for pkg_name, version in package["dependencies"].items():
        assert version[0].isdigit(), f"{name}: {pkg_name} {version} is a range"
        assert lock["packages"][f"node_modules/{pkg_name}"]["version"] == version
    assert set(DRIVER_DEPS) <= set(package["dependencies"])


def test_js_instrumentation_subjects_load():
    oi = subjects.load("openinference-js")
    assert oi.driver == "node"
    assert not oi.app
    assert set(oi.providers) == {"openai", "anthropic"}

    ol = subjects.load("openllmetry-js")
    assert ol.driver == "node"
    assert not ol.app
    assert set(ol.providers) == {"openai"}


def test_a_python_subject_is_still_python():
    assert subjects.load("control-honest").driver == "python"


def test_a_node_subject_loads_without_instrument_py(tmp_path):
    lib = subjects.load(str(_node_subject(tmp_path, 'scenarios = ["openai/basic"]\n')))
    assert (lib.driver, lib.app, lib.scenarios) == ("node", True, ("openai/basic",))


def test_a_node_library_needs_no_scenario_list(tmp_path):
    lib = subjects.load(str(_node_subject(tmp_path, files=("instrument.mjs",))))
    assert (lib.app, lib.scenarios) == (False, ())


def test_a_bad_node_subject_is_one_clear_error(tmp_path):
    directory = _node_subject(tmp_path / "b", files=())
    with pytest.raises(subjects.SubjectError, match=r"no instrument\.mjs or app\.mjs"):
        subjects.load(str(directory))
    directory = _node_subject(tmp_path / "c", 'scenarios = ["openai/basic"]\n')
    (directory / "package-lock.json").unlink()
    with pytest.raises(subjects.SubjectError, match=r"no package-lock\.json"):
        subjects.load(str(directory))
    directory = _node_subject(tmp_path / "d", 'scenarios = ["openai/basic"]\n', deps={"ai": "1"})
    with pytest.raises(subjects.SubjectError, match="needs the driver's packages"):
        subjects.load(str(directory))


def test_an_unknown_driver_is_refused(tmp_path):
    directory = _node_subject(tmp_path, 'scenarios = ["openai/basic"]\n')
    text = (directory / "subject.toml").read_text().replace('"node"', '"ruby"')
    (directory / "subject.toml").write_text(text)
    with pytest.raises(subjects.SubjectError, match='unknown driver "ruby"'):
        subjects.load(str(directory))


def test_the_node_driver_runs_only_openai_and_anthropic(tmp_path):
    directory = _node_subject(tmp_path, files=("instrument.mjs",))
    text = (directory / "subject.toml").read_text().replace('["openai"]', '["openai", "gemini"]')
    (directory / "subject.toml").write_text(text)
    with pytest.raises(subjects.SubjectError, match="the Node driver runs openai, anthropic"):
        subjects.load(str(directory))


def test_with_is_refused_for_a_node_subject(tmp_path, capsys):
    directory = _node_subject(tmp_path, 'scenarios = ["openai/basic"]\n')
    code = cli.main(["run", "--subject", str(directory), "--with", "ai==1.0.0"])
    assert code == 2
    err = capsys.readouterr().err
    assert "--with does not work for my-node-lib" in err
    assert "package-lock.json" in err
    with pytest.raises(subjects.SubjectError, match="--with does not work"):
        subjects.environment(subjects.load(str(directory)), tmp_path / "cache", overrides=("a",))


def _fake_npm(tmp_path, monkeypatch) -> Path:
    """An `npm` that records its arguments and installs each dependency as a package.json."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "npm.log"
    script = bin_dir / "npm"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        f"pathlib.Path({str(log)!r}).open('a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "deps = json.loads(pathlib.Path('package.json').read_text())['dependencies']\n"
        "for name, version in deps.items():\n"
        "    if sys.argv[1] == 'install':\n"
        "        version = '9.9.9'\n"
        "    d = pathlib.Path('node_modules', name)\n"
        "    d.mkdir(parents=True, exist_ok=True)\n"
        "    (d / 'package.json').write_text(json.dumps({'name': name, 'version': version}))\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return log


def test_a_node_environment_is_npm_ci_keyed_by_the_lock(tmp_path, monkeypatch):
    log = _fake_npm(tmp_path, monkeypatch)
    lib = subjects.load(str(_node_subject(tmp_path / "s", 'scenarios = ["openai/basic"]\n')))
    env, versions = subjects.environment(lib, tmp_path / "cache")
    assert (env / "node_modules").is_dir()
    assert versions == DRIVER_DEPS
    assert [json.loads(line)[0] for line in log.read_text().splitlines()] == ["ci"]
    # The same lock reuses the environment. A changed lock builds a new one.
    assert subjects.environment(lib, tmp_path / "cache")[0] == env
    assert len(log.read_text().splitlines()) == 1
    (lib.directory / "package-lock.json").write_text('{"lockfileVersion": 3, "x": 1}')
    assert subjects.environment(lib, tmp_path / "cache")[0] != env


def test_latest_installs_each_tracked_package_at_latest(tmp_path, monkeypatch):
    log = _fake_npm(tmp_path, monkeypatch)
    toml = 'scenarios = ["openai/basic"]\ntrack = ["openai"]\n'
    lib = subjects.load(str(_node_subject(tmp_path / "s", toml)))
    _, versions = subjects.environment(lib, tmp_path / "cache", latest=True)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls[0][0] == "ci"
    assert calls[1][0] == "install" and "openai@latest" in calls[1]
    assert versions["openai"] == "9.9.9"


def test_a_node_subject_without_npm_is_an_environment_error(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    lib = subjects.load(str(_node_subject(tmp_path / "s", 'scenarios = ["openai/basic"]\n')))
    result = runner.run_subject(
        lib,
        ["openai/basic"],
        None,  # ty: ignore[invalid-argument-type]  None: the mock is never reached
        tmp_path / "cache",
        False,
        tmp_path,
    )
    assert "npm" in result["error"]
    assert result["cells"] == {}


def test_a_node_process_honors_the_dead_proxy(tmp_path):
    node = subjects.load(str(_node_subject(tmp_path, 'scenarios = ["openai/basic"]\n')))
    env = runner._env(node, "http://127.0.0.1:9", tmp_path)
    assert env["NODE_USE_ENV_PROXY"] == "1"
    assert env["HTTPS_PROXY"] == runner.OFFLINE["HTTPS_PROXY"]
    assert "NODE_USE_ENV_PROXY" not in runner._env(subjects.load("control-honest"), "x", tmp_path)


def test_the_work_directory_links_the_environment(tmp_path):
    lib = subjects.load(str(_node_subject(tmp_path / "s", 'scenarios = ["openai/basic"]\n')))
    env = tmp_path / "env"
    (env / "node_modules").mkdir(parents=True)
    command, directory = runner.launcher(lib, env, tmp_path / "tmp")
    assert command[0] == "node"
    assert Path(command[1]).name == "driver.mjs"
    # Node resolves a bare import upward from the importing file, so both copies find the packages.
    for start in (Path(command[1]).parent, directory):
        assert (start.parent / "node_modules").resolve() == (env / "node_modules").resolve()
    assert (directory / "app.mjs").is_file()
    assert runner.baseline_args(lib, ["openai/basic"], "M", Path("F"), directory)[-1] == str(
        directory
    )


@pytest.mark.slow
@pytest.mark.external
@pytest.mark.timeout(600)
@pytest.mark.skipif(not NODE, reason="node or npm not available")
def test_vercel_ai_runs_end_to_end(tmp_path):
    lib = subjects.load("vercel-ai")
    doc = runner.run([lib], ["openai/basic", "anthropic/stream"], tmp_path / "v")
    result = doc["subjects"]["vercel-ai"]
    assert runner.incomplete(doc) == [], result.get("error")
    assert result["versions"]["ai"] == "7.1.0"
    for sid in ("openai/basic", "anthropic/stream"):
        cell = result["cells"][sid]
        # The verdict is what the SDK reports. The test asserts only that the cell was graded.
        assert cell["verdict"] in checks.SEVERITY
        assert not any(c["id"] == "harness" for c in cell["checks"])
        assert {c["id"] for c in cell["checks"]} >= {"app.unchanged", "input_tokens"}
        assert any(s["scope"] != "spantruth.driver" for s in cell["spans"]), "no SDK span"


def test_the_version_history_skips_a_node_subject(tmp_path, monkeypatch):
    """The history reads releases from PyPI, where an npm package has none."""
    fetched = []
    monkeypatch.setattr(history, "fetch", lambda p: fetched.append(p) or {"releases": {}})
    monkeypatch.setattr(
        history, "build", lambda selected, *a: {"subjects": [s.name for s in selected]}
    )
    args = argparse.Namespace(
        last=1, subject=["vercel-ai", "pydantic-ai"], previous=None, cache=str(tmp_path), jobs=1
    )
    args.out = str(tmp_path / "t.json")
    assert history.main(args) == 0
    assert json.loads((tmp_path / "t.json").read_text())["subjects"] == ["pydantic-ai"]
    assert fetched == ["pydantic-ai-slim"]
