"""Parity and verification tests for the Node.js driver."""

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

from spantruth import driver, scenarios, subjects
from spantruth.mockserver import MockServer
from spantruth.receiver import Receiver

NODE_AVAILABLE = shutil.which("node") is not None
NODE_MODULES = Path("drivers/node/node_modules").is_dir()
SKIP_NODE = not (NODE_AVAILABLE and NODE_MODULES)

# Scenarios where Node.js / undici / JS SDKs raise a different exception class than Python / httpx.
EXPECTED_EXCEPTION_DIFFS: dict[str, tuple[str, str]] = {
    "openai/stream-dropped": ("openai.APIConnectionError", "openai.TypeError"),
    "anthropic/stream-error-event": ("anthropic.APIStatusError", "anthropic.APIError"),
    "anthropic/stream-dropped": ("anthropic.APIConnectionError", "anthropic.TypeError"),
    "openai/async-stream-dropped": ("openai.APIConnectionError", "openai.TypeError"),
    "anthropic/async-stream-error-event": ("anthropic.APIStatusError", "anthropic.APIError"),
    "anthropic/async-stream-dropped": ("anthropic.APIConnectionError", "anthropic.TypeError"),
    "openai/responses-stream-missing-finish-abort": (
        "openai.APIConnectionError",
        "openai.TypeError",
    ),
}


# The scenarios that the Node driver can call, as a Node subject would run them.
NODE_IDS = [
    sid
    for sid, sc in scenarios.SCENARIOS.items()
    if sc.provider in subjects.NODE_PROVIDERS and sc.entrypoint in subjects.NODE_ENTRYPOINTS
]


