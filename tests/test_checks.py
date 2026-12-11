"""Every verdict the checks can return, on hand-built records. No subprocess, no network."""

import json
from dataclasses import replace
from typing import Any

import pytest

from spantruth import scenarios
from spantruth.checks import _formula, cell_verdict, grade
from spantruth.conventions import lookup
from spantruth.model import Truth
from spantruth.receiver import LogRecordData, MetricPoint, SpanRecord

TRACE, PARENT = "a" * 32, "b" * 16
BASE: dict[str, Any] = {
    "exception": None,
    "seen": {"text": "x", "events": 0, "response_id": "r", "usage": None},
}


def span(attrs, name="chat", trace=TRACE, status="UNSET", span_id="c" * 16):
    return SpanRecord(trace, span_id, PARENT, name, 3, 1, 2, status, "", attrs, {}, "lib", ())


def obs(probe=None, **seen):
    return {
        "exception": seen.pop("exception", None),
        "seen": BASE["seen"] | seen,
        "parent": {"trace_id": TRACE, "span_id": PARENT},
        "probe": probe or {},
    }


def by_id(checks):
    return {c.id: c for c in checks}


def honest(sid):
    t = scenarios.truth(scenarios.get(sid))
    attrs = {"gen_ai.operation.name": "chat", "gen_ai.request.model": t.request_model}
    for fact, name in [
        ("response_model", "gen_ai.response.model"),
        ("response_id", "gen_ai.response.id"),
        ("input_tokens", "gen_ai.usage.input_tokens"),
        ("output_tokens", "gen_ai.usage.output_tokens"),
        ("cache_read_tokens", "gen_ai.usage.cache_read.input_tokens"),
        ("cache_write_tokens", "gen_ai.usage.cache_creation.input_tokens"),
        ("reasoning_tokens", "gen_ai.usage.reasoning.output_tokens"),
    ]:
        if getattr(t, fact) is not None:
            attrs[name] = getattr(t, fact)
    if t.finish_reasons:
        attrs["gen_ai.response.finish_reasons"] = list(t.finish_reasons)
    return t, attrs


def point(name, value, count=1, temporality=2, time_ns=5, **attrs):
    kind = "histogram" if count is not None else "sum"
    # The exporter sends a histogram's sum as a double.
    value = float(value) if kind == "histogram" else value
    return MetricPoint(name, kind, "{token}", attrs, value, count, temporality, 1, time_ns, "lib")


def histograms(t, name="gen_ai.client.inference.operation"):
    return [
        point(f"{name}.input_tokens", t.input_tokens),
        point(f"{name}.output_tokens", t.output_tokens),
    ]


def test_correct_span_passes():
    sc = scenarios.get("anthropic/cache-hit")
    t, attrs = honest(sc.id)
    checks = grade(sc, t, BASE, obs(), [span(attrs)], metrics=histograms(t))
    assert cell_verdict(checks) == "pass", [c for c in checks if c.verdict != "pass"]


def test_anthropic_input_without_cache_is_wrong_and_the_formula_is_named():
    sc = scenarios.get("anthropic/cache-hit")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.input_tokens"] = 1187
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["input_tokens"]
    assert (c.verdict, c.expected, c.got) == ("wrong", 5802, 1187)
    assert c.detail == "cache reads and writes left out"


def test_cache_reads_counted_twice_is_named():
    sc = scenarios.get("anthropic/cache-hit")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.input_tokens"] = 5802 + 4096 + 519
    assert by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["input_tokens"].detail == (
        "cache tokens counted twice"
    )


def test_reasoning_tokens_left_out_of_output_is_named():
    sc = scenarios.get("anthropic/thinking")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.output_tokens"] = t.output_tokens - t.reasoning_tokens
    assert by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["output_tokens"].detail == (
        "reasoning tokens left out of output"
    )


@pytest.mark.parametrize(
    ("fact", "name"),
    [
        ("cache_read_tokens", "gen_ai.usage.input_tokens.cached"),
        ("cache_write_tokens", "gen_ai.usage.input_tokens.cache_write"),
        ("cache_write_tokens", "gen_ai.usage.cache_write_input_tokens"),
        ("reasoning_tokens", "gen_ai.usage.output_tokens.reasoning"),
        ("reasoning_tokens", "gen_ai.usage.reasoning_output_tokens"),
    ],
)
def test_a_vendor_name_for_a_count_is_read(fact, name):
    assert lookup({name: 5}, fact) == (name, 5)


def test_absent_value_is_missing_not_wrong():
    sc = scenarios.get("openai/basic")
    t, attrs = honest(sc.id)
    del attrs["gen_ai.response.id"]
    assert by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["response_id"].verdict == "missing"


def test_openinference_names_are_read_and_reported():
    sc = scenarios.get("openai/basic")
    t = scenarios.truth(sc)
    attrs = {
        "llm.token_count.prompt": 1187,
        "llm.token_count.completion": 263,
        "llm.model_name": t.response_model,
    }
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert (
        c["input_tokens"].verdict == "pass" and c["input_tokens"].where == "llm.token_count.prompt"
    )


def test_langfuse_names_are_read_and_reported():
    sc = scenarios.get("openai/basic")
    t = scenarios.truth(sc)
    attrs = {
        "langfuse.observation.type": "generation",
        "langfuse.observation.model.name": t.response_model,
        "langfuse.observation.usage_details": json.dumps(
            {"prompt_tokens": 1187, "completion_tokens": 263}
        ),
    }
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert (
        c["input_tokens"].verdict == "pass"
        and c["input_tokens"].where == "langfuse.observation.usage_details[prompt_tokens]"
    )
    assert (
        c["output_tokens"].verdict == "pass"
        and c["output_tokens"].where == "langfuse.observation.usage_details[completion_tokens]"
    )
    assert c["response_model"].verdict == "pass"
    assert c["request_model"].verdict == "n/a"
    assert c["response_id"].verdict == "n/a"
    assert c["finish_reasons"].verdict == "n/a"
    assert c["cache_write_tokens"].verdict == "n/a"


