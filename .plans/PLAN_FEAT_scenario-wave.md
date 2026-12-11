# PLAN_FEAT: twelve new scenarios from the public bug reports (2026-12-11)

Status: built on 2026-12-11. Open: step 6. Parent plan: [PLAN.md](../PLAN.md), epic E3. The research,
with each public report, is in
[CONTEXT_FEAT_scenario-candidates.md](../.context/CONTEXT_FEAT_scenario-candidates.md).
This plan is grounded in the code, read directly: `scenarios.py`, `model.py`, `calls.py`, `checks.py`,
`reference.py`, `driver.py`, `mockserver.py`, the wire modules, the Node driver and the tests.

## Why

The research ranked 15 candidates. 12 fit: each compares what a library reports with what the
provider sent, through a call that an app makes. They add 16 scenario IDs, from 86 to 102.

| Scenario ID | What the app or the provider does | Class it shows |
| --- | --- | --- |
| `gemini/tool-use-prompt` | `toolUsePromptTokenCount` next to `promptTokenCount` | ST05 |
| `bedrock/cache-hit`, `bedrock/stream-cache-hit` | Converse usage with cache reads and writes | ST03 |
| `openai/responses-incomplete` | A Responses stream that ends with `response.incomplete` | ST05 |
| `anthropic/stream-usage-grows` | `message_delta` carries a larger input count than `message_start` | ST05 |
| `openai/stream-n2` | Two choices in one stream, with two finish reasons | ST09 |
| `openai/stream-error-chunk` | HTTP 200, then an error in the stream, which the SDK raises | ST07, ST01 |
| `openai/compat-null-usage` | An OpenAI-compatible server sends `"usage": null` | ST08 |
| `openai/raw-stream`, `anthropic/raw` | `with_raw_response.create`, to read the headers | ST05, ST01 |
| `anthropic/stream-context` | `messages.stream()`, read through `text_stream` | ST01 |
| `anthropic/stream-next` | `next(stream)`, then the rest in a loop | ST10 |
| `anthropic/messages-generator` | `messages` passed as a generator | ST10 |
| `openai/async-cancelled`, `anthropic/async-cancelled`, `gemini/async-cancelled` | The app's timeout cancels the call | ST10, ST01 |

## Not in this wave

- `openai/responses-failed`: held until a rule says that a failed status on an HTTP 200 is an error.
- `anthropic/parse`, `anthropic/beta`, `openai/parse`: held. Most libraries wrap `create()` and
  `stream()` alone, so one reason would turn most cells red: the library does not know the method.
  Decide first which methods of an SDK a library is graded on.
- `openai/lone-surrogate`: dropped. No provider is known to send one.
- The four new bug classes of the research. They need rulings first.

## Decisions

**1. A new way into the SDK is a value of `entrypoint`.** The new values are `with_raw_response`,
`stream_context`, `next`, `messages_generator` and `cancelled`. Rejected: one boolean field per call
kind, which adds a call-plan key each time.

**2. A cancelled call is cancelled when the provider has the request, not after a delay.** The app
starts a silent provider inside its own event loop: it reads the request and never answers. The call
runs inside `asyncio.timeout(None)`, in the app's own task, and the arrival of the request moves the
deadline to now. So the app gets the `TimeoutError` that a real timeout raises. The provider never
waits for its connections to close, because `Server.wait_closed()` hangs on one that stays open.
Rejected: `task.cancel()` on a task of its own, which is not how an app sets a timeout.
Rejected: a timer, because libraries that import slowly were cancelled before the request left.
Rejected: a fake provider that holds its answer. The subjects of a run share one, so it would need a
token per cell to tell the app which request arrived.

**3. `Truth.cancelled` grades what the rules settle.** A cancelled call has `app.unchanged`,
`span.ended`, `span.recorded` and `span.parented`, and no status, no value and no metric. The rule for
`span.ended` names cancellation. No rule says which status a cancelled call has. Rejected:
`error="cancelled"`, which would grade the status. The pytest plugin refuses such a scenario, because
its user points a client at the fake provider, which answers.

**4. `Scenario.n` is a new call-plan key, at the end of the list.** The pack's format stays 1, because a
new key does not raise it. Rejected: counting the choices of the fixture, which hides what the app asks.

