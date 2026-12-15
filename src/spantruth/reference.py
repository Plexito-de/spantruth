"""A small, plain instrumentation of the openai, anthropic, google-genai and boto3 SDKs.

It exists to test the suite, not to be used. `control-honest` runs it as written and has to
pass every check. `control-faulty` runs it with known faults switched on and has to fail
exactly the checks those faults target. If either control moves, the suite is broken.

Content capture follows OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT, off by default, as
in the OpenTelemetry GenAI instrumentations: `true`, `span_only` or `span_and_event` records the
prompt and the completion text as `gen_ai.input.messages` and `gen_ai.output.messages`.

With a meter provider, each call that ends with usage also records the token histograms
`gen_ai.client.inference.operation.input_tokens` and `...output_tokens`, with the span's counts.

Faults:
    anthropic-raw-input         report Anthropic's wire `input_tokens`, without cache tokens
    close-leaks-span            `stream.close()` does not end the span
    content-first-chunk         a stream's recorded completion text is its first chunk only
    content-ignores-off         prompt and completion text are recorded with the switch off
    errors-as-success           exceptions are not recorded on the span
    estimate-tokens             a stream without usage gets an estimate from the text length
    gemini-candidates-output    report Gemini's `candidatesTokenCount` as output, without thoughts
    metric-reasoning-left-out   the output token metric leaves out reasoning tokens
    retry-as-error              a retried operation that succeeds still sets Error status
"""

from __future__ import annotations

import functools
import io
import json
import os
from collections.abc import Set as AbstractSet
from typing import Any

from opentelemetry.trace import SpanKind, Status, StatusCode, Tracer

CONTENT_SWITCH = "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"
CONTENT_ON = {"true", "span_only", "span_and_event"}


def _parts(text: str) -> list[dict[str, str]]:
    return [{"type": "text", "content": text}]


def _message(message: Any) -> dict:
    """A message of the prompt as a dict. An agent loop sends back the SDK's own message object."""
    if isinstance(message, dict):
        return message
    dump = getattr(message, "model_dump", None)
    return dump() if callable(dump) else {}


# The bucket boundaries the GenAI conventions advise for the token histograms.
TOKEN_BUCKETS = [4**i for i in range(14)]


class _Meters:
    def __init__(self, meter_provider: Any) -> None:
        meter = meter_provider.get_meter("spantruth.reference")
        self.input, self.output = (
            meter.create_histogram(
                f"gen_ai.client.inference.operation.{direction}_tokens",
                unit="{token}",
                explicit_bucket_boundaries_advisory=TOKEN_BUCKETS,
            )
            for direction in ("input", "output")
        )


