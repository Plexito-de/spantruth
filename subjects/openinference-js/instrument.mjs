/**
 * The setup that OpenInference JS documents for ESM: call `manuallyInstrument` on the
 * imported SDK modules and register both instrumentations on the driver's tracer provider.
 */
import Anthropic from "@anthropic-ai/sdk";
import { AnthropicInstrumentation } from "@arizeai/openinference-instrumentation-anthropic";
import { OpenAIInstrumentation } from "@arizeai/openinference-instrumentation-openai";
import { registerInstrumentations } from "@opentelemetry/instrumentation";
import OpenAI from "openai";

export function instrument({ tracerProvider }) {
  const openai = new OpenAIInstrumentation();
  openai.manuallyInstrument(OpenAI);
  const anthropic = new AnthropicInstrumentation();
  anthropic.manuallyInstrument(Anthropic);
  registerInstrumentations({
    instrumentations: [openai, anthropic],
    tracerProvider,
  });
  return [];
}
