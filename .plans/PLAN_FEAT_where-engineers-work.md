# PLAN_FEAT: meet engineers where they already work (2026-12-03)

Status: approved by Christopher on 2026-12-03, items 1 to 10. Item 8 waits for a maintainer answer on
openinference#4494. Parent plan: [PLAN.md](../PLAN.md).

## Why

Today a finding reaches an engineer only if they open the report or run `doctor` by hand. Each item
below puts the result where the engineer already is: a library's README, a search result for the
library's name, the pre-commit run, the coding agent, the dependency-bump pull request, the browser
with their own span dump, and the JavaScript ecosystem.

## Decisions

**The semantic-conventions pin stays at `6fd0d76`.** Badges go to library maintainers now. Moving the
pin past semconv-genai #678 (`interrupted` on a caller-closed stream) would turn two badges orange for a
rule the libraries have not had time to adopt. The nightly run against the latest releases shows when
they adopt it; the pin moves then. Rejected: move the pin first, which grades libraries against a rule
published days ago.

**The MCP server has no new dependency.** It is a stdio JSON-RPC loop with three methods
(`initialize`, `tools/list`, `tools/call`). Rejected: the `mcp` SDK, a framework and its dependency
tree for three methods, in a tool that promises no network after install.

**`doctor --fix` shows a diff and writes nothing without `--write`.** A fix touches the user's files.
Rejected: write by default, which is surprising in CI.

**The span checker runs in the browser and sends nothing**, like `check.html`. It checks only what a
span dump shows without the wire: two spans with usage for one call, cache tokens above input tokens,
a missing finish reason, status OK with an error attribute, a span that never ended. Rejected: an
upload endpoint, which is a hosted service and collects data.

**`npx spantruth` is a thin package that runs the Python CLI through `uvx`.** Rejected: a port of
`doctor` to JavaScript, a second implementation of every check. The package is staged in the
repository; publishing it needs an npm account, which is Christopher's step.

**A JavaScript subject is a subject with `driver = "node"`.** The runner already speaks the driver
protocol ([driver-protocol.md](../docs/driver-protocol.md)), and the Node driver is in
[`drivers/node/`](../drivers/node/). Rejected: a separate runner for JavaScript.

## Work, by stream

Each stream works in its own worktree and branch and owns the files in its row. `README.md`,
`CHANGELOG.md`, `PLAN.md` and this file belong to the lead. `cli.py` and `pyproject.toml` are shared:
each stream adds one small additive hunk, and the lead resolves conflicts at merge.

| Stream | Items | Owns |
| --- | --- | --- |
| A site | 1 badge kit, 2 one page per library | `site.py`, `report.py`, `tests/test_site.py`, `tests/test_report.py`, `.github/workflows/report.yml` |
| B devtools | 3 pre-commit hook, 4 MCP server | `.pre-commit-hooks.yaml`, new `mcp.py`, new `docs/editors.md`, new tests |
| C action | 5 comment on dependency bumps | `action.yml`, `tests/test_action.py`, `docs/for-app-engineers.md` |
| D fix | 6 `doctor --fix` | `doctor.py`, `bugclasses.py`, `tests/test_doctor.py`, `docs/remedies/` |
| E spans | 7 browser span checker | new `docs/site/spans.*`, new tests |
| F node | 9 JavaScript subjects, Vercel AI SDK, `npx spantruth` | `drivers/node/`, new `subjects/vercel-ai/`, `subjects.py`, `runner.py`, new `npm/`, `tests/test_node_driver.py` |
| G bedrock | 10 AWS Bedrock Converse | new `wire_bedrock.py`, `mockserver.py`, `calls.py`, `scenarios.py`, `reference.py`, subject `providers` lines, `subjects/control-*/` |

### Acceptance, per item

1. **Badge kit.** Each library's section on `latest.html` and its library page shows the badge and a
   copy-ready Markdown snippet. Test: the snippet names the endpoint URL of that subject and is escaped.
2. **One page per library.** `libraries/<subject>.html` for every non-control subject: title "Does
   <title> report the right token counts?", the findings at pinned and latest versions, the bug classes
   it shows, the fixes credited, and the badge. Listed in the sitemap, linked from the report. Test:
   one page per subject, sitemap lists each, every value escaped.
3. **pre-commit hook.** `.pre-commit-hooks.yaml` with hook `spantruth-doctor` running
   `spantruth doctor --fast` on lock-file changes. Test: the file parses, `files` matches `uv.lock`,
   `poetry.lock`, `requirements.txt`, and does not match `README.md`.
4. **MCP server.** `spantruth mcp` serves tools `doctor` (a directory, returns the `--json` document)
   and `bug_classes`. Test: a scripted stdio session gets `initialize`, lists both tools, calls
   `bug_classes`, and a malformed request gets a JSON-RPC error, not a crash.
