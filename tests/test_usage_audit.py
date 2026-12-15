from __future__ import annotations

import json
from pathlib import Path

from spantruth.cli import main

ANTHROPIC = {
    "provider": "anthropic",
    "response_id": "msg_cache",
    "usage": {
        "input_tokens": 100,
        "output_tokens": 40,
        "cache_read_input_tokens": 800,
        "cache_creation_input_tokens": 100,
    },
}
OPENAI = {
    "provider": "openai",
    "response_id": "chatcmpl_cache",
    "usage": {
        "prompt_tokens": 110,
        "completion_tokens": 20,
        "prompt_tokens_details": {"cached_tokens": 0},
    },
}


def span(
    provider,
    response_id,
    input_tokens,
    output_tokens,
    cached=None,
    *,
    number=1,
    provider_attribute="gen_ai.provider.name",
):
    attrs = [
        (provider_attribute, {"stringValue": provider}),
        ("gen_ai.response.id", {"stringValue": response_id}),
        ("gen_ai.usage.input_tokens", {"intValue": str(input_tokens)}),
        ("gen_ai.usage.output_tokens", {"intValue": str(output_tokens)}),
    ]
    if cached is not None:
        attrs.append(("gen_ai.usage.cache_read.input_tokens", {"intValue": str(cached)}))
    return {
        "traceId": "42" * 16,
        "spanId": f"{number:016x}",
        "kind": 3,
        "attributes": [{"key": name, "value": value} for name, value in attrs],
    }


def batch(*spans):
    return {"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}


def files(tmp: Path, rows: list[dict], otlp: str) -> list[str]:
    ledger, export = tmp / "usage.jsonl", tmp / "otlp.json"
    ledger.write_text("".join(json.dumps(row) + "\n" for row in rows))
    export.write_text(otlp)
    return ["audit-usage", str(ledger), str(export)]


def test_clean_counts_and_identical_replayed_jsonl_batch(tmp_path, capsys):
    recorded = span("anthropic", "msg_cache", 1000, 40, 800)
    recorded["attributes"].append(
        {"key": "gen_ai.usage.cache_creation.input_tokens", "value": {"intValue": "100"}}
    )
    batches = [
        batch(recorded),
        batch(span("openai", "chatcmpl_cache", 110, 20, 0, number=2)),
        batch(recorded),
    ]
    args = files(tmp_path, [ANTHROPIC, OPENAI], "\n".join(map(json.dumps, batches)))
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == {"usage_records": 2, "matches": 2, "findings": []}


def test_wrong_total_and_explicit_zero_missing(tmp_path, capsys):
    cached_twice = span("anthropic", "msg_cache", 1800, 40, 800)
    cached_twice["attributes"].append(
        {"key": "gen_ai.usage.cache_write.input_tokens", "value": {"intValue": "100"}}
    )
    otlp = batch(cached_twice, span("openai", "chatcmpl_cache", 110, 20, number=2))
    assert main(files(tmp_path, [ANTHROPIC, OPENAI], json.dumps(otlp))) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert [(f["issue"], f["expected"], f["observed"]) for f in findings] == [
        ("token_count_mismatch", 1000, 1800),
        ("span_count_missing", 0, None),
    ]
    assert all(f["rule"].startswith("https://") for f in findings)


def test_legacy_provider_attribute_matches_ledger(tmp_path, capsys):
    recorded = span("openai", "chatcmpl_cache", 110, 20, 0, provider_attribute="gen_ai.system")
    assert main(files(tmp_path, [OPENAI], json.dumps(batch(recorded)))) == 0
    assert json.loads(capsys.readouterr().out) == {"usage_records": 1, "matches": 1, "findings": []}


def test_lost_call_and_distinct_duplicate_with_same_span_count(tmp_path, capsys):
    otlp = batch(
        span("openai", "chatcmpl_cache", 110, 20, 0),
        span("openai", "chatcmpl_cache", 110, 20, 0, number=2),
    )
    assert main(files(tmp_path, [ANTHROPIC, OPENAI], json.dumps(otlp))) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert [f["issue"] for f in findings] == ["missing_client_span", "duplicate_client_spans"]


def test_reject_empty_reference_and_malformed_otlp(tmp_path, capsys):
    assert main(files(tmp_path, [], json.dumps(batch()))) == 2
    assert "usage ledger has no records" in capsys.readouterr().err
    assert main(files(tmp_path, [OPENAI], '{"resourceSpans":[{"scopeSpans":false}]}')) == 2
    assert "spantruth:" in capsys.readouterr().err
