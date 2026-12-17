"""Compare paired final provider usage and an offline OTLP JSON export."""

from __future__ import annotations

import base64
import json
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from google.protobuf import json_format
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from .conventions import FACTS, lookup
from .receiver import SpanRecord, decode_traces
from .rules import RULES

PROVIDERS = {"openai", "anthropic"}
COUNTS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
REQUIRED = {"input_tokens", "output_tokens"}
RESPONSE_ID = FACTS["response_id"].current

ResponseKey = tuple[str, str]


def _count(values: dict[str, Any], key: str) -> int | None:
    value = values.get(key)
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError(f"{key} must be a nonnegative integer")
    return value


def _provider_counts(provider: str, usage: dict[str, Any]) -> dict[str, int | None]:
    if provider == "openai":
        details = usage.get("prompt_tokens_details")
        if details is None:
            details = {}
        return {
            "input_tokens": _count(usage, "prompt_tokens"),
            "output_tokens": _count(usage, "completion_tokens"),
            "cache_read_tokens": _count(details, "cached_tokens"),
            "cache_write_tokens": _count(details, "cache_write_tokens"),
        }
    base = _count(usage, "input_tokens")
    read = _count(usage, "cache_read_input_tokens")
    write = _count(usage, "cache_creation_input_tokens")
    return {
        "input_tokens": base + read + write
        if base is not None and read is not None and write is not None
        else None,
        "output_tokens": _count(usage, "output_tokens"),
        "cache_read_tokens": read,
        "cache_write_tokens": write,
    }


def _ledger(path: Path) -> dict[ResponseKey, list[dict[str, int | None]]]:
    expected = defaultdict(list)
    with path.open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                provider, response_id = row["provider"], row["response_id"]
                if (
                    provider not in PROVIDERS
                    or not isinstance(response_id, str)
                    or not response_id.strip()
                ):
                    raise ValueError("expected openai or anthropic and a nonempty response_id")
                expected[(provider, response_id)].append(_provider_counts(provider, row["usage"]))
            except (ValueError, TypeError, AttributeError, KeyError) as exc:
                raise ValueError(f"usage ledger line {number}: {exc}") from exc
    if not expected:
        raise ValueError("usage ledger has no records")
    return expected


def _protobuf_json(node: Any) -> Any:
    # OTLP IDs are hex while protobuf JSON represents bytes in base64.
    if isinstance(node, dict):
        return {
            key: base64.b64encode(bytes.fromhex(value)).decode("ascii")
            if key in ("traceId", "spanId", "parentSpanId")
            else _protobuf_json(value)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [_protobuf_json(value) for value in node]
    return node


def _spans(path: Path) -> Iterator[SpanRecord]:
    text = path.read_text(encoding="utf-8")
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        # The Collector file exporter writes an OTLP document on each line.
        batches = (json.loads(line) for line in text.splitlines() if line.strip())
    else:
        batches = iter((document,))
    for batch in batches:
        if not isinstance(batch, dict) or not isinstance(batch.get("resourceSpans"), list):
            raise ValueError("expected OTLP JSON with a resourceSpans array")
        parsed = json_format.ParseDict(
            _protobuf_json(batch), ExportTraceServiceRequest(), ignore_unknown_fields=True
        )
        yield from decode_traces(parsed.SerializeToString())


def _span_counts(attrs: dict[str, Any]) -> dict[str, int | None]:
    counts = {}
    for field in COUNTS:
        candidates = [
            _count(attrs, key)
            for key in FACTS[field].names
            if key.startswith("gen_ai.") and key in attrs
        ]
        if len(set(candidates)) > 1:
            raise ValueError(f"conflicting GenAI attributes for {field}")
        counts[field] = candidates[0] if candidates else None
    return counts


def _paired_findings(expected: dict, observed: dict) -> list[dict]:
    findings = []
    for field in COUNTS:
        want, got = expected[field], observed[field]
        if want is None and (field in REQUIRED or got is not None):
            issue = "provider_count_unavailable"
        elif got is None and want is not None:
            issue = "span_count_missing"
        elif want is not None and got != want:
            issue = "token_count_mismatch"
        else:
            continue
        findings.append(
            {
                "issue": issue,
                "field": field,
                "expected": want,
                "observed": got,
                "rule": RULES[field][1],
            }
        )
    return findings


def audit(usage: Path, otlp: Path) -> dict:
    expected = _ledger(usage)
    exported: dict[ResponseKey, list[dict]] = defaultdict(list)
    findings = []
    for span in _spans(otlp):
        attrs = span.attributes
        provider_attribute = lookup(attrs, "provider")
        provider = provider_attribute[1] if provider_attribute else None
        response_id = attrs.get(RESPONSE_ID)
        if span.kind != 3 or (provider and provider not in PROVIDERS):
            continue
        counts = _span_counts(attrs)
        if not response_id and not any(value is not None for value in counts.values()):
            continue
        if not (
            provider in PROVIDERS
            and isinstance(response_id, str)
            and response_id
            and span.trace_id
            and span.span_id
        ):
            findings.append({"issue": "unkeyed_client_span", "span_id": span.span_id})
            continue
        entry = {"trace_id": span.trace_id, "span_id": span.span_id, "counts": counts}
        group = exported[(provider, response_id)]
        if entry not in group:
            group.append(entry)
    matches = 0
    for provider, response_id in sorted(expected.keys() | exported.keys()):
        key = (provider, response_id)
        references, spans = expected.get(key, []), exported.get(key, [])
        if len(references) != 1:
            items = [
                {
                    "issue": "duplicate_usage_records" if references else "missing_usage_record",
                    "usage_records": len(references),
                }
            ]
        elif len(spans) != 1:
            items = [
                {
                    "issue": "duplicate_client_spans" if spans else "missing_client_span",
                    "span_ids": [span["span_id"] for span in spans],
                }
            ]
        else:
            items = _paired_findings(references[0], spans[0]["counts"])
            matches += not items
        findings.extend(
            {"provider": provider, "response_id": response_id, **item} for item in items
        )
    return {
        "usage_records": sum(map(len, expected.values())),
        "matches": matches,
        "findings": findings,
    }
