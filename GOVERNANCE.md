# Governance

spantruth is maintained by [Plexito](https://plexito.de). The people with write access are listed
in [MAINTAINERS.md](MAINTAINERS.md).

## Decisions

- Maintainers merge pull requests after review. A change to a check, a verdict or a rule needs
  one maintainer approval and a test that fails without the change.
- A disputed finding is decided in public, in the issue that disputes it. The deciding question
  is always the same: does the cited rule say what the check claims? When the spec is unclear,
  the cell is marked as disputed and we ask the spec owners.
- A maintainer answers every issue within 7 days. An issue is never closed without a comment that
  says why: the pull request and release that fixed it, or the reason it is not planned.
- The project publishes no ranking and no total score. It shows each finding with its evidence.
  These four forms are allowed, because none of them orders vendors against each other:
  - `doctor` orders the findings inside one user's own stack, the largest cost error first.
  - The [choose page](https://plexito-de.github.io/spantruth/choose.html) filters libraries by
    criteria that the reader ticks. It lists them in alphabetical order, with no count per library.
  - Credit goes to people: who reported a bug and who fixed it. A time to fix is shown per fix,
    never as an average per vendor.
  - A badge shows one number for one library, on that library's own page. No page puts these
    numbers side by side.

## Becoming a maintainer

Contributors who have made several substantial contributions and reviews can be invited as
maintainers. Maintainers of instrumentation libraries are especially welcome. Ask in an issue or
in Discussions.

## Neutrality

Plexito does not sell an instrumentation library or an observability backend. If that changes,
this section says so.
