# spantruth

spantruth checks the telemetry of your LLM instrumentation against the provider wire: token counts,
spans that never end, double spans and errors that report OK. The full documentation is in the
[spantruth repository](https://github.com/Plexito-de/spantruth).

This npm package is a small starter. It runs the spantruth command line tool, which is written in
Python, through `uvx`. The results are the same as from `uvx spantruth`.

## Requirements

- Node.js 18 or later, for `npx`.
- [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings `uvx`. uv downloads
  spantruth and a Python for it on the first run.

## Use

```sh
npx spantruth doctor
```

`doctor` reads Python dependency files today. To check the Vercel AI SDK, run its subject:

```sh
npx spantruth run --subject vercel-ai
```

Every argument goes to spantruth unchanged, and the command exits with spantruth's exit code. Run
`npx spantruth --help` for the commands.

If `uvx` is not on your `PATH`, the command stops with exit code 127 and tells you how to install uv.
