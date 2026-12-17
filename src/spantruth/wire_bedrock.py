"""Amazon Bedrock Converse wire format (`Converse`, `ConverseStream`): builders, framing and truth.

Shapes follow the Bedrock Runtime service model that botocore ships (`ConverseResponse`, and the
events of `ConverseStreamOutput`). tests/test_bedrock.py checks every fixture against those shapes
and parses it with botocore's own parsers, so a fixture the SDK would read differently fails.

`Converse` answers one JSON document. `ConverseStream` answers an AWS event stream
(`application/vnd.amazon.eventstream`): binary frames, each with a prelude, headers, a JSON payload
and two CRC32 checksums. The events come in this order: `messageStart`, a `contentBlockDelta` per
text part, `contentBlockStop`, `messageStop` with the stop reason, and `metadata` with the usage.
So a stream carries its token counts only in its last event.

Converse names no model and no completion id in its response. The model is the `modelId` of the
request path, and the request id is an HTTP header, not part of the answer. So the response model
and the response id are not graded.
"""

from __future__ import annotations

import base64
import binascii
import json
import struct

from . import wire_anthropic as an
from .model import Event, Response, Truth

# The request fields that hold what the model reads: the prompt and the tools. The model ID is in
# the path, which is compared too.
MODEL_INPUT = frozenset({"messages", "system", "toolConfig"})

# Every Bedrock response carries a request id header. botocore reads it into ResponseMetadata.
REQUEST_ID = "a1b2c3d4-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
HEADERS = {"x-amzn-RequestId": REQUEST_ID}
BEDROCK_ONLY = frozenset({"amazon-bedrock-invocationMetrics"})
CONTENT_TYPE = "application/vnd.amazon.eventstream"
# Header value type 7 is a string: a two-byte length, then UTF-8 bytes.
_STRING = 7


def _header(name: str, value: str) -> bytes:
    raw_name, raw_value = name.encode(), value.encode()
    return (
        struct.pack("!B", len(raw_name))
        + raw_name
        + struct.pack("!BH", _STRING, len(raw_value))
        + raw_value
    )


def frame(payload: dict, event_type: str) -> bytes:
    """One event-stream message: the prelude and its CRC, the headers, the payload, the CRC.

    The prelude is the total length and the headers length, as big-endian 32-bit integers. The
    prelude CRC covers those 8 bytes. The message CRC covers every byte before it.
    """
    headers = (
        _header(":event-type", event_type)
        + _header(":content-type", "application/json")
        + _header(":message-type", "event")
    )
    body = json.dumps(payload, separators=(",", ":")).encode()
    total = 4 + 4 + 4 + len(headers) + len(body) + 4
    prelude = struct.pack("!II", total, len(headers))
    prelude += struct.pack("!I", binascii.crc32(prelude))
    message = prelude + headers + body
    return message + struct.pack("!I", binascii.crc32(message))


def _usage(
    input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0
) -> dict:
    """The `usage` of a call. `inputTokens` leaves out the tokens of the prompt cache.

    AWS: "total input tokens = inputTokens + cacheReadInputTokens + cacheWriteInputTokens"
    (https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html, read 2026-12-11).
    """
    cache = {"cacheReadInputTokens": cache_read, "cacheWriteInputTokens": cache_write}
    return {
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "totalTokens": input_tokens + cache_read + cache_write + output_tokens,
        **(cache if cache_read or cache_write else {}),
    }


def response(
    *,
    text: str,
    stop: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int = 0,
    cache_write: int = 0,
    latency_ms: int = 412,
) -> Response:
    return Response(
        headers=HEADERS,
        body={
            "output": {"message": {"role": "assistant", "content": [{"text": text}]}},
            "stopReason": stop,
            "usage": _usage(input_tokens, output_tokens, cache_read, cache_write),
            "metrics": {"latencyMs": latency_ms},
        },
    )


def events(
    *,
    parts: tuple[str, ...],
    stop: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int = 0,
    cache_write: int = 0,
    latency_ms: int = 389,
    drop_after: int | None = None,
) -> Response:
    """A ConverseStream answer. Each Event's `event` is the frame's `:event-type` header."""
    stream = [Event({"role": "assistant"}, "messageStart")]
    stream += [
        Event({"delta": {"text": part}, "contentBlockIndex": 0}, "contentBlockDelta")
        for part in parts
    ]
    stream += [
        Event({"contentBlockIndex": 0}, "contentBlockStop"),
        Event({"stopReason": stop}, "messageStop"),
        Event(
            {
                "usage": _usage(input_tokens, output_tokens, cache_read, cache_write),
                "metrics": {"latencyMs": latency_ms},
            },
            "metadata",
        ),
    ]
    return Response(headers=HEADERS, events=tuple(stream), drop_after=drop_after)


