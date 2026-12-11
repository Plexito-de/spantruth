"""The ways an app calls the SDK other than a plain `create`, and what the provider sees of them."""

import collections.abc
import json
import urllib.request

import anthropic
import openai
import openai.resources.chat.completions as oc
import pytest
from anthropic.lib.streaming import MessageStream
from anthropic.resources.messages import Messages

from spantruth import calls, driver, scenarios, subjects
from spantruth.mockserver import MockServer

NOWHERE = "http://127.0.0.1:9"
PATTERNS = [
    s
    for s in scenarios.SCENARIOS.values()
    if s.entrypoint not in ("create", "with_streaming_response")
]
CANCELLED = [s for s in PATTERNS if s.entrypoint == "cancelled"]


def run(sid: str) -> tuple[calls.Seen, list[bytes]]:
    """What the app saw of a scenario, and the request bodies that the fake provider got."""
    sc, seen = scenarios.get(sid), calls.Seen()
    with MockServer() as mock:
        calls.run(sc, mock.base_url(sc), seen)
        return seen, [body for _, _, body in mock.requests]


def test_the_registry_has_each_pattern():
    assert {s.id for s in PATTERNS} == {
        "openai/raw-stream",
        "anthropic/raw",
        "anthropic/stream-context",
        "anthropic/stream-next",
        "anthropic/messages-generator",
        "openai/async-cancelled",
        "anthropic/async-cancelled",
        "gemini/async-cancelled",
    }


@pytest.mark.parametrize("sc", [s for s in PATTERNS if s not in CANCELLED], ids=lambda s: s.id)
def test_the_app_gets_the_whole_answer(sc):
    seen, _ = run(sc.id)
    assert seen.text == "The capital of France is Paris."
    assert seen.response_id == scenarios.truth(sc).response_id


