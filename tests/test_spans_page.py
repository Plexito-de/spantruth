"""The span checker page: it reads real exporter output, cites real rules, and cannot leak.

The fixture dumps in tests/js/spans/ come from `dumps()` below, which builds the spans with the
OpenTelemetry SDK and writes them with its own ConsoleSpanExporter and OTLP encoder. So the page
is tested on the shapes those exporters write, not on shapes we imagined. Regenerate them with
`uv run python tests/test_spans_page.py`.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from google.protobuf.json_format import MessageToDict
from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode, set_span_in_context

from spantruth import bugclasses, conventions, rules

REPO = Path(__file__).resolve().parents[1]
PAGE = REPO / "docs" / "site"
FIXTURES = REPO / "tests" / "js" / "spans"
NODE = shutil.which("node")
T0 = 1_764_000_000_000_000_000  # A fixed start, in nanoseconds, so the fixtures do not churn.


def node(script: str) -> str:
    if NODE is None:
        if os.environ.get("CI"):
            pytest.fail("CI has no node, so the span checker's JavaScript tests cannot run")
        pytest.skip("node is not installed")
    proc = subprocess.run(
        [NODE, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


# ---------------------------------------------------------------------------------------------
# The fixture dumps, from the SDK's own exporters.


def _chat(tracer, name, parent, start, attrs, *, end=True, status=None):
    span = tracer.start_span(
        name, context=set_span_in_context(parent) if parent else None, start_time=T0 + start
    )
    span.set_attributes(attrs)
    if status:
        span.set_status(status)
    if end:
        span.end(end_time=T0 + start + 1_000_000)
    return span


def _calls(tracer, faulty: bool) -> list:
    """One trace per check. With `faulty`, each trace shows its fault; without, the fixed form."""
    chat = {"gen_ai.operation.name": "chat", "gen_ai.provider.name": "anthropic"}
    usage = {"gen_ai.usage.input_tokens": 1000, "gen_ai.usage.output_tokens": 200}
    done = {"gen_ai.response.finish_reasons": ("end_turn",)}

    # Double span: a library span and the SDK's own span under it, both with the call's usage.
    outer = tracer.start_span("chat claude-sonnet-4-5", start_time=T0)
    outer.set_attributes({**chat, **usage, **done})
    inner = {**chat, **usage, **done} if faulty else {"http.request.method": "POST"}
    _chat(tracer, "Messages.create", outer, 100_000, inner)
    outer.end(end_time=T0 + 5_000_000)

    # Two calls in sequence under one agent span, with equal usage: two calls, not a double.
    agent = tracer.start_span("invoke_agent planner", start_time=T0)
    agent.set_attribute("gen_ai.operation.name", "invoke_agent")
    _chat(tracer, "chat claude-sonnet-4-5", agent, 0, {**chat, **usage, **done})
    _chat(tracer, "chat claude-sonnet-4-5", agent, 2_000_000, {**chat, **usage, **done})
    agent.end(end_time=T0 + 5_000_000)

    # Cache reads above the input count: the input count left the cache out.
    _chat(
        tracer,
        "chat claude-haiku-4-5",
        None,
        0,
        {
            **chat,
            **done,
            "gen_ai.usage.input_tokens": 100 if faulty else 1000,
            "gen_ai.usage.cache_read.input_tokens": 900,
            "gen_ai.usage.output_tokens": 20,
        },
    )

    # A complete response with no finish reason.
    reason = {} if faulty else {"gen_ai.response.finish_reasons": ("max_tokens",)}
    _chat(tracer, "chat gpt-4.1", None, 0, {**chat, **usage, **reason})

    # A failed call: error.type with no Error status, and an Error status with no error.type.
    failed = Status(StatusCode.ERROR, "429")
    _chat(
        tracer,
        "chat gpt-4.1-mini",
        None,
        0,
        {**chat, "error.type": "RateLimitError"},
        status=None if faulty else failed,
    )
    _chat(
        tracer,
        "chat gpt-4.1-nano",
        None,
        0,
        {**chat, **({} if faulty else {"error.type": "APIConnectionError"})},
        status=failed,
    )

    # A stream span that never ended.
    return [_chat(tracer, "chat gpt-4.1 stream", None, 0, {**chat}, end=not faulty)]


def _hex(ids: dict) -> None:
    """OTLP JSON writes trace and span IDs as hex, where protobuf's JSON mapping writes base64."""
    for key in ("traceId", "spanId", "parentSpanId"):
        if key in ids:
            ids[key] = base64.b64decode(ids[key]).hex()


def dumps(faulty: bool) -> tuple[str, str]:
    """(console exporter output, OTLP JSON) of the same spans."""
    console, memory = io.StringIO(), InMemorySpanExporter()
    provider = TracerProvider(resource=Resource.create({"service.name": "demo"}))
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(out=console)))
    provider.add_span_processor(SimpleSpanProcessor(memory))
    tracer = provider.get_tracer("demo")
    still_open = _calls(tracer, faulty)
    spans = list(memory.get_finished_spans())
    # An exporter sees a span only when it ends, so a dump of the open span is its to_json().
    text = console.getvalue() + "".join(s.to_json() + "\n" for s in still_open if not s.end_time)
    spans += [s for s in still_open if not s.end_time]
    otlp = MessageToDict(encode_spans(spans))
    for rs in otlp["resourceSpans"]:
        for ss in rs["scopeSpans"]:
            for span in ss["spans"]:
                _hex(span)
    return text, json.dumps(otlp, indent=2) + "\n"


