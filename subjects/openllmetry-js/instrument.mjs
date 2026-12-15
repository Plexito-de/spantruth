/**
 * The setup that OpenLLMetry JS documents first: call `traceloop.initialize(...)` with
 * `baseUrl` / `exporter` pointed at the OTLP receiver and `instrumentModules` for ESM.
 */
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import * as traceloop from "@traceloop/node-server-sdk";
import OpenAI from "openai";

export function instrument({ otlpEndpoint }) {
  traceloop.initialize({
    disableBatch: true,
    exporter: new OTLPTraceExporter({ url: `${otlpEndpoint.replace(/\/$/, "")}/v1/traces` }),
    traceloopSyncEnabled: false,
    silenceInitializationMessage: true,
    instrumentModules: {
      openAI: OpenAI,
    },
  });
  return [
    {
      forceFlush: () => traceloop.forceFlush(),
    },
  ];
}
