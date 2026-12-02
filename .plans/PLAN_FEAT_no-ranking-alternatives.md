# PLAN: four alternatives to a ranking

Status: shipped 2026-12-02 in 6c81803, CI green. The public `choose.html` appears with the next
Report run. Parent plan: [PLAN.md](../PLAN.md). Rule this plan keeps:
[GOVERNANCE.md](../GOVERNANCE.md) ("no ranking and no total score").

## Why

A ranking of libraries gets attention and answers "which one should I pick?". It also needs weights
that are opinion, it punishes the libraries we tested hardest, it compares different scenario sets,
and it turns maintainers against the project. So we keep the rule and give users four things that
answer the same question without a ranking:

1. **Impact order in `doctor`.** Rank problems in the user's own stack, never vendors.
2. **A filter page, `choose.html`.** The user sets the criteria, the site publishes no weights.
3. **Fixes as credit.** Name who reported and who fixed each bug, never a per-vendor speed metric.
4. **One number for one library.** The badge, never side by side and sorted.

## What exists already (explored 2026-12-02)

| Item | Exists | Gap |
| --- | --- | --- |
| 1 | `doctor.summarize` sorts classes by the largest cost error (`_cost_order`). ST06 to ST10 have no cost figure and come after, in ID order. | Classes with the same figure, and all classes with no figure, keep ID order. That says nothing about the user's exposure. |
| 2 | Nothing. `site.py` pages ship no script. Only `docs/site/check.html` has JS, with a strict CSP. | The whole page. |
| 3 | `fixes.html` credits reporter and fixer. `known_issues.toml` holds `reported_by`, `fixed_by`, `fix_url`. | `doctor` text and `--json` show no credit. Report findings show no credit. |
| 4 | `report.badges` writes one shields endpoint per library (`P/N pass`). No page lists them. | Nothing to build. The boundary is not written down. |

## User stories and acceptance criteria

**1. As an app engineer, I see the problem that hurts my numbers most first.**
- Classes still come largest cost error first.
- Among classes with the same figure, or with no figure, the class that hits more scenarios comes
  first. Ties after that keep ID order, so the output is deterministic.
- Libraries are never sorted against each other.

**2. As an engineer choosing a library, I tick my providers and the bugs I cannot accept, and I see
the libraries that have none of them at the pinned versions. The others fold to a greyed name.**
- `choose.html`: one checkbox per provider in the run, one per bug class.
- No box ticked: every library shows. A ticked class folds a library with a finding of that class
  for a ticked provider, or for any provider when no provider is ticked.
- A ticked provider folds a library that ran no cell for that provider.
- A library that measured nothing folds once any box is ticked, and shows its error when shown.
- A folded library keeps its name, greyed, with "not what you ticked", so the reader sees what the
  ticks removed. A visual review asked for this: libraries that vanished left no trace.
- The list is in alphabetical order, and the page says that it is no ranking.
- An inconclusive cell is no finding: it never hides a library. Controls are not listed.
- Each library shows its classes, and per class the providers that show it. No count per library,
  because a total per library in one list reads as a scoreboard.
- No script: CSS `:has()` does the filtering. The checkboxes sit in `@supports selector(:has(a))`,
  so a browser without `:has()` shows every library and no controls that do nothing.
- Every value from the results document is escaped. A provider name becomes a CSS class only when
  it matches `[a-z0-9-]+`. A finding under a dropped provider name still carries its class token,
  so it still hides the library when no provider is ticked.
- Tokens per library item: `c-st01` (class, any provider), `f-<provider>-st01`, `has-<provider>`
  (the library ran cells for it), `not-run`. Rules on `main:has(...)`, so DOM order does not matter.
- Linked from the report, the bug page and the sitemap. Readable at phone width.

**3. As a maintainer or contributor, I see my name where my fix or report shows up.**
- `doctor` text: the upstream line ends with `reported by @x` and, when fixed, `fixed by @y`.
- `doctor --json`: each `upstream_issues` entry gains `reported_by`, `fixed_by`, `fix_url` (null when
  absent). Existing keys keep their meaning.
- Report findings: the Upstream row names the reporter and the fixer.
- `fixes.html` keeps "Report to merge N days": it is per fix, newest first, and never grouped by
  vendor. Recorded here so nobody adds an average.

