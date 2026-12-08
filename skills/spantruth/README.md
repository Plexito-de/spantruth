# spantruth plugin

This plugin adds one skill to Claude Code. After a change to LLM tracing, OpenTelemetry GenAI
instrumentation, or token and cost tracking in a Python project, the skill runs spantruth and reads
what it finds.

spantruth checks what an instrumentation library reports on its spans against what a local fake
provider sent. It reads the project's lock file and runs each library it knows at the project's
versions. It does not run the project's code, it needs no API key, and it makes no call to a
provider.

## Install

In Claude Code:

```text
/plugin marketplace add Plexito-de/spantruth
/plugin install spantruth@spantruth
```

## What the skill runs

The skill runs `uvx spantruth@0.8.0`, so it needs [uv](https://docs.astral.sh/uv/). On the first run,
uv downloads spantruth 0.8.0 from PyPI, and spantruth builds one environment per library with the
packages from PyPI. A new spantruth release changes nothing that the skill runs until the plugin
moves to it.

## What it can do

- `doctor` grades the instrumentation libraries that the project uses, at its versions.
- `issue` prints a finding as Markdown for the library's issue tracker. It posts nothing: you read
  the text and file it.
- `run` grades a wrapper that the project wrote itself.

## More

- The bug classes: <https://plexito-de.github.io/spantruth/bugs.html>
- The source and the docs: <https://github.com/Plexito-de/spantruth>
- License: Apache-2.0