class _Call:
    """The span of one call and the facts gathered for it."""

    def __init__(
        self,
        tracer: Tracer,
        provider: str,
        model: str,
        faults: AbstractSet[str],
        prompt: Any = None,
        operation: str = "chat",
        meters: _Meters | None = None,
    ) -> None:
        self.span = tracer.start_span(
            f"{operation} {model}",
            kind=SpanKind.CLIENT,
            attributes={
                "gen_ai.operation.name": operation,
                "gen_ai.provider.name": provider,
                "gen_ai.request.model": model,
            },
        )
        self.provider, self.faults, self.meters = provider, faults, meters
        self.operation = operation
        self.reasoning_in_output = True
        self.model = model
        # The usage and model values set on the span, which the token metrics repeat.
        self.tokens: dict[str, Any] = {}
        self.failed = False
        self.finish: list[str] = []
        self.text = ""
        self.chunks: list[str] = []
        self.capture = os.environ.get(CONTENT_SWITCH, "").lower() in CONTENT_ON or (
            "content-ignores-off" in faults
        )
        if "consume-iterable-prompt" in faults and not isinstance(prompt, (list, str, type(None))):
            list(prompt)  # Reads a one-pass prompt, such as a generator, so the SDK sends it empty.
        if self.capture and isinstance(prompt, list):
            sent = [_message(m) for m in prompt]
            messages = [
                {"role": m["role"], "parts": _parts(m["content"])}
                for m in sent
                if isinstance(m.get("content"), str)
            ]
            self.set("gen_ai.input.messages", json.dumps(messages))
        self.usage_seen = False
        self.ended = False
        self.response_id = ""

    def set(self, key: str, value: Any) -> None:
        if value is not None:
            if key == "gen_ai.response.id":
                self.response_id = str(value)
            if key.startswith("gen_ai.usage.") or key == "gen_ai.response.model":
                self.tokens[key] = value
            self.span.set_attribute(key, value)

    def usage(
        self, inp: int, out: int | None, read: int = 0, write: int = 0, reasoning: int = 0
    ) -> None:
        self.usage_seen = True
        # Anthropic and Bedrock report the cache tokens apart from their input count.
        raw = self.provider == "anthropic" and "anthropic-raw-input" in self.faults
        if self.provider in ("anthropic", "aws.bedrock") and not raw:
            inp += read + write
        self.set("gen_ai.usage.input_tokens", inp)
        self.set("gen_ai.usage.output_tokens", out)
        self.set("gen_ai.usage.cache_read.input_tokens", read or None)
        self.set("gen_ai.usage.cache_write.input_tokens", write or None)
        self.set("gen_ai.usage.reasoning.output_tokens", reasoning or None)

    def add_text(self, chunk: str) -> None:
        self.text += chunk
        self.chunks.append(chunk)

    def _record_output(self) -> None:
        text = self.text
        if "content-first-chunk" in self.faults and self.chunks:
            text = self.chunks[0]
        message = {"role": "assistant", "parts": _parts(text)}
        if self.finish:
            message["finish_reason"] = self.finish[0]
        self.set("gen_ai.output.messages", json.dumps([message]))

    def fail(self, exc: BaseException) -> None:
        self.failed = True
        if "errors-as-success" not in self.faults:
            self.span.set_status(Status(StatusCode.ERROR, str(exc)[:200]))
            self.set("error.type", type(exc).__name__)
        self.end()

    def end(self) -> None:
        if self.ended:
            return
        self.ended = True
        if self.finish:
            self.set("gen_ai.response.finish_reasons", self.finish)
        if self.capture and self.text:
            self._record_output()
        if not self.usage_seen and self.text and "estimate-tokens" in self.faults:
            self.set("gen_ai.usage.output_tokens", max(1, len(self.text) // 4))
        if "retry-as-error" in self.faults and (
            self.response_id.endswith("-retry") or self.response_id.endswith("_retry")
        ):
            self.span.set_status(Status(StatusCode.ERROR, "429 Too Many Requests"))
        if not self.failed:
            self._record_metrics()
        self.span.end()

    def _record_metrics(self) -> None:
        """The token histograms, with the counts the span carries."""
        if self.meters is None:
            return
        attributes = {
            "gen_ai.operation.name": self.operation,
            "gen_ai.provider.name": self.provider,
            "gen_ai.request.model": self.model,
        }
        if "gen_ai.response.model" in self.tokens:
            attributes["gen_ai.response.model"] = self.tokens["gen_ai.response.model"]
        inp = self.tokens.get("gen_ai.usage.input_tokens")
        out = self.tokens.get("gen_ai.usage.output_tokens")
        # The fault takes the reasoning tokens out of a count that holds them. A span count that
        # already leaves them out (gemini-candidates-output) goes to the metric as it is.
        if (
            out is not None
            and "metric-reasoning-left-out" in self.faults
            and self.reasoning_in_output
        ):
            out -= self.tokens.get("gen_ai.usage.reasoning.output_tokens") or 0
        if inp is not None:
            self.meters.input.record(inp, attributes)
        if out is not None:
            self.meters.output.record(out, attributes)


def _openai_response(call: _Call, r: Any) -> None:
    call.set("gen_ai.response.model", r.model)
    call.set("gen_ai.response.id", r.id)
    call.finish = [c.finish_reason for c in r.choices]
    if r.choices and r.choices[0].message.content:
        call.add_text(r.choices[0].message.content)
    _openai_usage(call, r.usage)


def _openai_usage(call: _Call, u: Any) -> None:
    if u is None:
        return  # an OpenAI-compatible server can send `"usage": null`
    cached = getattr(u.prompt_tokens_details, "cached_tokens", 0) or 0
    written = getattr(u.prompt_tokens_details, "cache_write_tokens", 0) or 0
    reasoning = getattr(u.completion_tokens_details, "reasoning_tokens", 0) or 0
    call.usage(
        u.prompt_tokens, u.completion_tokens, read=cached, write=written, reasoning=reasoning
    )


def _openai_chunk(call: _Call, c: Any) -> None:
    call.set("gen_ai.response.model", c.model)
    call.set("gen_ai.response.id", c.id)
    for choice in c.choices:
        if choice.delta.content:
            call.add_text(choice.delta.content)
        if choice.finish_reason:
            call.finish.append(choice.finish_reason)
    if c.usage:
        _openai_usage(call, c.usage)


def _responses_event(call: _Call, e: Any) -> None:
    ended = e.type in ("response.completed", "response.incomplete")
    if ended or e.type == "response.created":
        call.set("gen_ai.response.model", e.response.model)
        call.set("gen_ai.response.id", e.response.id)
    if ended and e.response.usage:
        u = e.response.usage
        call.usage(
            u.input_tokens,
            u.output_tokens,
            read=u.input_tokens_details.cached_tokens or 0,
            reasoning=u.output_tokens_details.reasoning_tokens or 0,
        )
    elif e.type == "response.output_text.delta":
        call.add_text(e.delta)


def _anthropic_response(call: _Call, r: Any) -> None:
    call.set("gen_ai.response.model", r.model)
    call.set("gen_ai.response.id", r.id)
    call.finish = [r.stop_reason]
    for block in r.content:
        if block.type == "text":
            call.add_text(block.text)
    u = r.usage
    thinking = getattr(getattr(u, "output_tokens_details", None), "thinking_tokens", 0) or 0
    call.usage(
        u.input_tokens,
        u.output_tokens,
        u.cache_read_input_tokens or 0,
        u.cache_creation_input_tokens or 0,
        reasoning=thinking,
    )


def _anthropic_event(call: _Call, e: Any) -> None:
    if e.type == "message_start":
        m = e.message
        call.set("gen_ai.response.model", m.model)
        call.set("gen_ai.response.id", m.id)
        u = m.usage
        call.usage(
            u.input_tokens, None, u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
        )
    elif e.type == "message_delta":
        # The counts here are cumulative, so each one replaces the count of message_start. It may
        # leave out the input and cache counts. A web fetch makes the input count grow.
        u = e.usage
        if u.input_tokens is not None:
            call.usage(
                u.input_tokens,
                None,
                u.cache_read_input_tokens or 0,
                u.cache_creation_input_tokens or 0,
            )
        call.set("gen_ai.usage.output_tokens", u.output_tokens)
        thinking = (
            getattr(getattr(e.usage, "output_tokens_details", None), "thinking_tokens", 0) or 0
        )
        if thinking:
            call.set("gen_ai.usage.reasoning.output_tokens", thinking)
        if e.delta.stop_reason:
            call.finish = [e.delta.stop_reason]
    elif e.type == "content_block_delta" and e.delta.type == "text_delta":
        call.add_text(e.delta.text)


def _gemini_usage(call: _Call, u: Any) -> None:
    """`promptTokenCount` holds the cached tokens, and leaves out those of a tool-use prompt.

    `candidatesTokenCount` leaves out thoughts.
    """
    if u is None or u.prompt_token_count is None:
        return
    # Every stream chunk carries the counts so far, so each one replaces the last.
    thoughts = u.thoughts_token_count or 0
    out = u.candidates_token_count or 0
    if "gemini-candidates-output" in call.faults:
        call.reasoning_in_output = False
    else:
        out += thoughts
    cached = u.cached_content_token_count or 0
    inp = u.prompt_token_count + (u.tool_use_prompt_token_count or 0)
    call.usage(inp, out, read=cached, reasoning=thoughts)


def _gemini_response(call: _Call, r: Any) -> None:
    call.set("gen_ai.response.model", r.model_version)
    call.set("gen_ai.response.id", r.response_id)
    finish = [c.finish_reason.value for c in r.candidates or () if c.finish_reason]
    if finish:
        call.finish = finish
    _gemini_usage(call, r.usage_metadata)
    call.text += r.text or ""


class _GeminiStream:
    """A google-genai stream is a plain generator, so the wrapper is one too."""

    def __init__(self, inner: Any, call: _Call) -> None:
        self._inner, self._call = inner, call

    def _closed(self) -> None:
        if "close-leaks-span" not in self._call.faults:
            self._call.end()

    def __iter__(self):
        try:
            for chunk in self._inner:
                _gemini_response(self._call, chunk)
                yield chunk
        except GeneratorExit:
            self._inner.close()
            self._closed()
            raise
        except Exception as exc:
            self._call.fail(exc)
            raise
        self._call.end()

    async def __aiter__(self):
        try:
            async for chunk in self._inner:
                _gemini_response(self._call, chunk)
                yield chunk
        except GeneratorExit:
            await self._inner.aclose()
            self._closed()
            raise
        except Exception as exc:
            self._call.fail(exc)
            raise
        self._call.end()


def _instrument_gemini(tracer: Tracer, faults: set[str], meters: _Meters | None = None) -> None:
    """Wrap `Models` and `AsyncModels` of google-genai, for the Gemini API.

    The conventions name the provider `gcp.gemini` for the generativelanguage.googleapis.com
    endpoint (`gcp.vertex_ai` is Vertex AI), and the operation `generate_content`:
    model/gen-ai/registry.yaml#L22-L28 and #L650-L653 at the pinned commit.
    """
    import google.genai.models as gm

    def begin(kwargs: dict) -> _Call:
        model = kwargs.get("model", "")
        operation = "generate_content"
        return _Call(tracer, "gcp.gemini", model, faults, operation=operation, meters=meters)

    def plain(create):
        @functools.wraps(create)
        def wrapper(self, *args, **kwargs):
            call = begin(kwargs)
            try:
                result = create(self, *args, **kwargs)
            except Exception as exc:
                call.fail(exc)
                raise
            _gemini_response(call, result)
            call.end()
            return result

        return wrapper

    def aplain(create):
        @functools.wraps(create)
        async def wrapper(self, *args, **kwargs):
            call = begin(kwargs)
            try:
                result = await create(self, *args, **kwargs)
            except BaseException as exc:  # a cancelled call too
                call.fail(exc)
                raise
            _gemini_response(call, result)
            call.end()
            return result

        return wrapper

    def stream(create):
        @functools.wraps(create)
        def wrapper(self, *args, **kwargs):
            # The SDK sends the request on the first `next()`, so errors surface while iterating.
            return iter(_GeminiStream(create(self, *args, **kwargs), begin(kwargs)))

        return wrapper

    def astream(create):
        @functools.wraps(create)
        async def wrapper(self, *args, **kwargs):
            call = begin(kwargs)
            try:
                inner = await create(self, *args, **kwargs)
            except BaseException as exc:
                call.fail(exc)
                raise
            return _GeminiStream(inner, call).__aiter__()

        return wrapper

    gm.Models.generate_content = plain(gm.Models.generate_content)
    gm.Models.generate_content_stream = stream(gm.Models.generate_content_stream)
    gm.AsyncModels.generate_content = aplain(gm.AsyncModels.generate_content)
    gm.AsyncModels.generate_content_stream = astream(gm.AsyncModels.generate_content_stream)


def _bedrock_usage(call: _Call, u: dict) -> None:
    call.usage(
        u["inputTokens"],
        u["outputTokens"],
        u.get("cacheReadInputTokens", 0),
        u.get("cacheWriteInputTokens", 0),
    )


def _bedrock_event(call: _Call, event: dict) -> None:
    """One ConverseStream event, as botocore yields it: `{event type: payload}`."""
    if "contentBlockDelta" in event:
        call.add_text(event["contentBlockDelta"]["delta"].get("text", ""))
    elif "messageStop" in event:
        call.finish = [event["messageStop"]["stopReason"]]
    elif "metadata" in event:
        _bedrock_usage(call, event["metadata"]["usage"])


def _bedrock_invoke_event(call: _Call, event: dict) -> None:
    """One InvokeModelWithResponseStream chunk: `{"chunk": {"bytes": b'...'}}`."""
    if "chunk" not in event:
        return
    data = json.loads(event["chunk"]["bytes"])
    etype = data.get("type")
    if etype == "message_start":
        m = data.get("message", {})
        call.set("gen_ai.response.model", m.get("model"))
        call.set("gen_ai.response.id", m.get("id"))
        u = m.get("usage") or {}
        call.usage(
            u["input_tokens"],
            None,
            u.get("cache_read_input_tokens") or 0,
            u.get("cache_creation_input_tokens") or 0,
        )
    elif etype == "message_delta":
        u = data.get("usage") or {}
        if u.get("input_tokens") is not None:
            call.usage(
                u["input_tokens"],
                None,
                u.get("cache_read_input_tokens") or 0,
                u.get("cache_creation_input_tokens") or 0,
            )
        call.set("gen_ai.usage.output_tokens", u.get("output_tokens"))
        stop = data.get("delta", {}).get("stop_reason")
        if stop:
            call.finish = [stop]
    elif etype == "content_block_delta" and data.get("delta", {}).get("type") == "text_delta":
        call.add_text(data["delta"].get("text", ""))


class _BedrockStream:
    """botocore's EventStream: iterated, then closed with `close()`, which ends the span."""

    def __init__(self, inner: Any, call: _Call, on_event=_bedrock_event) -> None:
        self._inner, self._call, self._on_event = inner, call, on_event

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __iter__(self):
        try:
            for event in self._inner:
                self._on_event(self._call, event)
                yield event
        except Exception as exc:
            self._call.fail(exc)
            raise
        self._call.end()

    def close(self) -> None:
        self._inner.close()
        if "close-leaks-span" not in self._call.faults:
            self._call.end()


def _instrument_bedrock(tracer: Tracer, faults: set[str], meters: _Meters | None = None) -> None:
    """Wrap botocore's API call for the `bedrock-runtime` operations.

    boto3 makes its client classes at run time, so the wrapper sits on the base class that every
    client calls through. The conventions name the provider `aws.bedrock`
    (model/gen-ai/registry.yaml#L49-L52 at the pinned commit), and a Converse call is a `chat`.
    """
    import botocore.client
    from botocore.response import StreamingBody

    original = botocore.client.BaseClient._make_api_call
    operations = {"Converse", "ConverseStream", "InvokeModel", "InvokeModelWithResponseStream"}

    @functools.wraps(original)
    def wrapper(self, operation_name: str, api_params: dict) -> Any:
        service = self.meta.service_model.service_name
        if service != "bedrock-runtime" or operation_name not in operations:
            return original(self, operation_name, api_params)
        model = api_params.get("modelId", "")
        call = _Call(tracer, "aws.bedrock", model, faults, meters=meters)
        try:
            result = original(self, operation_name, api_params)
        except Exception as exc:
            call.fail(exc)
            raise
        if operation_name == "ConverseStream":
            result["stream"] = _BedrockStream(result["stream"], call)
            return result
        if operation_name == "InvokeModelWithResponseStream":
            result["body"] = _BedrockStream(result["body"], call, _bedrock_invoke_event)
            return result
        if operation_name == "InvokeModel":
            raw = result["body"].read()
            result["body"] = StreamingBody(io.BytesIO(raw), len(raw))
            data = json.loads(raw)
            call.set("gen_ai.response.model", data.get("model"))
            call.set("gen_ai.response.id", data.get("id"))
            if data.get("stop_reason"):
                call.finish = [data["stop_reason"]]
            for block in data.get("content", ()):
                if block.get("type") == "text":
                    call.add_text(block.get("text", ""))
            u = data.get("usage") or {}
            call.usage(
                u["input_tokens"],
                u["output_tokens"],
                u.get("cache_read_input_tokens") or 0,
                u.get("cache_creation_input_tokens") or 0,
            )
            call.end()
            return result
        for block in result["output"]["message"]["content"]:
            call.add_text(block.get("text", ""))
        call.finish = [result["stopReason"]]
        _bedrock_usage(call, result["usage"])
        call.end()
        return result

    botocore.client.BaseClient._make_api_call = wrapper


class _Stream:
    def __init__(self, inner: Any, call: _Call, on_event) -> None:
        self._inner, self._call, self._on_event = inner, call, on_event

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def __iter__(self):
        try:
            for event in self._inner:
                self._on_event(self._call, event)
                yield event
        except Exception as exc:
            self._call.fail(exc)
            raise
        self._call.end()

    def __next__(self):
        try:
            event = next(self._inner)
        except StopIteration:
            self._call.end()
            raise
        except Exception as exc:
            self._call.fail(exc)
            raise
        self._on_event(self._call, event)
        return event

    def __aiter__(self):
        return self._agen()

    async def _agen(self):
        try:
            async for event in self._inner:
                self._on_event(self._call, event)
                yield event
        except Exception as exc:
            self._call.fail(exc)
            raise
        self._call.end()

    def parse(self) -> Any:
        parsed = self._inner.parse()
        if hasattr(parsed, "__await__"):

            async def _aparse():
                res = await parsed
                if hasattr(res, "__aiter__"):
                    return _Stream(res, self._call, self._on_event)
                return res

            return _aparse()
        if hasattr(parsed, "__iter__"):
            return _Stream(parsed, self._call, self._on_event)
        return parsed

    def _closed(self) -> None:
        if "close-leaks-span" not in self._call.faults:
            self._call.end()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._inner.__exit__(*exc)
        self._closed()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._inner.__aexit__(*exc)
        self._closed()

    def close(self):
        result = self._inner.close()
        if hasattr(result, "__await__"):
            return self._aclose(result)
        self._closed()
        return result

    async def _aclose(self, pending):
        await pending
        self._closed()


class _MessageStream(_Stream):
    """What `messages.stream()` gives the app: the events, the text alone, and the message."""

    @property
    def text_stream(self):
        return (event.text for event in self if event.type == "text")

    def get_final_message(self) -> Any:
        for _event in self:
            pass
        return self._inner.get_final_message()


class _MessageStreamManager:
    """`messages.stream()` is a context manager that sends the request when the app enters it."""

    def __init__(self, inner: Any, begin) -> None:
        self._inner, self._begin = inner, begin

    def __enter__(self) -> _MessageStream:
        call = self._begin()
        try:
            stream = self._inner.__enter__()
        except Exception as exc:
            call.fail(exc)
            raise
        self._stream = _MessageStream(stream, call, _anthropic_event)
        return self._stream

    def __exit__(self, *exc):
        self._inner.__exit__(*exc)
        self._stream._closed()


def _provider(resource: Any, provider: str) -> str:
    """`azure.ai.openai` for a call made through an Azure client: registry.yaml#L41-L44.

    The provider name follows the instrumentation's best knowledge of the endpoint
    (registry.yaml#L84-L87), and an AzureOpenAI client knows it calls Azure.
    """
    from openai.lib.azure import BaseAzureClient

    return "azure.ai.openai" if isinstance(resource._client, BaseAzureClient) else provider


def _wrap(
    tracer: Tracer,
    provider: str,
    faults: set[str],
    on_result,
    on_event,
    create,
    is_async,
    meters: _Meters | None = None,
):
    def begin(resource: Any, kwargs: dict) -> _Call:
        name = _provider(resource, provider) if provider == "openai" else provider
        prompt = kwargs.get("messages", kwargs.get("input"))
        return _Call(tracer, name, kwargs.get("model", ""), faults, prompt, meters=meters)

    # Decided by class, not by inspection: the SDKs wrap async methods in sync decorators.
    if is_async:

        @functools.wraps(create)
        async def acall(self, *args, **kwargs):
            call = begin(self, kwargs)
            try:
                result = await create(self, *args, **kwargs)
            except BaseException as exc:  # a cancelled call too
                call.fail(exc)
                raise
            return _finish(call, result, kwargs, on_result, on_event)

        return acall

    @functools.wraps(create)
    def scall(self, *args, **kwargs):
        call = begin(self, kwargs)
        try:
            result = create(self, *args, **kwargs)
        except Exception as exc:
            call.fail(exc)
            raise
        return _finish(call, result, kwargs, on_result, on_event)

    return scall


def _finish(call: _Call, result: Any, kwargs: dict, on_result, on_event) -> Any:
    if kwargs.get("stream"):
        return _Stream(result, call, on_event)
    # A raw response: the app calls `parse()` too, and the SDK keeps the parsed answer.
    on_result(call, result.parse() if hasattr(result, "parse") else result)
    call.end()
    return result


def _wrap_message_stream(tracer: Tracer, faults: set[str], create, meters: _Meters | None = None):
    """Wrap the Anthropic SDK's stream helper, which does not go through `Messages.create`."""

    @functools.wraps(create)
    def wrapper(self, *args, **kwargs):
        def begin() -> _Call:
            model, prompt = kwargs.get("model", ""), kwargs.get("messages")
            return _Call(tracer, "anthropic", model, faults, prompt, meters=meters)

        return _MessageStreamManager(create(self, *args, **kwargs), begin)

    return wrapper


def instrument(
    tracer_provider, faults: AbstractSet[str] = frozenset(), meter_provider=None
) -> None:
    tracer = tracer_provider.get_tracer("spantruth.reference")
    meters = _Meters(meter_provider) if meter_provider is not None else None
    _instrument_gemini(tracer, set(faults), meters)
    _instrument_bedrock(tracer, set(faults), meters)
    import anthropic.resources.messages as am
    import openai.resources.chat.completions as oc
    import openai.resources.responses as orr

    for cls, is_async in ((oc.Completions, False), (oc.AsyncCompletions, True)):
        cls.create = _wrap(
            tracer,
            "openai",
            set(faults),
            _openai_response,
            _openai_chunk,
            cls.create,
            is_async,
            meters,
        )
    for cls, is_async in ((orr.Responses, False), (orr.AsyncResponses, True)):
        # Only streams are exercised so far, so a plain response is not read.
        cls.create = _wrap(
            tracer,
            "openai",
            set(faults),
            lambda call, r: None,
            _responses_event,
            cls.create,
            is_async,
            meters,
        )
    for cls, is_async in ((am.Messages, False), (am.AsyncMessages, True)):
        cls.create = _wrap(
            tracer,
            "anthropic",
            set(faults),
            _anthropic_response,
            _anthropic_event,
            cls.create,
            is_async,
            meters,
        )
    am.Messages.stream = _wrap_message_stream(tracer, set(faults), am.Messages.stream, meters)
