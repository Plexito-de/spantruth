"""The process that runs inside a subject's virtual environment.

    python -m spantruth.driver baseline --mock URL --out FILE [--subject DIR] SCENARIO...
    python -m spantruth.driver instrumented --mock URL --otlp URL --subject DIR --out FILE SCENARIO

`baseline` runs scenarios with no instrumentation and records what the app saw.
`instrumented` runs one scenario, in a fresh process, with the subject attached, inside a parent
span, and records the same observations plus the parent span's ids and timing.

A subject with an `app.py` makes each call through its framework: the driver calls the app's
`run(scenario, base_url, seen)` in both modes, instead of `calls.run`.
"""

from __future__ import annotations

import argparse
import gc
import importlib.util
import inspect
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from . import calls, scenarios
from .mockserver import base_url

HANG_SECONDS = 20


def _exception_name(exc: BaseException) -> str:
    return f"{type(exc).__module__.split('.')[0]}.{type(exc).__name__}"


def observe(scenario_id: str, mock: str, app: Any = None) -> dict[str, Any]:
    sc = scenarios.get(scenario_id)
    seen = calls.Seen()
    start = time.time_ns()
    exception = None
    try:
        (app.run if app is not None else calls.run)(sc, base_url(mock, sc), seen)
    except Exception as exc:  # the observation IS which exception the app received
        exception = _exception_name(exc)
    return {
        "scenario": scenario_id,
        "exception": exception,
        "seen": seen.as_dict(),
        "start_ns": start,
        "end_ns": time.time_ns(),
    }


def _write(path: str, data: dict) -> None:
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True))


def _watchdog(out: str, scenario_id: str) -> threading.Timer:
    def fire() -> None:
        _write(out, {"scenario": scenario_id, "hang": True})
        sys.stdout.flush()
        os._exit(3)

    timer = threading.Timer(HANG_SECONDS, fire)
    timer.daemon = True
    timer.start()
    return timer


def _import_file(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path} as a module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_subject(directory: str):
    return _import_file("spantruth_subject", Path(directory) / "instrument.py")


def _load_app(directory: str | None):
    """The subject's `app.py`, or None when the app calls the SDK the way `calls.py` does."""
    path = Path(directory) / "app.py" if directory else None
    if path is None or not path.is_file():
        return None
    return _import_file("spantruth_app", path)


def _settle(app: Any) -> None:
    """Let a framework finish the work it does after the call returns, before the probe is read.

    A framework that ends its spans in a background thread or queue ends them in a process that
    keeps running. Without this, the probe would report such a span as never ended. Only an
    `app.py` can define `settle()`, so a subject without one is unchanged.
    """
    if app is not None and hasattr(app, "settle"):
        app.settle()


def _install_probe() -> dict[str, dict[str, Any]]:
    """Record every SDK span's start and end in this process, whichever provider made it.

    A span that never ends is never exported, so the receiver alone cannot tell a span that
    never ended from one that was never started. The probe can.
    """
    from opentelemetry.sdk import trace as sdk_trace

    spans: dict[str, dict[str, Any]] = {}
    start, end = sdk_trace.Span.start, sdk_trace.Span.end

    def probed_start(self, *args, **kwargs):
        start(self, *args, **kwargs)
        sid = format(self.get_span_context().span_id, "016x")
        spans[sid] = {"name": self.name, "start_ns": time.time_ns(), "end_ns": None}

    def probed_end(self, *args, **kwargs):
        sid = format(self.get_span_context().span_id, "016x")
        if sid in spans and spans[sid]["end_ns"] is None:
            spans[sid]["end_ns"] = time.time_ns()
        end(self, *args, **kwargs)

    sdk_trace.Span.start, sdk_trace.Span.end = probed_start, probed_end
    return spans


def _content_logs(otlp: str) -> Any:
    """A global logger provider that exports to the receiver, for a content scenario only.

    GenAI instrumentations can send prompt and completion text as log records, so the content
    checks search them too. Other scenarios get no logger provider, as before.
    """
    from opentelemetry._logs import set_logger_provider
    from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
    from opentelemetry.sdk._logs import LoggerProvider
    from opentelemetry.sdk._logs.export import SimpleLogRecordProcessor

    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(OTLPLogExporter(f"{otlp}/v1/logs")))
    set_logger_provider(provider)
    return provider


