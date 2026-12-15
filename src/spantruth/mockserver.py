"""A fake provider endpoint that serves scenario fixtures.

The scenario is chosen by a path prefix, `/s/<scenario key>/...`, so no SDK header
pass-through is needed. Streams use HTTP/1.1 chunked encoding, so a dropped connection is a
truncated body to the client, exactly as on the real network, and not a clean end of stream.
"""

from __future__ import annotations

import collections
import json
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import cast

from . import scenarios, wire_anthropic, wire_bedrock
from .model import Event, Response, Scenario


def _sse(event: Event) -> bytes:
    data = event.data if isinstance(event.data, str) else json.dumps(event.data)
    head = f"event: {event.event}\n" if event.event else ""
    return f"{head}data: {data}\n\n".encode()


def _planned(sc: Scenario, request: bytes) -> Response | None:
    """The response to one call of a scenario with several, picked from the request alone.

    Concurrent calls can arrive in any order, so a counter would not do.
    """
    try:
        body = json.loads(request)
    except ValueError:
        return None
    answered = sum(1 for m in body.get("messages", ()) if m.get("role") == "assistant")
    call = sc.call_for(body.get("model", ""), answered)
    return call.response if call else None


def _gemini_route(sc: Scenario, path: str) -> str | None:
    """Why a Gemini request went to the wrong method, or None when it is the right one.

    A stream is `models/{model}:streamGenerateContent?alt=sse`, a single response
    `models/{model}:generateContent`, under an API version such as `v1beta`.
    """
    route, _, query = path.partition("?")
    method = "streamGenerateContent" if sc.stream else "generateContent"
    if not route.endswith(f"/models/{sc.request_model}:{method}"):
        return f"{sc.id} expects models/{sc.request_model}:{method}, not {route}"
    if sc.stream and "alt=sse" not in query.split("&"):
        return f"{sc.id} expects alt=sse on a stream, not ?{query}"
    return None


def _azure_route(sc: Scenario, path: str) -> str | None:
    """Why an Azure request missed its deployment or its api-version, or None when it is right."""
    route, _, query = path.partition("?")
    want = f"/openai/deployments/{sc.request_model}/chat/completions"
    if not route.endswith(want):
        return f"{sc.id} expects {want}, not {route}"
    if not any(p.startswith("api-version=") for p in query.split("&")):
        return f"{sc.id} expects an api-version query parameter, not ?{query}"
    return None


