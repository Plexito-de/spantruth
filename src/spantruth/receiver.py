"""A minimal OTLP/HTTP receiver that keeps what it receives as plain records.

Only the exact paths `/v1/traces`, `/v1/logs` and `/v1/metrics` are kept. Any other POST is
answered 200 and dropped, so a library that also exports to its own backend path cannot deliver a
span twice.
"""

from __future__ import annotations

import gzip
import sys
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any, cast

from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
from opentelemetry.proto.common.v1.common_pb2 import AnyValue

STATUS = {0: "UNSET", 1: "OK", 2: "ERROR"}


@dataclass(frozen=True)
class SpanRecord:
    trace_id: str
    span_id: str
    parent_span_id: str
    name: str
    kind: int
    start_ns: int
    end_ns: int
    status: str
    status_message: str
    attributes: dict[str, Any]
    resource: dict[str, Any]
    scope: str
    events: tuple[str, ...]
    # The attributes of each span event, in the order of `events`. The content checks search them.
    event_attributes: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class LogRecordData:
    """One OTLP log record. GenAI instrumentations send prompt and completion events as these."""

    event_name: str
    body: Any
    attributes: dict[str, Any]
    trace_id: str
    span_id: str
    scope: str


@dataclass(frozen=True)
class MetricPoint:
    """One data point of one metric. A histogram point has `count`; a sum or gauge does not."""

    name: str
    kind: str
    unit: str
    attributes: dict[str, Any]
    value: float
    count: int | None
    # 1 delta, 2 cumulative, 0 for a gauge.
    temporality: int
    start_ns: int
    time_ns: int
    scope: str


def value(v: AnyValue) -> Any:
    kind = v.WhichOneof("value")
    if kind is None:
        return None
    if kind == "array_value":
        return [value(x) for x in v.array_value.values]
    if kind == "kvlist_value":
        return {kv.key: value(kv.value) for kv in v.kvlist_value.values}
    return getattr(v, kind)


def _attrs(kvs) -> dict[str, Any]:
    return {kv.key: value(kv.value) for kv in kvs}


def decode_traces(payload: bytes) -> list[SpanRecord]:
    req = trace_service_pb2.ExportTraceServiceRequest.FromString(payload)
    out = []
    for rs in req.resource_spans:
        resource = _attrs(rs.resource.attributes)
        for ss in rs.scope_spans:
            for s in ss.spans:
                out.append(
                    SpanRecord(
                        trace_id=s.trace_id.hex(),
                        span_id=s.span_id.hex(),
                        parent_span_id=s.parent_span_id.hex(),
                        name=s.name,
                        kind=s.kind,
                        start_ns=s.start_time_unix_nano,
                        end_ns=s.end_time_unix_nano,
                        status=STATUS.get(s.status.code, str(s.status.code)),
                        status_message=s.status.message,
                        attributes=_attrs(s.attributes),
                        resource=resource,
                        scope=ss.scope.name,
                        events=tuple(e.name for e in s.events),
                        event_attributes=tuple(_attrs(e.attributes) for e in s.events),
                    )
                )
    return out


def decode_logs(payload: bytes) -> list[LogRecordData]:
    req = logs_service_pb2.ExportLogsServiceRequest.FromString(payload)
    return [
        LogRecordData(
            event_name=rec.event_name or _attrs(rec.attributes).get("event.name", ""),
            body=value(rec.body),
            attributes=_attrs(rec.attributes),
            trace_id=rec.trace_id.hex(),
            span_id=rec.span_id.hex(),
            scope=sl.scope.name,
        )
        for rl in req.resource_logs
        for sl in rl.scope_logs
        for rec in sl.log_records
    ]


