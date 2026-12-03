# spantruth in your editor and your commits

Two ways to get the `doctor` result where you already work:

- A [pre-commit](https://pre-commit.com/) hook runs `spantruth doctor --fast` when a commit changes a
  dependency file.
- An MCP server, `spantruth mcp`, gives a coding agent two tools: `doctor` and `bug_classes`.

## The pre-commit hook

Add this to `.pre-commit-config.yaml` in your project:

```yaml
repos:
  - repo: https://github.com/Plexito-de/spantruth
    rev: vX.Y.Z  # a release tag; `pre-commit autoupdate` sets the newest one
    hooks:
      - id: spantruth-doctor
```

Then install it:

```sh
uvx pre-commit install
```

What the hook does:

- It runs only when the commit changes `uv.lock`, `poetry.lock`, `pdm.lock`, `Pipfile.lock`,
  `pyproject.toml` or a `requirements*.txt` file, in any directory. These are the files that
  `doctor` reads.
- It runs `spantruth doctor --fast` once, in the repository root. It does not get the file names.
- It answers from the version table that ships with spantruth. For a library version that the table
  does not have, it builds an environment and runs that library locally. That needs
  [uv](https://docs.astral.sh/uv/) on `PATH` and the network to install packages, and it takes about
  a minute the first time.

The exit code decides the commit:

| Exit code | Meaning | Commit |
| --- | --- | --- |
| 0 | No problem found. | Passes. |
| 1 | A problem found. | Fails. The output names the bug class and the fix. |
| 2 | Nothing to check: no instrumentation library that spantruth recognizes. | Fails. |
| 3 | spantruth could not run something. | Fails. |

Exit code 2 fails the commit, and the CLI has no option to change that. So add the hook only to a
project that uses an instrumentation library that spantruth covers. Run `spantruth doctor --fast`
once by hand first: when it exits 2, the hook is of no use in that project.

In a monorepo with a lock file per subproject, the root has none, and `doctor` names the
subprojects and exits 2. Add one hook entry per subproject, each with its own `files` and `args`:

```yaml
      - id: spantruth-doctor
        name: spantruth doctor (services/api)
        files: ^services/api/
        args: [services/api]
```

## The MCP server

`spantruth mcp` is an MCP server on stdio. It has two tools:

- `doctor` takes `path`, a project directory or one dependency file. It returns a JSON document with
  the answer from the version table: the libraries it found, the failing checks per scenario, the
  version that fixed each one, and `exit_code` with the same meanings as above. It never runs your
  project, never builds an environment and never reads the network. A library version that the
  table does not have is listed in `not_in_table`, the exit code is 3, and `next` tells you to run
  `spantruth doctor` for it.
- `bug_classes` returns the ten bug classes, each with `id`, `name`, `summary` and `remedy`.

The examples run the server with `uvx`, so you need uv. The first start downloads spantruth. After
that, the server reads nothing from the network. If spantruth is installed in your environment, use
`spantruth` as the command and `["mcp"]` as the arguments.

### Claude Code

Verified on 2026-12-03 against <https://code.claude.com/docs/en/mcp>.

```sh
claude mcp add --scope project spantruth -- uvx spantruth mcp
```

`--scope project` writes the server to `.mcp.json` in the project root, so the team shares it. Leave
it out to add the server for yourself only. The entry in `.mcp.json`:

```json
{
  "mcpServers": {
    "spantruth": {
      "type": "stdio",
      "command": "uvx",
      "args": ["spantruth", "mcp"]
    }
  }
}
```

### Cursor

Verified on 2026-12-03 against <https://cursor.com/docs/mcp>, which now redirects to
<https://docs.grok.com/build/agents-window/mcp>. Put this in `.cursor/mcp.json` in the project, or in
`~/.cursor/mcp.json` for every project:

```json
{
  "mcpServers": {
    "spantruth": {
      "type": "stdio",
      "command": "uvx",
      "args": ["spantruth", "mcp"]
    }
  }
}
```

### Codex

Verified on 2026-12-03 against <https://developers.openai.com/codex/mcp>, which now redirects to
<https://learn.chatgpt.com/docs/extend/mcp?surface=cli>.

```sh
codex mcp add spantruth -- uvx spantruth mcp
```

Or put this in `~/.codex/config.toml`, or in `.codex/config.toml` of a trusted project:

```toml
[mcp_servers.spantruth]
command = "uvx"
args = ["spantruth", "mcp"]
```

### Any other client

The server speaks the MCP stdio transport: one JSON-RPC 2.0 message per line. It implements
`initialize`, `ping`, `tools/list` and `tools/call`, and ignores notifications. A malformed line or
an unknown method gets a JSON-RPC error, and the server keeps serving. It stops when the client
closes stdin.
