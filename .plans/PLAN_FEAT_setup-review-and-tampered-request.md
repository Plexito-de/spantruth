# PLAN_FEAT: setup review, and the Tampered request class (2026-12-13)

Two features, two pull requests. Both remove a way for the report to make a false claim.

## A. Setup review: a setup that breaks only at the newest release

### Why

From 2026-11-26 to 2026-12-11 the page of the latest releases said that the documented setup of
the Sentry SDK raises. Our own setup code was out of date for Sentry SDK 3.x (#133). The check
`subject.instrument` reads "the setup that the library's documentation shows runs without an
exception", so the page blamed the library, and nothing told a maintainer.

The run cannot tell our setup code from the library's. One signal is strong: the same setup works at
the pinned versions and raises at the latest release. Then the most likely cause is our code, and in
every case a person must look before the page says anything.

### Decisions

1. **A new check ID, `subject.instrument_review`, verdict `inconclusive`.** Rule text: the run
   cannot tell the library's documented setup from spantruth's own setup code, and the cell is not
   graded until a maintainer checks it. It blames nobody. A new ID, because a check ID never changes
   meaning (AGENTS.md). Rejected: a red report run. It tells us faster, but the page still blames
   the library all night, and a red run on a public repository is noise for everyone else.
2. **Every raised setup is held, at both versions.** `spantruth run --review-setup` does the swap,
   and the report workflow passes it to both runs. Rejected, after the plan review: hold only a setup
   that works at the pinned versions and raises at the latest release. A pin bump to a broken
   release, or a new subject, would still blame the library. On 2026-12-12 no cell on either page had
   a raised setup, so the stricter rule changes no published cell. The flag is opt-in, so a
   maintainer's own CI keeps `subject.instrument` as a regression.
3. **An entry in `known_issues.toml` for that subject, scenario and check `subject.instrument`
   keeps the finding.** That is the path when a maintainer confirms that the library broke its own
   documented setup and reported it upstream.
4. **An issue in our repository is the alarm.** A new job `setup-review` in `report.yml`, after the
   deploy, reads the deployed `pinned.json` and `latest.json`. It opens one issue per subject with
   held cells, edits its body when they change, and closes it when no cell is held. It skips a
   subject whose environment did not build, because its cells are unknown. It finds its own issues
   by a marker and by the author `app/github-actions`, so it needs no label. It assigns a new issue
   to the maintainer in MAINTAINERS.md, because an assignee gets a mail whatever the watch setting
   is. The job has `issues: write` and `contents: read`, and nothing else.
   Rejected: a Bluesky post or the feed. Both are public statements, and the point is to check first.
5. **Error text from the library goes into the issue only inside a code fence**, cut to 1,500
   characters. A mention inside a code block notifies nobody.
6. **Not covered:** setup code that patches a library's private code (Sentry, ddtrace, Logfire) can
   break without an exception. Then a cell turns red. The feed names the version that moved it, and
   the rule to trace every red cell to code before publication still applies. Recorded in PLAN.md,
   Risks.

### Modules

- `setupreview.py`: `mark(doc, known)` swaps the checks and returns what it swapped.
  `plan(docs, open_issues)` returns the issues to open, edit and close, with their text. Pure.
- `cli.py`: `run --review-setup`, and a subcommand `setup-review --results URL --repo OWNER/NAME
  --assignee LOGIN` that runs the plan with `gh`. `--dry-run` prints the plan.
- `rules.py`, `bugclasses.py` (unclassified), `report.py` legend, `docs/how-it-works.md`.

### Acceptance criteria

- A raised setup gets `subject.instrument_review`, and its rule names spantruth's own setup code
  beside the library's. Check: `uv run pytest tests/test_setupreview.py`.
- A known issue with check `subject.instrument` keeps the finding. Check: same test file.
- The issue plan opens, edits and closes the right issues, and never opens a second one. Check: same
  test file, with a fake list of open issues.
- The published Sentry results from before #133 produce 8 held cells and one issue plan. Check:
  `mark` on the saved `latest.json` of 2026-12-11, then `setup-review --dry-run`.
- zizmor passes on `report.yml`. Check: CI job `zizmor`.

## B. Tampered request: the provider receives something other than what the app sent

### Why

ddtrace (OpenAI) and OpenLLMetry (Anthropic) send `"messages":[]` when the app passes a generator,
because they read the generator first. Public reports: openllmetry#4537, openllmetry#4544,
otel-genai#825, logfire#2587. Today only `app.unchanged` sees it, and only where the fake provider
refuses an empty list. A library that tampers with a request the provider still accepts is not seen
at all.

### Decisions

1. **Compare what the provider received with and without the library.** The harness already runs a
   baseline without the library for every cell. The fake provider records every request body. Each
   run gets its own path prefix, `/t/<tag>`, so requests of parallel runs do not mix.
2. **Red (`broken`) only for what the model reads:** messages, system prompt, instructions, input,
   contents, tools, the model name, and the request path, which holds the model for Gemini and
   Bedrock. No library changes these on purpose, so a red cell is a bug, not a design choice.
3. **Every other difference is a note, never a verdict.** ddtrace adds
   `stream_options.include_usage` and MLflow adds an empty `generationConfig`, both on purpose. The
   check passes and its detail names the changed fields.
4. **Compare as a multiset, and only when both runs sent the same number of requests.** Concurrent
   calls arrive in any order. A different count is a note too: an extra call is the open class
   "Hidden call", which needs a ruling first.
5. **New check `request.unchanged`, new class ST11 "Tampered request".** Rule: the OpenTelemetry
   [error handling principle](https://github.com/open-telemetry/opentelemetry-specification/blob/97ef7270f436ca703ba890b6231797fd99a56160/specification/error-handling.md#L5),
   "users would prefer to lose telemetry data rather than have the library significantly change the
   behavior of the instrumented application". Rejected: folding it into ST10 "Observer effect". ST10
   is what the app receives, this is what the provider receives, and a person searches for each in
   other words.
6. **Every new red cell is traced to a line of code before the report shows it** (PLAN.md, E5). The
   full pinned and latest runs are compared with the live report before the pull request.

### Modules

- `mockserver.py`: strip and record the `/t/<tag>` prefix. `sent(tag, scenario)` returns bodies.
- `runner.py`: one tag for the baseline of a subject, one per cell. Hands both lists to the check.
- `checks.py`: `_request(base, cell, provider)` returns the check.
- `rules.py`, `bugclasses.py` (ST11, its page), the class count in the site and the docs.

### Acceptance criteria

- Two runs that send the same messages pass, and the detail names other changed fields. Check:
  `uv run pytest tests/test_checks.py -k request`.
- An empty `messages` list where the app sent one is `broken`. Check: same.
- Two concurrent calls in another order pass. Check: same.
- Requests of a parallel run never reach another run's list. Check: `tests/test_mockserver.py`.
- `control-honest` passes `request.unchanged` everywhere; the controls move only where they tamper.
  Check: `uv run pytest -m slow`.
- Every new red cell in a full pinned run is explained. Check: full run, compared with the live
  `index.json` cell by cell.

## Results

To be filled in after each pull request.

## Related Context

- [Scenario candidates and the proposed classes](../.context/CONTEXT_FEAT_scenario-candidates.md)
- [The scenario wave](PLAN_FEAT_scenario-wave.md)
