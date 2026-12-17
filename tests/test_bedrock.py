"""Bedrock Converse: the event-stream framing, the app's calls through boto3, and the truth.

tests/test_wire.py checks every Bedrock fixture against botocore's shapes, with the other providers.
"""

import base64
import json
from typing import Any

import botocore.eventstream
import botocore.exceptions
import botocore.parsers
import botocore.session
import pytest
from botocore.config import Config

from spantruth import calls, scenarios
from spantruth import wire_bedrock as br
from spantruth.mockserver import MockServer

BEDROCK = [s for s in scenarios.SCENARIOS.values() if s.provider == "bedrock"]
MODEL = botocore.session.get_session().get_service_model("bedrock-runtime")
CONVERSE_STREAM = MODEL.operation_model("ConverseStream")
INVOKE_STREAM = MODEL.operation_model("InvokeModelWithResponseStream")


class _Raw:
    """The `raw_stream` that botocore's EventStream reads: an object with `stream()`."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def stream(self):
        # Odd chunk sizes, so a frame crosses a chunk boundary as on the network.
        for i in range(0, len(self._data), 7):
            yield self._data[i : i + 7]

    def close(self) -> None:
        return


def _decoded(data: bytes, op=CONVERSE_STREAM, member: str = "stream") -> list[dict]:
    """Parse framed bytes with botocore's own event-stream reader and parser."""
    shape = op.output_shape.members[member]
    stream = botocore.eventstream.EventStream(
        _Raw(data), shape, botocore.parsers.EventStreamJSONParser(), op.name
    )
    return list(stream)


def test_a_frame_is_read_by_botocores_event_stream_parser():
    data = br.frame({"role": "assistant"}, "messageStart")
    buffer = botocore.eventstream.EventStreamBuffer()
    buffer.add_data(data)
    (message,) = list(buffer)
    assert message.headers == {
        ":event-type": "messageStart",
        ":content-type": "application/json",
        ":message-type": "event",
    }
    assert json.loads(message.payload) == {"role": "assistant"}


def test_a_frame_with_a_wrong_checksum_is_refused():
    data = bytearray(br.frame({"role": "assistant"}, "messageStart"))
    data[-1] ^= 0xFF
    buffer = botocore.eventstream.EventStreamBuffer()
    buffer.add_data(bytes(data))
    with pytest.raises(botocore.eventstream.ChecksumMismatch):
        list(buffer)


def test_a_frame_with_a_wrong_prelude_checksum_is_refused():
    data = bytearray(br.frame({"role": "assistant"}, "messageStart"))
    data[9] ^= 0xFF
    buffer = botocore.eventstream.EventStreamBuffer()
    buffer.add_data(bytes(data))
    with pytest.raises(botocore.eventstream.ChecksumMismatch):
        list(buffer)


@pytest.mark.parametrize("sc", [s for s in BEDROCK if s.stream], ids=lambda s: s.id)
def test_every_stream_fixture_decodes_with_botocore(sc):
    events = sc.response.stream
    data = b"".join(br.frame(e.json, e.event or "") for e in events)
    if sc.api == "invoke_model":
        decoded = _decoded(data, INVOKE_STREAM, "body")
        assert decoded == [{"chunk": {"bytes": base64.b64decode(e.json["bytes"])}} for e in events]
    else:
        decoded = _decoded(data)
        assert decoded == [{e.event: e.json} for e in events]


def test_basic_truth_reads_the_usage_and_the_stop_reason():
    t = scenarios.truth(scenarios.get("bedrock/basic"))
    body = scenarios.get("bedrock/basic").response.document
    assert (t.input_tokens, t.output_tokens) == (
        body["usage"]["inputTokens"],
        body["usage"]["outputTokens"],
    )
    assert t.finish_reasons == ("end_turn",)
    # Converse names no model and no completion id in its response.
    assert t.response_model is None and t.response_id is None


def test_stream_truth_reads_the_metadata_event():
    sc = scenarios.get("bedrock/stream")
    t = scenarios.truth(sc)
    usage = sc.response.stream[-1].json["usage"]
    assert sc.response.stream[-1].event == "metadata"
    assert (t.input_tokens, t.output_tokens) == (usage["inputTokens"], usage["outputTokens"])
    assert t.finish_reasons == ("end_turn",)


def test_an_early_exit_knows_no_usage_and_marks_the_unread_counts():
    sc = scenarios.get("bedrock/stream-early-exit")
    t = scenarios.truth(sc)
    usage = sc.response.stream[-1].json["usage"]
    assert t.input_tokens is None and t.output_tokens is None and t.finish_reasons is None
    assert set(t.unread_counts) == {usage["inputTokens"], usage["outputTokens"]}


def test_a_dropped_stream_and_a_throttled_call_are_errors():
    assert scenarios.truth(scenarios.get("bedrock/stream-dropped")).error == "connection dropped"
    throttled = scenarios.get("bedrock/rate-limited")
    assert throttled.response.status == 429
    assert scenarios.truth(throttled).error == "HTTP 429"


def _client(mock: MockServer, sc) -> Any:
    return calls._bedrock_client(mock.base_url(sc))