def _points(metric) -> tuple[str, int, list[tuple[Any, float, int | None]]]:
    kind = metric.WhichOneof("data") or ""
    if kind == "histogram":
        data = metric.histogram
        return kind, data.aggregation_temporality, [(p, p.sum, p.count) for p in data.data_points]
    if kind in ("sum", "gauge"):
        data = getattr(metric, kind)
        temporality = data.aggregation_temporality if kind == "sum" else 0
        points = [
            (p, getattr(p, p.WhichOneof("value") or "as_int"), None) for p in data.data_points
        ]
        return kind, temporality, points
    return kind, 0, []  # exponential histograms and summaries are not graded


def decode_metrics(payload: bytes) -> tuple[int, list[MetricPoint]]:
    """The number of metrics in the request, and every point of the kinds that are graded."""
    req = metrics_service_pb2.ExportMetricsServiceRequest.FromString(payload)
    count, out = 0, []
    for rm in req.resource_metrics:
        for sm in rm.scope_metrics:
            for metric in sm.metrics:
                count += 1
                kind, temporality, points = _points(metric)
                out += [
                    MetricPoint(
                        name=metric.name,
                        kind=kind,
                        unit=metric.unit,
                        attributes=_attrs(p.attributes),
                        value=v,
                        count=n,
                        temporality=temporality,
                        start_ns=p.start_time_unix_nano,
                        time_ns=p.time_unix_nano,
                        scope=sm.scope.name,
                    )
                    for p, v, n in points
                ]
    return count, out


def _read_payload(handler: BaseHTTPRequestHandler) -> bytes:
    if handler.headers.get("transfer-encoding", "").lower() == "chunked":
        chunks = []
        while True:
            line = handler.rfile.readline().strip()
            if not line:
                break
            length = int(line.split(b";")[0], 16)
            if length == 0:
                handler.rfile.readline()
                break
            chunks.append(handler.rfile.read(length))
            handler.rfile.readline()
        return b"".join(chunks)
    return handler.rfile.read(int(handler.headers.get("content-length") or 0))


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def owner(self) -> Receiver:
        """The server that made this handler. `server` is typed as the base class."""
        return cast(Receiver, self.server)

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_POST(self) -> None:
        payload = _read_payload(self)
        if self.headers.get("content-encoding") == "gzip":
            payload = gzip.decompress(payload)
        kind = {"/v1/traces": "traces", "/v1/logs": "logs", "/v1/metrics": "metrics"}.get(self.path)
        try:
            if kind == "traces":
                self.owner.add_spans(decode_traces(payload))
            elif kind == "logs":
                self.owner.add_logs(decode_logs(payload))
            elif kind == "metrics":
                self.owner.add_metrics(*decode_metrics(payload))
        except DecodeError as exc:
            self.owner.add_error(f"{self.path}: {exc}")
            self.send_response(400)
            self.send_header("content-length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("content-type", "application/x-protobuf")
        self.send_header("content-length", "0")
        self.end_headers()


class Receiver(ThreadingHTTPServer):
    """Collect OTLP on 127.0.0.1. Use as a context manager."""

    daemon_threads = True

    def __init__(self, port: int = 0) -> None:
        super().__init__(("127.0.0.1", port), _Handler)
        self.spans: list[SpanRecord] = []
        self.logs: list[LogRecordData] = []
        self.metrics: list[MetricPoint] = []
        self.counts = {"logs": 0, "metrics": 0}
        self.errors: list[str] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def handle_error(self, request, client_address) -> None:
        # A client that closes its connection early is a scenario, not a server fault.
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def add_spans(self, spans: list[SpanRecord]) -> None:
        with self._lock:
            self.spans.extend(spans)

    def add_logs(self, logs: list[LogRecordData]) -> None:
        with self._lock:
            self.logs.extend(logs)
            self.counts["logs"] += len(logs)

    def add_metrics(self, n: int, points: list[MetricPoint]) -> None:
        with self._lock:
            self.counts["metrics"] += n
            self.metrics.extend(points)

    def add_error(self, message: str) -> None:
        with self._lock:
            self.errors.append(message)

    def __enter__(self) -> Receiver:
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
