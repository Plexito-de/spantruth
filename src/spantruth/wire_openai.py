"""OpenAI wire format, Chat Completions and Responses: response builders and the truth they imply.

Shapes follow the published API reference. tests/test_wire.py parses every body and every
chunk with the `openai` SDK's own types, so a fixture the SDK would reject fails the suite.
"""

from __future__ import annotations

from itertools import zip_longest

from .model import Event, Response, Truth

# The request fields that hold what the model reads, in Chat Completions and Responses: the prompt,
# the tools and the model name. No library changes these on purpose. A change to a sampling or limit
# field is a note, not a finding, because some libraries set one to its default.
MODEL_INPUT = frozenset(
    {"model", "messages", "input", "instructions", "prompt", "tools", "functions"}
)

CREATED = 1760000000
FINGERPRINT = "fp_wt0001"


# How a usage carries its two details objects. OpenAI sends both. OpenAI-compatible servers, such
# as vLLM and Ollama, can leave them out or send null: the API reference marks both as optional.
DETAILS = ("full", "absent", "null")


def _usage(
    prompt: int,
    completion: int,
    cached: int,
    reasoning: int,
    cache_write: int | None = None,
    details: str = "full",
) -> dict:
    """The `usage` of a completion. `prompt` includes the cached and the written tokens.

    `cache_write` is sent only when given: GPT-5.6 and later report the tokens a call wrote to
    the prompt cache, and bill them at their own rate. Earlier models send no such field.
    """
    usage: dict = {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "total_tokens": prompt + completion,
    }
    if details not in DETAILS:
        raise ValueError(f"details {details!r}, expected one of {DETAILS}")
    if details != "full":
        if cached or reasoning or cache_write is not None:
            raise ValueError("a usage without details has no cache or reasoning counts")
        nulls = {"prompt_tokens_details": None, "completion_tokens_details": None}
        return usage | (nulls if details == "null" else {})
    prompt_details: dict = {"cached_tokens": cached, "audio_tokens": 0}
    if cache_write is not None:
        prompt_details["cache_write_tokens"] = cache_write
    return usage | {
        "prompt_tokens_details": prompt_details,
        "completion_tokens_details": {
            "reasoning_tokens": reasoning,
            "audio_tokens": 0,
            "accepted_prediction_tokens": 0,
            "rejected_prediction_tokens": 0,
        },
    }


def _tool_call(index: int, call_id: str, name: str, arguments: str) -> dict:
    return {
        "index": index,
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": arguments},
    }


def completion(
    *,
    id: str,
    model: str,
    text: str | None,
    finish: str,
    prompt: int,
    completion_tokens: int,
    cached: int = 0,
    cache_write: int | None = None,
    reasoning: int = 0,
    tool_calls: tuple[tuple[str, str, str], ...] = (),
    details: str = "full",
    null_usage: bool = False,
) -> Response:
    """An answer. With `null_usage` its `usage` is null, as some OpenAI-compatible servers send."""
    usage = _usage(prompt, completion_tokens, cached, reasoning, cache_write, details)
    message: dict = {"role": "assistant", "content": text, "refusal": None, "annotations": []}
    if tool_calls:
        message["tool_calls"] = [
            {k: v for k, v in _tool_call(i, *call).items() if k != "index"}
            for i, call in enumerate(tool_calls)
        ]
    return Response(
        body={
            "id": id,
            "object": "chat.completion",
            "created": CREATED,
            "model": model,
            "system_fingerprint": FINGERPRINT,
            "service_tier": "default",
            "choices": [
                {"index": 0, "message": message, "finish_reason": finish, "logprobs": None}
            ],
            "usage": None if null_usage else usage,
        }
    )


def _chunk(
    id: str, model: str, delta: dict, finish_reason: str | None = None, index: int = 0
) -> Event:
    return Event(
        {
            "id": id,
            "object": "chat.completion.chunk",
            "created": CREATED,
            "model": model,
            "system_fingerprint": FINGERPRINT,
            "service_tier": "default",
            "choices": [
                {"index": index, "delta": delta, "finish_reason": finish_reason, "logprobs": None}
            ],
            "usage": None,
        }
    )


