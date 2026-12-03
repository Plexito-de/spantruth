"""`spantruth mcp`: doctor and the bug classes as tools for a coding agent, over MCP on stdio.

The transport is the MCP stdio transport: one JSON-RPC 2.0 message per line on stdin and stdout,
and nothing else on stdout. It is written by hand, because three methods do not need a framework
and its dependencies in a tool that promises no network after install.

The `doctor` tool answers from the version table that ships with spantruth, like `doctor --fast`.
It never builds an environment and never reads the network. It names the libraries the table
cannot answer, so the agent can tell the user to run `spantruth doctor` for them.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

from . import __version__, bugclasses, doctor, history

# The newest first. The methods here are the same in each, so the server speaks the client's.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

TOOLS = [
    {
        "name": "doctor",
        "description": (
            "Read the dependency files of a Python project (a lock file, requirements*.txt or "
            "pyproject.toml) and say what its LLM instrumentation library versions get wrong, "
            "from the version table that ships with spantruth. It never runs the project and "
            "never reads the network. Returns JSON. exit_code: 0 no problem found, 1 a problem "
            "found, 2 nothing to check, 3 something was not checked (see not_in_table and next)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "The project directory, or one dependency file.",
                }
            },
            "required": ["path"],
        },
    },
    {
        "name": "bug_classes",
        "description": (
            "The ten ways LLM telemetry goes wrong, as spantruth names them: id, name, summary, "
            "and the remedy an application can apply today. Returns JSON."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class RpcError(Exception):
    """A request that gets a JSON-RPC error object, not a result."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def doctor_doc(path: str) -> dict[str, Any]:
    """What `doctor --fast` knows without a run, as one JSON document.

    A library the table cannot answer goes to `not_in_table`, and the exit code is then 3, never
    0, because a library that nobody checked is not a clean result.
    """
    found = doctor.read_versions(Path(path))
    selected = doctor.match(found.versions)
    table = history.load()
    ids = doctor.scenario_ids(found.versions)
    if table is None:
        answered, missing, notes = [], [s.name for s in selected], []
    else:
        answered, missing, notes = history.answer(table, selected, found.versions, ids)
    rows = [p for s in answered for p in s["packages"]]
    if not selected:
        code = 2
    elif any(p["setup_failed"] for p in rows) or missing:
        code = 3
    else:
        code = 1 if any(p["failing"] for p in rows) else 0
    doc: dict[str, Any] = {
        "source": found.source,
        "table": table and {"created": table["created"], "spantruth": table["spantruth"]},
        "exit_code": code,
        "answered": answered,
        "not_in_table": missing,
        "notes": notes,
        "uncovered": doctor.uncovered(found.versions),
    }
    if missing:
        doc["next"] = (
            f"Run `spantruth doctor {path}` to check {', '.join(missing)}. It builds an "
            "environment per library, which takes about a minute the first time."
        )
    return doc


def bug_classes_doc() -> list[dict[str, str]]:
    return [
        {"id": c.id, "name": c.name, "summary": c.summary, "remedy": c.remedy}
        for c in bugclasses.CLASSES
    ]


def _text(value: Any, is_error: bool = False) -> dict[str, Any]:
    text = value if isinstance(value, str) else json.dumps(value, indent=1)
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


def _call_doctor(arguments: dict[str, Any]) -> dict[str, Any]:
    path = arguments.get("path")
    if not isinstance(path, str) or not path:
        raise RpcError(INVALID_PARAMS, "doctor needs `path`, a directory or a dependency file")
    try:
        return _text(doctor_doc(path))
    except (doctor.DoctorError, history.HistoryError) as exc:
        # The project is the problem, not the request, so the agent reads why as a tool result.
        return _text(f"spantruth: {exc}", is_error=True)


TOOL_CALLS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "doctor": _call_doctor,
    "bug_classes": lambda _: _text(bug_classes_doc()),
}


def _initialize(params: dict[str, Any]) -> dict[str, Any]:
    asked = params.get("protocolVersion")
    return {
        "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": {"name": "spantruth", "version": __version__},
    }


def _tools_call(params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if name not in TOOL_CALLS:
        raise RpcError(INVALID_PARAMS, f"unknown tool: {doctor._line(name)}")
    if not isinstance(arguments, dict):
        raise RpcError(INVALID_PARAMS, "`arguments` must be an object")
    # A library or a reader that prints would break the stream, so stdout goes to stderr here.
    with contextlib.redirect_stdout(sys.stderr):
        return TOOL_CALLS[name](arguments)


METHODS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "initialize": _initialize,
    "ping": lambda _: {},
    "tools/list": lambda _: {"tools": TOOLS},
    "tools/call": _tools_call,
}


def _error(id: Any, code: int, message: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": id, "error": {"code": code, "message": message}})


def handle(line: str) -> str | None:
    """The answer to one line from the client, or None for a notification or an empty line.

    A batch (a JSON array) gets an array of answers: MCP 2025-03-26 allowed batches, and a client
    may still negotiate that version.
    """
    if not line.strip():
        return None
    try:
        message = json.loads(line)
    except (ValueError, RecursionError) as exc:
        return _error(None, PARSE_ERROR, f"parse error: {type(exc).__name__}")
    if isinstance(message, list):
        if not message:
            return _error(None, INVALID_REQUEST, "an empty batch")
        answers = [a for a in map(_answer, message) if a is not None]
        return "[" + ",".join(answers) + "]" if answers else None
    return _answer(message)


def _answer(message: Any) -> str | None:
    """The answer to one request object, or None for a notification."""
    if not isinstance(message, dict):
        return _error(None, INVALID_REQUEST, "a request is one JSON object")
    id = message.get("id")
    method = message.get("method")
    if not isinstance(method, str):
        return _error(id, INVALID_REQUEST, "a request needs a `method`")
    if "id" not in message:
        return None  # A notification, such as notifications/initialized, gets no answer.
    params = message.get("params") or {}
    try:
        if method not in METHODS:
            raise RpcError(METHOD_NOT_FOUND, f"method not found: {doctor._line(method)}")
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "`params` must be an object")
        result = METHODS[method](params)
    except RpcError as exc:
        return _error(id, exc.code, str(exc))
    except Exception as exc:  # A bug in one call must not end the session.
        return _error(id, INTERNAL_ERROR, f"{type(exc).__name__}: {exc}")
    return json.dumps({"jsonrpc": "2.0", "id": id, "result": result})


def serve(stdin: IO[str] | None = None, stdout: IO[str] = sys.stdout) -> int:
    """Answer each line until the client closes stdin. That is how a client ends the session.

    Bytes that are not UTF-8 become U+FFFD, so the line gets a parse error, not a crash.
    """
    if stdin is None:
        stdin = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8", errors="replace")
    for line in stdin:
        out = handle(line)
        if out is not None:
            stdout.write(out + "\n")
            stdout.flush()
    return 0