def test_langfuse_observation_model_name_accepts_request_model():
    sc = scenarios.get("openai/basic")
    t = scenarios.truth(sc)
    attrs = {
        "langfuse.observation.type": "generation",
        "langfuse.observation.model.name": t.request_model,
    }
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert c["response_model"].verdict == "pass"


def test_openinference_model_name_holding_the_requested_model_records_it():
    sc = scenarios.get("gemini/basic")
    t = scenarios.truth(sc)
    assert t.response_model == t.request_model  # the provider serves the model asked for
    c = by_id(grade(sc, t, BASE, obs(), [span({"llm.model_name": t.request_model})]))
    assert (c["request_model"].verdict, c["request_model"].where) == ("pass", "llm.model_name")
    assert c["response_model"].verdict == "pass"


def test_openinference_model_name_holding_the_served_model_lacks_the_request_model():
    sc = scenarios.get("openai/basic")
    t = scenarios.truth(sc)
    assert t.response_model != t.request_model
    c = by_id(grade(sc, t, BASE, obs(), [span({"llm.model_name": t.response_model})]))
    assert c["request_model"].verdict == "missing"


def test_model_name_counts_as_request_model_only_on_an_openinference_span():
    sc = scenarios.get("gemini/basic")
    t = scenarios.truth(sc)
    attrs = {"llm.model_name": t.request_model, "gen_ai.response.model": t.response_model}
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert c["request_model"].verdict == "missing"


def test_span_that_never_ended_is_lost():
    sc = scenarios.get("openai/stream-early-exit")
    t = scenarios.truth(sc)
    probe = {"d" * 16: {"name": "chat gpt-5-mini", "start_ns": 1, "end_ns": None}}
    checks = grade(sc, t, BASE, obs(probe), [])
    assert cell_verdict(checks) == "lost"


def test_no_span_at_all_is_missing():
    sc = scenarios.get("openai/basic")
    checks = grade(sc, scenarios.truth(sc), BASE, obs(), [])
    assert by_id(checks)["span.recorded"].verdict == "missing"


def test_changed_exception_is_broken():
    sc = scenarios.get("openai/stream-dropped")
    base = BASE | {"exception": "httpx.RemoteProtocolError"}
    checks = grade(sc, scenarios.truth(sc), base, obs(), [])
    assert by_id(checks)["app.unchanged"].verdict == "broken"


def test_hang_is_broken():
    sc = scenarios.get("openai/basic")
    assert cell_verdict(grade(sc, scenarios.truth(sc), BASE, {"hang": True}, [])) == "broken"


def test_error_recorded_as_success_is_wrong():
    sc = scenarios.get("openai/rate-limited")
    attrs = {"gen_ai.request.model": "gpt-5-mini"}
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs, status="UNSET")]))
    assert c["error.status"].verdict == "wrong" and c["error.type"].verdict == "missing"


def test_error_status_on_successful_operation_is_wrong():
    sc = scenarios.get("openai/retry-429")
    t, attrs = honest(sc.id)
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs, status="ERROR")]))
    assert c["status.unset"].verdict == "wrong"
    assert c["status.unset"].expected == "UNSET"
    assert c["status.unset"].got == "ERROR"


def test_any_error_type_passes():
    sc = scenarios.get("anthropic/rate-limited")
    attrs = {"gen_ai.request.model": "m", "error.type": "RateLimitError"}
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs, status="ERROR")]))
    assert c["error.status"].verdict == "pass" and c["error.type"].verdict == "pass"


def test_span_in_another_trace_is_wrong():
    sc = scenarios.get("openai/basic")
    t, attrs = honest(sc.id)
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs, trace="f" * 32)]))
    assert c["span.parented"].verdict == "wrong"


def test_usage_on_two_spans_is_a_double_count():
    sc = scenarios.get("openai/stream")
    t, attrs = honest(sc.id)
    two = [span(attrs), span(attrs, name="streaming response", span_id="e" * 16)]
    assert by_id(grade(sc, t, BASE, obs(), two))["tokens.single-report"].verdict == "wrong"


def test_count_from_the_unread_stream_is_wrong():
    sc = scenarios.get("openai/stream-early-exit")
    t = scenarios.truth(sc)
    attrs = {"gen_ai.request.model": "gpt-5-mini", "gen_ai.usage.output_tokens": 347}
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["output_tokens"]
    assert c.verdict == "wrong" and "unread" in c.detail


def test_estimated_tokens_on_a_stream_without_usage_are_wrong():
    sc = scenarios.get("openai/stream-no-usage")
    attrs = {"gen_ai.request.model": "gpt-5-mini", "gen_ai.usage.output_tokens": 15}
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs)]))["output_tokens"]
    assert c.verdict == "wrong" and "estimated" in c.detail


def test_zero_for_an_absent_count_is_fine():
    sc = scenarios.get("openai/stream-no-usage")
    attrs = {"gen_ai.request.model": "gpt-5-mini", "gen_ai.usage.output_tokens": 0}
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs)]))["output_tokens"]
    assert c.verdict == "n/a"


