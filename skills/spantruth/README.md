# spantruth plugin

This plugin adds one skill to Claude Code. After a change to LLM tracing, OpenTelemetry GenAI
instrumentation, or token and cost tracking in a Python project, the skill runs spantruth and reads
what it finds.

spantruth checks what an instrumentation library reports on its spans against what a local fake
provider sent. It reads the project's dependency list and runs each library it knows at the
project's versions. Its main check does not run the project's code, it needs no API key, and it
makes no call to a model provider.

## What the skill runs

The skill runs spantruth 0.9.0 from the Python Package Index, with the package runner from Astral.
The version is fixed, so a new spantruth release changes nothing that the skill runs until the
plugin moves to it. On the first run, spantruth gets one environment per library that it checks.

## What it can do

- `doctor` grades the instrumentation libraries that the project uses, at its versions.
- `issue` prints a finding as Markdown for the library's issue tracker. It posts nothing: you read
  the text and file it.
- For a wrapper that the project wrote itself, the skill points to a guide in the spantruth docs.
  That check builds the project and runs its code, so the skill asks you first.

## Privacy

The plugin collects no data and has no telemetry. It sends nothing about you or your project to
Plexito. spantruth runs on your machine. Its fake provider and its trace receiver listen only on
the loopback address of the machine.

- Reads: the project's dependency list, and the result of the last check.
- Writes: environments and results go to a spantruth folder in your user cache directory. They stay
  there until you delete that folder. Temporary files are deleted after each run.
- Network: spantruth comes from the Python Package Index, or from the index that you set for the
  runner. Each library it checks, the provider SDKs and OpenTelemetry come from the Python Package
  Index, or from an index set in the runner's environment variables. The runner's settings files do
  not apply to them. These requests tell that index which library versions the project pins. When
  the machine has no matching Python, the runner gets one from Astral. No file of your project leaves the machine.
- The checked libraries: spantruth sends their web traffic to a dead proxy, so they reach no model
  provider. A library that opens its own connections is not stopped by the proxy.
- The wrapper check: it builds and runs your project, and gets the project's dependencies from the
  Python Package Index, not from the project's own index settings. So the names of private
  dependencies go to that index.
- Issues: the text that `issue` prints holds the project's library versions. It goes nowhere until
  you file it yourself.

[The full privacy page](https://github.com/Plexito-de/spantruth/blob/main/docs/privacy.md) names
each path, setting and variable.

## More

- [The bug classes](https://plexito-de.github.io/spantruth/bugs.html)
- [The source and the docs](https://github.com/Plexito-de/spantruth)
- License: Apache-2.0
