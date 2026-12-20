---
name: spantruth
license: Apache-2.0
description: Use after adding or changing LLM tracing, OpenTelemetry GenAI instrumentation, or token and cost tracking in a Python project, and when a token count or a cost figure from tracing looks wrong. Checks with spantruth what the instrumentation reports against what a local fake provider sent. Needs no API key and makes no call to a model provider. The first run downloads the libraries it checks. Not for evaluating model output.
---

# spantruth

spantruth checks whether LLM telemetry is true. A local fake provider serves OpenAI and Anthropic
responses, and spantruth compares what the instrumentation reports on its spans with what was sent.

Run each spantruth command below as `uvx spantruth@0.9.0 <command>`. When the runner is not on the machine, tell the user.
The version is fixed, so a new spantruth release cannot change what this skill runs until the skill
moves. spantruth needs no API key, and it makes no call to a model provider. Its first run downloads
spantruth and the libraries it checks.

## A project that uses an instrumentation library

Run `doctor --json` in the project directory. It reads the project's dependency list and runs each
library it recognizes at the project's versions, in an environment of its own. It does not run the
project's code.

| Exit code | Meaning | What to do |
| --- | --- | --- |
| 0 | No problem found. | Say which libraries and versions were checked. |
| 1 | A problem found. | Read `subjects[].classes`, and report each class. Also report the check IDs in `other`, and say how many scenarios `inconclusive` counts as not decided. |
| 2 | Nothing to check, such as no known library. | When the message names subprojects (a monorepo), run `doctor --json` with the path of each. For a wrapper of the project's own, go to the next section. |
| 3 | spantruth could not run something. | This is not a result. Read the message, and do not report a pass. |

Each class has an `id`, a `name`, a `summary`, a `remedy`, a `largest_cost_error` in percent, an `example`,
`upstream` links, and `upstream_issues` with each link's `status`, `note`, `fixed_in`, and the credit:
`reported_by`, `fixed_by` and `fix_url` (null when not known). Report them as they are. A
cost figure is for the token mix of one scenario at list price, so do not apply it to the whole
application.

`uncovered` lists the LLM libraries in the project that spantruth does not cover yet, each with a
`title`, its `packages` and the `issue` where the user can ask for it. Say that spantruth did not check
them, and give the issue link. It is in every document that `--json` prints. With exit code 2 there may
be no document, such as for a lock file that cannot be read: then read the message on stderr.

The classes come largest cost error first. Classes with the same figure or with none come by the
number of scenarios that show them, most first. When a class has an `upgrade`, the library has released the
fix: suggest it first. It is a command for the project's own package tool, or the edit of its
dependency file. When an upstream issue has the status `fixed-upstream` and the class has no
`upgrade`, suggest the upgrade that its `note` names. When `remedy` has a value, the project can act
today. Otherwise check for a newer release of the library in the `upstream` link. Ask before you
change a version.

## A wrapper or instrumentation that the project wrote itself

spantruth can check a wrapper too. The project adds a small subject directory, and spantruth runs it.
Follow the guide "Test your own LLM wrapper in five minutes" in the docs of the spantruth repository.
That check builds the project and runs its code, so ask the user before you start it.

## Reading a finding

The bug classes page on the spantruth report site describes each class. Before you call a finding a
bug in somebody's library, read the code that causes it. A finding is a claim about a version and a
scenario, and it cites the rule it applies.

## Reporting a finding upstream

When the user wants to report a finding to the library, run `doctor` in the project first, then
`issue`. It lists the findings of the last `doctor` run on this machine, each with an anchor. Then
`issue` with that anchor prints the issue body on stdout, and the title and the place to file it on
stderr. The body has the values, the versions, and a command that reproduces the finding.

When stderr names an upstream issue that already tracks the finding, give the user that link instead.
Show the body to the user. Do not file the issue yourself.