def test_normalized_finish_reason_is_accepted():
    sc = scenarios.get("anthropic/basic")
    t, attrs = honest(sc.id)
    attrs["gen_ai.response.finish_reasons"] = ["stop"]
    assert by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["finish_reasons"].verdict == "pass"


def test_estimated_tokens_on_a_body_without_usage_are_wrong():
    sc = scenarios.get("openai/compat-null-usage")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.output_tokens"] = 15
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["output_tokens"]
    assert c.verdict == "wrong" and "estimated: the response carried no usage" in c.detail


def test_a_good_call_without_usage_marked_as_failed_is_wrong():
    sc = scenarios.get("openai/compat-null-usage")
    t, attrs = honest(sc.id)
    found = by_id(grade(sc, t, BASE, obs(), [span(attrs, status="ERROR")]))
    assert found["status.unset"].verdict == "wrong"


@pytest.mark.parametrize("exception", ["builtins.TypeError", "anthropic.BadRequestError"])
def test_a_call_the_library_broke_is_graded_on_the_break_alone(exception):
    """The span of such a call is right to say that it failed, and it has no answer to report."""
    sc = scenarios.get("anthropic/messages-generator")
    t = scenarios.truth(sc)
    failed = span({"gen_ai.request.model": t.request_model}, status="ERROR")
    seen = obs(exception=exception, text="")
    checks = grade(sc, t, BASE, seen, [failed], metrics=[], metrics_docs="https://x")
    assert {c.id: c.verdict for c in checks} == {"app.unchanged": "broken", "span.parented": "pass"}


CANCELLED = "openai/async-cancelled"


def cancelled(spans, probe=None, exception="builtins.TimeoutError"):
    sc = scenarios.get(CANCELLED)
    base = BASE | {"exception": "builtins.TimeoutError"}
    points = [point("gen_ai.client.inference.operation.input_tokens", 9)]
    seen = obs(probe, exception=exception)
    return grade(
        sc, scenarios.truth(sc), base, seen, spans, metrics=points, metrics_docs="https://x"
    )


@pytest.mark.parametrize("status", ["UNSET", "ERROR", "OK"])
def test_a_cancelled_call_grades_neither_status_nor_values_nor_metrics(status):
    found = cancelled([span({"gen_ai.request.model": "gpt-5-mini"}, status=status)])
    assert {c.id: c.verdict for c in found} == {"app.unchanged": "pass", "span.parented": "pass"}


def test_a_cancelled_call_whose_span_never_ends_is_lost():
    probe = {"c" * 16: {"name": "chat", "start_ns": 1, "end_ns": None}}
    found = by_id(cancelled([], probe))
    assert found["span.ended"].verdict == "lost" and "span.recorded" not in found


def test_a_cancelled_call_with_no_span_is_missing():
    assert by_id(cancelled([]))["span.recorded"].verdict == "missing"


def test_a_cancelled_call_counts_a_span_that_only_its_name_gives_away():
    # OpenLIT sets a span's attributes when the answer arrives, so a cancelled call's span has none.
    found = cancelled([span({}, name="chat gpt-5-mini")])
    assert {c.id: c.verdict for c in found} == {"app.unchanged": "pass", "span.parented": "pass"}


def test_a_failed_call_counts_a_span_that_only_its_name_gives_away():
    sc = scenarios.get("openai/rate-limited")
    spans = [span({}, name="chat gpt-5-mini", status="ERROR")]
    found = {c.id: c.verdict for c in grade(sc, scenarios.truth(sc), BASE, obs(), spans)}
    assert found == {
        "app.unchanged": "pass",
        "span.parented": "pass",
        "error.status": "pass",
        "error.type": "missing",
    }


@pytest.mark.parametrize(
    "other",
    [
        span({"http.request.method": "POST"}, name="POST /v1/models/gpt-5-mini"),
        span({"url.full": "http://x/gpt-5-mini"}, name="POST gpt-5-mini"),
        span({}, name="POST"),
        span({}, name="chat gpt-5-mini", span_id=PARENT),
    ],
)
def test_an_http_span_or_the_apps_own_span_is_not_the_llm_span_of_a_cancelled_call(other):
    assert by_id(cancelled([other]))["span.recorded"].verdict == "missing"


def test_a_span_with_llm_attributes_is_the_only_one_graded():
    # The second span is in another trace. Only the first one is the call's span.
    marked = span({"gen_ai.request.model": "gpt-5-mini"})
    found = by_id(cancelled([marked, span({}, name="chat gpt-5-mini", trace="f" * 32)]))
    assert found["span.parented"].verdict == "pass"


def test_an_answered_call_needs_a_span_with_llm_attributes():
    sc = scenarios.get("openai/basic")
    found = grade(sc, scenarios.truth(sc), BASE, obs(), [span({}, name="chat gpt-5-mini")])
    assert by_id(found)["span.recorded"].verdict == "missing"


def test_a_cancelled_call_that_returns_to_the_app_is_broken():
    found = by_id(cancelled([span({"gen_ai.request.model": "gpt-5-mini"})], exception=None))
    assert found["app.unchanged"].verdict == "broken"


@pytest.mark.parametrize(
    ("value", "verdict"), [("stop", "n/a"), ("length", "n/a"), ("content_filter", "wrong")]
)
def test_one_finish_reason_of_two_is_not_graded_on_openinference(value, verdict):
    # Its convention holds one finish reason for a span, as a string.
    sc = scenarios.get("openai/stream-n2")
    attrs = {"llm.model_name": "gpt-5-mini", "llm.finish_reason": value}
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs)]))["finish_reasons"]
    assert c.verdict == verdict


