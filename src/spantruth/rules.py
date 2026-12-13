"""The rule each check applies, with a permalink to the sentence that states it."""

from __future__ import annotations

GENAI = (
    "https://github.com/open-telemetry/semantic-conventions-genai/blob/"
    "6fd0d763a092db245a54104fc1124031eb3c51d2"
)
RECORDING_ERRORS = (
    "https://github.com/open-telemetry/semantic-conventions/blob/v1.44.0/"
    "docs/general/recording-errors.md"
)

REQUIREMENT_LEVELS = (
    "https://github.com/open-telemetry/semantic-conventions/blob/v1.44.0/"
    "docs/general/attribute-requirement-level.md"
)

RULES: dict[str, tuple[str, str]] = {
    "app.unchanged": (
        "spantruth rule: instrumentation does not change what the application receives: the same "
        "return values, the same chunks, the same exceptions, and no hang.",
        "",
    ),
    "request.unchanged": (
        "We assume that users would prefer to lose telemetry data rather than have the library "
        "significantly change the behavior of the instrumented application.",
        "https://github.com/open-telemetry/opentelemetry-specification/blob/"
        "97ef7270f436ca703ba890b6231797fd99a56160/specification/error-handling.md#L5",
    ),
    "span.ended": (
        "GenAI spans SHOULD end when the response is fully received or the operation is "
        "terminated due to an error or cancellation.",
        f"{GENAI}/docs/gen-ai/gen-ai-spans.md#L29-L31",
    ),
    "subject.instrument": (
        "spantruth rule: the setup that the library's documentation shows runs without an "
        "exception. When it raises, no cell of the subject can be graded.",
        "",
    ),
    "subject.instrument_review": (
        "spantruth rule: the setup raised, and the run cannot tell the library's documented setup "
        "from spantruth's own setup code, which a new release can leave behind. The cell is not "
        "graded until a maintainer checks whose code raised.",
        "",
    ),
    "span.recorded": (
        "spantruth rule: a call the application made produces at least one span.",
        "",
    ),
    "span.parented": (
        "The span belongs to the trace that was active when the application made the call.",
        "https://opentelemetry.io/docs/specs/otel/trace/api/#context-interaction",
    ),
    "error.status": (
        "Span status SHOULD follow Recording Errors: an operation that ended in an error "
        "sets the status to Error.",
        RECORDING_ERRORS,
    ),
    "status.unset": (
        "Span Status Code MUST be left unset if the instrumented operation has ended without "
        "any errors.",
        f"{RECORDING_ERRORS}#L44-L45",
    ),
    "error.type": (
        "`error.type` is conditionally required if the operation ended in an error. Any "
        "low-cardinality identifier is allowed, so only its presence is graded.",
        f"{GENAI}/model/gen-ai/spans.yaml#L3-L12",
    ),
    "request_model": (
        "The model name the request asked for.",
        f"{GENAI}/model/gen-ai/registry.yaml#L98",
    ),
    "response_model": (
        "The name of the model that generated the response.",
        f"{GENAI}/model/gen-ai/registry.yaml#L205",
    ),
    "response_id": (
        "The unique identifier of the completion.",
        f"{GENAI}/model/gen-ai/registry.yaml#L200",
    ),
    "finish_reasons": (
        "One finish reason per choice, as received. A normalized value is accepted too.",
        f"{GENAI}/model/gen-ai/registry.yaml#L210-L221",
    ),
    "input_tokens": (
        "Input tokens SHOULD include all types of input tokens, including cached tokens. For "
        "Anthropic, whose `input_tokens` excludes them, cache reads and cache writes MUST be "
        "added. Gemini's `promptTokenCount` is the total effective prompt size, cached content "
        "included, and its `toolUsePromptTokenCount` is apart from it and is added "
        "(ai.google.dev/api/generate-content#UsageMetadata). Bedrock's `inputTokens` excludes "
        "cached tokens, and cache reads and cache writes are added "
        "(docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html). "
        "OpenInference states the same rule for `llm.token_count.prompt`.",
        f"{GENAI}/model/gen-ai/spans.yaml#L842-L866",
    ),
    "output_tokens": (
        "Output tokens, with reasoning tokens included. For Anthropic, whose `output_tokens` "
        "includes thinking tokens, reasoning tokens are part of, not in addition to, output "
        "tokens. For Gemini, whose `candidatesTokenCount` excludes `thoughtsTokenCount`, the two "
        "are added. OpenInference states the same rule for `llm.token_count.completion`.",
        f"{GENAI}/model/gen-ai/registry.yaml#L336-L350",
    ),
    "cache_read_tokens": (
        "Input tokens read from the provider cache.",
        f"{GENAI}/model/gen-ai/registry.yaml#L301",
    ),
    "cache_write_tokens": (
        "Input tokens written to the provider cache.",
        f"{GENAI}/model/gen-ai/registry.yaml#L308",
    ),
    "reasoning_tokens": (
        "Output tokens used for reasoning. For Anthropic, thinking tokens reported in "
        "`output_tokens_details` map to this count. OpenInference records them as "
        "`llm.token_count.completion_details.reasoning`.",
        f"{GENAI}/model/gen-ai/registry.yaml#L346",
    ),
    "tokens.single-report": (
        "spantruth rule: one call reports its token usage on one span. Usage on two spans of one "
        "call is counted twice by any backend that sums token attributes across spans.",
        "",
    ),
    "content.off_respected": (
        "Prompt and completion text are Opt-In: instrumentations SHOULD populate them if and only "
        "if the user configures the instrumentation to do so. spantruth grades the documented off "
        "switch, not the library's default: with the switch set to off, no prompt or completion "
        "text appears in the exported spans, span events or log records.",
        f"{REQUIREMENT_LEVELS}#L115-L117",
    ),
    "content.output_matches": (
        "Opt-In content SHOULD be populated if the user configures the instrumentation to do "
        "so, so with the library's content switch on, the completion text is recorded, and it "
        "equals the text the application read. Instrumentations MAY give users a way to filter "
        "or truncate output messages; no scenario sets such an option, so the text is compared "
        "whole. `gen_ai.output.messages` and the other conventions' output names are read.",
        f"{REQUIREMENT_LEVELS}#L115-L117",
    ),
    "metric.input_tokens": (
        "The input token metric is Recommended: it SHOULD be reported when an operation involves "
        "the usage of tokens and the count is readily available, and the recorded value SHOULD "
        "match the token count returned by the provider, cached tokens included. Read from "
        "`gen_ai.client.inference.operation.input_tokens`, `gen_ai.client.inference.usage."
        "input_tokens`, or the deprecated `gen_ai.client.token.usage` with `gen_ai.token.type` "
        "`input`. The histograms count tokens per inference operation, so one call is one "
        "recording. Graded only for a library that documents token metrics (`[metrics]` in "
        "subject.toml); a documented library that emits none is missing.",
        f"{GENAI}/model/gen-ai/token-metrics.yaml#L100-L121",
    ),
    "metric.output_tokens": (
        "The output token metric counts the output tokens of the call, reasoning tokens "
        "included, with the same rules as the input token metric. Read from "
        "`gen_ai.client.inference.operation.output_tokens`, `gen_ai.client.inference.usage."
        "output_tokens`, or the deprecated `gen_ai.client.token.usage` with `gen_ai.token.type` "
        "`output`.",
        f"{GENAI}/model/gen-ai/token-metrics.yaml#L33-L38",
    ),
}
