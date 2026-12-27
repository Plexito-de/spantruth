# PLAN_FIX: pass the Claude plugin directory's word check (2026-12-17)

Status: merged in #144. Parent plan: [PLAN.md](../PLAN.md). Earlier plugin plan:
[PLAN_FEAT_issue-body.md](PLAN_FEAT_issue-body.md).

## Outcome (2026-12-18)

- The appeal CASE-CF1158D7 (filed 2026-12-17) closed as "No longer needed": every commit on `main`
  is a new directory version, and a new version ends the appeal of the old one.
- Every version from 50e15da (Dec 10) to 15a8fab says "Scan passed, but this version doesn't meet
  directory policy". The Review tab names one finding, `AUTO_REFUSED` "Needs a person's approval":
  sending data elsewhere, fetching instructions from a server, or running a little-known package.
  The likely cause is the `uvx` line in SKILL.md. The directory checklist holds every pinned `uvx`
  or `npx` launcher for a reviewer, and lets only a Verified organization run PyPI packages.
- Waiting: Verified status for the organization, CASE-4F1D2ED3, requested 2026-12-18 on the
  developer portal's "Help and appeals" page (legal name Plexito UG (haftungsbeschränkt),
  website plexito.de). A person at Anthropic decides it, and replies only on the case page.
- plexito.de is proven by the TXT record `anthropic-directory-verification=264670b5...` at the
  apex, set on Cloudflare with `make cf-txt-set` in plexito-core-infra. Keep it: a later check
  that does not find it records a miss.
- When Verified is granted, check the newest version again. If it is still refused, appeal that
  version and say why the plugin runs a pinned PyPI package.

## Why

The Claude plugin directory refused plugin version 0.8.1 (commit c9008cc) with an automatic
"directory policy" check. Its two findings: "Commands in the plugin's text" and "Files with commands
or web addresses: README.md (package settings), SKILL.md (install)". The check matches words. It
flags install steps, shell commands, package manager names, `$` variables, names of settings or
credential files, hook names, agent file names, Claude Code options, `${...}` options, character
codes and links that are not plain `[text](target)`. Web addresses do not stop a new plugin, but
once it is live they can stop an update that changes its text, unless they are only in the
top-level README, changelog, license or link fields. The owner can appeal once.

A max-tier review on 2026-12-17 (7 lenses, 72 of 74 findings confirmed) ranked the routes. This plan
follows its recommendation, which the owner accepted: remove every flagged word that the skill does
not need, keep the one pinned command the skill exists to run, then appeal that one line.

## Decisions

**Keep one pinned command line in SKILL.md.** The skill exists to run spantruth and read its JSON.
Without the line the agent guesses an unpinned command. Rejected: a skill with no command at all,
which two lenses preferred. It makes the skill weaker for every user of the self-hosted
marketplace, who get the same files, and it still names subcommands.

**State the pin once.** One line says how to run every spantruth command (`uvx spantruth@X
<command>`). The rest of the skill names subcommands (`doctor --json`, `issue`). So the appeal
defends one line, and a release changes one line. The wrapper steps (`run`, `report`, the subject
files) leave the skill: it names the guide in words.

**The plugin version stays the package version.** Rejected: let the plugin pin lag the package, so
that fewer releases send the text to the check again. The plan review found two blockers. A text
fix like this one would never reach users while the version stays put. And
`test_every_field_the_skill_names_is_in_the_doctor_json` checks the skill against the code on
`main`, which equals the pinned release only while the two move together. The cost we accept: each
release changes the one pinned line, and the directory may check it again. With no web address in
SKILL.md, only the command rule can apply to that change.

**The plugin README is prose.** No install steps (the directory installs the plugin), no file
names, no `$` variables, no flags, no package runner names. Its Privacy section states the facts in
words. The exact details (paths, variables, flags) move to a new repository doc,
[docs/privacy.md](../docs/privacy.md), which the directory does not scan, and `privacyPolicyUrl`
points there. Rejected: keep the details in the plugin README, which the check flags.

**No web addresses in SKILL.md.** Links stay in the plugin README (the top-level README of the
plugin) and in `plugin.json` link fields, all as plain `[text](target)`.

**Fix the claims the review proved wrong while the text is open.** "No network" in the
description is false on a first run. "Does not run the project's code" holds for `doctor` only. The
offline guard is a dead proxy that stops only clients that honor the proxy variables. `run --with .`
resolves the project's dependencies without the project's uv index settings. The pin fixes
spantruth's own version, not its dependencies. Exit code 1 can come with findings outside
`classes` (`other`, `inconclusive`).

**A test mirrors the word check.** The real matcher is not public, so a green test proves only
that the words we know about are gone. It stops a later commit from adding them back, which an
earlier commit (ec27a11) showed can happen while a submission is open.

Out of scope: code changes (the `issue` result path, the MCP tool annotations, dependency upper
bounds). The review's other findings stay in its report.

## Blind spots

- The matcher is opaque. A word we do not know about can still be flagged. The appeal covers that.
- "Top-level README" may mean the repository README, not the plugin README. Then the plugin README's
  links can block a later update. Its links are few and plain, so moving them later is cheap.
- The directory picks up commits about every 6 hours. A commit that touches `skills/spantruth`
  while the appeal is open makes a new version. Owner action: hold such commits until the decision.

## Acceptance criteria

1. Every file under `skills/spantruth` is free of the flagged words; SKILL.md has exactly one
   line with the package runner and no web address. Check: `uv run pytest tests/test_plugin.py -q`
   (new test `test_the_plugin_text_passes_the_directory_word_check`), and the test goes red when
   `uv add` or a `<https://` link is put back.
2. The skill states its pin on one line, and it is `__version__`. Check:
   `uv run pytest tests/test_plugin.py tests/test_packaging.py -q`, and the test goes red with a
   second runner line.
3. Every field name the skill tells the agent to read is in the `doctor --json` output. Check: the
   existing `test_every_field_the_skill_names_is_in_the_doctor_json`.
4. Every privacy claim matches the code. Check: a fresh judge agent compares docs/privacy.md and
   the plugin README with `runner.py`, `subjects.py`, `paths.py`, `mockserver.py`, `receiver.py`.
5. The whole suite and the linters pass. Check: `uv run pytest -m "not slow"`, `uv run ty check`,
   `uv run ruff check .`, `uv run ruff format --check .`.
6. The plugin still validates. Check: `claude plugin validate ./skills/spantruth`.
7. The appeal text is drafted and on the owner's clipboard. The owner files it once, after the
   merge (so the privacy link resolves) and after the directory has checked the new version. No
   commit touches `skills/spantruth` until the decision. Check: the owner (rung: me last).

## Tests

- New `test_the_plugin_text_passes_the_directory_word_check`: the word list is in the test.
- New `test_the_plugin_has_web_addresses_only_where_an_update_allows_them`: none in SKILL.md,
  and in `plugin.json` only in link fields.
- `test_the_skill_runs_the_version_it_ships_with` becomes
  `test_the_skill_states_the_version_it_runs_once`: one runner line, with `__version__`.
- `test_the_plugin_readme_says_what_the_plugin_runs`: the facts are prose now (no `uvx`, no
  `PyPI`).
- `test_the_skill_names_the_issue_command`: checks the `issue` subcommand, not a full command.
- `tests/test_packaging.py` stays as it is. The `CONTRIBUTING.md` release step 2 names "the
  `uvx spantruth@` pin" (one now).

## Prior art

The review report (2026-12-17, job scratch) is the research. No public lint for the directory's
word check exists that we know of; the directory's refusal text is the only specification.