def _meters(otlp: str) -> Any:
    """A global meter provider that exports OTLP metrics to the receiver, once, at the flush."""
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.metrics import set_meter_provider
    from opentelemetry.sdk.metrics import MeterProvider
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
    from opentelemetry.sdk.resources import Resource

    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(f"{otlp}/v1/metrics"), export_interval_millis=3_600_000
    )
    provider = MeterProvider(
        metric_readers=[reader], resource=Resource.create({"service.name": "spantruth"})
    )
    set_meter_provider(provider)
    return provider


def _call_instrument(module: Any, **providers: Any) -> Any:
    """Call the subject's instrument() with the providers it accepts.

    An instrument() written for an older spantruth takes only (tracer_provider, otlp_endpoint).
    It still runs, and its library finds the meter provider as the global one.
    """
    params = inspect.signature(module.instrument).parameters
    takes_any = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    kwargs = {k: v for k, v in providers.items() if takes_any or k in params}
    return module.instrument(**kwargs)


def _flush_all(providers: list[Any]) -> None:
    seen: set[int] = set()
    for p in providers:
        if p is not None and id(p) not in seen and hasattr(p, "force_flush"):
            seen.add(id(p))
            p.force_flush()


def instrumented(scenario_id: str, mock: str, otlp: str, subject: str, out: str) -> int:
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor

    probe = _install_probe()
    provider = TracerProvider(resource=Resource.create({"service.name": "spantruth"}))
    provider.add_span_processor(SimpleSpanProcessor(OTLPSpanExporter(f"{otlp}/v1/traces")))
    result: dict[str, Any] = {"scenario": scenario_id, "hang": False}
    logs = _content_logs(otlp) if scenarios.get(scenario_id).content else None
    meters = _meters(otlp)
    try:
        # The subject owns the global tracer provider: some libraries set it themselves, and the
        # OpenTelemetry API refuses a second set without an error. The driver owns the global meter
        # provider. A library that makes its own exports it at exit, to the same receiver.
        extra = _call_instrument(
            _load_subject(subject),
            tracer_provider=provider,
            otlp_endpoint=otlp,
            meter_provider=meters,
        )
    except Exception:
        result["instrument_error"] = traceback.format_exc(limit=5)
        _write(out, result)
        return 2
    current = trace.get_tracer_provider()
    if not isinstance(current, TracerProvider):
        trace.set_tracer_provider(provider)
        current = provider
    timer = _watchdog(out, scenario_id)
    try:
        # After instrument(), as an app's own code loads after the setup at its start.
        app = _load_app(subject)
    except Exception:
        timer.cancel()
        result["instrument_error"] = traceback.format_exc(limit=5)
        _write(out, result)
        return 2
    with current.get_tracer("spantruth.driver").start_as_current_span("spantruth.scenario") as p:
        ctx = p.get_span_context()
        result |= observe(scenario_id, mock, app)
        result["parent"] = {
            "trace_id": format(ctx.trace_id, "032x"),
            "span_id": format(ctx.span_id, "016x"),
        }
    _settle(app)
    timer.cancel()
    gc.collect()
    result["probe"] = {sid: dict(rec) for sid, rec in probe.items()}
    _flush_all([provider, current, logs, meters, *(extra or [])])
    _write(out, result)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="spantruth.driver")
    parser.add_argument("mode", choices=["baseline", "instrumented"])
    parser.add_argument("scenarios", nargs="+")
    parser.add_argument("--mock", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--otlp")
    parser.add_argument("--subject")
    args = parser.parse_args(argv)
    if args.mode == "baseline":
        app = _load_app(args.subject)
        _write(args.out, {sid: observe(sid, args.mock, app) for sid in args.scenarios})
        return 0
    if len(args.scenarios) != 1 or not (args.otlp and args.subject):
        parser.error("instrumented mode takes one scenario, --otlp and --subject")
    return instrumented(args.scenarios[0], args.mock, args.otlp, args.subject, args.out)


if __name__ == "__main__":
    sys.exit(main())