def test_one_finish_reason_of_two_is_wrong_under_the_genai_name():
    sc = scenarios.get("openai/stream-n2")
    t, attrs = honest(sc.id)
    attrs["gen_ai.response.finish_reasons"] = ["stop"]
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["finish_reasons"]
    assert c.verdict == "wrong"


def test_langfuse_names_of_a_responses_usage_are_read():
    usage = {
        "input_tokens": 1433,
        "output_tokens": 307,
        "input_tokens_details": {"cached_tokens": 1024},
        "output_tokens_details": {"reasoning_tokens": 128},
    }
    attrs = {"langfuse.observation.usage_details": json.dumps(usage)}
    found = {
        fact: hit[1]
        for fact in ("input_tokens", "output_tokens", "cache_read_tokens", "reasoning_tokens")
        if (hit := lookup(attrs, fact))
    }
    assert found == {
        "input_tokens": 1433,
        "output_tokens": 307,
        "cache_read_tokens": 1024,
        "reasoning_tokens": 128,
    }


def test_instrument_failure_is_inconclusive_not_a_verdict_on_the_library():
    sc = scenarios.get("openai/basic")
    checks = grade(sc, scenarios.truth(sc), BASE, {"instrument_error": "ImportError"}, [])
    assert cell_verdict(checks) == "inconclusive"


def test_fact_outside_openinference_conventions_is_not_graded():
    sc = scenarios.get("openai/basic")
    t = scenarios.truth(sc)
    attrs = {"llm.token_count.prompt": 1187, "llm.model_name": t.response_model}
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert c["response_id"].verdict == "n/a"
    assert c["finish_reasons"].verdict == "missing"


def test_fact_outside_langfuse_conventions_is_not_graded():
    sc = scenarios.get("openai/basic")
    t = scenarios.truth(sc)
    attrs = {
        "langfuse.observation.type": "generation",
        "langfuse.observation.model.name": t.response_model,
    }
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert c["response_id"].verdict == "n/a"
    assert c["request_model"].verdict == "n/a"
    assert c["finish_reasons"].verdict == "n/a"
    assert c["cache_write_tokens"].verdict == "n/a"


def test_lookup_follows_dotted_json_key():
    usage = {
        "prompt_tokens_details": {"cached_tokens": 4096},
        "completion_tokens_details": {"reasoning_tokens": 1792},
    }
    attrs = {"langfuse.observation.usage_details": json.dumps(usage)}
    assert lookup(attrs, "cache_read_tokens") == (
        "langfuse.observation.usage_details[prompt_tokens_details.cached_tokens]",
        4096,
    )
    assert lookup(attrs, "reasoning_tokens") == (
        "langfuse.observation.usage_details[completion_tokens_details.reasoning_tokens]",
        1792,
    )


def test_with_block_variant_exists():
    sc = scenarios.get("anthropic/stream-early-exit-with")
    assert sc.with_block and sc.read_events == 2


def test_error_type_is_not_graded_on_openinference_spans():
    sc = scenarios.get("openai/rate-limited")
    attrs = {"llm.system": "openai", "llm.invocation_parameters": "{}"}
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs, status="ERROR")]))
    assert c["error.status"].verdict == "pass" and c["error.type"].verdict == "n/a"


def test_error_type_is_not_graded_on_langfuse_spans():
    sc = scenarios.get("openai/rate-limited")
    attrs = {
        "langfuse.observation.type": "generation",
        "langfuse.observation.model.name": "gpt-5-mini",
    }
    c = by_id(grade(sc, scenarios.truth(sc), BASE, obs(), [span(attrs, status="ERROR")]))
    assert c["error.status"].verdict == "pass" and c["error.type"].verdict == "n/a"


def test_finish_reasons_as_a_json_string_are_wrong_and_say_so():
    sc = scenarios.get("openai/basic")
    t, attrs = honest(sc.id)
    attrs["gen_ai.response.finish_reasons"] = '["stop"]'
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["finish_reasons"]
    assert c.verdict == "wrong"
    assert "JSON string" in c.detail and "string array" in c.detail


def test_one_hour_cache_writes_left_out_is_named():
    sc = scenarios.get("anthropic/cache-1h")
    t, attrs = honest(sc.id)
    long_write = t.cache_write_long_tokens
    attrs["gen_ai.usage.cache_creation.input_tokens"] = t.cache_write_tokens - long_write
    attrs["gen_ai.usage.input_tokens"] = t.input_tokens - long_write
    checks = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert checks["cache_write_tokens"].detail == "1-hour cache writes left out"
    assert checks["input_tokens"].detail == "1-hour cache writes left out"


def test_ttl_breakdown_added_to_cache_writes_is_named():
    sc = scenarios.get("anthropic/cache-1h")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.cache_creation.input_tokens"] = 2 * t.cache_write_tokens
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["cache_write_tokens"]
    assert c.verdict == "wrong" and c.detail == "cache writes counted twice"


def test_five_minute_cache_writes_left_out_is_named():
    sc = scenarios.get("anthropic/cache-1h")
    t, attrs = honest(sc.id)
    short_write = t.cache_write_tokens - t.cache_write_long_tokens
    attrs["gen_ai.usage.cache_creation.input_tokens"] = t.cache_write_long_tokens
    attrs["gen_ai.usage.input_tokens"] = t.input_tokens - short_write
    checks = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))
    assert checks["cache_write_tokens"].detail == "5-minute cache writes left out"
    assert checks["input_tokens"].detail == "5-minute cache writes left out"