@pytest.mark.parametrize(
    ("sid", "target"), [("openai/raw-stream", oc.Completions), ("anthropic/raw", Messages)]
)
def test_a_raw_call_asks_the_sdk_for_the_raw_response(monkeypatch, sid, target):
    sent = []
    real = target.create

    def spy(self, *args, **kwargs):
        sent.append((kwargs.get("extra_headers") or {}).get("X-Stainless-Raw-Response"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(target, "create", spy)
    run(sid)
    # The two ways the SDKs mark such a call. "stream" is with_streaming_response.
    assert sent in (["raw"], ["true"])


def test_a_raw_response_without_its_headers_breaks_the_app():
    """The headers are why an app asks for a raw response, so it reads them."""

    class NoHeaders:
        def parse(self):
            return "parsed"

    with pytest.raises(AttributeError, match="headers"):
        calls._parsed(NoHeaders())


def test_the_stream_context_reads_the_text_stream(monkeypatch):
    read = []
    real = MessageStream.__stream_text__

    def spy(self):
        for text in real(self):
            read.append(text)
            yield text

    monkeypatch.setattr(MessageStream, "__stream_text__", spy)
    seen, _ = run("anthropic/stream-context")
    assert tuple(read) == scenarios.PARTS
    assert seen.usage["output_tokens"] == 443  # from the final message


def test_the_next_call_takes_the_first_event(monkeypatch):
    taken = []
    real = anthropic.Stream.__next__

    def spy(self):
        event = real(self)
        taken.append(event.type)
        return event

    monkeypatch.setattr(anthropic.Stream, "__next__", spy)
    seen, _ = run("anthropic/stream-next")
    assert taken == ["message_start"]
    assert seen.events == len(scenarios.get("anthropic/stream-next").response.stream)


def test_the_generator_call_passes_a_generator(monkeypatch):
    sent = []
    real = Messages.create

    def spy(self, *args, **kwargs):
        sent.append(isinstance(kwargs["messages"], collections.abc.Generator))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Messages, "create", spy)
    _, (body,) = run("anthropic/messages-generator")
    assert sent == [True]
    assert json.loads(body)["messages"] == calls.PROMPT


def test_the_fake_anthropic_api_refuses_a_request_without_messages():
    """As the API does. A library that consumes the app's generator sends an empty list."""
    sc = scenarios.get("anthropic/messages-generator")
    with MockServer() as mock:
        client = anthropic.Anthropic(base_url=mock.base_url(sc), api_key="t", max_retries=0)
        with pytest.raises(anthropic.BadRequestError, match="at least one message is required"):
            client.messages.create(model=sc.request_model, max_tokens=16, messages=[])


def test_only_the_generator_scenario_refuses_a_request_without_messages():
    """A user's own test may send one to another scenario."""
    sc = scenarios.get("anthropic/basic")
    body = json.dumps({"model": sc.request_model, "messages": []}).encode()
    with MockServer() as mock:
        req = urllib.request.Request(f"{mock.base_url(sc)}/v1/messages", data=body)
        assert urllib.request.urlopen(req).status == 200


@pytest.mark.parametrize("sc", CANCELLED, ids=lambda s: s.id)
def test_a_cancelled_call_raises_a_timeout_in_the_app(sc):
    seen = calls.Seen()
    with pytest.raises(TimeoutError):
        calls.run(sc, NOWHERE, seen)
    assert (seen.text, seen.events, seen.response_id, seen.usage) == ("", 0, None, None)


@pytest.mark.parametrize("sc", CANCELLED, ids=lambda s: s.id)
def test_a_cancelled_call_always_reaches_the_provider_first(monkeypatch, sc):
    """A cancel on a timer raced the request: a library that imports slowly had sent nothing yet."""
    requests = []
    real = calls._SilentProvider.__aexit__

    async def spy(self, *exc):
        requests.append(self.request)
        await real(self, *exc)

    monkeypatch.setattr(calls._SilentProvider, "__aexit__", spy)
    for _ in range(20):
        with pytest.raises(TimeoutError):
            calls.run(sc, NOWHERE, calls.Seen())
    assert len(requests) == 20
    assert all(r.startswith(b"POST /") for r in requests)


@pytest.mark.parametrize("sc", CANCELLED, ids=lambda s: s.id)
def test_a_swallowed_cancellation_changes_what_the_app_sees(monkeypatch, sc):
    """A wrapper that catches the cancellation and returns None, as MLflow 3.18.1 does."""

    async def swallow(pending):
        try:
            return await pending
        except BaseException:
            return None

    real = calls._cancellable
    monkeypatch.setattr(calls, "_cancellable", lambda *args: swallow(real(*args)))
    obs = driver.observe(sc.id, NOWHERE)
    assert obs["exception"] is None
    assert obs["seen"]["text"] == "the cancelled call returned NoneType"


@pytest.mark.parametrize("sc", CANCELLED, ids=lambda s: s.id)
def test_a_call_that_fails_before_the_cancel_shows_its_own_error(monkeypatch, sc):
    async def fails(*args):
        raise KeyError("a wrapper broke")

    monkeypatch.setattr(calls, "_cancellable", fails)
    assert driver.observe(sc.id, NOWHERE)["exception"] == "builtins.KeyError"


def test_no_call_raises_unless_its_truth_says_so():
    """A crash of the app itself would be the same in both runs, so `app.unchanged` would pass."""
    with MockServer() as mock:
        for sid, sc in scenarios.SCENARIOS.items():
            raised = driver.observe(sid, mock.url)["exception"]
            t = scenarios.truth(sc)
            assert (raised is not None) == (t.error is not None or t.cancelled), (sid, raised)


def test_a_cancelled_call_has_no_values_and_no_error():
    for sc in CANCELLED:
        t = scenarios.truth(sc)
        assert t.cancelled and t.error is None, sc.id
        assert (t.input_tokens, t.output_tokens, t.response_id) == (None, None, None), sc.id


def test_only_a_call_for_two_choices_sends_n():
    _, (body,) = run("openai/stream-n2")
    assert json.loads(body)["n"] == 2
    _, (body,) = run("openai/stream")
    assert "n" not in json.loads(body)


def test_an_error_chunk_raises_in_the_app_after_the_text_before_it():
    sc, seen = scenarios.get("openai/stream-error-chunk"), calls.Seen()
    with MockServer() as mock, pytest.raises(openai.APIError, match="server had an error"):
        calls.run(sc, mock.base_url(sc), seen)
    assert seen.text == "".join(scenarios.PARTS[:2])


def test_a_body_without_usage_reaches_the_app():
    seen, _ = run("openai/compat-null-usage")
    assert seen.text == "The capital of France is Paris." and seen.usage is None


def test_an_incomplete_response_gives_the_app_its_text_and_usage():
    seen, _ = run("openai/responses-incomplete")
    assert seen.text == "The capital of France is Paris."
    assert (seen.usage["input_tokens"], seen.usage["output_tokens"]) == (1433, 307)


def node_subject(tmp_path) -> subjects.Subject:
    return subjects.Subject(
        name="n",
        title="n",
        homepage="https://example.org",
        providers=("openai", "anthropic"),
        packages=(),
        directory=tmp_path,
        driver="node",
    )


@pytest.mark.parametrize("sc", PATTERNS, ids=lambda s: s.id)
def test_a_node_subject_does_not_run_a_call_its_driver_cannot_make(tmp_path, sc):
    assert not node_subject(tmp_path).supports(sc.id)


@pytest.mark.parametrize("sid", ["openai/basic", "openai/stream-helper", "openai/stream-n2"])
def test_a_node_subject_runs_the_calls_its_driver_makes(tmp_path, sid):
    assert node_subject(tmp_path).supports(sid)


def test_a_python_subject_runs_every_pattern_of_its_provider():
    honest = subjects.load("control-honest")
    assert all(honest.supports(s.id) for s in PATTERNS)
