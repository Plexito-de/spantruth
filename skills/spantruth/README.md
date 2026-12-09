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

The skill runs `uvx spantruth@0.8.1`, so it needs [uv](https://docs.astral.sh/uv/). On the first run,
uv downloads spantruth 0.8.1 from PyPI, and spantruth builds one environment per library with the
packages from PyPI. A new spantruth release changes nothing that the skill runs until the plugin
moves to it.

## What it can do

- `doctor` grades the instrumentation libraries that the project uses, at its versions.
- `issue` prints a finding as Markdown for the library's issue tracker. It posts nothing: you read
  the text and file it.
- `run` grades a wrapper that the project wrote itself.

## Privacy

The plugin collects no data and has no telemetry. It sends nothing about you or your project to
Plexito. spantruth runs on your machine, and its only network traffic is the downloads under
Network below. Its fake provider and its trace receiver listen only on 127.0.0.1.

- Reads: `doctor` reads the project's dependency files: the lock file, or else
  `requirements*.txt`, the packages in `.venv`, or `pyproject.toml`. `issue` reads the last
  `doctor` result. `run --with .` installs the project and runs the `instrument.py` you wrote.
- Writes: environments and results go to `~/.cache/spantruth` (or `$XDG_CACHE_HOME/spantruth`),
  and stay there until you delete that directory.
  `run --out` writes the results file to the path you give. Temporary files go to the system
  temp directory and are deleted after each run. uv keeps its own cache and the Pythons it
  installs in its usual directories.
- Network: uv downloads spantruth from PyPI, or from the package index you configured for uv. To
  build an environment for each library it checks, spantruth runs uv without your uv
  configuration files, so uv downloads that library, the provider SDKs and OpenTelemetry from
  PyPI, or from an index set in uv's environment variables (such as `UV_DEFAULT_INDEX`). It uses
  the project's versions where the project pins them. So these download requests tell PyPI, or
  the index you set, which versions of those libraries the project pins. `run --with .` also
  downloads the project's own dependencies. When no Python 3.12 is installed, uv downloads one
  from Astral's python-build-standalone releases. No file of your project leaves the machine.
- Issues: the text that `issue` prints holds the project's library versions. It goes nowhere
  until you file it yourself.

## More

- The bug classes: <https://plexito-de.github.io/spantruth/bugs.html>
- The source and the docs: <https://github.com/Plexito-de/spantruth>
- License: Apache-2.0