def test_ttl_breakdown_added_to_input_tokens_is_named():
    sc = scenarios.get("anthropic/cache-1h")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.input_tokens"] = t.input_tokens + t.cache_write_tokens
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["input_tokens"]
    assert c.verdict == "wrong" and c.detail == "cache writes counted twice"


def test_two_equal_parts_of_a_cache_write_are_not_told_apart():
    t = Truth(
        request_model="claude-sonnet-5-5",
        input_tokens=900,
        cache_write_tokens=200,
        cache_write_long_tokens=100,
    )
    assert _formula("cache_write_tokens", 100, t) == "one part of the cache writes left out"
    assert _formula("input_tokens", 800, t) == "one part of the cache writes left out"


def test_a_cache_scenario_without_a_ttl_breakdown_gets_no_new_guess():
    t = scenarios.truth(scenarios.get("anthropic/cache-hit"))
    assert t.input_tokens is not None and t.cache_write_tokens is not None
    assert _formula("cache_write_tokens", 2 * t.cache_write_tokens, t) == ""
    assert _formula("input_tokens", t.input_tokens + t.cache_write_tokens, t) == ""


@pytest.mark.parametrize("sid", ["openai/compat-no-details", "openai/compat-extra-timing-fields"])
def test_a_cache_count_the_usage_has_no_field_for_is_invented(sid):
    sc = scenarios.get(sid)
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.cache_read.input_tokens"] = t.input_tokens
    c = by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["cache_read_tokens"]
    assert (c.verdict, c.got) == ("wrong", t.input_tokens)
    assert c.detail == "invented: the usage has no field for it"


@pytest.mark.parametrize("value", [0, None])
def test_a_zero_or_no_cache_count_on_a_usage_without_details_is_not_graded(value):
    sc = scenarios.get("openai/compat-null-details")
    t, attrs = honest(sc.id)
    if value is not None:
        attrs["gen_ai.usage.cache_read.input_tokens"] = value
    checks = grade(sc, t, BASE, obs(), [span(attrs)])
    assert by_id(checks)["cache_read_tokens"].verdict == "n/a"
    assert cell_verdict(checks) == "pass"


def test_a_cache_count_where_the_wire_sends_zero_is_still_not_graded():
    # `cached_tokens: 0` is a field, so no invention can be shown: the check keeps its old verdict.
    sc = scenarios.get("openai/basic")
    t, attrs = honest(sc.id)
    attrs["gen_ai.usage.cache_read.input_tokens"] = 97
    assert by_id(grade(sc, t, BASE, obs(), [span(attrs)]))["cache_read_tokens"].verdict == "n/a"


def test_a_cache_count_in_partial_details_passes():
    sc = scenarios.get("openai/compat-partial-details")
    t, attrs = honest(sc.id)
    checks = grade(sc, t, BASE, obs(), [span(attrs)])
    assert by_id(checks)["cache_read_tokens"].verdict == "pass"
    assert cell_verdict(checks) == "pass"


# Content capture: graded against the library's own switch.
SWITCH = "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"
ANSWER = "The capital of France is Paris."
QUESTION = "What is the capital of France?"


def content(sid, spans, logs=(), switch=SWITCH, text=ANSWER):
    sc = scenarios.get(sid)
    base = BASE | {"seen": BASE["seen"] | {"text": text}}
    checks = grade(sc, scenarios.truth(sc), base, obs(text=text), spans, list(logs), switch)
    return by_id(checks)


def log(body=None, event_name="gen_ai.client.inference.operation.details", **attrs):
    return LogRecordData(event_name, body, attrs, TRACE, "c" * 16, "lib")


def _messages(role, text):
    return json.dumps([{"role": role, "parts": [{"type": "text", "content": text}]}])


def test_no_content_with_the_switch_off_passes():
    _t, attrs = honest("openai/content-off")
    c = content("openai/content-off", [span(attrs)])["content.off_respected"]
    assert c.verdict == "pass"


@pytest.mark.parametrize(
    "where",
    [
        {"gen_ai.input.messages": _messages("user", QUESTION)},
        {"llm.output_messages.0.message.content": ANSWER},
        {"gen_ai.completion.0.content": " of France"},  # one chunk of a stream
        {"output.value": json.dumps({"choices": [{"message": {"content": ANSWER}}]})},
    ],
)
def test_prompt_or_completion_text_with_the_switch_off_is_wrong(where):
    _t, attrs = honest("openai/content-off")
    c = content("openai/content-off", [span(attrs | where)])["content.off_respected"]
    assert c.verdict == "wrong" and SWITCH in c.detail
    assert c.where == f"span chat: {next(iter(where))}"


def test_completion_text_in_a_log_record_with_the_switch_off_is_wrong():
    _t, attrs = honest("anthropic/stream-content-off")
    record = log({"message": {"role": "assistant", "content": ANSWER}}, "gen_ai.choice")
    c = content("anthropic/stream-content-off", [span(attrs)], [record])["content.off_respected"]
    assert c.verdict == "wrong" and c.where == "log record gen_ai.choice: <body>"


def test_a_redacted_value_is_not_content():
    _t, attrs = honest("openai/content-off")
    attrs["llm.output_messages.0.message.content"] = "__REDACTED__"
    assert content("openai/content-off", [span(attrs)])["content.off_respected"].verdict == "pass"


def test_without_a_declared_switch_content_is_not_graded():
    _t, attrs = honest("openai/content-off")
    attrs["gen_ai.input.messages"] = QUESTION
    off = content("openai/content-off", [span(attrs)], switch=None)["content.off_respected"]
    on = content("openai/content-on", [span(attrs)], switch=None)["content.output_matches"]
    assert (off.verdict, on.verdict) == ("n/a", "n/a")