def chunks(
    *,
    id: str,
    model: str,
    parts: tuple[str, ...],
    finish: str,
    prompt: int,
    completion_tokens: int,
    cached: int = 0,
    cache_write: int | None = None,
    reasoning: int = 0,
    drop_after: int | None = None,
    include_usage: bool = True,
    tool_calls: tuple[tuple[str, str, str], ...] = (),
    details: str = "full",
    usage_on_finish: bool = False,
    error_after: int | None = None,
) -> Response:
    """A stream. With `include_usage`, as sent for `stream_options={"include_usage": True}`.

    OpenAI sends the usage in one more chunk, whose `choices` is empty. `usage_on_finish` puts it
    on the chunk that carries the finish reason instead, as DeepSeek and OpenRouter do.
    `error_after` replaces the rest of the stream with an error after that many chunks. The status
    is 200 by then, so the API can report the failure only in the stream.
    """

    def chunk(delta: dict, finish_reason: str | None = None) -> Event:
        return _chunk(id, model, delta, finish_reason)

    events = [chunk({"role": "assistant", "content": None if tool_calls else "", "refusal": None})]
    if tool_calls:
        for i, (call_id, name, args) in enumerate(tool_calls):
            events.append(
                chunk(
                    {
                        "tool_calls": [
                            {
                                "index": i,
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": ""},
                            }
                        ]
                    }
                )
            )
            if args:
                events.append(
                    chunk(
                        {
                            "tool_calls": [
                                {
                                    "index": i,
                                    "function": {"arguments": args},
                                }
                            ]
                        }
                    )
                )
    events += [chunk({"content": part}) for part in parts]
    events.append(chunk({}, finish))
    if include_usage:
        usage = _usage(prompt, completion_tokens, cached, reasoning, cache_write, details)
        if usage_on_finish:
            events[-1] = Event(events[-1].json | {"usage": usage})
        else:
            events.append(Event(chunk({}).json | {"choices": [], "usage": usage}))
    events.append(Event("[DONE]"))
    if error_after is not None:
        failure = {
            "message": "The server had an error while processing your request. Sorry about that!",
            "type": "server_error",
            "param": None,
            "code": None,
        }
        events = [*events[:error_after], Event({"error": failure})]
    return Response(events=tuple(events), drop_after=drop_after)


def choice_chunks(
    *,
    id: str,
    model: str,
    choices: tuple[tuple[tuple[str, ...], str], ...],
    prompt: int,
    completion_tokens: int,
) -> Response:
    """A stream of several choices, as sent for `n`. Each choice is (its text parts, its finish).

    A chunk holds one choice, named by its `index`, and the choices come side by side. The usage in
    the last chunk is the total of all of them.
    """
    role = {"role": "assistant", "content": "", "refusal": None}
    events = [_chunk(id, model, role, index=i) for i in range(len(choices))]
    for row in zip_longest(*(parts for parts, _ in choices)):
        events += [
            _chunk(id, model, {"content": part}, index=i)
            for i, part in enumerate(row)
            if part is not None
        ]
    events += [_chunk(id, model, {}, finish, i) for i, (_, finish) in enumerate(choices)]
    usage = _usage(prompt, completion_tokens, cached=0, reasoning=0)
    events.append(Event(_chunk(id, model, {}).json | {"choices": [], "usage": usage}))
    return Response(events=(*events, Event("[DONE]")))


