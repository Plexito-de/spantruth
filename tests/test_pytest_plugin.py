"""The pytest plugin grades spans in the test process with the same checks as `spantruth run`.

The proof is the controls again: the reference instrumentation passes every scenario in process, and
with its faults on it fails exactly the checks in control-faulty's expected.toml.
"""

import ast
import os
import subprocess
import sys
from pathlib import Path

import anthropic
import anthropic.resources.messages as am
import botocore.client
import google.genai.models as gm
import openai
import openai.resources.chat.completions as oc
import openai.resources.responses as orr
import pytest

from spantruth import expectations, reference, scenarios
from spantruth.inprocess import NOT_COMPARED
from spantruth.pytest_plugin import scenario_ids
from spantruth.subjects import SUBJECTS

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples" / "in-house-wrapper"
PATCHED = (
    oc.Completions,
    oc.AsyncCompletions,
    orr.Responses,
    orr.AsyncResponses,
    am.Messages,
    am.AsyncMessages,
)


@pytest.fixture
def attach(monkeypatch, spantruth):
    """Attach the reference instrumentation for one test, and take it off again after."""

    def attach_reference(faults=frozenset()):
        for cls in PATCHED:
            monkeypatch.setattr(cls, "create", cls.create)
        monkeypatch.setattr(am.Messages, "stream", am.Messages.stream)
        for cls in (gm.Models, gm.AsyncModels):
            for name in ("generate_content", "generate_content_stream"):
                monkeypatch.setattr(cls, name, getattr(cls, name))
        api_call = botocore.client.BaseClient._make_api_call
        monkeypatch.setattr(botocore.client.BaseClient, "_make_api_call", api_call)
        reference.instrument(spantruth.tracer_provider, faults=faults)

    return attach_reference


# A content cell sets a subject's switch, which the plugin has not got, a scenario with several
# calls needs the driver's call windows, and a cancelled call needs a provider that never answers.
IN_PROCESS = [
    sid
    for sid, sc in scenarios.SCENARIOS.items()
    if not (sc.content or sc.calls or sc.entrypoint == "cancelled")
]


def test_a_content_scenario_is_refused_in_process(spantruth):
    with pytest.raises(ValueError, match="content switch"):
        spantruth.run("openai/content-on")


def test_a_scenario_with_several_calls_is_refused_in_process(spantruth):
    with pytest.raises(ValueError, match="several calls"):
        spantruth.run("openai/agent-loop")


def test_the_reference_passes_every_scenario_in_process(spantruth, attach):
    attach()
    for sid in IN_PROCESS:
        result = spantruth.run(sid)
        assert result.failing == {}, result.explain()
        (app,) = [c for c in result.checks if c.id == "app.unchanged"]
        assert (app.verdict, app.detail) == ("n/a", NOT_COMPARED)


def test_the_faulty_reference_fails_exactly_its_planted_faults(spantruth, attach):
    faulty = SUBJECTS / "control-faulty"
    namespace: dict = {}
    exec((faulty / "instrument.py").read_text(), namespace)
    attach(namespace["FAULTS"])
    planted = expectations.load(faulty / "expected.toml")
    # A fault that changes the request breaks the call. A test has no run without the library to
    # compare with, so it reads the broken call as one that succeeded with missing values. Only
    # `spantruth run` can grade those cells.
    needs_baseline = {"app.unchanged", "request.unchanged"}
    ran = [sid for sid in IN_PROCESS if not set(planted.get(sid, {})) & needs_baseline]
    got = {sid: f for sid in ran if (f := spantruth.run(sid).failing)}
    # The plugin grades spans: token metrics are graded by `spantruth run`, which gives the
    # subject a meter provider.
    expected = {
        sid: spans
        for sid, checks in planted.items()
        if sid in ran
        and (spans := {c: v for c, v in checks.items() if not c.startswith("metric.")})
    }
    assert got == expected


def test_no_wrapper_is_a_ghost_span(spantruth):
    result = spantruth.run("openai/basic")
    assert result.failing == {"span.recorded": "missing"}
    with pytest.raises(AssertionError, match=r"span\.recorded: missing"):
        result.assert_pass()


def test_a_call_the_test_makes_itself_is_graded(spantruth, attach):
    attach(frozenset({"anthropic-raw-input"}))
    with spantruth.call("anthropic/cache-hit") as call:
        client = anthropic.Anthropic(base_url=call.base_url, api_key="test", max_retries=0)
        client.messages.create(model=call.scenario.request_model, max_tokens=8, messages=[])
    assert call.result.failing == {"input_tokens": "wrong"}
    message = call.result.explain()
    assert "input_tokens: wrong, expected 5802, got 1187" in message
    assert "cache reads and writes left out" in message
    assert "rule: https://" in message


def test_an_error_the_test_catches_is_graded(spantruth, attach):
    attach(frozenset({"errors-as-success"}))
    with spantruth.call("openai/rate-limited") as call:
        client = openai.OpenAI(base_url=call.base_url, api_key="test", max_retries=0)
        with pytest.raises(openai.RateLimitError):
            client.chat.completions.create(model="gpt-5-mini", messages=[])
    assert call.result.failing == {"error.status": "wrong", "error.type": "missing"}


def test_scenario_ids_filter_by_provider_and_api():
    openai_ids = scenario_ids("openai")
    assert "openai/basic" in openai_ids and "anthropic/basic" not in openai_ids
    assert scenario_ids("openai", api="responses") == [
        "openai/responses-incomplete",
        "openai/responses-stream-missing-finish-abort",
    ]
    assert scenario_ids() == IN_PROCESS
    assert "openai/content-on" not in openai_ids and "openai/agent-loop" not in openai_ids
    assert "openai/async-cancelled" not in openai_ids


@pytest.mark.parametrize(
    "sid", ["openai/content-on", "openai/agent-loop", "openai/async-cancelled"]
)
def test_a_scenario_the_plugin_cannot_grade_is_refused(spantruth, sid):
    with pytest.raises(ValueError, match="use spantruth run"):
        spantruth.run(sid)


@pytest.mark.slow
def test_the_documented_example_runs(tmp_path):
    """docs/pytest.md shows this file. It passes where the wrapper is right, and fails strictly
    (xfail) where it has its bugs, so a fixed bug or a check that stops firing fails the run."""
    env = os.environ | {"PYTHONPATH": str(EXAMPLE)}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(EXAMPLE / "tests")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # The PASSING scenarios pass, and the explicit cache-hit test. Every other one is a bug.
    tree = ast.parse((EXAMPLE / "tests" / "test_spans.py").read_text())
    (passing,) = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PASSING"
    ]
    xfailed = len(scenario_ids("openai")) - len(passing)
    assert f"{len(passing) + 1} passed, {xfailed} xfailed" in proc.stdout, proc.stdout


def test_the_documentation_shows_the_example_as_it_runs():
    doc = (REPO / "docs" / "pytest.md").read_text()
    assert (EXAMPLE / "tests" / "test_spans.py").read_text() in doc


def test_loading_the_plugin_imports_nothing_heavy():
    """pytest loads the plugin in every session where spantruth is installed. Loading it must
    cost nothing, and a broken import further in must not break an unrelated test suite."""
    probe = (
        "import sys, spantruth.pytest_plugin; "
        "print(sorted(m for m in ('google.protobuf', 'spantruth.scenarios', "
        "'spantruth.inprocess', 'opentelemetry') if m in sys.modules))"
    )
    proc = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    assert proc.stdout.strip() == "[]"
