"""The scenario registry. Every token count is distinct and non-round on purpose.

A swapped field, a dropped cache count or a wrong sum then shows up as a wrong number,
never as a coincidental pass. Model names are placeholders: no request leaves the machine.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, TypedDict

from . import recorded
from . import wire_anthropic as an
from . import wire_azure as az
from . import wire_bedrock as br
from . import wire_gemini as ge
from . import wire_openai as oa
from .model import Call, Response, Scenario, Truth

OPENAI_MODEL = "gpt-5-mini"
OPENAI_SERVED = "gpt-5-mini-2026-08-07"
# GPT-5.6 and later bill a prompt-cache write and report it, so the cache-write scenarios use one.
OPENAI_CACHE_MODEL = "gpt-5.6-luna"
OPENAI_CACHE_SERVED = "gpt-5.6-luna-2026-10-14"
# An open-weights model behind an OpenAI-compatible server, such as vLLM or Ollama.
COMPAT_MODEL = "qwen3.5-27b"
COMPAT_SERVED = "Qwen/Qwen3.5-27B-Instruct"
ANTHROPIC_MODEL = "claude-sonnet-5-5"
# The second model of the concurrent scenarios. Placeholders too.
OPENAI_PAIR_MODEL = "gpt-5-nano"
OPENAI_PAIR_SERVED = "gpt-5-nano-2026-08-07"
ANTHROPIC_PAIR_MODEL = "claude-haiku-5-5"
ANTHROPIC_PAIR_SERVED = "claude-haiku-5-5-20261001"
ANTHROPIC_SERVED = "claude-sonnet-5-5-20260915"
# The Gemini API answers with `modelVersion` equal to the requested model id.
GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_SERVED = GEMINI_MODEL
# An Azure request names a deployment. The response names the model behind it.
AZURE_DEPLOYMENT = "wt-chat-deployment"
# A Bedrock request names the model in its path. The Converse response names no model.
BEDROCK_MODEL = "amazon.nova-2-lite-v1:0"
BEDROCK_ANTHROPIC_MODEL = "anthropic.claude-sonnet-5-5-20260915-v1:0"
PARTS = ("The capital", " of France", " is Paris.")


# The shared response arguments below are unpacked with ** into the wire builders. Typing them
# lets a type checker match each key to its keyword; a plain dict reads as one value union.
class _Body(TypedDict):
    model: str
    text: str
    finish: str


class _Stream(TypedDict):
    model: str
    parts: tuple[str, ...]
    finish: str


class _ToolBody(TypedDict):
    model: str
    text: None
    finish: str


class _AnBody(TypedDict):
    model: str
    text: str
    stop: str


class _AnStream(TypedDict):
    model: str
    parts: tuple[str, ...]
    stop: str


class _AnToolBody(TypedDict):
    model: str
    text: None
    stop: str


WEATHER = ("get_weather", {"city": "Paris"})
TIME = ("get_time", {"zone": "Europe/Paris"})

# Async variants run the same fixture through the async client.
ASYNC_PATTERNS = (
    "basic",
    "stream",
    "stream-early-exit",
    "stream-dropped",
    "stream-error-event",
    "stream-helper",
)


def _openai() -> list[Scenario]:
    def sc(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        fields: dict[str, Any] = {"request_model": OPENAI_MODEL} | kw
        return Scenario(
            id=f"openai/{name}",
            provider="openai",
            title=title,
            catches=catches,
            response=response,
            **fields,
        )

    body: _Body = {
        "model": OPENAI_SERVED,
        "text": "The capital of France is Paris.",
        "finish": "stop",
    }
    stream: _Stream = {"model": OPENAI_SERVED, "parts": PARTS, "finish": "stop"}
    return [
        sc(
            "basic",
            "One call",
            "model, id, finish reason and tokens",
            oa.completion(id="chatcmpl-wt-basic", prompt=1187, completion_tokens=263, **body),
        ),
        sc(
            "stream",
            "Stream read to the end",
            "usage read from the final chunk",
            oa.chunks(id="chatcmpl-wt-stream", prompt=2311, completion_tokens=419, **stream),
            stream=True,
        ),
        sc(
            "stream-early-exit",
            "App closes the stream after two chunks",
            "a span that never ends, a drained response",
            oa.chunks(id="chatcmpl-wt-early", prompt=1913, completion_tokens=347, **stream),
            stream=True,
            read_events=2,
        ),
        sc(
            "cache-hit",
            "Prompt cache hit",
            "cached tokens dropped from usage",
            oa.completion(
                id="chatcmpl-wt-cache", prompt=5379, completion_tokens=377, cached=4096, **body
            ),
        ),
        sc(
            "stream-cache-hit",
            "Prompt cache hit, streamed",
            "cached tokens lost in a stream",
            oa.chunks(
                id="chatcmpl-wt-scache", prompt=7213, completion_tokens=511, cached=6144, **stream
            ),
            stream=True,
        ),
        sc(
            "cache-write",
            "Prompt cache read and write",
            "cache writes dropped from usage",
            oa.completion(
                id="chatcmpl-wt-cwrite",
                prompt=6619,
                completion_tokens=401,
                cached=2753,
                cache_write=3181,
                **body | {"model": OPENAI_CACHE_SERVED},
            ),
            request_model=OPENAI_CACHE_MODEL,
        ),
        sc(
            "stream-cache-write",
            "Prompt cache read and write, streamed",
            "cache writes lost in a stream",
            oa.chunks(
                id="chatcmpl-wt-scwrite",
                prompt=8237,
                completion_tokens=457,
                cached=3967,
                cache_write=3539,
                **stream | {"model": OPENAI_CACHE_SERVED},
            ),
            request_model=OPENAI_CACHE_MODEL,
            stream=True,
        ),
        sc(
            "stream-no-usage",
            "Stream without include_usage",
            "token counts invented when the stream carries none",
            oa.chunks(
                id="chatcmpl-wt-nousage",
                prompt=1667,
                completion_tokens=389,
                include_usage=False,
                **stream,
            ),
            stream=True,
            stream_usage=False,
        ),
        sc(
            "tool-call",
            "Two parallel tool calls",
            "the finish reason of a tool-call response",
            oa.completion(
                id="chatcmpl-wt-tools",
                model=OPENAI_SERVED,
                text=None,
                finish="tool_calls",
                prompt=931,
                completion_tokens=88,
                tool_calls=(
                    ("call_wt_1", WEATHER[0], '{"city":"Paris"}'),
                    ("call_wt_2", TIME[0], '{"zone":"Europe/Paris"}'),
                ),
            ),
            tools=True,
        ),
        sc(
            "stream-tool-call",
            "Two parallel tool calls, streamed",
            "the finish reason of a streamed tool-call response",
            oa.chunks(
                id="chatcmpl-wt-stools",
                model=OPENAI_SERVED,
                parts=(),
                finish="tool_calls",
                prompt=1553,
                completion_tokens=173,
                tool_calls=(
                    ("call_wt_1", WEATHER[0], '{"city":"Paris"}'),
                    ("call_wt_2", TIME[0], '{"zone":"Europe/Paris"}'),
                ),
            ),
            tools=True,
            stream=True,
        ),
        sc(
            "rate-limited",
            "HTTP 429",
            "a failed call recorded as a success",
            oa.error(429, "rate_limit_exceeded", "Rate limit reached for gpt-5-mini."),
        ),
        sc(
            "retry-429",
            "HTTP 429 with retry-after, then a success",
            "an error status or duplicate span on a retried call",
            oa.completion(id="chatcmpl-wt-retry", prompt=2477, completion_tokens=367, **body),
            responses=(
                oa.error(
                    429,
                    "rate_limit_exceeded",
                    "Rate limit reached for gpt-5-mini.",
                    headers={"retry-after": "0.1"},
                ),
                oa.completion(id="chatcmpl-wt-retry", prompt=2477, completion_tokens=367, **body),
            ),
            retries=2,
        ),
        sc(
            "stream-dropped",
            "Connection drops mid-stream",
            "an error swallowed into a cut-off answer",
            oa.chunks(
                id="chatcmpl-wt-drop", prompt=1427, completion_tokens=301, drop_after=3, **stream
            ),
            stream=True,
        ),
        sc(
            "reasoning",
            "Reasoning tokens",
            "reasoning tokens lost from output",
            oa.completion(
                id="chatcmpl-wt-reason", prompt=1601, completion_tokens=2219, reasoning=1792, **body
            ),
        ),
        sc(
            "stream-reasoning",
            "Reasoning tokens, streamed",
            "reasoning tokens lost from output in a stream",
            oa.chunks(
                id="chatcmpl-wt-sreason",
                prompt=2089,
                completion_tokens=2459,
                reasoning=1931,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "stream-helper",
            "Stream via with_streaming_response",
            "nothing recorded when using SDK helper context managers",
            oa.chunks(id="chatcmpl-wt-shelper", prompt=2137, completion_tokens=313, **stream),
            stream=True,
            entrypoint="with_streaming_response",
        ),
        sc(
            "stream-n2",
            "Two choices in one stream",
            "one of two finish reasons lost",
            oa.choice_chunks(
                id="chatcmpl-wt-n2",
                model=OPENAI_SERVED,
                choices=((PARTS, "stop"), (("Paris", " is the"), "length")),
                prompt=1381,
                completion_tokens=467,
            ),
            stream=True,
            n=2,
        ),
        sc(
            "stream-error-chunk",
            "The provider fails mid-stream, after HTTP 200",
            "an error in the stream recorded as a success, or a span that never ends",
            oa.chunks(
                id="chatcmpl-wt-errchunk",
                prompt=1451,
                completion_tokens=337,
                error_after=3,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "responses-incomplete",
            "Responses API stream cut off by the token limit",
            "usage read from response.completed only",
            oa.incomplete_response(
                id="resp_wt_incomplete",
                model=OPENAI_SERVED,
                parts=PARTS,
                input_tokens=1433,
                output_tokens=307,
            ),
            stream=True,
            api="responses",
        ),
    ]


def _compat() -> list[Scenario]:
    """OpenAI-compatible servers, called with the openai SDK: vLLM, Ollama, LiteLLM, Together.

    Their usage leaves out the details objects, or sends null for them. The API reference marks
    both as optional, so the shape is valid, and a library must still report input and output
    tokens and must not report a cache count that the response does not carry.
    """

    def sc(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            id=f"openai/compat-{name}",
            provider="openai",
            title=title,
            catches=catches,
            request_model=COMPAT_MODEL,
            response=response,
            **kw,
        )

    body: _Body = {
        "model": COMPAT_SERVED,
        "text": "The capital of France is Paris.",
        "finish": "stop",
    }
    stream: _Stream = {"model": COMPAT_SERVED, "parts": PARTS, "finish": "stop"}
    return [
        sc(
            "no-details",
            "OpenAI-compatible server, usage without details",
            "a crash or an invented cache count when prompt_tokens_details is absent",
            oa.completion(
                id="chatcmpl-wt-cnodet",
                prompt=1129,
                completion_tokens=241,
                details="absent",
                **body,
            ),
        ),
        sc(
            "null-details",
            "OpenAI-compatible server, details sent as null",
            "a crash or an invented cache count when prompt_tokens_details is null",
            oa.completion(
                id="chatcmpl-wt-cnull", prompt=1213, completion_tokens=277, details="null", **body
            ),
        ),
        sc(
            "null-usage",
            "OpenAI-compatible server, usage sent as null",
            "a crash, an error status or an invented count when the answer has no usage",
            oa.completion(
                id="chatcmpl-wt-cnousage",
                prompt=1259,
                completion_tokens=281,
                null_usage=True,
                **body,
            ),
        ),
        sc(
            "stream-no-details",
            "OpenAI-compatible server, streamed usage without details",
            "usage lost in a stream whose final chunk has no details",
            oa.chunks(
                id="chatcmpl-wt-csnodet",
                prompt=1361,
                completion_tokens=293,
                details="absent",
                **stream,
            ),
            stream=True,
        ),
        sc(
            "stream-usage-on-finish",
            "Usage on the chunk with the finish reason",
            "usage lost when it is not in a chunk of its own",
            oa.chunks(
                id="chatcmpl-wt-csfinish",
                prompt=1489,
                completion_tokens=331,
                cached=1063,
                usage_on_finish=True,
                **stream,
            ),
            stream=True,
        ),
    ]


def _replayed(name: str, path, title: str, catches: str) -> Scenario:
    """An OpenAI-compatible response replayed from a fixture file, tagged with its tier."""
    return Scenario(
        id=f"openai/compat-{name}",
        provider="openai",
        title=title,
        catches=catches,
        request_model=recorded.requested_model(path),
        response=recorded.load(path),
        tags=("recorded", recorded.tier(path)),
    )


def _recorded() -> list[Scenario]:
    """Scenarios replayed from fixture files, rather than built in code.

    A file is the way to send a field that the SDK types do not declare, such as DeepSeek's
    `prompt_cache_hit_tokens`: its provenance says where the shape comes from, so the fixture
    check need not accept invented fields in built fixtures.
    """
    abort = recorded.FIXTURES / "openai-responses" / "stream.missing-finish-abort.json"
    compat = [
        _replayed(
            "partial-details",
            recorded.FIXTURES / "ollama-openai" / "truncation.text.json",
            "Ollama, details with a cache count only",
            "a crash or a lost cache count when the details hold only cached_tokens",
        ),
        _replayed(
            "extra-cache-fields",
            recorded.FIXTURES / "deepseek" / "usage.cached-tokens.json",
            "DeepSeek, cache counts in its own fields too",
            "the standard cache count lost next to provider fields",
        ),
        _replayed(
            "extra-timing-fields",
            recorded.FIXTURES / "groq" / "usage.timings.json",
            "Groq, timings in usage and no details",
            "a crash or an invented count when usage holds timings",
        ),
    ]
    return [
        Scenario(
            id="openai/responses-stream-missing-finish-abort",
            provider="openai",
            api="responses",
            title="Responses API stream cut after eight recorded events",
            catches="an aborted stream recorded as a success",
            request_model=recorded.requested_model(abort),
            response=recorded.load(abort),
            stream=True,
            tags=("recorded",),
        ),
        *compat,
    ]


def _anthropic() -> list[Scenario]:
    def sc(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            id=f"anthropic/{name}",
            provider="anthropic",
            title=title,
            catches=catches,
            request_model=ANTHROPIC_MODEL,
            response=response,
            **kw,
        )

    body: _AnBody = {
        "model": ANTHROPIC_SERVED,
        "text": "The capital of France is Paris.",
        "stop": "end_turn",
    }
    stream: _AnStream = {"model": ANTHROPIC_SERVED, "parts": PARTS, "stop": "end_turn"}
    return [
        sc(
            "basic",
            "One call",
            "model, id, finish reason and tokens",
            an.message(id="msg_wt_basic", input_tokens=1187, output_tokens=263, **body),
        ),
        sc(
            "stream",
            "Stream read to the end",
            "usage split across message_start and message_delta",
            an.events(id="msg_wt_stream", input_tokens=2311, output_tokens=419, **stream),
            stream=True,
        ),
        sc(
            "stream-early-exit",
            "App closes the stream after two events",
            "a span that never ends, a drained response",
            an.events(id="msg_wt_early", input_tokens=1913, output_tokens=347, **stream),
            stream=True,
            read_events=2,
        ),
        sc(
            "cache-hit",
            "Prompt cache read and write",
            "cache tokens not added to input tokens",
            an.message(
                id="msg_wt_cache",
                input_tokens=1187,
                output_tokens=377,
                cache_read=4096,
                cache_write=519,
                **body,
            ),
        ),
        sc(
            "stream-cache-hit",
            "Prompt cache read and write, streamed",
            "cache counts reset by message_delta",
            an.events(
                id="msg_wt_scache",
                input_tokens=1543,
                output_tokens=511,
                cache_read=6144,
                cache_write=737,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "stream-cache-cumulative",
            "Cache counts repeated in message_delta",
            "cache tokens counted twice",
            an.events(
                id="msg_wt_cumul",
                input_tokens=1279,
                output_tokens=467,
                cache_read=3583,
                cache_write=811,
                cumulative_delta=True,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "cache-1h",
            "Prompt cache write with a 1-hour part",
            "the TTL breakdown added to the cache writes, or only one part of it reported",
            an.message(
                id="msg_wt_cache1h",
                input_tokens=1307,
                output_tokens=389,
                cache_read=2861,
                cache_write=2120,
                cache_write_1h=1663,
                **body,
            ),
        ),
        sc(
            "stream-cache-1h",
            "Prompt cache write with a 1-hour part, streamed",
            "the TTL breakdown in message_start added to the cache writes",
            an.events(
                id="msg_wt_scache1h",
                input_tokens=1451,
                output_tokens=523,
                cache_read=3217,
                cache_write=2492,
                cache_write_1h=1879,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "stream-error-event",
            "Overloaded error event mid-stream",
            "an error event swallowed into a cut-off answer",
            an.events(
                id="msg_wt_overload",
                input_tokens=1301,
                output_tokens=283,
                error_after=3,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "tool-call",
            "Two parallel tool uses",
            "the finish reason of a tool-call response",
            an.message(
                id="msg_wt_tools",
                model=ANTHROPIC_SERVED,
                text=None,
                stop="tool_use",
                input_tokens=931,
                output_tokens=88,
                tool_uses=(("toolu_wt_1", *WEATHER), ("toolu_wt_2", *TIME)),
            ),
            tools=True,
        ),
        sc(
            "stream-tool-call",
            "Two parallel tool uses, streamed",
            "the finish reason of a streamed tool-call response",
            an.events(
                id="msg_wt_stools",
                model=ANTHROPIC_SERVED,
                parts=(),
                stop="tool_use",
                input_tokens=1619,
                output_tokens=197,
                tool_uses=(("toolu_wt_1", *WEATHER), ("toolu_wt_2", *TIME)),
            ),
            tools=True,
            stream=True,
        ),
        sc(
            "rate-limited",
            "HTTP 429",
            "a failed call recorded as a success",
            an.error(429, "rate_limit_error", "Number of request tokens has exceeded your limit."),
        ),
        sc(
            "retry-429",
            "HTTP 429 with retry-after, then a success",
            "an error status or duplicate span on a retried call",
            an.message(id="msg_wt_retry", input_tokens=2477, output_tokens=367, **body),
            responses=(
                an.error(
                    429,
                    "rate_limit_error",
                    "Number of request tokens has exceeded your limit.",
                    headers={"retry-after": "0.1"},
                ),
                an.message(id="msg_wt_retry", input_tokens=2477, output_tokens=367, **body),
            ),
            retries=2,
        ),
        sc(
            "stream-dropped",
            "Connection drops mid-stream",
            "an error swallowed into a cut-off answer",
            an.events(
                id="msg_wt_drop", input_tokens=1427, output_tokens=301, drop_after=3, **stream
            ),
            stream=True,
        ),
        sc(
            "thinking",
            "Extended thinking",
            "thinking tokens lost from output",
            an.message(
                id="msg_wt_thinking",
                input_tokens=1627,
                output_tokens=1273,
                thinking=(
                    "Let me think about the capital of France. The capital of France is Paris."
                ),
                thinking_tokens=947,
                **body,
            ),
        ),
        sc(
            "stream-thinking",
            "Extended thinking, streamed",
            "thinking tokens lost from output in a stream",
            an.events(
                id="msg_wt_sthink",
                input_tokens=1831,
                output_tokens=1439,
                thinking_parts=(
                    "Let me think about",
                    " the capital of France.",
                    " The capital is Paris.",
                ),
                thinking_tokens=1103,
                **stream,
            ),
            stream=True,
        ),
        sc(
            "stream-usage-grows",
            "Input tokens that grow during the stream",
            "the first input count kept after a web fetch adds a page to the prompt",
            an.events(
                id="msg_wt_grows",
                input_tokens=2687,
                grown_input=10691,
                output_tokens=521,
                **stream,
            ),
            stream=True,
        ),
    ]


def _entrypoints() -> list[Scenario]:
    """Ways into the SDK other than a plain `create`, on ordinary answers.

    An instrumentation wraps the SDK's functions, so each way in can pass around the wrapper, or
    meet a wrapper that does not behave like the object it replaces.
    """
    said = "The capital of France is Paris."

    def openai(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            f"openai/{name}", "openai", title, OPENAI_MODEL, response, catches=catches, **kw
        )

    def anthropic(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            f"anthropic/{name}",
            "anthropic",
            title,
            ANTHROPIC_MODEL,
            response,
            catches=catches,
            **kw,
        )

    def gemini(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            f"gemini/{name}", "gemini", title, GEMINI_MODEL, response, catches=catches, **kw
        )

    body: _Body = {"model": OPENAI_SERVED, "text": said, "finish": "stop"}
    stream: _Stream = {"model": OPENAI_SERVED, "parts": PARTS, "finish": "stop"}
    abody: _AnBody = {"model": ANTHROPIC_SERVED, "text": said, "stop": "end_turn"}
    astream: _AnStream = {"model": ANTHROPIC_SERVED, "parts": PARTS, "stop": "end_turn"}
    gbody: _Body = {"model": GEMINI_SERVED, "text": said, "finish": "STOP"}
    cancelled: dict[str, Any] = {
        "title": "The app's timeout cancels the call (async)",
        "catches": "a span that never ends, or a cancellation that the app does not get",
        "entrypoint": "cancelled",
        "asynchronous": True,
    }
    return [
        openai(
            "raw-stream",
            "Stream read through with_raw_response",
            "nothing recorded when the app also reads the response headers",
            oa.chunks(id="chatcmpl-wt-raw", prompt=2161, completion_tokens=331, **stream),
            stream=True,
            entrypoint="with_raw_response",
        ),
        anthropic(
            "raw",
            "One call through with_raw_response",
            "nothing recorded when the app also reads the response headers",
            an.message(id="msg_wt_raw", input_tokens=1283, output_tokens=239, **abody),
            entrypoint="with_raw_response",
        ),
        anthropic(
            "stream-context",
            "Text read from messages.stream()",
            "nothing recorded through the SDK's stream helper",
            an.events(id="msg_wt_context", input_tokens=2203, output_tokens=443, **astream),
            stream=True,
            entrypoint="stream_context",
        ),
        anthropic(
            "stream-next",
            "Stream whose first event the app takes with next()",
            "a wrapper around the stream that is not an iterator",
            an.events(id="msg_wt_next", input_tokens=2221, output_tokens=449, **astream),
            stream=True,
            entrypoint="next",
        ),
        anthropic(
            "messages-generator",
            "Messages passed as a generator",
            "a generator that the library consumes before the SDK can read it",
            an.message(id="msg_wt_generator", input_tokens=1229, output_tokens=251, **abody),
            entrypoint="messages_generator",
        ),
        openai(
            "async-cancelled",
            response=oa.completion(
                id="chatcmpl-wt-cancelled", prompt=1151, completion_tokens=257, **body
            ),
            **cancelled,
        ),
        anthropic(
            "async-cancelled",
            response=an.message(
                id="msg_wt_cancelled", input_tokens=1151, output_tokens=257, **abody
            ),
            **cancelled,
        ),
        gemini(
            "async-cancelled",
            response=ge.response(id="wt-gemini-cancelled", prompt=1151, candidates=257, **gbody),
            **cancelled,
        ),
    ]


def _plans() -> list[Scenario]:
    """Scenarios with more than one call in the app's trace. Each call's span has its own counts.

    An agent loop asks for the weather, then for the time, then answers. The second and third
    calls send the tool results back, and read most of their prompt from the cache, as a loop does.
    """
    weather = (("call_wt_w", WEATHER[0], '{"city":"Paris"}'),)
    time_ = (("call_wt_t", TIME[0], '{"zone":"Europe/Paris"}'),)
    answer = "It is 18 C and sunny in Paris, and the time is 14:05."
    stream: _Stream = {"model": OPENAI_SERVED, "parts": PARTS, "finish": "stop"}
    astream: _AnStream = {"model": ANTHROPIC_SERVED, "parts": PARTS, "stop": "end_turn"}
    tool: _ToolBody = {"model": OPENAI_SERVED, "text": None, "finish": "tool_calls"}
    openai_loop = (
        oa.completion(
            id="chatcmpl-wt-loop1", prompt=1171, completion_tokens=97, tool_calls=weather, **tool
        ),
        oa.completion(
            id="chatcmpl-wt-loop2",
            prompt=1307,
            completion_tokens=89,
            cached=1093,
            tool_calls=time_,
            **tool,
        ),
        oa.completion(
            id="chatcmpl-wt-loop3",
            model=OPENAI_SERVED,
            text=answer,
            finish="stop",
            prompt=1459,
            completion_tokens=211,
            cached=1279,
        ),
    )
    use: _AnToolBody = {"model": ANTHROPIC_SERVED, "text": None, "stop": "tool_use"}
    anthropic_loop = (
        an.message(
            id="msg_wt_loop1",
            input_tokens=1171,
            output_tokens=97,
            tool_uses=(("toolu_wt_w", *WEATHER),),
            **use,
        ),
        an.message(
            id="msg_wt_loop2",
            input_tokens=214,
            output_tokens=89,
            cache_read=1093,
            tool_uses=(("toolu_wt_t", *TIME),),
            **use,
        ),
        an.message(
            id="msg_wt_loop3",
            model=ANTHROPIC_SERVED,
            text=answer,
            stop="end_turn",
            input_tokens=180,
            output_tokens=211,
            cache_read=1279,
        ),
    )

    def loop(provider: str, model: str, responses: tuple) -> Scenario:
        return Scenario(
            id=f"{provider}/agent-loop",
            provider=provider,
            title="Agent loop: three calls, two with tool results",
            catches="one call's counts on another call's span, or a call with no span",
            request_model=model,
            response=responses[0],
            tools=True,
            calls=tuple(Call(model, r) for r in responses),
        )

    def gather(provider: str, calls: tuple[Call, ...]) -> Scenario:
        return Scenario(
            id=f"{provider}/async-concurrent-streams",
            provider=provider,
            title="Two streams at once with asyncio.gather (async)",
            catches="the counts of one concurrent call on the span of the other",
            request_model=calls[0].request_model,
            response=calls[0].response,
            stream=True,
            asynchronous=True,
            concurrent=True,
            calls=calls,
        )

    # Two models, so each span names its call by its request model, whatever the timing.
    openai_pair = (
        Call(
            OPENAI_MODEL,
            oa.chunks(
                id="chatcmpl-wt-par1", prompt=1033, completion_tokens=149, cached=769, **stream
            ),
        ),
        Call(
            OPENAI_PAIR_MODEL,
            oa.chunks(
                id="chatcmpl-wt-par2",
                prompt=1747,
                completion_tokens=181,
                **stream | {"model": OPENAI_PAIR_SERVED},
            ),
        ),
    )
    anthropic_pair = (
        Call(
            ANTHROPIC_MODEL,
            an.events(
                id="msg_wt_par1", input_tokens=264, output_tokens=149, cache_read=769, **astream
            ),
        ),
        Call(
            ANTHROPIC_PAIR_MODEL,
            an.events(
                id="msg_wt_par2",
                input_tokens=1747,
                output_tokens=181,
                **astream | {"model": ANTHROPIC_PAIR_SERVED},
            ),
        ),
    )
    return [
        loop("openai", OPENAI_MODEL, openai_loop),
        loop("anthropic", ANTHROPIC_MODEL, anthropic_loop),
        gather("openai", openai_pair),
        gather("anthropic", anthropic_pair),
    ]


def _gemini() -> list[Scenario]:
    def sc(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            id=f"gemini/{name}",
            provider="gemini",
            title=title,
            catches=catches,
            request_model=GEMINI_MODEL,
            response=response,
            **kw,
        )

    body: _Body = {
        "model": GEMINI_SERVED,
        "text": "The capital of France is Paris.",
        "finish": "STOP",
    }
    stream: _Stream = {"model": GEMINI_SERVED, "parts": PARTS, "finish": "STOP"}
    return [
        sc(
            "basic",
            "One call",
            "model, id, finish reason and tokens",
            ge.response(id="wt-gemini-basic", prompt=1193, candidates=271, **body),
        ),
        sc(
            "stream",
            "Stream read to the end",
            "usage read from the last chunk",
            ge.chunks(id="wt-gemini-stream", prompt=2333, candidates=431, **stream),
            stream=True,
        ),
        sc(
            "stream-early-exit",
            "App closes the stream after two chunks",
            "a span that never ends, a drained response",
            ge.chunks(id="wt-gemini-early", prompt=1949, candidates=359, **stream),
            stream=True,
            read_events=2,
        ),
        sc(
            "thinking",
            "Thinking tokens",
            "thoughtsTokenCount left out of output tokens",
            ge.response(id="wt-gemini-think", prompt=1609, candidates=241, thoughts=1877, **body),
        ),
        sc(
            "stream-thinking",
            "Thinking tokens, streamed",
            "thoughtsTokenCount left out of output tokens in a stream",
            ge.chunks(id="wt-gemini-sthink", prompt=2083, candidates=317, thoughts=1999, **stream),
            stream=True,
        ),
        sc(
            "cache-hit",
            "Context cache hit",
            "cachedContentTokenCount dropped, or added to input a second time",
            ge.response(id="wt-gemini-cache", prompt=5417, candidates=383, cached=4099, **body),
        ),
        sc(
            "stream-cache-hit",
            "Context cache hit, streamed",
            "cached tokens lost in a stream",
            ge.chunks(id="wt-gemini-scache", prompt=7229, candidates=523, cached=6151, **stream),
            stream=True,
        ),
        sc(
            "rate-limited",
            "HTTP 429 RESOURCE_EXHAUSTED",
            "a failed call recorded as a success",
            ge.error(429, "RESOURCE_EXHAUSTED", "Resource has been exhausted (e.g. check quota)."),
        ),
        sc(
            "stream-dropped",
            "Connection drops mid-stream",
            "an error swallowed into a cut-off answer",
            ge.chunks(id="wt-gemini-drop", prompt=1439, candidates=307, drop_after=2, **stream),
            stream=True,
        ),
        sc(
            "tool-use-prompt",
            "Tokens that Google's own tools add to the prompt",
            "toolUsePromptTokenCount left out of input tokens",
            ge.response(id="wt-gemini-tooluse", prompt=1217, candidates=283, tool_use=613, **body),
        ),
    ]


def _azure() -> list[Scenario]:
    def sc(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        return Scenario(
            id=f"azure/{name}",
            provider="azure",
            title=title,
            catches=catches,
            request_model=AZURE_DEPLOYMENT,
            response=response,
            **kw,
        )

    return [
        sc(
            "basic",
            "One call to a deployment",
            "the deployment name taken for the model, Azure's filter results in the way",
            az.completion(
                id="chatcmpl-wt-azbasic",
                model=OPENAI_SERVED,
                text="The capital of France is Paris.",
                finish="stop",
                prompt=1213,
                completion_tokens=277,
            ),
        ),
        sc(
            "stream",
            "Stream from a deployment",
            "the empty id and model of Azure's first chunk recorded",
            az.chunks(
                id="chatcmpl-wt-azstream",
                model=OPENAI_SERVED,
                parts=PARTS,
                finish="stop",
                prompt=2341,
                completion_tokens=433,
            ),
            stream=True,
        ),
    ]


def _bedrock() -> list[Scenario]:
    """Converse and ConverseStream through boto3. boto3 has no async client, so no async twins."""

    def sc(name: str, title: str, catches: str, response: Response, **kw: Any) -> Scenario:
        kw.setdefault("request_model", BEDROCK_MODEL)
        return Scenario(
            id=f"bedrock/{name}",
            provider="bedrock",
            title=title,
            catches=catches,
            response=response,
            **kw,
        )

    return [
        sc(
            "basic",
            "One Converse call",
            "stop reason and tokens",
            br.response(
                text="The capital of France is Paris.",
                stop="end_turn",
                input_tokens=1201,
                output_tokens=263,
            ),
        ),
        sc(
            "stream",
            "ConverseStream read to the end",
            "usage read from the metadata event",
            br.events(parts=PARTS, stop="end_turn", input_tokens=2339, output_tokens=419),
            stream=True,
        ),
        sc(
            "stream-early-exit",
            "App closes the stream after two events",
            "a span that never ends, a drained response",
            br.events(parts=PARTS, stop="end_turn", input_tokens=1951, output_tokens=353),
            stream=True,
            read_events=2,
        ),
        sc(
            "rate-limited",
            "HTTP 429 ThrottlingException",
            "a failed call recorded as a success",
            br.error(
                429, "ThrottlingException", "Too many requests, please wait before trying again."
            ),
        ),
        sc(
            "stream-dropped",
            "Connection drops mid-stream",
            "an error swallowed into a cut-off answer",
            br.events(
                parts=PARTS, stop="end_turn", input_tokens=1447, output_tokens=311, drop_after=2
            ),
            stream=True,
        ),
        sc(
            "cache-hit",
            "Prompt cache read and write",
            "cache tokens left out of input",
            br.response(
                text="The capital of France is Paris.",
                stop="end_turn",
                input_tokens=1237,
                output_tokens=269,
                cache_read=4111,
                cache_write=1031,
            ),
        ),
        sc(
            "stream-cache-hit",
            "Prompt cache read and write, streamed",
            "cache tokens left out of input in a stream",
            br.events(
                parts=PARTS,
                stop="end_turn",
                input_tokens=1553,
                output_tokens=433,
                cache_read=5171,
                cache_write=823,
            ),
            stream=True,
        ),
        sc(
            "invoke-model",
            "InvokeModel with an Anthropic body",
            "Anthropic body and tokens through invoke_model",
            br.invoke_response(
                id="msg_wt_br_invoke",
                model=ANTHROPIC_SERVED,
                text="The capital of France is Paris.",
                stop="end_turn",
                input_tokens=1277,
                output_tokens=281,
            ),
            request_model=BEDROCK_ANTHROPIC_MODEL,
            api="invoke_model",
        ),
        sc(
            "invoke-model-stream",
            "InvokeModelWithResponseStream with an Anthropic body",
            "Anthropic stream events inside Bedrock chunk frames",
            br.invoke_events(
                id="msg_wt_br_invoke_stream",
                model=ANTHROPIC_SERVED,
                parts=PARTS,
                stop="end_turn",
                input_tokens=2389,
                output_tokens=439,
            ),
            request_model=BEDROCK_ANTHROPIC_MODEL,
            api="invoke_model",
            stream=True,
        ),
        sc(
            "invoke-model-stream-early-exit",
            "App closes the InvokeModel stream after two events",
            "a span that never ends, a drained response",
            br.invoke_events(
                id="msg_wt_br_invoke_early",
                model=ANTHROPIC_SERVED,
                parts=PARTS,
                stop="end_turn",
                input_tokens=1993,
                output_tokens=367,
            ),
            request_model=BEDROCK_ANTHROPIC_MODEL,
            api="invoke_model",
            stream=True,
            read_events=2,
        ),
        sc(
            "invoke-model-cache-hit",
            "InvokeModel prompt cache read and write",
            "cache tokens left out of input",
            br.invoke_response(
                id="msg_wt_br_invoke_cache",
                model=ANTHROPIC_SERVED,
                text="The capital of France is Paris.",
                stop="end_turn",
                input_tokens=1291,
                output_tokens=293,
                cache_read=4153,
                cache_write=1049,
            ),
            request_model=BEDROCK_ANTHROPIC_MODEL,
            api="invoke_model",
        ),
        sc(
            "invoke-model-stream-cache-hit",
            "InvokeModel prompt cache read and write, streamed",
            "cache tokens left out of input in a stream",
            br.invoke_events(
                id="msg_wt_br_invoke_stream_cache",
                model=ANTHROPIC_SERVED,
                parts=PARTS,
                stop="end_turn",
                input_tokens=1579,
                output_tokens=449,
                cache_read=5209,
                cache_write=853,
            ),
            request_model=BEDROCK_ANTHROPIC_MODEL,
            api="invoke_model",
            stream=True,
        ),
    ]


# The early exit through a `with` block, for the SDKs whose stream is a context manager. The
# google-genai stream is a plain generator.
WITH_BLOCK_PROVIDERS = ("openai", "anthropic")


def _with_block(scenarios: list[Scenario]) -> list[Scenario]:
    """The early exit again, leaving a `with` block instead of calling `close()`."""
    extra = []
    for s in scenarios:
        provider, name = s.id.split("/", 1)
        if name == "stream-early-exit" and provider in WITH_BLOCK_PROVIDERS:
            extra.append(
                replace(
                    s,
                    id=f"{provider}/stream-early-exit-with",
                    with_block=True,
                    title=f"{s.title.replace('closes', 'leaves')} with a with block",
                )
            )
    return scenarios + extra


def _with_async(scenarios: list[Scenario]) -> list[Scenario]:
    extra = []
    for s in scenarios:
        provider, name = s.id.split("/", 1)
        if name in ASYNC_PATTERNS:
            extra.append(
                replace(
                    s, id=f"{provider}/async-{name}", asynchronous=True, title=f"{s.title} (async)"
                )
            )
    return scenarios + extra


# Content capture: the basic call and the full stream again, with the library's own switch for
# recording prompt and completion text set off, and set on. The other scenarios leave it alone.
CONTENT_PATTERNS = {"basic": "content", "stream": "stream-content"}


def _with_content(scenarios: list[Scenario]) -> list[Scenario]:
    extra = []
    for s in scenarios:
        provider, name = s.id.split("/", 1)
        if name in CONTENT_PATTERNS:
            for mode in ("off", "on"):
                extra.append(
                    replace(
                        s,
                        id=f"{provider}/{CONTENT_PATTERNS[name]}-{mode}",
                        content=mode,
                        title=f"{s.title}, content capture switched {mode}",
                        catches="prompt and completion text recorded against the switch"
                        if mode == "off"
                        else "completion text that differs from what the app read",
                    )
                )
    return scenarios + extra


SCENARIOS: dict[str, Scenario] = {
    s.id: s
    for s in _with_content(_with_async(_with_block(_openai() + _anthropic())))
    + _with_async(_with_block(_gemini() + _azure()))
    + _bedrock()
    + _compat()
    + _recorded()
    + _plans()
    + _entrypoints()
}


def depends_on(scenario_id: str) -> str | None:
    """The scenario whose cell decides this one's verdict: an early exit depends on its full stream.

    When a library records no span for the full stream, an early exit is graded as the same gap
    (`missing`), not as a span lost by the exit. See runner._downgrade_unsupported_streams.
    """
    if "early-exit" not in scenario_id:
        return None
    full = scenario_id.replace("-early-exit", "").removesuffix("-with")
    return full if full in SCENARIOS else None


def with_dependencies(ids: list[str]) -> list[str]:
    """The selected scenarios, each once, followed by the scenarios their verdicts depend on."""
    out = list(dict.fromkeys(ids))
    for sid in list(out):
        if (needed := depends_on(sid)) and needed not in out:
            out.append(needed)
    return out


def get(scenario_id: str) -> Scenario:
    try:
        return SCENARIOS[scenario_id]
    except KeyError:
        raise KeyError(f"unknown scenario {scenario_id!r}; run `spantruth list`") from None


def by_key(key: str) -> Scenario:
    return get(key.replace("--", "/"))


def truth(scenario: Scenario) -> Truth:
    if scenario.entrypoint == "cancelled":
        return Truth(request_model=scenario.request_model, cancelled=True)
    if scenario.calls:
        one = [
            replace(
                scenario, calls=(), responses=(), request_model=c.request_model, response=c.response
            )
            for c in scenario.calls
        ]
        return Truth(request_model=scenario.request_model, calls=tuple(truth(c) for c in one))
    if scenario.api == "responses":
        derive = oa.responses_truth
    elif scenario.provider == "gemini":
        derive = ge.truth
    elif scenario.provider == "azure":
        derive = az.truth
    elif scenario.provider == "bedrock":
        derive = br.invoke_truth if scenario.api == "invoke_model" else br.truth
    else:
        derive = oa.truth if scenario.provider == "openai" else an.truth
    return derive(scenario.request_model, scenario.response, scenario.read_events)


def call_plan(scenario_id: str) -> dict[str, Any]:
    return get(scenario_id).call_plan()


def all_call_plans() -> dict[str, dict[str, Any]]:
    return {s.id: s.call_plan() for s in SCENARIOS.values()}
