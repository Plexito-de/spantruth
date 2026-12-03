/**
 * The app calls the AI SDK as its documentation shows first: `generateText` for one answer and
 * `streamText` with `textStream` for a stream, over `@ai-sdk/openai` in chat mode or
 * `@ai-sdk/anthropic`, with the provider's `baseURL` at the fake provider.
 *
 * The AI SDK retries twice by default. The app sets `maxRetries` to the scenario's retries, as
 * calls.py does for the SDK clients. An error reaches the app as an exception, from the call or
 * from the stream, and propagates.
 */
import { createAnthropic } from "@ai-sdk/anthropic";
import { createOpenAI } from "@ai-sdk/openai";
import { generateText, streamText } from "ai";

const QUESTION = "What is the capital of France?";

function model(plan, baseUrl) {
  if (plan.provider === "anthropic") {
    return createAnthropic({ baseURL: baseUrl, apiKey: "wt-test" })(plan.request_model);
  }
  return createOpenAI({ baseURL: baseUrl, apiKey: "wt-test" }).chat(plan.request_model);
}

function settings(plan, baseUrl) {
  const options = { model: model(plan, baseUrl), prompt: QUESTION, maxRetries: plan.retries ?? 0 };
  if (plan.provider === "anthropic") {
    options.maxOutputTokens = 1024;
  }
  return options;
}

// The usage as JSON, so the baseline and the instrumented run compare equal.
function plain(value) {
  return value == null ? null : JSON.parse(JSON.stringify(value));
}

export async function run(plan, baseUrl, seen) {
  if (!plan.stream) {
    const result = await generateText(settings(plan, baseUrl));
    seen.text = result.text;
    seen.response_id = result.response.id;
    seen.usage = plain(result.usage);
    return;
  }
  let failure = null;
  const result = streamText({
    ...settings(plan, baseUrl),
    // streamText reports an error here and ends the text stream. The app raises it after the loop.
    onError({ error }) {
      failure = error;
    },
  });
  for await (const delta of result.textStream) {
    seen.events += 1;
    seen.text += delta;
    if (plan.read_events != null && seen.events >= plan.read_events) {
      return;
    }
  }
  if (failure) {
    throw failure;
  }
  seen.response_id = (await result.response).id;
  seen.usage = plain(await result.usage);
}