def _strip_nulls(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_nulls(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_strip_nulls(v) for v in obj]
    return obj


@pytest.fixture
def mock():
    with MockServer() as server:
        yield server


def test_scenario_call_plans_serializable():
    plans = scenarios.all_call_plans()
    assert len(plans) == len(scenarios.SCENARIOS)
    encoded = json.dumps(plans)
    assert len(encoded) > 0
    for sid, sc in scenarios.SCENARIOS.items():
        plan = sc.call_plan()
        assert plan["id"] == sid
        assert plan["provider"] == sc.provider
        assert plan["request_model"] == sc.request_model
        assert plan["stream"] == sc.stream


def test_scenarios_json_matches_registered_scenarios():
    plans_file = Path("drivers/node/scenarios.json")
    assert plans_file.is_file()
    on_disk = json.loads(plans_file.read_text())
    expected = scenarios.all_call_plans()
    assert on_disk == expected


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
def test_node_driver_baseline_parity():
    single_call_ids = [
        sid
        for sid in NODE_IDS
        if len(scenarios.get(sid).responses) == 1 or scenarios.get(sid).retries > 0
    ]
    with MockServer() as node_mock, tempfile.NamedTemporaryFile(suffix=".json") as tmp:
        proc = subprocess.run(
            [
                "node",
                "drivers/node/driver.mjs",
                "baseline",
                *single_call_ids,
                "--mock",
                node_mock.url,
                "--out",
                tmp.name,
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Node baseline failed: {proc.stderr}"
        node_results = json.loads(Path(tmp.name).read_text())

    with MockServer() as py_mock:
        for sid in single_call_ids:
            py_obs = driver.observe(sid, py_mock.url)
            node_obs = node_results[sid]

            assert node_obs["scenario"] == sid
            assert _strip_nulls(node_obs["seen"]) == _strip_nulls(py_obs["seen"]), (
                f"{sid}: seen mismatch"
            )
            if sid in EXPECTED_EXCEPTION_DIFFS:
                assert (py_obs["exception"], node_obs["exception"]) == EXPECTED_EXCEPTION_DIFFS[
                    sid
                ], f"{sid}: unexpected exception pair"
            else:
                assert node_obs["exception"] == py_obs["exception"], f"{sid}: exception mismatch"


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
@pytest.mark.parametrize("sid", ["gemini/basic", "azure/basic"])
def test_node_driver_refuses_unknown_provider(sid):
    with tempfile.NamedTemporaryFile(suffix=".json") as tmp:
        proc = subprocess.run(
            [
                "node",
                "drivers/node/driver.mjs",
                "baseline",
                sid,
                "--mock",
                "http://127.0.0.1:9",
                "--out",
                tmp.name,
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode != 0
        assert "unsupported provider" in proc.stderr


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
def test_node_driver_refuses_bedrock():
    """Bedrock has no Node client in calls.mjs. The driver refuses it before any call."""
    plan = json.dumps({"id": "bedrock/basic", "provider": "bedrock"})
    with tempfile.NamedTemporaryFile(suffix=".json") as tmp:
        proc = subprocess.run(
            [
                *("node", "drivers/node/driver.mjs", "baseline", "bedrock/basic", "--plan", plan),
                *("--mock", "http://127.0.0.1:9", "--out", tmp.name),
            ],
            capture_output=True,
            text=True,
        )
    assert proc.returncode != 0
    assert "unsupported provider: bedrock" in proc.stderr


# A minimal framework: it calls the SDK through calls.mjs and marks what the app saw. It ends a
# span of its own after the call returns, and settle() waits for that.
APP_MJS = """
import {{ createRequire }} from "node:module";
import {{ run as plain }} from {calls};

const {{ trace }} = createRequire({package})("@opentelemetry/api");
const pending = [];

export async function run(plan, baseUrl, seen) {{
  await plain(plan, baseUrl, seen);
  seen.text = "app:" + seen.text;
  const span = trace.getTracer("late-framework").startSpan("framework.log");
  pending.push(new Promise((done) => setTimeout(() => done(span.end()), 300)));
}}

export async function settle() {{
  await Promise.all(pending);
}}
"""


def _node_app(tmp_path) -> Path:
    directory = tmp_path / "framework"
    directory.mkdir()
    calls = json.dumps(Path("drivers/node/calls.mjs").resolve().as_uri())
    package = json.dumps(Path("drivers/node/package.json").resolve().as_uri())
    (directory / "app.mjs").write_text(APP_MJS.format(calls=calls, package=package))
    return directory


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
def test_node_driver_runs_the_app_instead_of_calls_mjs(mock, tmp_path):
    out = tmp_path / "baseline.json"
    argv = ["node", "drivers/node/driver.mjs", "baseline", "openai/basic", "--mock", mock.url]
    argv += ["--out", str(out)]
    proc = subprocess.run([*argv, "--subject", str(_node_app(tmp_path))], capture_output=True)
    assert proc.returncode == 0, proc.stderr
    framework = json.loads(out.read_text())["openai/basic"]
    assert subprocess.run(argv, capture_output=True).returncode == 0
    plain = json.loads(out.read_text())["openai/basic"]
    assert framework["exception"] is None
    assert framework["seen"]["text"] == "app:" + plain["seen"]["text"]
    assert framework["seen"]["usage"] == plain["seen"]["usage"]


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
def test_node_driver_instrumented_mode_runs_the_app(mock, tmp_path):
    directory = _node_app(tmp_path)
    out = tmp_path / "obs.json"
    with Receiver() as rx:
        proc = subprocess.run(
            [
                *("node", "drivers/node/driver.mjs", "instrumented", "openai/basic"),
                *("--mock", mock.url, "--otlp", rx.url, "--subject", str(directory)),
                *("--out", str(out)),
            ],
            capture_output=True,
            text=True,
        )
    assert proc.returncode == 0, proc.stderr
    obs = json.loads(out.read_text())
    assert obs["seen"]["text"].startswith("app:")
    assert obs["parent"]["span_id"] in obs["probe"]
    # settle() ran before the probe was read, so the framework's late span is not lost.
    late = [rec for rec in obs["probe"].values() if rec["name"] == "framework.log"]
    assert len(late) == 1 and late[0]["end_ns"] is not None


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
def test_node_driver_instrumented_mode(mock):
    sc = scenarios.get("openai/basic")
    with Receiver() as rx, tempfile.TemporaryDirectory() as tmp:
        subject_dir = Path(tmp) / "dummy_subject"
        subject_dir.mkdir()
        (subject_dir / "instrument.mjs").write_text("export function instrument() { return []; }")

        out_file = Path(tmp) / "obs.json"
        proc = subprocess.run(
            [
                "node",
                "drivers/node/driver.mjs",
                "instrumented",
                sc.id,
                "--mock",
                mock.url,
                "--otlp",
                rx.url,
                "--subject",
                str(subject_dir),
                "--out",
                str(out_file),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Node instrumented failed: {proc.stderr}"
        obs = json.loads(out_file.read_text())

        assert obs["scenario"] == "openai/basic"
        assert obs["hang"] is False
        assert obs["exception"] is None
        assert obs["seen"]["text"] == "The capital of France is Paris."
        assert "parent" in obs
        assert obs["parent"]["trace_id"]
        assert obs["parent"]["span_id"]
        assert "probe" in obs
        assert obs["parent"]["span_id"] in obs["probe"]

        spans = list(rx.spans)
        assert any(s.name == "spantruth.scenario" for s in spans)


@pytest.mark.skipif(SKIP_NODE, reason="node or node_modules not available")
def test_node_driver_context_propagation(mock):
    sc = scenarios.get("openai/basic")
    node_pkg = Path("drivers/node/package.json").resolve()
    with Receiver() as rx, tempfile.TemporaryDirectory() as tmp:
        subject_dir = Path(tmp) / "ctx_subject"
        subject_dir.mkdir()
        (subject_dir / "instrument.mjs").write_text(
            f"""
import {{ createRequire }} from "node:module";
const require = createRequire({json.dumps(node_pkg.as_uri())});
const {{ trace }} = require("@opentelemetry/api");

export function instrument() {{
  const origFetch = globalThis.fetch;
  globalThis.fetch = async (...args) => {{
    const span = trace.getTracer("ctx-test").startSpan("child.fetch");
    try {{
      return await origFetch(...args);
    }} finally {{
      span.end();
    }}
  }};
  return [];
}}
"""
        )

        out_file = Path(tmp) / "obs.json"
        proc = subprocess.run(
            [
                "node",
                "drivers/node/driver.mjs",
                "instrumented",
                sc.id,
                "--mock",
                mock.url,
                "--otlp",
                rx.url,
                "--subject",
                str(subject_dir),
                "--out",
                str(out_file),
            ],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Node instrumented failed: {proc.stderr}"
        obs = json.loads(out_file.read_text())

        spans = {s.name: s for s in rx.spans}
        assert "child.fetch" in spans
        child = spans["child.fetch"]
        assert child.trace_id == obs["parent"]["trace_id"]
        assert child.parent_span_id == obs["parent"]["span_id"]