def test_other_scenarios_get_no_content_check():
    _t, attrs = honest("openai/basic")
    attrs["gen_ai.input.messages"] = QUESTION
    graded = content("openai/basic", [span(attrs)])
    assert not {"content.off_respected", "content.output_matches"} & graded.keys()


@pytest.mark.parametrize(
    "where",
    [
        {"gen_ai.output.messages": _messages("assistant", ANSWER)},
        {"gen_ai.output.messages": json.loads(_messages("assistant", ANSWER))},
        {"llm.output_messages.0.message.content": ANSWER},
        {
            "llm.output_messages.0.message.contents.0.message_content.text": "The capital",
            "llm.output_messages.0.message.contents.1.message_content.text": " of France is Paris.",
        },
        {"gen_ai.completion.0.content": ANSWER},
        {"gen_ai.response.text": json.dumps([ANSWER])},
        {"langfuse.observation.output": json.dumps({"role": "assistant", "content": ANSWER})},
    ],
)
def test_output_text_equal_to_what_the_app_read_passes(where):
    _t, attrs = honest("openai/content-on")
    c = content("openai/content-on", [span(attrs | where)])["content.output_matches"]
    assert c.verdict == "pass" and c.got == ANSWER


def test_output_text_in_the_details_event_is_read():
    _t, attrs = honest("openai/stream-content-on")
    record = log(**{"gen_ai.output.messages": _messages("assistant", ANSWER)})
    c = content("openai/stream-content-on", [span(attrs)], [record])["content.output_matches"]
    assert c.verdict == "pass"
    assert c.where == "log record gen_ai.client.inference.operation.details: gen_ai.output.messages"


def test_a_first_chunk_as_the_output_is_wrong():
    _t, attrs = honest("anthropic/stream-content-on")
    attrs["gen_ai.output.messages"] = _messages("assistant", "The capital")
    c = content("anthropic/stream-content-on", [span(attrs)])["content.output_matches"]
    assert (c.verdict, c.expected, c.got) == ("wrong", ANSWER, "The capital")


def test_no_output_text_with_the_switch_on_is_missing():
    _t, attrs = honest("openai/content-on")
    c = content("openai/content-on", [span(attrs)])["content.output_matches"]
    assert c.verdict == "missing" and c.expected == ANSWER


def _call_spans(sid, mutate=lambda i, attrs: None):
    """One honest span per call of a plan, each starting inside its call's window."""
    sc = scenarios.get(sid)
    t = scenarios.truth(sc)
    spans, windows = [], []
    for i, ct in enumerate(t.calls):
        windows.append({"window": [100 * i + 10, 100 * i + 90]})
        assert ct.finish_reasons is not None
        attrs: dict[str, Any] = {
            "gen_ai.operation.name": "chat",
            "gen_ai.request.model": ct.request_model,
        }
        attrs |= {
            "gen_ai.response.model": ct.response_model,
            "gen_ai.response.id": ct.response_id,
            "gen_ai.response.finish_reasons": list(ct.finish_reasons),
            "gen_ai.usage.input_tokens": ct.input_tokens,
            "gen_ai.usage.output_tokens": ct.output_tokens,
        }
        if ct.cache_read_tokens:
            attrs["gen_ai.usage.cache_read.input_tokens"] = ct.cache_read_tokens
        mutate(i, attrs)
        start = 100 * i + 20
        spans.append(
            SpanRecord(
                TRACE,
                f"{i:016x}",
                PARENT,
                "chat",
                3,
                start,
                start + 5,
                "UNSET",
                "",
                attrs,
                {},
                "lib",
                (),
            )
        )
    seen = {"response_id": [c.response_id for c in t.calls], "calls": windows}
    o = obs(**seen)
    base = {"exception": None, "seen": o["seen"]}
    return sc, t, base, o, spans


@pytest.mark.parametrize("sid", ["openai/agent-loop", "anthropic/agent-loop"])
def test_each_call_of_an_agent_loop_on_its_own_span_passes(sid):
    sc, t, base, o, spans = _call_spans(sid)
    checks = grade(sc, t, base, o, spans)
    assert cell_verdict(checks) == "pass", [c for c in checks if c.verdict != "pass"]
    assert len([c for c in checks if c.id == "input_tokens"]) == 1


def test_three_spans_with_usage_are_not_one_call_reported_three_times():
    # Each call reports once, so the single-report check does not fire on the plan.
    sc, t, base, o, spans = _call_spans("openai/agent-loop")
    assert "tokens.single-report" not in by_id(grade(sc, t, base, o, spans))


def test_a_count_of_another_call_is_named():
    def cross(i, attrs):
        if i == 1:
            attrs["gen_ai.usage.input_tokens"] = 1171  # the input tokens of call 1

    sc, t, base, o, spans = _call_spans("openai/agent-loop", cross)
    c = by_id(grade(sc, t, base, o, spans))["input_tokens"]
    assert (c.verdict, c.expected, c.got) == ("wrong", 1307, 1171)
    assert c.detail == "call 2 of 3: the input tokens of call 1"


def test_every_call_that_fails_is_named():
    def raw(i, attrs):
        attrs["gen_ai.usage.input_tokens"] -= attrs.get("gen_ai.usage.cache_read.input_tokens", 0)

    sc, t, base, o, spans = _call_spans("anthropic/agent-loop", raw)
    c = by_id(grade(sc, t, base, o, spans))["input_tokens"]
    assert c.verdict == "wrong" and c.detail.startswith("call 2 of 3: cache reads")
    assert c.detail.endswith("; failed on calls 2, 3")