**4. As a maintainer, I show one honest number for my library.**
- GOVERNANCE.md states what is allowed and what is not: one number per library on its own page or
  README, never a list of them side by side; findings ordered inside one user's stack; filters the
  user sets; credit to people.

## Modules

- `doctor._cost_order`: the sort key gains the scenario count as the second key.
- `doctor._upstream_line` and `summarize`: the credit text and the three new JSON keys.
- `site._finding`: the credit in the Upstream row. One helper `site._credit(issue)` builds it.
- `site.render_choose(doc)`: the filter page. Helpers: `_choose_rows(doc)` (per library: versions,
  findings by class and provider, providers without cells), `_choose_css(providers)` (the generated
  `:has()` rules).
- `report.bug_pages`: writes `choose.html` from the pinned run, beside `fixes.html`.
- `site.sitemap`, `site.render`, `site.render_bugs`: the link and the sitemap entry.

## Design decisions

- **CSS `:has()` filter, not JavaScript.** Rejected: a JS page like `check.html`. It needs a CSP, a
  second copy of the bug-class mapping in JS (or a new JSON export), and a node test. The CSS rules
  are generated in Python from the same `report.findings` that the report uses, so there is one
  mapping. `:has()` is in every current engine since December 2023.
- **Pinned run, not latest.** `bug_pages` runs on the pinned document in `report.yml`. Building
  from the latest run would need a new CLI flag and a workflow change. The page names its versions
  and links to `latest.html`.
- **Scenario count as the tie-break, not a severity table.** A severity per class is a weight, which
  is opinion. The scenario count is a measured fact about this user's stack. Two equal non-zero
  figures are rare, so in practice it orders the classes with no figure (ST06 to ST10).
- **No sync/async/stream criteria yet.** The results document has no such fields. YAGNI until a
  user asks.

## Tests (each fails first)

- `test_classes_with_the_same_cost_come_by_scenario_count`: equal figures, more scenarios first.
- `test_classes_without_a_cost_come_by_scenario_count_then_id`: no-figure classes, more scenarios first.
- `test_the_upstream_line_credits_the_reporter_and_the_fixer`: text names both logins.
- `test_json_upstream_issues_carry_the_credit`: the three keys, null when absent.
- `test_a_finding_credits_its_reporter_and_fixer`: the report's Upstream row.
- `test_choose_lists_libraries_alphabetically_without_controls`.
- `test_choose_marks_a_finding_by_provider_and_class`: CSS classes on the row.
- `test_choose_marks_a_provider_without_cells`.
- `test_choose_css_hides_by_ticked_criteria`: the generated rules for one provider and one class.
- `test_choose_escapes_every_value_and_drops_a_bad_provider_name`.
- `test_choose_has_no_script_and_no_ranking_words`.
- `test_sitemap_lists_choose`, and the bug pages include `choose.html`.

## Docs

README (where to go next), CHANGELOG (Unreleased), GOVERNANCE (the boundary), PLAN.md (shipped),
`skills/spantruth/SKILL.md` (order and credit keys), `docs/for-app-engineers.md` (choose page).

## Blind spots

- **A filter that hides everything looks like an empty page.** The page says under the list what an
  empty list means.
- **A filter result reads as a recommendation.** The page says that a library with no finding at
  these versions is not certified, and names the scenario count it ran.
- **Pinned versions go stale.** The page prints the run date and the versions per library.

## Plan review (separate instance, 2026-12-02)

Taken: inconclusive cells kept apart; class token kept when a provider name is dropped; flat tokens
on `main:has()`; `@supports` around the controls; no per-library count; controls excluded; sitemap
and bug-pages tests; the link from `latest.html` says the page uses the pinned run; SKILL.md lists
the credit keys. Status: items 1 and 3 are built, item 2 in progress, item 4 is docs only.

## Code review (separate instance, 2026-12-02)

Taken: an inconclusive cell counts as run for `has-<provider>`, so it never folds a library; a
library with an error and measured cells keeps its findings; hostile subject names, errors and a
`ok;}x` provider in the tests; the full folded declaration block is asserted; `_pkgs`, `_error` and
`report.CREDIT` remove three copies; the provider map is built once. Five mutants each turn a
test red. Not taken: casefold sorting and anchor collisions, because subject names are the
project's own built-in names.

Status: built and verified, 2026-12-02.
