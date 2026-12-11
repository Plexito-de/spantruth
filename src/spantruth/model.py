"""The data model: what the fake provider sends, and the truth that implies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Event:
    """One server-sent event. `event` is None for providers that send data lines only."""

    data: dict | str
    event: str | None = None

    @property
    def json(self) -> dict:
        """The data of an event that carries a JSON document, which is every event but `[DONE]`."""
        if not isinstance(self.data, dict):
            raise ValueError(f"event data is not a JSON document: {self.data!r}")
        return self.data


@dataclass(frozen=True)
class Response:
    """What the mock server answers.

    Exactly one of `body` (a JSON document) and `events` (an SSE stream) is set.
    `drop_after` closes the connection after that many events, without ending the stream.
    """

    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    body: dict | None = None
    events: tuple[Event, ...] | None = None
    drop_after: int | None = None

    def __post_init__(self) -> None:
        if (self.body is None) == (self.events is None):
            raise ValueError("a Response needs exactly one of body and events")
        if self.drop_after is not None and self.events is None:
            raise ValueError("drop_after needs an event stream")

    @property
    def document(self) -> dict:
        """The JSON body of a response that is not a stream."""
        if self.body is None:
            raise ValueError("this Response is an event stream")
        return self.body

    @property
    def stream(self) -> tuple[Event, ...]:
        """The events of a response that is a stream."""
        if self.events is None:
            raise ValueError("this Response is a JSON body")
        return self.events

    def reaches_drop(self, read_events: int | None) -> bool:
        """True when the app reads up to the point where the connection drops."""
        return self.drop_after is not None and (
            read_events is None or read_events > self.drop_after
        )

    def consumed(self, read_events: int | None) -> tuple[Event, ...]:
        """The events an app receives when it stops reading after `read_events`."""
        stream = self.events or ()
        limits = [n for n in (read_events, self.drop_after) if n is not None]
        return stream[: min(limits)] if limits else stream


@dataclass(frozen=True)
class Truth:
    """What a correct instrumentation reports for one call.

    None means the wire carries no value for that fact, so the fact is not graded.
    Token totals follow the OpenTelemetry GenAI rules: input tokens include cached tokens,
    output tokens include reasoning tokens.
    """

    request_model: str
    response_model: str | None = None
    response_id: str | None = None
    finish_reasons: tuple[str, ...] | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    # The part of `cache_write_tokens` cached for 1 hour, which costs more than the 5-minute part.
    # Only the cost figure reads it: no convention attribute separates the two, so no check does.
    cache_write_long_tokens: int | None = None
    reasoning_tokens: int | None = None
    # Why the call failed, as the app experienced it: "HTTP 429", "connection dropped", ...
    error: str | None = None
    # Token counts that only the unread part of a stream carries. Reporting one proves the
    # instrumentation read past the point where the app closed the stream.
    unread_counts: tuple[int, ...] = ()
    # The wire carries no usage at all, so any token count is an estimate.
    no_usage: bool = False
    # Token facts the usage has no field for, such as a cache count from a server that sends no
    # `prompt_tokens_details`. A non-zero value for one of them did not come from the wire.
    uncounted: tuple[str, ...] = ()
    # The app cancelled the call before an answer came, for example by a timeout. No rule says which
    # status the span of such a call has, so only its existence, its end and its trace are graded.
    cancelled: bool = False
    # The truth of each call, for a scenario that makes more than one. The fields above then hold
    # only the request model of the first call.
    calls: tuple[Truth, ...] = ()


@dataclass(frozen=True)
class Call:
    """One call of a scenario that makes more than one: the model it asks for, and its answer."""

    request_model: str
    response: Response


@dataclass(frozen=True)
class Scenario:
    """One call pattern against one fixture.

    `read_events` makes the app stop reading after that many stream events and close the stream.
    `with_block` makes the app read the stream inside a `with` block and leave it, instead of
    calling `close()`.
    `entrypoint` is the way into the SDK: `create`, or one that docs/scenario-pack.md lists.
    `cancelled` is a call that the app cancels while the provider is silent, so its `response` is
    never sent.
    `n` is the number of choices the app asks for.
    `stream_usage` False leaves out OpenAI's `include_usage`, so the stream carries no usage.
    `api` is the OpenAI API the app calls: `chat` (Chat Completions) or `responses`.
    `content` is `off` or `on` for a scenario that sets the library's own switch for recording
    prompt and completion text, as the subject declares it. Empty: the switch is left alone.
    `calls` makes the app call more than once in its trace. As an agent loop, each call sends the
    tool results of the call before it. With `concurrent`, the app starts every call at once
    with `asyncio.gather` instead, and reads their streams side by side.
    """

    id: str
    provider: str
    title: str
    request_model: str
    response: Response
    stream: bool = False
    read_events: int | None = None
    with_block: bool = False
    tools: bool = False
    stream_usage: bool = True
    asynchronous: bool = False
    api: str = "chat"
    entrypoint: str = "create"
    catches: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)
    responses: tuple[Response, ...] = ()
    retries: int = 0
    content: str = ""
    calls: tuple[Call, ...] = ()
    concurrent: bool = False
    n: int = 1

    def __post_init__(self) -> None:
        if not self.responses:
            object.__setattr__(
                self, "responses", tuple(c.response for c in self.calls) or (self.response,)
            )

    def call_for(self, model: str, answered: int) -> Call | None:
        """The planned call for a request: its model, and how many replies it sends back.

        Calls to one model are told apart by the number of assistant messages in the request,
        which grows by one with each step of an agent loop.
        """
        same = [c for c in self.calls if c.request_model == model]
        return same[answered] if answered < len(same) else None

    @property
    def key(self) -> str:
        """The path-safe form of the id, used in the mock server URL."""
        return self.id.replace("/", "--")

    def call_plan(self) -> dict[str, Any]:
        """A plain JSON dictionary describing the call the application makes."""
        return {
            "id": self.id,
            "provider": self.provider,
            "request_model": self.request_model,
            "stream": self.stream,
            "stream_usage": self.stream_usage,
            "tools": self.tools,
            "read_events": self.read_events,
            "with_block": self.with_block,
            "asynchronous": self.asynchronous,
            "api": self.api,
            "entrypoint": self.entrypoint,
            "retries": self.retries,
            "n": self.n,
        }

    @property
    def expects_error(self) -> bool:
        return (
            self.response.status >= 400
            or self.response.drop_after is not None
            or any(
                # Anthropic sends an event of type `error`, OpenAI a chunk with an `error` object.
                isinstance(e.data, dict) and (e.data.get("type") == "error" or "error" in e.data)
                for e in self.response.events or ()
            )
        )
