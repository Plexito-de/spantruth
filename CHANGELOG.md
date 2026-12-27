# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- LlamaIndex (`llama-index-core==0.14.26` with `llama-index-observability-otel==0.8.0`) as a
  framework subject (#78).

## [0.9.0] - 2026-12-20

### Added

- Amazon Bedrock `InvokeModel` and `InvokeModelWithResponseStream` scenarios with an Anthropic
  Messages body (`bedrock/invoke-model`, `bedrock/invoke-model-stream`,
  `bedrock/invoke-model-stream-early-exit`, `bedrock/invoke-model-cache-hit`,
  `bedrock/invoke-model-stream-cache-hit`) (#4). With them the pack has 107 scenarios.
- OpenInference JS (`openinference-js`) and OpenLLMetry JS (`openllmetry-js`) as Node subjects (#5).
- `spantruth` is on npm, so `npx spantruth doctor` runs it without a Python setup of your own. It needs
  [uv](https://docs.astral.sh/uv/) on the machine.
- `spantruth audit-usage` compares saved OpenAI and Anthropic token usage with an offline
  OTLP JSON or Collector JSON Lines export from the same run. Provider matching
  accepts the current OpenTelemetry attribute and known aliases.
- A new check, `request.unchanged`, and a new bug class, ST11 Tampered request: the provider gets
  another request with the library than without it. The check compares what the fake provider
  received in the run without the library and in the run with it. It fails only for a field that the
  model reads, such as the messages, the tools or the model name, and names other changed fields,
  such as `stream_options`, in its detail. It fails today where a library reads a generator of
  messages before the SDK sends it. An expectation file that lists failing checks can now meet
  `request.unchanged` in a cell that passed before. `spantruth run` grades it, the pytest plugin
  does not, because a test has no run without the library.
- The public report no longer says that a library's setup raises before a maintainer checked it.
  The run cannot tell the library's documented setup from spantruth's own setup code, which a new
  release can leave behind, as Sentry SDK 3.0 did. `spantruth run --review-setup` holds such a cell
  for review with the check `subject.instrument_review`, not graded. The nightly run uses it, and
  opens one issue per library, edits it, and closes it when no cell is held any more
  (`spantruth setup-review`). An entry in `known_issues.toml` with the check `subject.instrument`
  shows the finding again.
- 16 scenarios, from 86 to 102, each from a bug that somebody reported in public or that a probe of
  the released libraries found.
  - Ways into the SDK: `openai/raw-stream` and `anthropic/raw` call through `with_raw_response`,
    `anthropic/stream-context` reads `messages.stream()`, `anthropic/stream-next` takes the first event
    with `next()`, and `anthropic/messages-generator` passes the messages as a generator.
  - A timeout: `openai/async-cancelled`, `anthropic/async-cancelled` and `gemini/async-cancelled` cancel
    the call while the provider works on it. They grade the app's exception, and whether the span ends.
  - What the provider sends: `openai/stream-error-chunk` fails after HTTP 200, `openai/stream-n2` has
    two choices, `openai/responses-incomplete` hits the token limit, `openai/compat-null-usage` sends no
    usage, `anthropic/stream-usage-grows` ends with a larger input count than it starts with,
    `gemini/tool-use-prompt` adds the tokens of Google's own tools, and `bedrock/cache-hit` and
    `bedrock/stream-cache-hit` read and write the prompt cache.
- The call plan has a new key, `n`: the number of choices that the app asks for. The `entrypoint` key has
  five new values, and the truth has a new key, `cancelled`. See
  [the scenario pack](docs/scenario-pack.md).
- The checks read the token counts that Langfuse records for the OpenAI Responses API.
- The report links 16 more public reports to the findings that they explain, some of them on older
  scenarios.
- The nightly run posts each new entry of the
  [changes feed](https://plexito-de.github.io/spantruth/feed.xml) to the project's Bluesky account,
  [@spantruth.bsky.social](https://bsky.app/profile/spantruth.bsky.social). It posts at most 3 entries
  a run, oldest first, and never an entry it posted before.

### Changed

- The Claude Code plugin's text is free of the words that the Claude plugin directory refuses: no
  install steps, file names or variables. The skill names its pinned command on one line, and no
  web address. The privacy facts are prose in the plugin README, and each path and variable is in
  the new [privacy page](docs/privacy.md). The text now says that `doctor` runs the checked
  libraries but not the project's code, that the first run downloads packages, and that the
  wrapper check gets the project's dependencies from PyPI, not from the project's index settings.
- When an instrumentation makes a good call raise in the app, the cell is graded on that alone
  (`app.unchanged`). Its span is right to say that the call failed, so no status, value or metric check
  runs.
- The `input_tokens` rule names Gemini's tool-use prompt tokens and Bedrock's cache tokens.
- An OpenInference span with one finish reason, for a call with several choices, is not graded on it:
  its convention holds one.
- The pytest plugin refuses the cancelled calls, as it does the content scenarios. Use `spantruth run`.

### Fixed

- `spantruth doctor` and `spantruth mcp` no longer say the first run "takes about a minute". A first
  run with one library took 6 minutes on a 64 GB workstation. They now say it can take several
  minutes.
- `span.recorded` said that no span arrived when a library sets its attributes only after the
  answer. On a call that got no answer, the checks now also count a span that is named after the
  model. The three `*/rate-limited` cells of OpenLIT now show what its span lacks, which is
  `error.type`.
- The fixes page and each library's page list an upstream thread one time, also when several
  checks link to it.
- The content scenarios of the Sentry SDK had no verdict on 3.x, which removed `send_default_pii`. The
  adapter now sets its successor, `data_collection`, so 8 more cells of the latest releases are graded.
- A finding whose reported value is an empty list now says "reported an empty list". It said
  "reported" and then nothing, on the report and in `spantruth doctor`.
- A `request.unchanged` finding names the changed field in words, and a list of messages keeps its
  brackets, so the example no longer reads as a record compared with a list. The Logfire and
  OpenLLMetry cells link to their upstream threads, and the ST11 page lists the Logfire fix.
- On a phone, the report and two library pages no longer scroll sideways: a long word in a library's
  note now wraps.

## [0.8.1] - 2026-12-08

### Fixed

- `spantruth issue` kept private things in the body: the token in the query of a package URL, the
  name of a private repository or of a company's own server, and the home directory.
  - It now names the source of a package only when that source is a commit of the public
    repository of a built-in subject, and it writes the address again from its own table, as
    `git+https://github.com/<owner>/<repository>@<commit>`. Every other source is left out: a fork,
    another host, a link with a query, a local checkout, a build with a local version label. The
    package is then named with no source.
  - It refuses a finding of a directory subject. That subject is the user's own code, with no
    upstream tracker, and its title and packages can name the user's project.
  - It writes the home directory in a value from the library as `~`, and it leaves out the
    directories in front of `site-packages` and `node_modules`, so a traceback shows no user name
    and no place of a cache.

## [0.8.0] - 2026-12-08

### Added

- `spantruth issue` writes the upstream issue for a finding. With no argument, it lists the
  findings of the last `doctor` run, each with an anchor. With an anchor, it prints a Markdown body
  with the expected and the reported value, the rule, what the fake provider sent, the versions,
  and a command that reproduces the finding. The title and the tracker go to stderr. It posts
  nothing, and it leaves out local paths and the credentials of a git URL. `--results` reads
  another results document, such as one from `spantruth run`.
- `doctor` names `spantruth issue` when it finds something.
- The results document of `doctor` has the key `command`. When an Anthropic scenario ran, each
  subject has `env` with the value of `ANTHROPIC_OPEN_TELEMETRY` that it ran with, which `doctor`
  sets as the application has it. Both are new optional keys in the schema.
- The skill directory is a plugin of its own, with `.claude-plugin/plugin.json`, an icon and a
  README, so the Claude plugin directory can list it. `docs/assets/plugin-icon.py` draws the icon.

## [0.7.2] - 2026-12-08

### Added

- `spantruth mcp` is listed in the [MCP Registry](https://registry.modelcontextprotocol.io/) as
  `io.github.Plexito-de/spantruth`, so an MCP client can find the server and start it with
  `uvx spantruth mcp`. `server.json` describes it, and the Release workflow publishes it after
  each upload to PyPI.

## [0.7.1] - 2026-12-04

### Fixed

- The container image builds again. The wheel includes the Node driver since 0.7.0, and the
  Dockerfile did not copy those files, so the 0.7.0 image was not published. A test now keeps
  the Dockerfile and `.dockerignore` in step with the files the wheel includes.

## [0.7.0] - 2026-12-04

### Added

- A subject can run on Node.js with `driver = "node"`: npm builds its environment from its lock file, and the Node driver runs its `instrument.mjs` and `app.mjs`.
- A `vercel-ai` subject grades the OpenTelemetry integration of the Vercel AI SDK 7 on OpenAI chat and Anthropic calls.
- An npm package `spantruth`, kept in [`npm/`](npm/) and not yet published, runs the CLI through `uvx`: `npx spantruth doctor`.
- Amazon Bedrock Converse as a provider: boto3 `converse` and `converse_stream` (AWS event stream), with plain, stream, early-exit, dropped-stream and throttling scenarios, run by OpenLLMetry, OpenInference, OpenTelemetry GenAI, MLflow, OpenLIT and ddtrace (#4).
- One page per library: `libraries/<subject>.html` shows the library's findings at the pinned versions and at the latest releases, the bug classes it shows, the upstream fixes with credit, and its badge. The sitemap lists every page, and the report links them. `spantruth report --libraries DIR --latest-results FILE` writes them. The page of a library on Node.js gives the `spantruth run` command, because `doctor` reads Python projects only.
- Badge kit: each library's section on `latest.html` and its library page show the live spantruth badge and the Markdown to paste into a README.
- `spantruth doctor --fix` shows the change for each finding. For an upgrade that a fixed upstream issue proves, it shows a diff of the version in `pyproject.toml` or `requirements*.txt` (never a lock file) and the lock command. For a setting such as `ANTHROPIC_OPEN_TELEMETRY=false`, it shows the line to set. `--write` applies the version edits, and `--json` adds a `fixes` list.
- `spans.html` checks a pasted OTLP JSON or ConsoleSpanExporter dump in the browser for double spans, cache tokens above the input count, missing finish reasons, error status without `error.type` and the reverse, and spans with no end time, each with its rule and bug class. The dump is never sent anywhere.
- Action input `only-on-dependency-change`: with `command: doctor`, the step skips doctor and succeeds when the pull request changes no dependency file. A missing base commit fails the step and asks for `fetch-depth: 0`. `spantruth doctor --changed-since REF` answers the same question locally (exit 0 changed, 1 unchanged).
- A pre-commit hook, `spantruth-doctor`, runs `spantruth doctor --fast` when a commit changes a lock file, `pyproject.toml` or a `requirements*.txt` file. See [docs/editors.md](docs/editors.md).
- `spantruth mcp` is an MCP server on stdio for coding agents, with the tools `doctor` (answers from the version table, with no environment build and no network) and `bug_classes`. See [docs/editors.md](docs/editors.md).
- `doctor` ends its text output with a one-line ask to star the repository, and the site footers link to it. `--json` is unchanged.
- The sitemap lists `check.html` and `receipts.html`.
- Node.js driver foundations for running scenarios against JavaScript instrumentation libraries (#5).
- Scenario call-plan serialization protocol (`Scenario.call_plan()` and `all_call_plans()`).
- Support for chunked transfer-encoding requests in `spantruth.receiver`.
- A choose page (`choose.html`) beside the fixes page. Tick the providers you call and the bug
  classes you cannot accept, and every library with such a finding at the pinned versions folds
  to a greyed name. CSS does the filtering, with no script. The list is alphabetical and shows
  no count per library, because the project publishes no ranking.
- `doctor` credits people: each upstream line names who reported the bug and who fixed it, and
  `--json` gives `reported_by`, `fixed_by` and `fix_url` for each upstream issue. The report's
  findings name them too.
- GOVERNANCE.md lists the four forms that answer "which library?" without a ranking.

### Changed

- `doctor` orders classes with the same cost figure, and classes with no figure, by the number of
  scenarios that show them, most first. Before, they kept class order.
- The version table keeps its entries when only the version string, `mcp` or `doctor_base` changes.
  None of them changes a verdict, so a release no longer runs every library again.

### Fixed

- `--latest` unpinned a provider SDK that a subject pins itself because its library cannot run
  newer versions. The nightly run of the latest releases then installed google-genai 3.x for
  the OpenTelemetry GenAI instrumentation and Logfire, whose google-genai instrumentor declares
  `< 3`, and every Gemini cell lost its span. The latest run now keeps that pin, as the pinned
  run does.
- `request_model` was `missing` on an OpenInference span that names the model only in
  `llm.model_name`, also when that name holds the model the app asked for. OpenInference sets
  `llm.request.model_name` only when the provider serves another model, so `llm.model_name` with
  the requested model now passes. With another model in it, the check stays `missing`. This moves
  the OpenInference Gemini cells, where the provider serves the model asked for.

## [0.6.0] - 2026-11-26

### Added

- Google Gemini through `google-genai`. The fake provider serves `generateContent` and
  `streamGenerateContent?alt=sse`, with a running usage on every stream chunk, as the live API
  sends it. Thirteen scenarios cover thinking tokens, a context cache hit, 429
  `RESOURCE_EXHAUSTED`, dropped and abandoned streams, and async calls. The output count includes
  `thoughtsTokenCount`, as the conventions require. The OpenTelemetry GenAI instrumentation, Logfire,
  OpenInference, OpenLLMetry, OpenLIT, Sentry, MLflow and ddtrace have Gemini cells.
- Azure OpenAI through `AzureOpenAI`: the deployment path with an `api-version`, Azure's content
  filter fields and its empty first stream chunk. Four scenarios: `azure/basic`, `azure/stream` and
  their async forms.
- Framework subjects. A subject can bring an `app.py` that makes each call through the framework,
  and it lists the scenarios it supports. New subjects: LiteLLM, Pydantic AI, the OpenAI Agents SDK,
  and LangChain with OpenInference and with OpenLLMetry.
- Seven `openai/compat-*` scenarios for the usage shapes of OpenAI-compatible servers (vLLM,
  Ollama, LiteLLM, DeepSeek, Groq). A cache or reasoning count is `wrong` ("invented") only when the
  usage has no field for it.
- Agent loops and concurrent calls. `openai/agent-loop` and `anthropic/agent-loop` make three calls
  in one trace, and the `*/async-concurrent-streams` scenarios read two streams side by side. Each
  call is graded on its own span, placed by its request model, and a value that belongs to another
  call is named.
- Content capture checks, graded against each library's own documented switch for prompt and
  completion text. `content.off_respected` fails when text appears with the switch off.
  `content.output_matches` fails when the recorded completion differs from what the app read. A
  subject declares its switch in a `[content]` table.
- Token usage metrics, graded per call for the libraries that document them
  (`metric.input_tokens`, `metric.output_tokens`). A subject declares its metrics documentation in a
  `[metrics]` table, and its `instrument()` can take a `meter_provider`.
- `doctor` names each LLM library in a project that no subject covers yet, with the issue where you
  can ask for it. It prints the fix first for a finding that the library has fixed: the upgrade
  command for the project's tool, or the requirement to set in the file it read.
- `doctor --base REF` compares the project with its dependency files at a git ref, and fails only on
  a finding that the change adds. The action runs it with `command: doctor`, for an application
  repository, and keeps one comment on each pull request.
- `doctor --fast` answers from the version table that ships with the release, and runs locally only
  what the table does not cover. `spantruth history` runs the last releases of each library every
  night and records which release fixed a check.
- A lock-file checker in the browser (`check.html`): paste a lock file, and the page shows what the
  nightly table says for those versions. Nothing leaves the browser.
- The report keeps a dated copy every night, so a link in an upstream issue still resolves after
  the fix lands. New pages: the fixes upstream with their credits, one page per bug class titled by
  its symptom, and how we know that a check is right. Each class page has a preview card.
- A pytest plugin: `spantruth.run("openai/stream").assert_pass()` grades the spans of your own
  wrapper in your own test suite. Install `spantruth[pytest]`.
- `spantruth export` writes every scenario as language-neutral JSON, for a driver in another
  language. `spantruth new subject <name>` writes a subject from a template. `spantruth run
  --quick` and the action input `quick` run one scenario per bug class and provider.
- A JSON Schema for the results document (`schema/results.schema.json`).
- Remedies: what an OpenTelemetry Collector can and cannot fix for each bug class, with recipes
  that are tested in otelcol-contrib (`docs/remedies/`).
- Receipts: six bug classes as the wrong numbers they produce in self-hosted Phoenix, MLflow and
  Jaeger, with screenshots and the commands that repeat them.
- A weekly mutation test of the checks (`scripts/mutate.py`). Its first run found six untested
  lines, and each now has a test.
- The repository is a Claude Code plugin marketplace: `/plugin marketplace add Plexito-de/spantruth`.
  A container image per release: `ghcr.io/plexito-de/spantruth:<version>`.
- Pydantic Logfire is a subject (`logfire==5.4.0`), instrumenting the OpenAI and Anthropic SDKs
  with no Logfire account.

### Changed

- The README is a short landing page, with one guide per reader and a recording of
  `uvx spantruth doctor`.
- `doctor` lists the bug classes of a library largest cost error first.
- The action's `subject` input is required only for `command: run`.
- `known_issues.toml` entries carry the dates, the release that fixes them, and who reported and
  fixed them.

### Fixed

- The `sentry` subject runs with Sentry SDK 3.x, so the nightly run of the latest releases grades
  Sentry again. The pin stays at 2.74.0.
- `doctor` gives one clear line, not a traceback, when `uv` is missing, and names the subprojects
  of a monorepo root. Every path and package name it prints is on one line, with no control
  characters.
- `doctor` read no pin from a `requirements.txt` compiled with `--generate-hashes`, and graded
  spantruth's own versions instead (#60).
- `doctor` said "Tracked at" for a finding that the library has already fixed. It now prints the
  fix note with the link for a `fixed-upstream` finding, and `--json` puts each link's `status` and
  `note` in `upstream_issues`, next to `upstream` (#56).

## [0.5.0] - 2026-11-15

### Added

- `openai/stream-tool-call` and `anthropic/stream-tool-call` scenarios for parallel tool calls in a
  stream: streamed deltas and `input_json_delta` chunks with finish reasons `tool_calls` and `tool_use`.
- A write-up of the double span on the site: one Claude call shows twice its cost when the
  Anthropic SDK's own tracing and an instrumentation library both report usage.
- Langfuse Python SDK (`langfuse.openai`) as a subject, reading its native `langfuse.observation.*`
  attributes.
- `openai/stream-helper` and `openai/async-stream-helper` scenarios for a stream consumed via
  `with_streaming_response.create`.
- `anthropic/cache-1h` and `anthropic/stream-cache-1h` scenarios for a prompt-cache write with a
  1-hour part and a 5-minute part. The response carries the `cache_creation` breakdown, so a
  library that adds the breakdown to the total, or reports one part alone, shows a wrong count.
  The report names that arithmetic.
- `openai/cache-write` and `openai/stream-cache-write` scenarios for a prompt-cache write on
  GPT-5.6, which OpenAI bills at its own rate and reports as `prompt_tokens_details.cache_write_tokens`.
  The cost figure prices it, with a `gpt-5.6-luna` row in `prices.toml`.

### Changed

- The cost figure prices a 1-hour cache write at its own rate (`cache_write_long` in `prices.toml`,
  $4.00 per million tokens for Claude Sonnet 5.5). It used the 5-minute rate for every cache
  write. No scenario sent a 1-hour write before, so no published figure changes.
- The test suite fails on a fixture whose `usage` has a field the cost figure does not price: a
  batch, priority or fast tier, US-only inference, an Anthropic web search or code execution,
  audio tokens, or an OpenAI cache write. The scenario that adds one decides its price first.
- The test suite fails on a built fixture with a field that the provider's SDK types do not
  declare. The SDK types accept an unknown field, so such a fixture parsed before.
- Prices checked against both pricing pages on 2026-11-15.

## [0.4.2] - 2026-11-06

### Fixed

- `doctor` left the Anthropic SDK's own tracing off when a project got `anthropic` through a
  dependency and did not name it, so it missed the double span and could report no problem.

## [0.4.1] - 2026-11-06

### Added

- `openai/stream-reasoning` scenario for a streamed chat completion whose last chunk carries
  reasoning tokens.

### Fixed

- `spantruth doctor` no longer fails with exit code 3 on a project that pins `opentelemetry-sdk` but
  not the OTLP HTTP exporter, or that uses the gRPC exporter. The harness's exporter now follows the
  project's SDK version.
- A selection with no scenario for one of the subjects, such as OpenAI scenarios with an Anthropic-only
  subject, no longer ends in exit code 3.

### Changed

- The output of `spantruth doctor` says that it cannot see settings in the application's code or its
  backend.

## [0.4.0] - 2026-11-06

### Added

- `anthropic/thinking` and `anthropic/stream-thinking` scenarios for Anthropic extended thinking:
  a response with thinking content blocks, non-streamed and streamed.
- Ten named bug classes, `ST01` Ghost span to `ST10` Observer effect, on a new page
  (`spantruth report --bugs FILE`, published as `bugs.html`). Each finding names its class. A class is
  a reading of a check, so results documents of any age get classes, and a class ID never changes
  meaning.
- A finding shows what it does to a cost figure, at list price, for the token mix of its scenario.
  `prices.toml` holds the prices, with their sources and their date.
- `spantruth doctor` reads a project's lock file, runs the instrumentation libraries it recognizes at those
  versions, and says what they get wrong, by bug class. It leaves the Anthropic SDK's own tracing on, as an
  application does. `--json` prints a result for a script or a coding agent.
- `comment: "true"` on the GitHub Action keeps one comment on each pull request with the checks that
  changed. `spantruth run --comment FILE` writes the text.
- `spantruth watch` compares a run with the last one. The nightly run publishes a history, a
  [page](https://plexito-de.github.io/spantruth/changes.html) and an
  [Atom feed](https://plexito-de.github.io/spantruth/feed.xml) of new releases that change a result.
- [A guide](docs/test-your-wrapper.md) and an example for testing an in-house LLM wrapper.
- An agent skill, `skills/spantruth`, and `llms.txt` on the report site.
- Three subjects: the Sentry SDK and Datadog ddtrace through a local adapter that copies their span data
  unchanged, and MLflow Tracing through its own GenAI export. The suite also reads the names that Sentry
  and ddtrace use for cache and reasoning counts.
- `otel-official-sdk-on`, the OpenTelemetry GenAI instrumentation with the Anthropic SDK's own tracing
  left on. The library passes every scenario alone, so this subject shows what the SDK's tracing does:
  14 of its 19 cells report usage on two spans.
- OpenLIT is a subject (`openlit==1.45.0`), instrumenting the OpenAI and Anthropic SDKs.
- `openai/retry-429` and `anthropic/retry-429` scenarios where the SDK's own retry runs:
  HTTP 429 with `retry-after`, then a successful response. Per-scenario state in the mock
  server ensures cells stay independent.
- The `status.unset` check: a span that set status Error on an operation that ended without an
  error is `wrong`, and `control-faulty` plants it on the retried cells.

### Changed

- `--with` with a version no longer rebuilds the environment on each run. A git ref or a checkout still
  does.
- spantruth is on PyPI, so the README quick start is `uvx spantruth`.
- CI tests Python 3.13 and 3.14 as well as 3.11 and 3.12. Subject environments stay on 3.12.

## [0.3.0] - 2026-11-03

### Added

- A recorded response can be replayed as a scenario, from a fixture in kartsan03/wiretruth's
  `wiretruth.fixture/v1` format. The first is `openai/responses-stream-missing-finish-abort`, the
  first OpenAI Responses API scenario: eight recorded events, then the connection drops.
- The reference instrumentation covers the Responses API, so both controls grade it.
- spantruth runs without a clone. The wheel carries the subjects and the known issues, so
  `uvx --from git+https://github.com/Plexito-de/spantruth spantruth run` works in any directory.
- `spantruth list` names the directory that the subjects come from.
- `anthropic-sdk`, a subject for the Anthropic SDK's built-in tracing, which is on by default since
  anthropic 1.14.0. Its spans get the tokens, the cache counts and the errors right, and record the
  stop reason as `anthropic.message.stop_reason` instead of `gen_ai.response.finish_reasons`.
- `subjects/_base.toml` can set environment variables for every subject (`[env]`). A subject
  package replaces the base package of the same name, for a library that cannot run the base SDK
  versions.
- `--subject ./path` runs a subject from any directory, such as the repository of the library it
  tests. The subject takes the name of its directory.
- `--with ./path` installs a local checkout in place of a released package. The package name comes
  from the checkout's `pyproject.toml`.
- A subject that cannot load, an unknown scenario, or two subjects with one name is one error line
  and exit code 2, not a traceback.
- `--expect FILE` compares the failing checks of one subject with a file of known failures, in the
  format of `subjects/control-faulty/expected.toml`, and exits 1 on any difference. `--write-expect
  FILE` records them. The controls test compares with the same code.
- `--summary FILE` appends the Markdown report and the differences to a file, such as
  `$GITHUB_STEP_SUMMARY`.
- Every finding on the HTML report has its own link, shows its expected and reported values in its
  summary line, the command that reproduces it, and the spans the library exported. A matrix cell
  links to its finding.
- A results document carries `"schema": 1`.
- A GitHub Action, `Plexito-de/spantruth@<tag>`. One step runs a subject, writes the job summary,
  uploads the results and the HTML report, and fails with the exit code of the run. It installs
  spantruth from its own ref. CI runs it on both controls and checks that a run against an empty
  expectation file fails with exit code 1.

### Changed

- Subjects run openai 3.42.1 and anthropic 2.4.0 (were 3.28.0 and 1.13.0) and opentelemetry-sdk
  1.45.2. OpenInference moves to openai 0.1.69 and anthropic 3.3.0, which fix both of its early-exit
  findings, and the OpenTelemetry GenAI instrumentation to 1.3b0. `--latest` also unpins openai and
  anthropic, so the nightly run of the latest releases runs the SDKs that people install today.
- The Anthropic SDK's own spans are off for the library subjects (`ANTHROPIC_OPEN_TELEMETRY=false`),
  so each library is graded on its own spans. With them on, every library reports each Anthropic
  call on two spans.
- The test environment checks the fixtures with the SDK versions that the subjects run.
- `spantruth run` exits 3 when it could not build an environment, run a baseline, or get an
  observation from a cell. It used to exit 0. The nightly report still publishes on 3.
- When a subject's setup raises, its cells fail the new check `subject.instrument`, with the verdict
  `inconclusive`, so an expectation file can compare it.
- A scenario selection brings the scenarios its verdicts depend on: an early exit runs with its
  full stream.
- Finish reasons recorded as a JSON string instead of a string array are still `wrong`, and the
  finding now says so in words.
- The findings on the HTML report leave out the controls, whose cells CI checks on every change.
- A value from a library cannot break a Markdown table cell any more: pipes and newlines are
  escaped.
- A run writes nothing into the working directory by default. Environments go to
  `~/.cache/spantruth/venvs` and results to `~/.cache/spantruth/results/latest.json`, or under
  `$XDG_CACHE_HOME/spantruth`.
- A subject environment no longer holds an editable install of spantruth. The driver of the running
  spantruth reaches it through `PYTHONPATH`, and it runs with `python -P` in a scratch directory, so
  nothing in the caller's directory can shadow a module.
- uv builds subject environments with `--no-config`, so the caller's `uv.toml` or `[tool.uv]` cannot
  change them. A failed build is retried once.
- The version has one source, `src/spantruth/__init__.py`, and the release job checks that the tag
  matches it.

### Fixed

- An unexpected error in `spantruth run` exits 3, not 1, so it never reads as a regression in CI.
- `--expect` and `--write-expect` refuse a selection with no scenario for the subject, instead of
  passing on zero cells. On an incomplete run, the comparison is skipped and says so, and
  `--write-expect` writes nothing.
- A checkout with a broken `pyproject.toml` is a usage error (exit 2).
- The action reports exit code 3 when it cannot install spantruth.
- The reproduce command on the report names a directory subject by its path, quoted.
- Known issues annotate only the built-in subjects, not a directory subject with the same name.

- The fake provider now drops the connection when `drop_after` equals the number of events, where
  it used to end the stream cleanly.

### Security

- The report links only http and https addresses, so a `javascript:` homepage or rule address is
  text. A subject's homepage must be an http or https address.
- Values from a library reach the Markdown report as code spans, and errors as fenced blocks, so
  they cannot carry links or images into a GitHub job summary.
- Only a built-in subject can be a control, so a directory subject cannot hide its findings.
- The release workflow uses `pypa/gh-action-pypi-publish` v1.14.3, which fixes
  [GHSA-5xjx-3w67-w9x9](https://github.com/advisories/GHSA-5xjx-3w67-w9x9).

## [0.2.0] - 2026-10-12

### Changed

- Renamed from wiretruth to spantruth: the package, the command, the module and the repository.
  [kartsan03/wiretruth](https://github.com/kartsan03/wiretruth) is a separate project that checks
  what provider SDKs return to the caller. The cache directory is now `.spantruth/`.
- Each tag now also publishes a wheel to PyPI as `spantruth`. A run still needs a clone, and
  `spantruth list` and `spantruth run` say so when the subjects are missing.

### Added

- `spantruth run --with SPEC` replaces one package of a subject with any pip requirement, such as
  the head of a pull request, and records the commit it resolved to.
- `spantruth report --badges DIR` writes a shields.io endpoint document per library. The nightly
  run publishes them under `badges/` on the report site.

## [0.1.0] - 2026-10-10

### Added

- 31 scenarios for the OpenAI Chat Completions and Anthropic Messages APIs, sync and async: plain
  calls, streams, prompt-cache hits, tool calls, reasoning tokens, HTTP 429, a stream the app
  leaves early (by `close()` and by a `with` block), a dropped connection, and Anthropic's
  mid-stream `error` event.
- A fake provider endpoint and an OTLP/HTTP receiver, both local, both offline.
- Value checks against the wire, convention-neutral across OpenTelemetry GenAI, OpenInference and
  older OpenLLMetry names. Each check cites the rule it applies.
- An in-process probe that finds spans that never end.
- Two controls: a reference instrumentation that passes every check, and the same code with four
  planted faults that fails exactly the checks it targets.
- Subjects: the OpenTelemetry GenAI instrumentation, OpenLLMetry and OpenInference.
- A Markdown and a static HTML report.

[Unreleased]: https://github.com/Plexito-de/spantruth/compare/v0.9.0...HEAD
[0.9.0]: https://github.com/Plexito-de/spantruth/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/Plexito-de/spantruth/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/Plexito-de/spantruth/compare/v0.7.2...v0.8.0
[0.7.2]: https://github.com/Plexito-de/spantruth/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/Plexito-de/spantruth/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/Plexito-de/spantruth/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/Plexito-de/spantruth/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/Plexito-de/spantruth/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/Plexito-de/spantruth/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/Plexito-de/spantruth/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/Plexito-de/spantruth/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/Plexito-de/spantruth/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Plexito-de/spantruth/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Plexito-de/spantruth/releases/tag/v0.1.0
