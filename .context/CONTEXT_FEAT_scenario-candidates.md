# Scenario and bug class candidates

Researched on 2026-12-11. Candidates 1, 3 to 9 and 11 to 14 are scenarios since the same day: the
[plan](../.plans/PLAN_FEAT_scenario-wave.md) holds the decisions and what each library does. Candidates 2 and 10
are held, 15 is dropped, and the four classes below are proposals. Each claim says how it is known:

- **Ran**: run on 2026-12-11 with a patched copy of spantruth 0.8.1, on the latest releases. 126 probe
  scenarios, 10 libraries, 1,093 cells.
- **Ran alone**: also reproduced in a short script without the harness.
- **Reported**: a public issue says so. State checked on 2026-12-11.
- **Read**: read in an issue or in source code, and not run.

Versions: OpenLLMetry 0.64.0, OpenInference openai 0.1.79, anthropic 3.4.1, bedrock 0.1.73 and
google-genai 1.7.1, OpenTelemetry GenAI 1.3b0, OpenLIT 1.45.0, Langfuse 5.3.0, Logfire 6.2.0, Sentry
3.1.0, ddtrace 4.17.3, MLflow 3.18.1. SDKs: openai 3.66.0, anthropic 2.20.0, google-genai 3.9.0.
OpenLIT pins older ones (openai 2.54.0, anthropic 0.125.0), and OpenTelemetry and Logfire run
google-genai 2.34.0.

## Ready: existing checks are enough

Strongest first. The scenario IDs are proposals.