def _bedrock_route(sc: Scenario, path: str) -> str | None:
    """Why a Bedrock request went to the wrong operation or model, or None when it is right.

    Converse uses `/model/{modelId}/converse` and `/converse-stream`; InvokeModel uses
    `/model/{modelId}/invoke` and `/invoke-with-response-stream`.
    botocore escapes the model id in the path, so the `:` of a version arrives as `%3A`.
    """
    route = urllib.parse.unquote(path.partition("?")[0])
    if sc.api == "invoke_model":
        operation = "invoke-with-response-stream" if sc.stream else "invoke"
    else:
        operation = "converse-stream" if sc.stream else "converse"
    if not route.endswith(f"/model/{sc.request_model}/{operation}"):
        return f"{sc.id} expects /model/{sc.request_model}/{operation}, not {route}"
    return None


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def owner(self) -> MockServer:
        """The server that made this handler. `server` is typed as the base class."""
        return cast(MockServer, self.server)

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        request = self.rfile.read(length)
        parts = self.path.split("/")
        # `/t/<tag>` before the scenario names one run, so the requests of parallel runs stay apart.
        tag = ""
        if len(parts) > 3 and parts[1] == "t":
            tag, self.path = parts[2], "/" + "/".join(parts[3:])
            parts = self.path.split("/")
        if tag and len(parts) > 2 and parts[1] == "s":
            # Before any route check: a library that changes the path must show up as a request.
            # Only a tagged run keeps them, because nothing takes the requests of an untagged one.
            self.owner.keep(tag, parts[2], self.path, request)
        if len(parts) < 3 or parts[1] != "s":
            self._json(404, {"error": {"message": f"no scenario in path {self.path}"}})
            return
        try:
            sc = scenarios.by_key(parts[2])
        except KeyError as exc:
            self._json(404, {"error": {"message": str(exc)}})
            return
        if sc.provider == "gemini" and (problem := _gemini_route(sc, self.path)):
            self._json(404, {"error": {"code": 404, "message": problem, "status": "NOT_FOUND"}})
            return
        if sc.provider == "azure" and (problem := _azure_route(sc, self.path)):
            self._json(404, {"error": {"code": "DeploymentNotFound", "message": problem}})
            return
        if sc.provider == "bedrock" and (problem := _bedrock_route(sc, self.path)):
            headers = {"x-amzn-ErrorType": "UnknownOperationException"}
            self._json(404, {"message": problem}, headers)
            return
        self.owner.record(sc.id, self.path, request)
        if sc.entrypoint == "messages_generator" and json.loads(request).get("messages") == []:
            # As the API answers. A library that consumes the app's generator sends an empty list.
            refusal = wire_anthropic.error(
                400, "invalid_request_error", "messages: at least one message is required"
            )
            self._json(refusal.status, refusal.document)
            return
        retry_header = self.headers.get("x-stainless-retry-count")
        retry_count = (
            int(retry_header) if retry_header is not None and retry_header.isdigit() else None
        )
        response = (
            _planned(sc, request) if sc.calls else self.owner.next_response(sc, retry_count, tag)
        )
        if response is None:
            self._json(404, {"error": {"message": f"no planned call of {sc.id} fits the request"}})
            return
        if response.body is not None:
            self._json(response.status, response.body, response.headers)
        else:
            self._stream(response, sc.provider)

    def _json(self, status: int, body: dict, headers: dict[str, str] | None = None) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.send_header("x-request-id", "req_spantruth")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(payload)

    def _stream(self, response: Response, provider: str) -> None:
        bedrock = provider == "bedrock"
        self.send_response(response.status)
        self.send_header(
            "content-type", wire_bedrock.CONTENT_TYPE if bedrock else "text/event-stream"
        )
        self.send_header("transfer-encoding", "chunked")
        self.send_header("x-request-id", "req_spantruth")
        for k, v in response.headers.items():
            self.send_header(k, v)
        self.end_headers()
        events = response.events or ()
        drop = response.drop_after
        for event in events[:drop]:
            chunk = wire_bedrock.frame(event.json, event.event or "") if bedrock else _sse(event)
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.flush()
        if drop is not None:
            # A drop after the last event too: a recorded abort ends where the recording stops.
            self.connection.shutdown(socket.SHUT_RDWR)
            self.close_connection = True
            return
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


class MockServer(ThreadingHTTPServer):
    """Serve fixtures on 127.0.0.1. Use as a context manager."""

    daemon_threads = True

    def __init__(self, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.requests: list[tuple[str, str, bytes]] = []
        self._sent: dict[tuple[str, str], list[tuple[str, bytes]]] = collections.defaultdict(list)
        self._counts: dict[tuple[str, str], int] = collections.defaultdict(int)
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def next_response(
        self, sc: Scenario, retry_count: int | None = None, tag: str = ""
    ) -> Response:
        """The next response in the scenario's sequence. Each tagged run has its own position."""
        with self._lock:
            responses = sc.responses
            if len(responses) <= 1:
                return sc.response
            key = (tag, sc.id)
            if retry_count is not None:
                idx = min(retry_count, len(responses) - 1)
                self._counts[key] = (idx + 1) % len(responses)
                return responses[idx]
            idx = self._counts[key]
            self._counts[key] = (idx + 1) % len(responses)
            return responses[idx]

    def reset(self) -> None:
        with self._lock:
            self._counts.clear()
            self.requests.clear()
            self._sent.clear()

    def handle_error(self, request, client_address) -> None:
        # A client that closes its connection early is a scenario, not a server fault.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def base_url(self, sc: Scenario) -> str:
        return base_url(self.url, sc)

    def keep(self, tag: str, key: str, path: str, body: bytes) -> None:
        with self._lock:
            self._sent[(tag, key)].append((path, body))

    def take(self, tag: str, key: str) -> list[tuple[str, bytes]]:
        """The (path, body) of each request that run `tag` sent for the scenario with this key."""
        with self._lock:
            return self._sent.pop((tag, key), [])

    def record(self, scenario_id: str, path: str, body: bytes) -> None:
        with self._lock:
            self.requests.append((scenario_id, path, body))

    def __enter__(self) -> MockServer:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.shutdown()
        self.server_close()


def base_url(server_url: str, sc: Scenario) -> str:
    """The `base_url` an SDK client needs for this scenario. google-genai adds `v1beta` itself."""
    prefix = f"{server_url}/s/{sc.key}"
    return f"{prefix}/v1" if sc.provider == "openai" else prefix