def test_a_call_with_no_span_is_missing():
    sc, t, base, o, spans = _call_spans("openai/agent-loop")
    c = by_id(grade(sc, t, base, o, spans[:2]))["span.recorded"]
    assert (c.verdict, c.detail) == ("missing", "call 3 of 3: no LLM span matched this call")


def test_a_span_outside_every_call_window_belongs_to_no_call():
    sc, t, base, o, spans = _call_spans("openai/agent-loop")
    late = replace(spans[0], span_id="f" * 16, start_ns=10_000, attributes=spans[0].attributes)
    checks = grade(sc, t, base, o, [*spans, late])
    assert cell_verdict(checks) == "pass"


def test_all_usage_on_the_first_call_span_is_wrong_for_the_others():
    def all_on_first(i, attrs):
        if i:
            del attrs["gen_ai.usage.input_tokens"], attrs["gen_ai.usage.output_tokens"]

    sc, t, base, o, spans = _call_spans("openai/agent-loop", all_on_first)
    assert by_id(grade(sc, t, base, o, spans))["input_tokens"].verdict == "missing"


def _overlapping(sid, mutate=lambda i, attrs: None):
    """Spans of a concurrent plan: both start at the same moment, inside both call windows."""
    sc, t, base, o, spans = _call_spans(sid, mutate)
    o["seen"]["calls"] = [{"window": [0, 1000]} for _ in spans]
    return sc, t, base, o, [replace(s, start_ns=50) for s in reversed(spans)]


@pytest.mark.parametrize(
    "sid", ["openai/async-concurrent-streams", "anthropic/async-concurrent-streams"]
)
def test_concurrent_calls_are_matched_by_request_model(sid):
    sc, t, base, o, spans = _overlapping(sid)
    checks = grade(sc, t, base, o, spans)
    assert cell_verdict(checks) == "pass", [c for c in checks if c.verdict != "pass"]


def test_swapped_counts_between_concurrent_calls_are_named():
    def swap(i, attrs):
        attrs["gen_ai.usage.output_tokens"] = (181, 149)[i]

    sc, t, base, o, spans = _overlapping("openai/async-concurrent-streams", swap)
    c = by_id(grade(sc, t, base, o, spans))["output_tokens"]
    assert c.verdict == "wrong"
    assert c.detail == "call 1 of 2: the output tokens of call 2; failed on calls 1, 2"


def _served_only(keep_own_name=True):
    """ddtrace's shape: the served model as `gen_ai.request.model`, and no response id or model."""

    def mutate(i, attrs):
        requested = attrs["gen_ai.request.model"]
        attrs["gen_ai.request.model"] = attrs.pop("gen_ai.response.model")
        del attrs["gen_ai.response.id"]
        if keep_own_name:
            attrs["openai.request.model"] = requested

    return mutate


def test_a_request_model_under_a_library_name_places_the_span():
    sc, t, base, o, spans = _overlapping("openai/async-concurrent-streams", _served_only())
    checks = by_id(grade(sc, t, base, o, spans))
    assert "span.recorded" not in checks
    assert checks["request_model"].verdict == "wrong"
    assert checks["input_tokens"].verdict == "pass"


def test_counts_crossed_onto_a_span_placed_by_its_request_model_are_named():
    def crossed(i, attrs):
        _served_only()(i, attrs)
        if i == 0:  # call 1's span carries call 2's served model and counts
            attrs["gen_ai.request.model"] = "gpt-5-nano-2026-08-07"
            attrs["gen_ai.usage.input_tokens"], attrs["gen_ai.usage.output_tokens"] = 1747, 181

    sc, t, base, o, spans = _overlapping("openai/async-concurrent-streams", crossed)
    c = by_id(grade(sc, t, base, o, spans))["input_tokens"]
    assert c.verdict == "wrong" and c.detail == "call 1 of 2: the input tokens of call 2"


def test_a_served_model_alone_does_not_place_a_span_of_overlapping_calls():
    # The served model is what crosses: matching on it would hide this crossing.
    def crossed(i, attrs):
        _served_only(keep_own_name=False)(i, attrs)
        if i == 0:
            attrs["gen_ai.request.model"] = "gpt-5-nano-2026-08-07"
            attrs["gen_ai.usage.input_tokens"], attrs["gen_ai.usage.output_tokens"] = 1747, 181

    sc, t, base, o, spans = _overlapping("openai/async-concurrent-streams", crossed)
    checks = grade(sc, t, base, o, spans)
    c = by_id(checks)["span.recorded"]
    assert c.verdict == "inconclusive" and "not graded" in c.detail
    assert "input_tokens" not in by_id(checks) and cell_verdict(checks) != "pass"


def test_a_span_that_names_two_calls_is_a_crossing_not_a_missing_span():
    def mixed(i, attrs):
        _served_only(keep_own_name=False)(i, attrs)
        if i == 0:  # call 1's served model, and call 2's response id
            attrs["gen_ai.response.id"] = "chatcmpl-wt-par2"

    sc, t, base, o, spans = _overlapping("openai/async-concurrent-streams", mixed)
    checks = by_id(grade(sc, t, base, o, spans))
    assert "span.recorded" not in checks  # both calls are graded on the span that names them
    c = checks["response_id"]
    assert c.verdict == "wrong"
    assert c.detail.startswith("call 1 of 2: a span names calls 1 and 2; the response id of call 2")