5. **Dependency bumps.** Action input `only-on-dependency-change`: with `command: doctor`, the step
   skips (success, one log line) when the pull request changes no dependency file. The example workflow
   in `docs/for-app-engineers.md` runs it on Dependabot and Renovate pull requests. Test: the skip
   logic, in `tests/test_action.py`.
6. **`doctor --fix`.** For each finding whose bug class has a machine-readable remedy (an environment
   variable, or an upgrade the version table proves), print a unified diff of the change; `--write`
   applies it. Test: the diff for an upgrade remedy against a fixture `pyproject.toml`; `--write`
   changes the file; no remedy, no diff.
7. **Span checker.** `spans.html` reads a pasted OTLP JSON or console-exporter dump and lists each
   finding with its bug class link. Test: node tests of each check on a fixture dump; no network call
   beyond the page.
8. **Adopters.** Waits for openinference#4494.
9. **JavaScript.** The runner starts a subject with `driver = "node"` through the Node driver. A
   `vercel-ai` subject runs the OpenAI and Anthropic scenarios. `npm/` holds a `spantruth` package whose
   bin runs `uvx spantruth`. Test: the subject loads; with node and `node_modules` present, one
   scenario runs end to end (skipped otherwise, as today).
10. **Bedrock.** Provider `bedrock`: Converse and ConverseStream wire format in the mock (AWS
    event-stream framing for the stream), scenarios for a plain call, a stream, a stream the app
    leaves early, a dropped stream and a throttling error, graded by the reference instrumentation.
    Subjects that document Bedrock support list it. Test: fixtures parse with the `botocore` shapes,
    both controls stay as expected, and any new `control-faulty` line is a planted fault that fires as
    designed.

## Rules every stream keeps

From [AGENTS.md](../AGENTS.md): run `uv run pytest -m "not slow"` and `uv run ty check` after every
change, and `uv run pytest -m slow` before handing back. Never edit `subjects/control-faulty/expected.toml`
to make a test pass. Never change a fixture value to make a library pass. A new check needs a rule in
`rules.py` with a permalink. Every string from a results document is escaped. The harness stays
offline. A scenario ID or check ID never changes meaning.

## Amendments after the plan review (2026-12-03)

A separate reviewer found eleven gaps. Each is decided here, and a builder follows this section where it
differs from the rows above.

- **`drivers/node/scenarios.json`** is generated from `scenarios.py`. Stream G regenerates it with the
  existing generator after adding Bedrock scenarios; no stream edits it by hand, and the lead
  regenerates it once more after the merges. The Node driver skips the `bedrock` provider.
- **The sitemap entry for `spans.html`** belongs to stream A, which owns `site.py` and its test.
- **Stream G plants no new fault.** The existing planted faults fire on the Bedrock cells, as new lines
  in `subjects/control-faulty/expected.toml`. Each new line is a fault firing as designed.
- **`subjects/_base.toml`** belongs to stream G. Bedrock adds `boto3` to every subject environment, and
  `[env]` gains dummy AWS credentials, a region and `AWS_EC2_METADATA_DISABLED=true`, so no credential
  lookup reaches the network.
- **Throttling** is one attempt: `calls.py` builds the Bedrock client with
  `Config(retries={"max_attempts": 1})`, so a planned throttling error is an error, not a retry.
- **A Node subject** declares `driver = "node"` in `subject.toml` and ships `package.json` and
  `package-lock.json` instead of `instrument.py`. Its environment is `npm ci` into the cache, keyed by
  the lock hash. `--latest` installs each `track` package at `@latest`. `--with` is refused for a Node
  subject with a clear message. The versions come from the installed `package.json` files. The runner
  sets `NODE_USE_ENV_PROXY=1`, so Node's fetch honors the dead proxy.
- **A framework on Node** brings `app.mjs`, the counterpart of `app.py`, and lists its scenarios. The
  Vercel AI SDK subject uses `@ai-sdk/openai` in chat mode and `@ai-sdk/anthropic`, with
  `experimental_telemetry` on. Its outbound calls are reviewed before merge.
- **Every span-checker finding cites an existing rule ID** in `rules.py` (`tokens.single-report`,
  `span.ended`, `finish_reasons`, `error.status`, `input_tokens` and their kin). A check with no rule is
  not shipped. Stream E may add a rule with a permalink if one is missing.
- **`doctor --fix`:** a remedy gains a structured form in `bugclasses.py`. An environment-variable
  remedy prints the setting as a snippet, with no diff. An upgrade edits only the version constraint
  in `pyproject.toml` or `requirements*.txt`, never a lock file, and only to a version that
  `known_issues.toml` names in `fixed_in`.
- **The pre-commit hook** sets `pass_filenames: false` and runs `doctor --fast`.
- **The MCP `doctor` tool** runs `doctor --fast` only, so it never builds an environment or reaches the
  network.
- **Dependency bumps:** the action decides "changed a dependency file" with the same file list that
  `doctor_base.py` uses, through a small CLI entry, and the example workflow checks out with enough
  history to diff against the base commit.
