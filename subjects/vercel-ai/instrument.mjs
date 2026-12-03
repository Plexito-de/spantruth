/**
 * The setup that the AI SDK documents first for OpenTelemetry: register the `OpenTelemetry`
 * integration from `@ai-sdk/otel` once at startup. It takes its tracer from the global tracer
 * provider, which the driver registers after this function returns.
 *
 * Since AI SDK 7, telemetry is on for every call once an integration is registered, so the app
 * passes no `telemetry` option. https://ai-sdk.dev/docs/ai-sdk-core/telemetry
 */
import { OpenTelemetry } from "@ai-sdk/otel";
import { registerTelemetry } from "ai";

export function instrument() {
  registerTelemetry(new OpenTelemetry());
  return [];
}