def write_fixtures() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for faulty, name in ((True, "faulty"), (False, "clean")):
        console, otlp = dumps(faulty)
        (FIXTURES / f"console-{name}.txt").write_text(console)
        (FIXTURES / f"otlp-{name}.json").write_text(otlp)


# ---------------------------------------------------------------------------------------------
# The tests.


def test_the_javascript_tests_pass():
    if NODE is None and not os.environ.get("CI"):
        pytest.skip("node is not installed")
    proc = subprocess.run(
        [NODE or "node", "--test", "--test-reporter=tap", "tests/js/spans.test.mjs"],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=REPO,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert re.search(r"^# fail 0$", proc.stdout, re.M), proc.stdout


def _findings(text: str) -> list[list[str]]:
    script = (
        f"import {{ checkDump }} from {json.dumps((PAGE / 'spans.js').as_uri())};"
        "let text = '';"
        "process.stdin.setEncoding('utf8');"
        "for await (const chunk of process.stdin) text += chunk;"
        "const r = checkDump(text);"
        "console.log(JSON.stringify(r.findings.map((f) => [f.check, f.span])));"
    )
    if NODE is None:
        node("")  # skips, or fails on CI
    proc = subprocess.run(
        [NODE or "node", "--input-type=module", "-e", script],
        input=text,
        capture_output=True,
        text=True,
        timeout=60,
        cwd=REPO,
    )
    assert proc.returncode == 0, proc.stderr
    return sorted(json.loads(proc.stdout))


EXPECTED = [
    ["error.status", "chat gpt-4.1-mini"],
    ["error.type", "chat gpt-4.1-nano"],
    ["finish_reasons", "chat gpt-4.1"],
    ["input_tokens", "chat claude-haiku-4-5"],
    ["span.ended", "chat gpt-4.1 stream"],
    ["tokens.single-report", "chat claude-sonnet-4-5 and Messages.create"],
]


@pytest.mark.parametrize("kind", ["console", "otlp"])
def test_fresh_sdk_output_shows_each_fault_once_and_the_fixed_form_none(kind):
    faulty, clean = dumps(True), dumps(False)
    index = 0 if kind == "console" else 1
    assert _findings(faulty[index]) == EXPECTED
    assert _findings(clean[index]) == []


def test_the_fixtures_are_the_generators_output():
    """The committed fixtures differ from a fresh run only in random IDs and the SDK version."""

    def shape(text: str) -> str:
        text = re.sub(r'"(0x)?[0-9a-f]{16,32}"', '"<id>"', text)
        text = re.sub(r'"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}"', '"<uuid>"', text)
        # OTLP JSON carries the version as a key/value pair, not as one "name": "value" entry.
        text = re.sub(
            r'("key": "telemetry\.sdk\.version",\s*"value": \{\s*"stringValue": )"[^"]*"',
            r'\1"<v>"',
            text,
        )
        return re.sub(r'"(telemetry\.sdk\.version|version)": "[^"]*"', '"<v>"', text)

    for faulty, name in ((True, "faulty"), (False, "clean")):
        console, otlp = dumps(faulty)
        assert shape((FIXTURES / f"console-{name}.txt").read_text()) == shape(console)
        assert shape((FIXTURES / f"otlp-{name}.json").read_text()) == shape(otlp)


def _constants() -> dict:
    script = (
        f"import {{ NAMES, LLM_MARKERS, RULES, CLASSES }} from "
        f"{json.dumps((PAGE / 'spans.js').as_uri())};"
        "console.log(JSON.stringify({NAMES, LLM_MARKERS, RULES, CLASSES}));"
    )
    return json.loads(node(script))


def test_the_page_reads_each_fact_under_the_names_the_harness_reads():
    js = _constants()
    for fact, names in js["NAMES"].items():
        assert names == list(conventions.FACTS[fact].names), fact
    assert set(js["LLM_MARKERS"]) == set(conventions.LLM_MARKERS)


def test_each_finding_cites_the_rule_and_the_class_the_harness_gives_it():
    js = _constants()
    for check, (cls, url) in js["RULES"].items():
        assert url == rules.RULES[check][1], check
        finding = {"id": check, "verdict": "wrong", "detail": "cache tokens left out"}
        bug = bugclasses.classify(finding)
        assert bug is not None and bug.id == cls, check
        assert js["CLASSES"][cls] == [bug.name, bugclasses.slug(bug)], cls


def test_the_page_writes_text_only_and_requests_nothing():
    js = (PAGE / "spans.js").read_text()
    for sink in (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "Function(",
    ):
        assert sink not in js, sink
    for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource", "import("):
        assert call not in js, call


def test_the_page_has_a_strict_policy_and_loads_only_its_own_files():
    html = (PAGE / "spans.html").read_text()
    found = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', html)
    assert found is not None
    policy = dict(r.strip().split(" ", 1) for r in found[1].split(";"))
    assert policy["default-src"] == "'none'"
    assert policy["script-src"] == "'self'"
    assert policy["connect-src"] == "'none'"
    assert policy["form-action"] == "'none'"
    assert policy["require-trusted-types-for"] == "'script'"
    assert re.findall(r'<script[^>]*src="([^"]+)"', html) == ["spans.js"]
    assert re.findall(r'<link rel="stylesheet" href="([^"]+)"', html) == ["check.css", "spans.css"]
    assert "<style" not in html and " style=" not in html
    assert "sends it nowhere" in html
    assert 'href="https://github.com/Plexito-de/spantruth">source</a>' in html


if __name__ == "__main__":
    write_fixtures()