def _response(id: str, model: str, status: str, text: str, usage: dict | None) -> dict:
    """The `response` object that the first and the last event of a Responses stream carry."""
    item = {
        "id": "msg_wt_1",
        "type": "message",
        "role": "assistant",
        "status": status,
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    return {
        "id": id,
        "object": "response",
        "created_at": CREATED,
        "status": status,
        "error": None,
        "incomplete_details": None,
        "instructions": None,
        "metadata": {},
        "model": model,
        "output": [item] if text else [],
        "parallel_tool_calls": True,
        "service_tier": "default",
        "temperature": 1.0,
        "tool_choice": "auto",
        "tools": [],
        "top_p": 1.0,
        "usage": usage,
    }


def incomplete_response(
    *, id: str, model: str, parts: tuple[str, ...], input_tokens: int, output_tokens: int
) -> Response:
    """A Responses API stream that the token limit cuts off. It ends with `response.incomplete`.

    That event takes the place of `response.completed`, and carries the usage in the same way.
    """
    text = "".join(parts)
    usage = {
        "input_tokens": input_tokens,
        "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
        "output_tokens": output_tokens,
        "output_tokens_details": {"reasoning_tokens": 0},
        "total_tokens": input_tokens + output_tokens,
    }
    started = _response(id, model, "in_progress", "", None)
    ended: dict = _response(id, model, "incomplete", text, usage) | {
        "incomplete_details": {"reason": "max_output_tokens"}
    }
    item = ended["output"][0]
    place = {"item_id": item["id"], "output_index": 0, "content_index": 0}
    empty = {"type": "output_text", "text": "", "annotations": []}
    stream: list[tuple[str, dict]] = [
        ("response.created", {"response": started}),
        ("response.in_progress", {"response": started}),
        (
            "response.output_item.added",
            {"output_index": 0, "item": item | {"status": "in_progress", "content": []}},
        ),
        ("response.content_part.added", place | {"part": empty}),
        *(("response.output_text.delta", place | {"delta": p, "logprobs": []}) for p in parts),
        ("response.output_text.done", place | {"text": text, "logprobs": []}),
        ("response.content_part.done", place | {"part": empty | {"text": text}}),
        ("response.output_item.done", {"output_index": 0, "item": item}),
        ("response.incomplete", {"response": ended}),
    ]
    return Response(
        events=tuple(
            Event({"type": kind, "sequence_number": i, **data}, event=kind)
            for i, (kind, data) in enumerate(stream)
        )
    )


def error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> Response:
    return Response(
        status=status,
        headers=headers or {},
        body={"error": {"message": message, "type": "requests", "param": None, "code": code}},
    )


def truth(request_model: str, response: Response, read_events: int | None = None) -> Truth:
    """Derive the truth from what the app received.

    For a stream, only the events the app consumed count. An instrumentation sees the same
    events, so a value that never reached the app cannot be expected in the telemetry.
    """
    if response.status >= 400:
        return Truth(request_model=request_model, error=f"HTTP {response.status}")
    if response.body is not None:
        body = response.body
        return Truth(
            request_model=request_model,
            response_model=body["model"],
            response_id=body["id"],
            finish_reasons=tuple(c["finish_reason"] for c in body["choices"]),
            no_usage=body["usage"] is None,
            uncounted=_uncounted(body["usage"]) if body["usage"] else (),
            **(_tokens(body["usage"]) if body["usage"] else {}),
        )
    if response.reaches_drop(read_events):
        return Truth(request_model=request_model, error="connection dropped")
    seen = [e.data for e in response.consumed(read_events) if isinstance(e.data, dict)]
    if failure := next((d["error"] for d in seen if "error" in d), None):
        return Truth(request_model=request_model, error=f"error chunk: {failure['type']}")
    every = [e.data for e in response.events or () if isinstance(e.data, dict)]
    usage = next((d["usage"] for d in seen if d.get("usage")), None)
    full = next((d["usage"] for d in every if d.get("usage")), None)
    finishes = tuple(
        c["finish_reason"] for d in seen for c in d["choices"] if c.get("finish_reason")
    )
    return Truth(
        request_model=request_model,
        response_model=seen[0]["model"] if seen else None,
        response_id=seen[0]["id"] if seen else None,
        finish_reasons=finishes or None,
        unread_counts=tuple(v for v in _tokens(full).values() if v) if full and not usage else (),
        no_usage=full is None,
        uncounted=_uncounted(usage) if usage else (),
        **(_tokens(usage) if usage else {}),
    )


def responses_truth(
    request_model: str, response: Response, read_events: int | None = None
) -> Truth:
    """The truth of a Responses API stream that fails, or that the app reads to its end.

    The last event holds the whole response. The API has a status and no finish reason, so none is
    graded.
    """
    if response.status >= 400:
        return Truth(request_model=request_model, error=f"HTTP {response.status}")
    if response.reaches_drop(read_events):
        return Truth(request_model=request_model, error="connection dropped")
    if read_events is not None:
        raise NotImplementedError("a Responses stream that the app leaves early is not graded yet")
    done = response.stream[-1].json["response"]
    usage = done["usage"]
    return Truth(
        request_model=request_model,
        response_model=done["model"],
        response_id=done["id"],
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        cache_read_tokens=usage["input_tokens_details"]["cached_tokens"] or None,
        reasoning_tokens=usage["output_tokens_details"]["reasoning_tokens"] or None,
    )


def _tokens(usage: dict) -> dict:
    """`prompt_tokens` already holds the cached and the written tokens, unlike Anthropic's count.

    Each details object, and each count inside one, is optional. An absent count is not graded.
    """
    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}
    return {
        "input_tokens": usage["prompt_tokens"],
        "output_tokens": usage["completion_tokens"],
        "cache_read_tokens": prompt_details.get("cached_tokens") or None,
        "cache_write_tokens": prompt_details.get("cache_write_tokens") or None,
        "reasoning_tokens": completion_details.get("reasoning_tokens") or None,
    }


def _uncounted(usage: dict) -> tuple[str, ...]:
    """The counts the usage has no field for, as opposed to a field that holds zero.

    A server that sends no `prompt_tokens_details` reports no cache count at all, so a non-zero
    cache count on a span did not come from the wire. Only the counts that a details object holds
    are listed: `prompt_tokens` and `completion_tokens` are required.
    """
    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}
    fields = {
        "cache_read_tokens": prompt_details.get("cached_tokens"),
        "reasoning_tokens": completion_details.get("reasoning_tokens"),
    }
    return tuple(fact for fact, value in fields.items() if value is None)
