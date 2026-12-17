# Check saved token usage against a Collector export

Use `spantruth audit-usage` when a canary already captured final provider
usage and exported its spans through the telemetry pipeline you want to
check. Both inputs are local files. The command makes no network calls.

Collect one final usage object per OpenAI Chat Completions or Anthropic
Messages response. Keep the provider response ID and copy just the fields
below into a JSON Lines file (one object per line).

```json
{"provider":"openai","response_id":"chatcmpl_test","usage":{"prompt_tokens":110,"completion_tokens":20,"prompt_tokens_details":{"cached_tokens":0}}}
```

Export the same canary's spans as an OTLP JSON request or the OpenTelemetry
Collector file exporter's JSON Lines. Keep `gen_ai.response.id` and the provider
attribute on the GenAI client span. The audit accepts `gen_ai.provider.name` or a
recognized alias such as `gen_ai.system`. Use test IDs if sharing the output.

```sh
spantruth audit-usage usage.jsonl traces.jsonl > usage-audit.json
```

The command compares inclusive input and output totals, cache reads, and
cache writes. OpenAI's prompt total includes cached tokens. For Anthropic,
the reference total uses uncached input plus cache reads and writes.
Capture the final usage of a streamed response after assembly. An absent
reference field is unknown. For Anthropic, supply zero values for cache
components only when the source establishes that no cache tokens were used.

The comparison is strict by design. It reports an explicitly observed zero
that the export omitted. A library may omit zero-valued optional attributes
by design, so this finding describes coverage for your canary. Exact repeat
copies of the same span count once. Distinct spans for a response remain
ambiguous. The report contains counts, findings, response IDs, and span IDs
and omits prompt and completion content.

Exit codes are 0 for agreement, 1 for a mismatch or coverage finding, and 2
for invalid input. The [browser span checker](https://plexito-de.github.io/spantruth/spans.html)
can inspect an OTLP export on its own. Pairing the export with final provider
usage lets this command check values and identify missing responses.
