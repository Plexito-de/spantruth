# PLAN_FEAT: the star wave (2026-12-03)

Status: items 1, 2, 6 and 8 shipped on 2026-12-03 in 8e265ab, CI green. Ten open "Add X" issues carry
`good first issue` and `help wanted`. Items 4 and 5 are drafts in the outreach pipeline
(`plexito-oss-contribution/.drafts/`), behind openinference#4494. Items 3 (Show HN) and 7 (Reddit) are
on hold until Christopher has more karma there. Parent plan: [PLAN.md](../PLAN.md).

## Why

Measured on 2026-12-03: 243 views and 94 unique visitors in 14 days. The 2026-11-26 release spike
brought 65 uniques and no star. The last star was on 2026-11-10. Visitors read the page and find no
reason to star it, and nothing asks them to.

## Work

| # | Idea | Where | Outcome |
| --- | --- | --- | --- |
| 1 | Ask for the star where the user just got value | `doctor.render_text`, the site footers | One line, with the repo link. Not in `--json`. Not in the pull request comment or the step summary: that text lands in a maintainer's repository. |
| 2 | Lead the README with the finding | `README.md` | One concrete sentence above the install line. |
| 6 | Search engine basics | `src/spantruth/site.py`, the static `docs/site/*.html` | Check sitemap, title and description per page. |
| 8 | Label the open "Add X" issues | GitHub issues | `good first issue` and `help wanted`. A GitHub write: needs `gitok`. |
| 4 | Ask credited upstream maintainers to share the report | drafts only | Draft comments in `plexito-oss-contribution/.drafts/`. Christopher sends. |
| 5 | One pull request that adds the action to an outside repo | draft only | Draft in `.drafts/`. Christopher picks the repo and sends. |

## Decisions

**The star line is plain text, one line, after the results.** Rejected: a prompt that waits for input,
because `doctor` runs in CI and in agents.

**JSON output stays unchanged.** Exit codes and `--json` are an interface other tools read.

## Outside the repository

Items 4 and 5 write to other people's repositories. Every message to a human is a draft until
Christopher says send.