def error(status: int, code: str, message: str) -> Response:
    """An error as Bedrock sends it: the code in `x-amzn-ErrorType`, the text in the body."""
    return Response(
        status=status,
        headers=HEADERS
        | {"x-amzn-ErrorType": f"{code}:http://internal.amazon.com/coral/com.amazon.bedrock/"},
        body={"message": message},
    )


def _tokens(usage: dict) -> dict:
    read = usage.get("cacheReadInputTokens") or 0
    write = usage.get("cacheWriteInputTokens") or 0
    return {
        "input_tokens": usage["inputTokens"] + read + write,
        "output_tokens": usage["outputTokens"],
        "cache_read_tokens": read or None,
        "cache_write_tokens": write or None,
    }


def truth(request_model: str, response: Response, read_events: int | None = None) -> Truth:
    """Derive the truth from what the app received. Only consumed events count in a stream.

    The usage is in the last event, so an app that leaves early has read no count, and both
    counts are unread: reporting one proves the library read past the point where the app stopped.
    """
    if response.status >= 400:
        return Truth(request_model=request_model, error=f"HTTP {response.status}")
    if response.body is not None:
        body = response.body
        return Truth(
            request_model=request_model,
            finish_reasons=(body["stopReason"],),
            **_tokens(body["usage"]),
        )
    if response.reaches_drop(read_events):
        return Truth(request_model=request_model, error="connection dropped")
    seen = response.consumed(read_events)
    stops = tuple(e.json["stopReason"] for e in seen if e.event == "messageStop")
    usage = [e.json["usage"] for e in seen if e.event == "metadata"]
    final = _tokens(response.stream[-1].json["usage"])
    known = _tokens(usage[-1]) if usage else {}
    return Truth(
        request_model=request_model,
        finish_reasons=stops or None,
        unread_counts=() if usage else tuple(v for v in final.values() if v),
        **known,
    )


def invoke_response(*, latency_ms: int = 412, **kw) -> Response:
    """An InvokeModel answer carrying an Anthropic Messages body and Bedrock token headers."""
    res = an.message(**kw)
    headers = dict(HEADERS)
    headers["X-Amzn-Bedrock-Input-Token-Count"] = str(kw["input_tokens"])
    headers["X-Amzn-Bedrock-Output-Token-Count"] = str(kw["output_tokens"])
    headers["X-Amzn-Bedrock-Invocation-Latency"] = str(latency_ms)
    cache_read = kw.get("cache_read", 0)
    cache_write = kw.get("cache_write", 0)
    if cache_read or cache_write:
        headers["X-Amzn-Bedrock-Cache-Read-Input-Token-Count"] = str(cache_read)
        headers["X-Amzn-Bedrock-Cache-Write-Input-Token-Count"] = str(cache_write)
    return Response(status=res.status, headers=headers, body=res.body)


def invoke_events(
    *,
    latency_ms: int = 389,
    first_byte_ms: int = 112,
    drop_after: int | None = None,
    **kw,
) -> Response:
    """An InvokeModelWithResponseStream answer: `chunk` frames holding Anthropic SSE events."""
    res = an.events(**kw)
    metrics: dict[str, int] = {
        "inputTokenCount": kw["input_tokens"],
        "outputTokenCount": kw["output_tokens"],
        "invocationLatency": latency_ms,
        "firstByteLatency": first_byte_ms,
    }
    cache_read = kw.get("cache_read", 0)
    cache_write = kw.get("cache_write", 0)
    if cache_read or cache_write:
        metrics["cacheReadInputTokenCount"] = cache_read
        metrics["cacheWriteInputTokenCount"] = cache_write
    chunks = []
    for e in res.stream:
        payload = dict(e.json)
        if payload.get("type") == "message_stop":
            payload["amazon-bedrock-invocationMetrics"] = metrics
        chunks.append(
            Event(
                {"bytes": base64.b64encode(json.dumps(payload).encode()).decode()},
                "chunk",
            )
        )
    return Response(headers=HEADERS, events=tuple(chunks), drop_after=drop_after)


def invoke_truth(request_model: str, response: Response, read_events: int | None = None) -> Truth:
    """Derive the truth from an InvokeModel or InvokeModelWithResponseStream response."""
    if response.status >= 400:
        return Truth(request_model=request_model, error=f"HTTP {response.status}")
    if response.body is not None:
        return an.truth(request_model, response, read_events)
    if response.reaches_drop(read_events):
        return Truth(request_model=request_model, error="connection dropped")
    unwrapped = tuple(
        Event(
            data := json.loads(base64.b64decode(e.json["bytes"])),
            event=data.get("type"),
        )
        for e in response.stream
    )
    unwrapped_response = Response(headers=response.headers, events=unwrapped)
    return an.truth(request_model, unwrapped_response, read_events)
