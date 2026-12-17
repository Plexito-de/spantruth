# Privacy

spantruth collects no data and has no telemetry. It sends nothing about you or your project to
Plexito. It runs on your machine. Its fake provider and its trace receiver listen only on
127.0.0.1. This page holds for `doctor`, `issue`, `run`, `report`, the MCP server
(`spantruth mcp`) and the Claude Code plugin, which runs `doctor` and `issue`. Two maintainer
commands also reach the network: `history` reads the PyPI JSON API, and `setup-review` downloads
the results URL you give and calls `gh`.

## What it reads

- `doctor` reads the project's dependency files: the lock file, or else `requirements*.txt`, the
  packages in `.venv`, or `pyproject.toml`. It does not run the project's code.
- `issue` reads the result of the last `doctor` run on this machine, or the file that `--results`
  names.
- `run --with .` builds and installs the project, and runs the `instrument.py` that you wrote. So
  it runs the project's code, and the build backend of the project.

## What it writes

- Environments and results go to `~/.cache/spantruth`, or to `$XDG_CACHE_HOME/spantruth` when that
  variable is set. They stay there until you delete that directory.
- `run --out` writes the results file to the path you give.
- `doctor --fix --write` changes the versions in the project's dependency files. Without
  `--write`, `doctor` changes no file of the project.
- Temporary files go to the system temp directory and are deleted after each run.
- uv keeps its own cache and the Pythons it installs in its usual directories.

## What it downloads

- `uvx spantruth@X` downloads spantruth from PyPI, or from the package index you configured for
  uv. The version fixes spantruth itself. Its own dependencies resolve when uv first installs it.
- To build an environment for each library it checks, spantruth runs uv with `--no-config`, so uv
  reads none of your uv configuration files (`uv.toml`, `[tool.uv]` in `pyproject.toml`). uv then
  downloads that library, the provider SDKs and OpenTelemetry from PyPI, or from an index set in
  uv's environment variables (such as `UV_DEFAULT_INDEX`). It uses the project's versions where the
  project pins them. So these download requests tell PyPI, or the index you set, which versions of
  those libraries the project pins.
- `run --with .` also resolves the project's own dependencies the same way: from PyPI or an index
  in uv's environment variables, not from the project's own index settings. So the names of
  private dependencies go to that index. Set `UV_DEFAULT_INDEX` or `UV_INDEX` to keep them on
  your own index.
- When no Python 3.12 is installed, uv downloads one from Astral's python-build-standalone
  releases.

No file of your project leaves the machine.

## What the checked libraries can do

spantruth runs each checked library in a subprocess. It sets `HTTP_PROXY` and `HTTPS_PROXY` to a
dead address, so a client that honors those variables fails fast and reaches no provider. A client
that ignores them, such as a raw socket, is not stopped. Where spantruth knows of a library's own
usage reporting, the subject turns it off (for example `DD_INSTRUMENTATION_TELEMETRY_ENABLED` for
ddtrace). Under `run --with .`, the code is your project, and spantruth does not vet it.

## Issues

The text that `issue` prints holds the project's library versions. It goes nowhere until you file
it yourself.
