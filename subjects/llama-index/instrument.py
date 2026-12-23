"""The documented setup: LlamaIndex's native OpenTelemetry integration."""


def instrument(tracer_provider, otlp_endpoint):
    from llama_index.observability.otel import LlamaIndexOpenTelemetry
    from opentelemetry import trace
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    instrumentor = LlamaIndexOpenTelemetry(
        span_exporter=OTLPSpanExporter(f"{otlp_endpoint}/v1/traces"),
        span_processor="simple",
    )
    instrumentor.start_registering()
    return [trace.get_tracer_provider()]