**5. The fake Anthropic provider refuses an empty `messages` list on `anthropic/messages-generator`**,
with the HTTP 400 that the API sends. Other scenarios accept one, as a user's test may send it.
OpenLLMetry consumes the generator and sends `[]`, so the app would get an answer to no question and
the cell would be green. Rejected: a check that compares request bodies. That is the
proposed class "Tampered request", which is a separate decision.

**6. The Node driver runs no new entrypoint.** `Subject.supports` leaves them out for a Node subject,
and `calls.mjs` refuses them. Rejected: porting the call patterns now. No built-in Node subject runs
the SDK's own calls.

**7. Two rule texts change, no check does.** `input_tokens` names Gemini's tool-use prompt tokens and
Bedrock's cache tokens. The sources: Google's
[UsageMetadata](https://ai.google.dev/api/generate-content#UsageMetadata) defines `totalTokenCount` as
prompt + tool-use prompt + thoughts + candidates, and AWS's
[prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html) says
`total input tokens = inputTokens + cacheReadInputTokens + cacheWriteInputTokens`.

**8. One finish reason per span is not graded where the convention holds one.** OpenInference's
`llm.finish_reason` is a single string, so with two choices it gets `n/a` when it holds one of them.

**9. Langfuse's Responses usage names are read.** It writes `input_tokens` and `output_tokens` into
`usage_details` on the Responses API. The suite reads only the Chat Completions names today, so the new
cell would be falsely red.

**10. A call that the instrumentation broke is graded on the break alone.** When the app gets an
exception that it does not get without the library, on a call that succeeds, the truth describes an
answer that never came. So the status, the values and the metrics are not graded. `app.unchanged` is
`broken` already. Without this, an honest span of the 400 above would get a false `status.unset`. No
cell of the published results changes: none has such an exception.

## Plan review (2026-12-11, a fresh reviewer: CHANGE)

Five blocking points, all accepted: the grading of a broken call (decision 10), the scope of the 400
(decision 5), a silent provider that can hang (decision 2), a null usage that crashes the app itself in
both runs (a criterion below), and the Node parity test, `n` and `scenarios.json` (step 2). Also
accepted: the plugin refusal (decision 3), tests that pin the Bedrock and Gemini totals, the server-tool
blocks in `anthropic/stream-usage-grows`, no reasoning tokens in a new fixture, and the new quick picks:
Bedrock gains ST03 and Gemini gains ST10. A cancelled call stays a pick for ST10, because an
instrumentation that swallows the cancellation is an observer effect.

## Code review (2026-12-11, a fresh reviewer: CHANGE)

Taken:

- OpenLIT sets its attributes after the answer, so its span of a cancelled or failed call has none, and
  the checks said that no span arrived. `checks._llm_spans` now counts a span that is named after the
  model, when the call got no answer. Three older cells change: OpenLIT's `*/rate-limited` miss
  `error.type`, and no longer the span.
- A test that every other Anthropic scenario accepts an empty `messages` list, and a sentence in
  [how it works](../docs/how-it-works.md): an answer can hold more than the call asked for.
- The public report of OpenLLMetry's missing Responses metrics, which stay red.

Not taken: that `openai/raw-stream` is unfair to Langfuse and ddtrace, which leave a raw streaming call
out on purpose. A library that instruments the SDK meets every way to call it, so no subject may leave a
scenario out, and Langfuse's older `openai/stream-helper` cells are red for the same reason. The notes
of both subjects link the line in the library's source.

A second fresh reviewer, after those changes: SHIP. Taken from its notes: OpenLIT estimates the token
counts of `openai/responses-incomplete`, so the table says so, and openinference#1134 is fixed.

## What the faulty control fails on the new scenarios

Written before the first run, from the planted faults in `reference.py`:

- `openai/stream-error-chunk`: `error.status` wrong and `error.type` missing (`errors-as-success`).
- `openai/compat-null-usage`: `output_tokens` and `metric.output_tokens` wrong (`estimate-tokens`).
- No other new scenario fails a check. The cancelled calls grade no status, and no new Anthropic
  fixture has cache tokens.

## Acceptance criteria

- [x] The registry holds 102 scenarios, with the 16 IDs above, and no existing ID, truth or fixture
  changes. Check: `uv run pytest -m "not slow"`, and a script that compares the export of `main` before
  and after for the 86 old IDs.
- [x] Every new fixture parses with the SDK's own types. Check:
  `uv run pytest tests/test_wire.py -k test_fixtures_parse_with_sdk_types`.
- [x] `control-honest` passes all 102, and `control-faulty` fails what the section above says.
  Check: `uv run pytest -m slow tests/test_controls_e2e.py`.
- [x] Without instrumentation, no scenario raises unless its truth is an error or a cancellation. Check:
  a test over every scenario in `tests/test_call_patterns.py`.
- [x] A cancelled call reaches the provider before the cancel, in every run. Check: a test that repeats
  the call 20 times and sees the request each time.
- [x] Each new test fails with its production change reverted. Check: a falsification run, whose result
  is in this plan.
- [x] Every red cell of the new scenarios on the built-in subjects is read and traced to the library, not
  to spantruth. Check: the table in "Results", one line per red cell.
- [x] Types, lint and format are clean. Check: `uv run ty check`, `uv run ruff check .`,
  `uv run ruff format --check .`.
- [x] A fresh reviewer of the code says SHIP. Check: the review ends with `JUDGE: SHIP`.

## Steps

1. Fixtures and truth: the wire builders, `Scenario.n`, the langfuse names, the rule texts, the prices.
2. Calls: the five entrypoints, the silent provider, the Node refusal, `n` in the Node driver, and
   `drivers/node/scenarios.json`.
3. The reference instrumentation, until `control-honest` passes.
4. All subjects on the new scenarios. Read each red cell. Add the public reports to `known_issues.toml`.
5. Docs: `CHANGELOG.md`, `README.md`, `docs/how-it-works.md`, `docs/scenario-pack.md`, `PLAN.md`.
6. Open: Sentry raises in the app on `anthropic/messages-generator`, and a search on 2026-12-11 found no
   public report of it. Link one in `known_issues.toml` when there is one.

## Results

Run on 2026-12-11, at the pinned versions, on all 102 scenarios and every subject.

- **The 86 older scenarios:** 1,121 cells, and every verdict is the one of the report site's nightly run
  of 2026-12-10, except OpenLIT's three `*/rate-limited` cells, which the code review corrected.
- **The controls:** `control-honest` passes all 102. `control-faulty` fails what is written above, and
  nothing else that is new.
- **The 16 new scenarios:** 142 cells, of which 52 pass and 90 are red. In 43 of the red cells, every
  check that fails also fails on the plain call of the same SDK, so they show nothing new. In the other
  47, at least one check fails that passes on the plain call. Each of those is traced to the line of the
  library that causes it, in the table below.
- **The latest releases of that day:** two cells differ. OpenInference's openai package 0.1.79 passes
  `openai/responses-incomplete`. Logfire 6.2.0 passes `app.unchanged` on `anthropic/messages-generator`,
  so that cell then fails only `finish_reasons`, as the plain call does.
- **Falsification:** 64 mutants of the new code, and each one turned a test red. One of them, a span that
  the reference instrumentation leaves open on a cancelled call, shows up in the slow tests alone.

The cells that show something new. An empty last column means that `known_issues.toml` links no report.

| Library | Scenario | Check | Why | Public report |
| --- | --- | --- | --- | --- |
| ddtrace | `anthropic/async-cancelled` | `span.ended` | A failed call ends its span in `except Exception`, and `CancelledError` is not one. | |
| ddtrace | `anthropic/raw` | `input_tokens`, `output_tokens` | The raw response is not a message, so no usage is read. | |
| ddtrace | `openai/raw-stream` | `span.recorded` | On purpose: its source leaves out a raw streaming call. | |
| langfuse | `openai/async-cancelled` | `span.ended` | A failed call ends its span in `except Exception`, and `CancelledError` is not one. | |
| langfuse | `openai/raw-stream` | `span.recorded` | On purpose: its source says that a raw streaming call is not traced. | |
| logfire | `anthropic/messages-generator` | `app.unchanged` | It reads the generator before the SDK does, so the request has no messages. | [logfire#2587](https://github.com/pydantic/logfire/issues/2587), fixed in 6.0.0 |
| logfire | `anthropic/raw` | `response_model`, `response_id`, `finish_reasons`, `input_tokens`, `output_tokens` | `on_response` reads a `Message`, and the raw response is not one. | |
| logfire | `gemini/tool-use-prompt` | `input_tokens` | The Google instrumentation under it reads `prompt_token_count` alone. | |
| mlflow | `anthropic/async-cancelled`, `gemini/async-cancelled` | `app.unchanged`, `span.ended` | `record_exception()` refuses `CancelledError`, so the app gets `None`. | [mlflow#27773](https://github.com/mlflow/mlflow/pull/27773) |
| mlflow | `openai/async-cancelled` | `span.ended` | A failed call ends its span in `except Exception`, and `CancelledError` is not one. | |
| mlflow | `anthropic/raw` | `response_model`, `response_id`, `input_tokens`, `output_tokens` | The raw response is not a message, so no value is read. | |
| mlflow | `anthropic/stream-context` | `span.recorded` | It wraps `create()` only. | [mlflow#27208](https://github.com/mlflow/mlflow/issues/27208) |
| mlflow | `bedrock/cache-hit`, `bedrock/stream-cache-hit` | `cache_read_tokens`, `cache_write_tokens` | Its translation to GenAI names drops the cache counts. Its own attribute keeps them. | |
| mlflow | `gemini/tool-use-prompt` | `input_tokens` | It reads `prompt_token_count` alone. | [mlflow#27344](https://github.com/mlflow/mlflow/issues/27344), fixed on the main branch |
| mlflow | `openai/stream-n2` | `finish_reasons` | It puts the stream together again as one choice. | |
| openinference | `anthropic/stream-next` | `app.unchanged` | The wrapper has no `__next__()`, so `next()` raises `TypeError`. | [openinference#4546](https://github.com/Arize-ai/openinference/issues/4546) |
| openinference | `openai/responses-incomplete` | `input_tokens`, `output_tokens` | It reads `response.completed` alone. | [openinference#4102](https://github.com/Arize-ai/openinference/pull/4102), fixed in 0.1.79 |
| openlit | `anthropic/stream-context` | `metric.input_tokens`, `metric.output_tokens` | `text_stream` and `get_final_message()` each reach the end of the stream, and each records the metrics. | |
| openlit | `anthropic/stream-usage-grows` | `input_tokens`, `metric.input_tokens` | It reads the input count of `message_start` alone. | [openlit#1825](https://github.com/openlit/openlit/issues/1825), fixed on the main branch |
| openlit | `bedrock/cache-hit` | `input_tokens`, `metric.input_tokens` | It reports Bedrock's `inputTokens`, which leaves out the cached tokens. | |
| openlit | `gemini/tool-use-prompt` | `input_tokens`, `metric.input_tokens` | It reads `prompt_token_count` alone. | |
| openlit | `openai/compat-null-usage` | `status.unset`, `response_model`, `response_id`, `finish_reasons` | It raises on `usage: null` and marks the good call as failed. | [openlit#1697](https://github.com/openlit/openlit/issues/1697), fixed on the main branch |
| openlit | `openai/raw-stream` | `span.ended` | The span ends when its own wrapper is read, and the app reads what `parse()` returns. | |
| openlit | `openai/responses-incomplete` | `response_model`, `response_id`, `input_tokens`, `output_tokens`, `metric.input_tokens`, `metric.output_tokens` | It reads `response.completed` alone, and estimates the token counts. | [openlit#1750](https://github.com/openlit/openlit/issues/1750), fixed on the main branch |
| openlit | `openai/stream-n2` | `finish_reasons` | It keeps one finish reason, the last. | |
| openllmetry | `openai/async-cancelled`, `anthropic/async-cancelled`, `gemini/async-cancelled` | `span.ended` | A failed call ends its span in `except Exception`, and `CancelledError` is not one. | [openllmetry#4576](https://github.com/traceloop/openllmetry/issues/4576) |
| openllmetry | `anthropic/messages-generator` | `app.unchanged` | It reads the generator before the SDK does, so the request has no messages. | [openllmetry#4544](https://github.com/traceloop/openllmetry/pull/4544) |
| openllmetry | `anthropic/stream-usage-grows` | `input_tokens`, `metric.input_tokens` | It reads the input count of `message_start` alone. | |
| openllmetry | `bedrock/cache-hit`, `bedrock/stream-cache-hit` | `input_tokens`, `metric.input_tokens` | It reports Bedrock's `inputTokens`, which leaves out the cached tokens. | [openllmetry#4449](https://github.com/traceloop/openllmetry/issues/4449) |
| openllmetry | `gemini/tool-use-prompt` | `input_tokens`, `metric.input_tokens` | It reads `prompt_token_count` alone. | |
| openllmetry | `openai/compat-null-usage` | `response_model` | It cuts the vendor from a model name, as in the older `openai/compat-*` cells. | |
| openllmetry | `openai/raw-stream` | `response_model`, `response_id`, `finish_reasons`, `input_tokens`, `output_tokens`, `metric.input_tokens`, `metric.output_tokens` | The raw response is not a stream, so no value is read. | |
| openllmetry | `openai/responses-incomplete` | `metric.input_tokens`, `metric.output_tokens` | The Responses API records no metrics. | [openllmetry#4585](https://github.com/traceloop/openllmetry/issues/4585) |
| otel-official | `bedrock/cache-hit`, `bedrock/stream-cache-hit` | `input_tokens`, `metric.input_tokens` | It reports Bedrock's `inputTokens`, which leaves out the cached tokens. | [otel-genai#1018](https://github.com/open-telemetry/opentelemetry-python-genai/pull/1018), merged |
| otel-official | `gemini/tool-use-prompt` | `input_tokens`, `metric.input_tokens` | It reads `prompt_token_count` alone. | |
| sentry | `openai/async-cancelled`, `anthropic/async-cancelled` | `span.ended` | A failed call ends its span in `except Exception`, and `CancelledError` is not one. | |
| sentry | `anthropic/messages-generator` | `app.unchanged`, `span.ended` | `len(messages)` raises `TypeError` in the app. | |
| sentry | `anthropic/raw` | `response_model`, `response_id`, `finish_reasons`, `input_tokens`, `output_tokens` | A raw response is not read. | [sentry-python#7948](https://github.com/getsentry/sentry-python/issues/7948) |
| sentry | `openai/raw-stream` | `response_model`, `input_tokens`, `output_tokens` | A raw response is not read. | [sentry-python#7948](https://github.com/getsentry/sentry-python/issues/7948) |
| sentry | `openai/responses-incomplete` | `response_model`, `input_tokens`, `output_tokens` | It reads `response.completed` alone. | |

The cells that are red for an older reason alone:

- anthropic-sdk: `anthropic/messages-generator`, `anthropic/raw`, `anthropic/stream-context`,
  `anthropic/stream-next`, `anthropic/stream-usage-grows`.
- ddtrace: `anthropic/messages-generator`, `anthropic/stream-context`, `anthropic/stream-next`,
  `anthropic/stream-usage-grows`, `bedrock/cache-hit`, `bedrock/stream-cache-hit`,
  `gemini/tool-use-prompt`, `openai/compat-null-usage`, `openai/responses-incomplete`,
  `openai/stream-n2`.
- langfuse: `openai/stream-error-chunk`.
- logfire: `anthropic/stream-context`, `anthropic/stream-next`, `anthropic/stream-usage-grows`,
  `openai/compat-null-usage`, `openai/raw-stream`, `openai/responses-incomplete`, `openai/stream-n2`.
- mlflow: `anthropic/messages-generator`, `anthropic/stream-next`, `anthropic/stream-usage-grows`,
  `openai/compat-null-usage`, `openai/raw-stream`, `openai/responses-incomplete`,
  `openai/stream-error-chunk`.
- openlit: `bedrock/stream-cache-hit`, `openai/stream-error-chunk`.
- openllmetry: `anthropic/stream-context`, `anthropic/stream-next`, `openai/stream-error-chunk`.
- otel-official-sdk-on: `anthropic/messages-generator`, `anthropic/raw`, `anthropic/stream-context`,
  `anthropic/stream-next`, `anthropic/stream-usage-grows`.
- sentry: `openai/compat-null-usage`, `openai/stream-error-chunk`, `openai/stream-n2`.
