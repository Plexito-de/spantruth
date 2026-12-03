#!/usr/bin/env node
// Run the spantruth Python CLI through uvx, with every argument as given.
// spantruth is one implementation, in Python. This package only starts it, so `npx spantruth`
// and `uvx spantruth` give the same results.
"use strict";

const { spawnSync } = require("node:child_process");

const UV_INSTALL = "https://docs.astral.sh/uv/getting-started/installation/";

const result = spawnSync("uvx", ["spantruth", ...process.argv.slice(2)], { stdio: "inherit" });

if (result.error && result.error.code === "ENOENT") {
  console.error(
    "spantruth: this package runs the spantruth Python CLI with uvx, and uvx is not on PATH.\n" +
      `Install uv, which brings uvx: ${UV_INSTALL}`
  );
  process.exit(127);
}
if (result.error) {
  console.error(`spantruth: could not start uvx: ${result.error.message}`);
  process.exit(1);
}
// A signal ends uvx with no status. Exit as a shell reports it: 128 plus the signal number.
process.exit(result.status ?? 128 + (require("node:os").constants.signals[result.signal] ?? 0));