def test_a_span_that_names_no_call_of_overlapping_calls_is_not_graded():
    def anonymous(i, attrs):
        del attrs["gen_ai.request.model"], attrs["gen_ai.response.model"]
        del attrs["gen_ai.response.id"]

    sc, t, base, o, spans = _overlapping("openai/async-concurrent-streams", anonymous)
    c = by_id(grade(sc, t, base, o, spans))["span.recorded"]
    assert c.verdict == "inconclusive" and c.detail.endswith("failed on calls 1, 2")


# Token usage metrics, per call, against the wire.
METRIC_DOCS = "https://example.org/docs#token-metrics"


def metric(sid, points, attrs=None, docs=METRIC_DOCS):
    sc = scenarios.get(sid)
    t, honest_attrs = honest(sid)
    spans = [span(attrs or honest_attrs)]
    checks = by_id(grade(sc, t, BASE, obs(), spans, metrics=points, metrics_docs=docs))
    return checks["metric.input_tokens"], checks["metric.output_tokens"]


def token_usage(t):
    return [
        point("gen_ai.client.token.usage", t.input_tokens, **{"gen_ai.token.type": "input"}),
        point("gen_ai.client.token.usage", t.output_tokens, **{"gen_ai.token.type": "output"}),
    ]


@pytest.mark.parametrize(
    "points",
    [histograms, lambda t: histograms(t, "gen_ai.client.inference.usage"), token_usage],
)
def test_every_token_metric_name_is_read(points):
    t = scenarios.truth(scenarios.get("openai/cache-hit"))
    inp, out = metric("openai/cache-hit", points(t))
    assert (inp.verdict, inp.got, out.verdict, out.got) == ("pass", 5379, "pass", 377)


def test_a_counter_split_by_modality_is_summed():
    t = scenarios.truth(scenarios.get("openai/basic"))
    assert t.input_tokens is not None
    name = "gen_ai.client.inference.usage.input_tokens"
    split = [
        point(name, 1000, None, **{"gen_ai.token.modality": "text"}),
        point(name, t.input_tokens - 1000, None, **{"gen_ai.token.modality": "image"}),
    ]
    assert metric("openai/basic", split)[0].verdict == "pass"


def test_a_cumulative_stream_exported_twice_counts_once():
    t = scenarios.truth(scenarios.get("openai/basic"))
    again = [replace(p, time_ns=9) for p in histograms(t)]
    assert [c.verdict for c in metric("openai/basic", histograms(t) + again)] == ["pass", "pass"]


def test_two_recordings_for_one_call_are_wrong():
    t = scenarios.truth(scenarios.get("openai/basic"))
    assert t.output_tokens is not None
    name = "gen_ai.client.inference.operation.output_tokens"
    halves = [point(name, 200, temporality=1), point(name, t.output_tokens - 200, temporality=1)]
    out = metric("openai/basic", halves)[1]
    assert (out.verdict, out.got, out.detail) == ("wrong", 2, "recorded 2 times for one call")


def test_cache_left_out_of_the_input_metric_is_wrong_and_named():
    t = scenarios.truth(scenarios.get("anthropic/cache-hit"))
    assert t.input_tokens is not None and t.cache_read_tokens is not None
    assert t.cache_write_tokens is not None
    raw = t.input_tokens - t.cache_read_tokens - t.cache_write_tokens
    name = "gen_ai.client.inference.operation.input_tokens"
    inp = metric("anthropic/cache-hit", [point(name, raw)])[0]
    assert (inp.verdict, inp.got, inp.detail) == ("wrong", raw, "cache reads and writes left out")


def test_reasoning_left_out_of_the_output_metric_is_wrong_and_named():
    t = scenarios.truth(scenarios.get("anthropic/thinking"))
    assert t.output_tokens is not None and t.reasoning_tokens is not None
    name = "gen_ai.client.inference.operation.output_tokens"
    out = metric("anthropic/thinking", [point(name, t.output_tokens - t.reasoning_tokens)])[1]
    assert out.verdict == "wrong" and out.detail == "reasoning tokens left out of output"


def test_an_estimate_on_a_stream_without_usage_is_wrong():
    attrs = {"gen_ai.request.model": "gpt-5-mini", "gen_ai.operation.name": "chat"}
    estimate = point("gen_ai.client.token.usage", 16, **{"gen_ai.token.type": "output"})
    out = metric("openai/stream-no-usage", [estimate], attrs)[1]
    assert out.verdict == "wrong" and "estimated" in out.detail


def test_no_metric_from_a_library_that_documents_them_is_missing():
    inp, out = metric("openai/basic", [])
    assert (inp.verdict, out.verdict) == ("missing", "missing")
    assert inp.detail == "no token usage metric arrived"


def test_a_library_that_documents_no_token_metrics_is_not_graded():
    t = scenarios.truth(scenarios.get("anthropic/cache-hit"))
    wrong = [point("gen_ai.client.inference.operation.input_tokens", 1)]
    for points in ([], histograms(t), wrong):
        checks = metric("anthropic/cache-hit", points, docs=None)
        assert [(c.verdict, c.detail) for c in checks] == [
            ("n/a", "the library documents no token metrics")
        ] * 2


def test_metrics_are_not_graded_on_a_failed_call_or_without_a_span():
    sc = scenarios.get("openai/rate-limited")
    graded = grade(sc, scenarios.truth(sc), BASE, obs(), [span({"gen_ai.request.model": "m"})])
    assert not {"metric.input_tokens", "metric.output_tokens"} & by_id(graded).keys()
    sc = scenarios.get("openai/basic")
    assert "metric.input_tokens" not in by_id(grade(sc, scenarios.truth(sc), BASE, obs(), []))