def test_requests_reach_the_converse_routes_of_the_real_api():
    with MockServer() as mock:
        for sid in ("bedrock/basic", "bedrock/stream"):
            calls.run(scenarios.get(sid), mock.base_url(scenarios.get(sid)), calls.Seen())
        paths = [path for _, path, _ in mock.requests]
    model = scenarios.BEDROCK_MODEL.replace(":", "%3A")
    assert paths[0].endswith(f"/model/{model}/converse")
    assert paths[1].endswith(f"/model/{model}/converse-stream")


def test_a_request_to_the_wrong_operation_is_a_404():
    sc = scenarios.get("bedrock/stream")
    with MockServer() as mock:
        client = _client(mock, sc)
        with pytest.raises(botocore.exceptions.ClientError) as caught:
            client.converse(modelId=sc.request_model, messages=calls.BEDROCK_PROMPT)
    assert caught.value.response["ResponseMetadata"]["HTTPStatusCode"] == 404


def test_a_throttled_call_is_one_attempt_and_raises_throttling_exception():
    sc = scenarios.get("bedrock/rate-limited")
    with MockServer() as mock:
        with pytest.raises(botocore.exceptions.ClientError) as caught:
            calls.run(sc, mock.base_url(sc), calls.Seen())
        assert len(mock.requests) == 1
    assert caught.value.response["Error"]["Code"] == "ThrottlingException"
    assert caught.value.response["ResponseMetadata"]["HTTPStatusCode"] == 429


def test_the_app_sees_the_text_and_usage_of_a_stream():
    sc = scenarios.get("bedrock/stream")
    seen = calls.Seen()
    with MockServer() as mock:
        calls.run(sc, mock.base_url(sc), seen)
    assert seen.text == "".join(scenarios.PARTS)
    assert seen.events == len(sc.response.stream)
    assert seen.usage == sc.response.stream[-1].json["usage"]


def test_the_app_stops_after_two_events_of_an_early_exit():
    sc = scenarios.get("bedrock/stream-early-exit")
    seen = calls.Seen()
    with MockServer() as mock:
        calls.run(sc, mock.base_url(sc), seen)
    assert seen.events == 2 and seen.usage is None


def test_a_dropped_stream_raises_in_the_app():
    sc = scenarios.get("bedrock/stream-dropped")
    with MockServer() as mock, pytest.raises(Exception) as caught:
        calls.run(sc, mock.base_url(sc), calls.Seen())
    assert not isinstance(caught.value, AssertionError)


def test_the_client_is_boto3_pointed_at_the_mock():
    client = calls._bedrock_client("http://127.0.0.1:9/s/x")
    assert client.meta.service_model.service_name == "bedrock-runtime"
    assert client.meta.endpoint_url == "http://127.0.0.1:9/s/x"
    assert isinstance(client.meta.config, Config)


def test_invoke_model_truth_and_cache():
    t = scenarios.truth(scenarios.get("bedrock/invoke-model"))
    assert (t.input_tokens, t.output_tokens) == (1277, 281)
    assert t.finish_reasons == ("end_turn",)
    assert t.response_id == "msg_wt_br_invoke"
    plain = scenarios.get("bedrock/invoke-model").response
    assert plain.headers["X-Amzn-Bedrock-Input-Token-Count"] == "1277"
    assert plain.headers["X-Amzn-Bedrock-Output-Token-Count"] == "281"
    assert plain.headers["X-Amzn-Bedrock-Invocation-Latency"] == "412"

    cached = scenarios.truth(scenarios.get("bedrock/invoke-model-cache-hit"))
    actual = (
        cached.input_tokens,
        cached.output_tokens,
        cached.cache_read_tokens,
        cached.cache_write_tokens,
    )
    assert actual == (
        1291 + 4153 + 1049,
        293,
        4153,
        1049,
    )
    cached_res = scenarios.get("bedrock/invoke-model-cache-hit").response
    assert cached_res.headers["X-Amzn-Bedrock-Cache-Read-Input-Token-Count"] == "4153"
    assert cached_res.headers["X-Amzn-Bedrock-Cache-Write-Input-Token-Count"] == "1049"

    stream_cached = scenarios.get("bedrock/invoke-model-stream-cache-hit").response
    stop_event = json.loads(base64.b64decode(stream_cached.stream[-1].json["bytes"]))
    assert stop_event["amazon-bedrock-invocationMetrics"] == {
        "inputTokenCount": 1579,
        "outputTokenCount": 449,
        "invocationLatency": 389,
        "firstByteLatency": 112,
        "cacheReadInputTokenCount": 5209,
        "cacheWriteInputTokenCount": 853,
    }


def test_invoke_model_calls_round_trip():
    expected_ids = {
        "bedrock/invoke-model": "msg_wt_br_invoke",
        "bedrock/invoke-model-stream": "msg_wt_br_invoke_stream",
    }
    for sid, expected_id in expected_ids.items():
        sc = scenarios.get(sid)
        seen = calls.Seen()
        with MockServer() as mock:
            calls.run(sc, mock.base_url(sc), seen)
        assert seen.text == "The capital of France is Paris."
        assert seen.response_id == expected_id
        assert seen.usage is not None


def test_invoke_model_stream_early_exit():
    sc = scenarios.get("bedrock/invoke-model-stream-early-exit")
    seen = calls.Seen()
    with MockServer() as mock:
        calls.run(sc, mock.base_url(sc), seen)
    assert seen.events == 2
    t = scenarios.truth(sc)
    assert t.output_tokens is None and 367 in t.unread_counts
