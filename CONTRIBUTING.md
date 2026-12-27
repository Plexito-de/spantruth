# Contributing to spantruth

Thank you for your interest. spantruth gets better with every library, provider and failure mode
that somebody adds, and with every maintainer who tells us where a check is unfair.

## Ways to help

New here? Start with an issue labeled
[`good first issue`](https://github.com/Plexito-de/spantruth/labels/good%20first%20issue). Each one
adds one library or one provider, and the issue says what to do. Larger items have the
[`help wanted`](https://github.com/Plexito-de/spantruth/labels/help%20wanted) label.

- **Add a subject.** Instructor, AgentOps, Haystack, DSPy, CrewAI and LlamaIndex are not covered
  yet. [Add a subject](#add-a-subject) and [Add a framework](#add-a-framework) show the steps.
- **Add a provider.** Mistral, Cohere and Groq come next.
- **Add a scenario.** A bug shape with a public instance in a library's tracker. The
  [scenario candidates](.context/CONTEXT_FEAT_scenario-candidates.md) list the open ones, and
  [Add a scenario](#add-a-scenario) shows the steps.
- **Maintain an instrumentation library?** Review the adapter for your library in
  `subjects/<name>/instrument.py`. If it does not use your documented setup, the results are not
  fair, and we want to know.
- **Dispute a finding.** Open an issue with the **Dispute a finding** form. If the rule we cite
  does not say what we claim, we fix the check. If the spec is unclear, we mark the cell as
  disputed in `known_issues.toml` and link the discussion.

## Set up

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 or later.

```sh
git clone https://github.com/Plexito-de/spantruth.git
cd spantruth
uv sync
uv run pytest -m "not slow"     # unit tests, about 5 seconds
uv run pytest -m slow           # both controls end to end, about 2 minutes
uv run ruff check . && uv run ruff format --check .
uv run ty check                 # types, about 1 second
```

`uvx pre-commit install` runs the linters on every commit.

Keep `XDG_CACHE_HOME` outside the checkout. The subject environments live under it, and a
cache inside the tree goes into the source distribution, which fails
`test_wheel_runs_a_control_without_a_clone`.

## Add a subject

1. Create `subjects/<name>/subject.toml` with `title`, `homepage`, `providers`, the pinned
   `packages`, and the package names to `track` in the nightly run of the latest versions.
2. Create `subjects/<name>/instrument.py` with one function:

   ```python
   def instrument(tracer_provider, otlp_endpoint):
       # The library's documented quickstart, pointed at tracer_provider or otlp_endpoint.
       return None
   ```

   The subject's `track` packages also tell `spantruth doctor` that a project uses this library. Set
   `detect` in `subject.toml` when other packages mean the same, such as a meta-package.

   Use the setup that the library's own documentation shows first. Return nothing, or a list of
   extra tracer providers to flush when the library makes its own.

   Every subject gets the SDK versions in `subjects/_base.toml`. When a library declares that it
   cannot run them, list the newest versions it accepts in its own `packages`, which replace the
   base ones, and say why in `notes`. Never force a version the library excludes.
3. Run it: `uv run spantruth run --subject <name>`. A subject directory outside `subjects/` runs
   the same way, by its path: `--subject ./path/to/subject`.
4. Read every red cell before you open the pull request. A red cell is a claim about somebody's
   library. Find the line of code that causes it, or tell us in the pull request that you could
   not.

## Add a framework

A framework such as LiteLLM or Pydantic AI makes the provider call itself, so the app calls the
framework and not the SDK. Such a subject also brings an `app.py` with one function:

```python
def run(scenario, base_url, seen):
    # Make the scenario's call through the framework, pointed at base_url.
    # Record what the app saw on `seen` (a `spantruth.calls.Seen`), as calls.py does.
    ...
```

The driver calls it in the baseline run and in the instrumented run, so `app.unchanged` still
compares the two. Keep the instrumentation in `instrument.py`, not in `app.py`: the baseline run
must not trace. Exceptions propagate, as in `calls.py`.

A framework that ends its spans after the call returns, in a thread or a queue, can also define
`settle()` in `app.py`. The instrumented run calls it after the call and before it reads which
spans ended, so a span that the framework ends later is not reported as lost.

List the scenarios that the framework can make in `subject.toml`, such as
`scenarios = ["openai/basic", "openai/stream"]`. The other scenarios are not run and have no cell.
Only a subject with an `app.py` can list scenarios: a library that instruments the SDK meets every
call that the SDK makes.

A scenario with `calls`, such as an agent loop, makes several calls in one trace. For it, the app
must call `seen.add(one, start_ns, end_ns)` once per call, with what the app saw of that call and
when it ran, and send the message history from call to call the way `calls._loop` does. No app does
that yet, so `subject.toml` cannot list such a scenario for a subject with an `app.py`.

### A subject on Node.js

A JavaScript library is a subject with `driver = "node"` in `subject.toml`. It ships `package.json`
and `package-lock.json` instead of `instrument.py`, and its `package.json` also lists the Node
driver's own packages, so one `npm ci` builds the whole environment. `instrument.mjs` attaches the
library, and a framework brings `app.mjs`, the counterpart of `app.py`, with the same `settle()`
rule. Pin exact versions and commit the lock file. The runner sets `NODE_USE_ENV_PROXY=1`, so
Node's fetch honors the dead proxy. A client that ignores it is not stopped, so check a new
subject's outbound calls. `--with` does not apply to a Node subject yet. See
[`subjects/vercel-ai/`](subjects/vercel-ai/) and the [driver protocol](docs/driver-protocol.md).

## Add a scenario

1. Build the response in `src/spantruth/scenarios.py` with the builders in `wire_openai.py` or
   `wire_anthropic.py`. Give every token count a value that no other count in the scenario has.
2. If the scenario needs a new kind of call, add it to `src/spantruth/calls.py`.
3. Run `uv run pytest`. `test_fixtures_parse_with_sdk_types` proves that the provider's SDK
   accepts your fixture.
4. Run the controls. `control-honest` must pass the new scenario. If it does not, fix the
   reference instrumentation or the check, never the expected result.

## Stable IDs

A scenario ID, such as `anthropic/stream`, and a check ID, such as `output_tokens`, never change
meaning. Maintainers keep expectation files in their own repositories that name them, so a change
of meaning would silently change their CI. A new meaning gets a new ID.

## How we review

A contributor should never have to guess when they are done. So a maintainer's review follows these
rules:

1. **The first review is complete.** It names every change that blocks the merge, in one comment.
   Anything not in it does not block.
2. **Later rounds check only those changes**, plus anything the new code itself breaks. A new idea
   after the first review is not a new condition. The maintainer opens an issue for it or does it
   after the merge. This holds for a real problem the first review overlooked too, such as a wrong
   verdict or a broken control: the maintainer fixes it after the merge, and the contributor does not
   get a new condition for it.
3. **A conflict that `main` caused is the maintainer's to resolve**, not the contributor's.
4. **Optional suggestions are marked as optional**, and they never hold a merge.

## Pull requests

- One topic per pull request. Write the title as a
  [Conventional Commit](https://www.conventionalcommits.org/): `feat(subjects): add logfire`.
- Add a test with every change in behavior. A test must fail when you revert the change.
- Update `CHANGELOG.md` under **Unreleased**.

## Using AI tools

AI tools are fine here. You own every line you submit, whatever wrote it.

- **Run it yourself.** Paste the command and its output under "How it was tested". CI is not the test.
- **Be able to explain it.** If a reviewer asks why a line is there, you answer.
- **Disclosure is optional.** If you like, add a trailer to the commit: `Assisted-by: <tool>`.
  Nobody is turned away for leaving it out, or for adding it.

A pull request with output nobody has run or read gets closed, with or without a trailer.

## Cut a release

For maintainers. A release is a tag `vX.Y.Z`. The tag must match `__version__`, or the Release
workflow stops.

1. Move **Unreleased** in `CHANGELOG.md` to a section `## [X.Y.Z] - date`, and add its compare
   link at the end of the file.
2. Set the version in `src/spantruth/__init__.py`, `CITATION.cff` (also `date-released`),
   `.claude-plugin/marketplace.json`, `skills/spantruth/.claude-plugin/plugin.json`,
   `npm/package.json`, both versions in `server.json`, the one `uvx spantruth@` pin in
   `skills/spantruth/SKILL.md`, the version in `skills/spantruth/README.md`, and the action refs,
   the image tag and the call-plan example in `docs/`. `tests/test_packaging.py` fails when one of
   them names another version. Open a pull request and merge it when its checks pass. GitHub
   refuses a direct push to `main`. The Claude plugin directory checks the plugin text again after
   each change. `tests/test_plugin.py` fails on the words that its check refuses, so keep the
   plugin text free of commands, file names and variables. Put such details in `docs/`.
3. Ship the version table that this version makes. A run on push keeps the old table, so start the
   Report workflow by hand (`gh workflow run report.yml`). When it has deployed, run
   `scripts/refresh-versions.sh` and merge `versions.json` through a pull request. `doctor --fast`
   and `spantruth mcp` answer from this table. A later change to grading code (any module not in
   `history.PRESENTATION`, a fixture or a subject) makes the table stale again.
4. Build the image (`docker build .`). The tag publishes it, and a build that fails then leaves
   the release without an image. Then push the tag. The Release workflow creates the GitHub
   release and publishes the wheel to PyPI. The Container workflow publishes the image. The
   release also opens an issue for the GitHub Marketplace listing, which a maintainer completes
   by hand with 2FA.
5. When the wheel is on PyPI, the Release workflow publishes `server.json` to the
   [MCP Registry](https://registry.modelcontextprotocol.io/). The registry accepts it only when the
   PyPI description, which is `README.md`, holds the `mcp-name` line. If only that job fails,
   re-run the failed job: the wheel is already on PyPI.
6. The Release workflow also publishes `npm/` to npm, with no token, because the repository
   variable `NPM_TRUSTED_PUBLISHING` is `true`. The npm package
   [`spantruth`](https://www.npmjs.com/package/spantruth) belongs to the npm account `plexito`,
   which has 2FA. Its trusted publisher is GitHub Actions, repository `Plexito-de/spantruth`,
   workflow `release.yml`, environment `npm`. To check it: `npm trust list spantruth` (npm 12, which has
   the `trust` command; log in as a maintainer). This was set up on December 18, 2026, in three steps:
   1. Publish the first version by hand, from an npm account with 2FA:
      `cd npm && npm publish --access public`. npm accepts a trusted publisher only for a package
      that exists.
   2. Add the trusted publisher:
      `npm trust github spantruth --file release.yml --repo Plexito-de/spantruth --env npm --allow-publish`.
   3. Set the variable: `gh variable set NPM_TRUSTED_PUBLISHING --body true`.

   A new npm trusted publisher expires when no publish through it succeeds within two days
   ([npm docs](https://docs.npmjs.com/trusted-publishers)). So add it on the day of a release. An
   expired one still shows in `npm trust list`, and the publish fails with E404 on `PUT`. To renew
   it, revoke it (`npm trust revoke spantruth --id=<id>`), add it again, and re-run the failed `npm`
   job. This happened to 0.9.0 on December 20, 2026.

   The package has no npm organization. The account `plexito` holds the `@plexito` scope. Add an
   organization when a second person needs publish rights.

## Post the feed to Bluesky

For maintainers. The job `bluesky` in the Report workflow runs
[`scripts/post_feed_to_bluesky.py`](scripts/post_feed_to_bluesky.py) after the Pages deploy. It posts
each new entry of `feed.xml` to [@spantruth.bsky.social](https://bsky.app/profile/spantruth.bsky.social).
A failure in this job does not stop the deploy.

- **Which entries:** only entries updated after `--since` (default `2026-12-09T00:00:00Z`) and in the
  last `--max-age-days` (default 14), at most `--max-posts` a run (default 3), oldest first. The others
  wait for the next run. An entry that is older than 14 days before its turn comes is not posted.
- **No double posts:** the script keeps no state. Each post links to
  `changes.html#e-<key>`, where the key comes from the entry's `<id>`. Before it posts, the script
  reads the account's own posts back to the cutoff and skips an entry whose link it finds. The age
  limit keeps that read short.
- **Credentials:** the app password is `BLUESKY_APP_PASSWORD` in Doppler, project `spantruth`, config
  `prd`. The workflow reads it with the repository secret `DOPPLER_TOKEN`, a service token for that
  config. No other job reads a secret.
- **Switch it on:** set the repository variable `BLUESKY_POSTING` to `on`.
- **Stop it:** delete the variable `BLUESKY_POSTING`, or set it to anything other than `on`. The next
  run skips the job.
- **See what it would post:** `python3 scripts/post_feed_to_bluesky.py --dry-run`. It needs no
  credentials and posts nothing.

## Contributor License Agreement

Before we can merge your first pull request, you sign the
[Plexito Contributor License Agreement](https://github.com/Plexito-de/.github/blob/main/cla/INDIVIDUAL.md).
A bot asks you on the pull request, and you sign with one comment. It is a license, not a
transfer: you keep the copyright in your work. If you contribute for your employer, your employer
signs the [Entity Agreement](https://github.com/Plexito-de/.github/blob/main/cla/ENTITY.md) first.

## Code of Conduct

This project follows the
[Plexito Code of Conduct](https://github.com/Plexito-de/.github/blob/main/CODE_OF_CONDUCT.md).
Report unacceptable behavior to [info@plexito.de](mailto:info@plexito.de).