| # | Scenario | Class | What goes wrong | Public report |
| --- | --- | --- | --- | --- |
| 1 | `*/async-cancelled`: the app's timeout cancels the call | ST10, ST01 | **Ran alone.** With MLflow on, the timed-out Anthropic call returns `None` to the app and no `TimeoutError` is raised. **Ran:** Gemini does the same. The span never ends in OpenLLMetry, MLflow, Sentry (OpenAI, Anthropic), Langfuse (OpenAI) and ddtrace (Anthropic). OpenLIT ends its span, which carries no attributes. | [mlflow#27773](https://github.com/mlflow/mlflow/pull/27773) open PR, [openllmetry#4576](https://github.com/traceloop/openllmetry/issues/4576) open |
| 2 | `openai/responses-failed`, plain and streamed | ST07 | **Ran.** The provider answers HTTP 200 with `status: failed`. Plain: 6 of 9 libraries report no error (OpenLLMetry, Logfire, Langfuse, Sentry, ddtrace, MLflow). Streamed: the same six and OpenLIT. The SDK does not raise, so decide first that a failed status is an error. OpenTelemetry and OpenInference treat it as one. | [openinference#4237](https://github.com/Arize-ai/openinference/issues/4237) closed, fixed there |
| 3 | `openai/stream-error-chunk` | ST07, ST01 | **Ran.** An error arrives mid-stream and the SDK raises. OpenLLMetry says OK, Langfuse reports no error, and the span never ends in OpenLIT and Sentry. | Related: [otel-genai#1189](https://github.com/open-telemetry/opentelemetry-python-genai/issues/1189) open |
| 4 | `gemini/tool-use-prompt` | ST05 | **Ran.** `toolUsePromptTokenCount` is missing from the input count in OpenTelemetry, OpenLLMetry, OpenLIT, Logfire and MLflow. | [mlflow#27344](https://github.com/mlflow/mlflow/issues/27344) closed, [fix merged](https://github.com/mlflow/mlflow/pull/27484), not in 3.18.1. [dd-trace-py#20783](https://github.com/DataDog/dd-trace-py/issues/20783) closed |
| 5 | `bedrock/cache-hit`, plain and streamed | ST03 | **Ran.** Bedrock's `inputTokens` excludes the cache. OpenTelemetry and OpenLLMetry report it unchanged, and so does OpenLIT on the plain call. MLflow's GenAI translation drops the cache counts, and its native attribute keeps them. | [openllmetry#4449](https://github.com/traceloop/openllmetry/issues/4449) open, asks which count is intended. OpenTelemetry: [fix merged](https://github.com/open-telemetry/opentelemetry-python-genai/pull/1018), not in 1.3b0 |
| 6 | `openai/compat-null-usage` | ST08 | **Ran.** A compatible server sends no usage. OpenLIT marks the good call as failed and drops the model and the ID. This would be the first public instance of ST08. | [openlit#1697](https://github.com/openlit/openlit/issues/1697) open, same cause on Responses |
| 7 | `anthropic/stream-next` | ST10 | **Ran.** The app calls `next()` on a stream. OpenInference raises `TypeError` in the app. | [openinference#4546](https://github.com/Arize-ai/openinference/issues/4546) open |
| 8 | `anthropic/messages-generator` | ST10 | **Ran alone.** The app passes its messages as a generator. Sentry raises `TypeError` in the app and no request leaves. | None found for Sentry |
| 9 | `anthropic/stream-context` (`messages.stream()`) | ST01 | **Ran.** MLflow records no span. OpenLIT's token metrics are doubled, which no class covers yet. | [mlflow#27208](https://github.com/mlflow/mlflow/issues/27208) open |
| 10 | `anthropic/parse`, `anthropic/beta`, `openai/parse` | ST01 | **Ran.** No span. `anthropic/parse`: OpenLLMetry, OpenLIT, Sentry, ddtrace, MLflow. `anthropic/beta`: OpenLIT, Sentry, MLflow. `openai/parse`: Sentry. | [sentry-python#7891](https://github.com/getsentry/sentry-python/issues/7891) open, for Sentry's `parse` only |
| 11 | `openai/raw-stream`, `anthropic/raw` | ST05, ST01 | **Ran.** `with_raw_response` loses the tokens. `anthropic/raw`: Logfire, Sentry, ddtrace, MLflow. `openai/raw-stream`: OpenLLMetry and Sentry lose them, Langfuse and ddtrace record no span, and OpenLIT's span never ends. | [sentry-python#7948](https://github.com/getsentry/sentry-python/issues/7948) open. Related: [newrelic#1855](https://github.com/newrelic/newrelic-python-agent/issues/1855) closed |
| 12 | `openai/responses-incomplete`, streamed | ST05 | **Ran.** The reply hits the length limit. OpenLIT reports wrong tokens, Sentry none. | [openlit#1750](https://github.com/openlit/openlit/issues/1750) open, [openinference fix](https://github.com/Arize-ai/openinference/pull/4102) merged |
| 13 | `openai/stream-n2` | ST09 | **Ran.** Two choices end for different reasons. OpenLIT and MLflow keep one reason. | None found. [dd-trace-py#21353](https://github.com/DataDog/dd-trace-py/issues/21353) (open) is a neighbor: with `n>1`, the app loses a chunk |
| 14 | `anthropic/stream-usage-grows` | ST05 | **Read.** The final `message_delta` carries a larger input count after a server tool. OpenLIT keeps the first count. | [openlit#1825](https://github.com/openlit/openlit/issues/1825) open |
| 15 | `openai/lone-surrogate` | ST10 | **Ran alone.** The reply holds half an emoji (`\ud83d`). With LLM Observability on, ddtrace's OpenAI integration raises `RuntimeError: failed to pack span` in the app. APM alone does not. | [dd-trace-py#20788](https://github.com/DataDog/dd-trace-py/pull/20788) (closed unmerged, for inactivity) names the cause and a fix, for other input. [inspect_ai#6365](https://github.com/UKGovernmentBEIS/inspect_ai/issues/6365) shows that such text occurs |

## Proposed new classes

Four shapes do not fit ST01 to ST10. Each one needs a new check and a rule first.

### Tampered request

The model receives something other than what the app sent. Check: compare the request body with and
without the library. Generator messages are the clearest case.

- **Ran:** ddtrace (OpenAI) and OpenLLMetry (Anthropic) send `"messages":[]`. The probe's fake provider
  answered that request, so every check passed on the OpenLLMetry cell. In
  `anthropic/messages-generator` the fake provider refuses it, as the API does, and `app.unchanged`
  fails.
- **Reported:** [openllmetry#4537](https://github.com/traceloop/openllmetry/issues/4537) (closed, fixed on
  the OpenAI path), [openllmetry#4544](https://github.com/traceloop/openllmetry/pull/4544) (open, for
  Anthropic too), [otel-genai#825](https://github.com/open-telemetry/opentelemetry-python-genai/issues/825)
  (open, with content capture on), [logfire#2587](https://github.com/pydantic/logfire/issues/2587) (closed).
- Rule: [error handling](https://github.com/open-telemetry/opentelemetry-specification/blob/97ef7270f436ca703ba890b6231797fd99a56160/specification/error-handling.md#L5)
  in the OpenTelemetry specification.
- Trap: ddtrace adds `stream_options.include_usage` by design, and MLflow adds an empty
  `generationConfig`. Start with messages only.

### Hidden call

The SDK or the framework makes more provider calls than the telemetry shows.

- **Ran:** Gemini automatic function calling makes two requests for one `generate_content` call. Seven
  of eight libraries report only the last request's tokens. MLflow shows both calls and counts one twice.
- **Reported:** [strands#3863](https://github.com/strands-agents/harness-sdk/issues/3863) (open).
- Fairness: the app made one call, and the SDK returns only the last usage. Ask the OpenTelemetry
  GenAI group which total a span must carry before any cell turns red.

### Crossed wires

Data from one call lands on another: a wrong parent, a mixed stream, a mixed choice.

- **Reported:** [openlit#1765](https://github.com/openlit/openlit/issues/1765) (closed: a failed call
  becomes the parent of the next), [opik#10127](https://github.com/comet-ml/opik/issues/10127)
  (closed), [opik#9991](https://github.com/comet-ml/opik/issues/9991) (open),
  [openllmetry#4637](https://github.com/traceloop/openllmetry/issues/4637) (open).
- Check: the current span after a failed or cancelled call is the app's own span again.

### Invented parameters

The span shows request parameters the app never sent.

- **Ran:** OpenLIT 1.45.0 records `seed=0`, `temperature=1.0`, `top_p=1.0` on a call that set none.
- **Reported:** [openlit#1708](https://github.com/openlit/openlit/issues/1708) (closed). [Fix
  merged](https://github.com/openlit/openlit/pull/1712) on 2026-12-08, not in 1.45.0.
- Check: every `gen_ai.request.*` value is in the request body.

## Hold

- **Leaked secret:** [openllmetry#4829](https://github.com/traceloop/openllmetry/issues/4829) (open)
  reports that credentials which the caller passes in `extra_headers` land on the span. Our probes
  pass none, so they say nothing about it. No OpenTelemetry rule covers it.
- **Zombie wrapper:** [openllmetry#4552](https://github.com/traceloop/openllmetry/issues/4552) (open),
  `uninstrument()` of the OpenAI package removes nothing. Setting up Sentry or ddtrace twice gave two spans in our probe, but
  the probe calls the subject's setup twice, which an app may not do.
- **Slow leak:** [dd-trace-py#21666](https://github.com/DataDog/dd-trace-py/issues/21666) (open). Needs
  a memory budget that does not flake.
- **The app's own exception inside a stream:** OpenTelemetry and OpenInference mark the span as
  failed. [otel-genai#1186](https://github.com/open-telemetry/opentelemetry-python-genai/issues/1186)
  (closed) calls it a bug for the stream helper. The plain stream needs a ruling first.
- **Anthropic compaction:** no library adds up `usage.iterations`. The convention's formula starts
  from the top-level count, so this needs a ruling too.
- **Replayed bill:** a hit in the app's own response cache repeats the provider's cache tokens in
  Prometheus counters ([litellm#51909](https://github.com/BerriAI/litellm/issues/51909), open).
- **Retrieving a stored response:** **Ran.** OpenInference, OpenLIT and Logfire report its tokens again
  on a second call. A background response has usage only there, so this needs a ruling.
- **A null delta in a chunk:** **Ran.** OpenLIT raises `AttributeError` in the app. No provider is known
  to send that shape, so find one first.
- **Do not grade:** time to first token, the status of a cancelled call, streams that are never
  closed, an abandoned stream's status, an HTTP 200 whose body is an error.

## Traps for whoever builds this

- **Langfuse adapter.** On the Responses API, Langfuse writes `input_tokens` and `output_tokens`. The suite reads
  `prompt_tokens` and `completion_tokens`. Extend the mapping first, or every cell is falsely red.
- **Finish reasons.** `content_filter` for Gemini's `SAFETY` and for Bedrock's `guardrail_intervened` is
  a normalized value, which the rule accepts and the check does not.
- **OpenInference and `n=2`.** Its convention holds one finish reason. Do not grade it there.
- **Cancellation timing.** Libraries that import slowly were cancelled before the request left.
  Cancel on a server event, not on a timer.
- **Cancellation errors.** `CancelledError` is not an `Exception`, so `observe` does not catch it.
- **Response IDs.** OpenLLMetry keeps Responses state by ID. Give each fixture its own.
- **`--latest` in parallel.** Two runs of one subject rebuild the same environment under each other.
- **Agent spans.** `tokens.single-report` has no filter for them. Newer conventions allow the same
  tokens on an agent span and an inference span, so the `vercel-ai` double-span cells need a review.

## Housekeeping found on the way

- [openinference#1134](https://github.com/Arize-ai/openinference/issues/1134) is closed. **Ran:**
  `openai/async-stream-helper` passes on 0.1.79. Four `known_issues.toml` entries can become
  `fixed-upstream`.

## Related Context

- [The landscape around testing LLM telemetry values](CONTEXT_llm_telemetry_testing_landscape.md)
