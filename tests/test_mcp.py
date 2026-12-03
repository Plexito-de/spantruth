"""`spantruth mcp`: a coding agent asks doctor and reads the bug classes over MCP on stdio."""

import io
import json
import subprocess
import sys

import pytest
from test_history import fast_table

from spantruth import bugclasses, doctor, history, mcp


def ask(method, params=None, id=1):
    """One request as a client sends it: a JSON object on one line."""
    message = {"jsonrpc": "2.0", "id": id, "method": method}
    if params is not None:
        message["params"] = params
    return json.dumps(message)


def reply(line):
    out = mcp.handle(line)
    assert out is not None and "\n" not in out
    return json.loads(out)


def tool_text(response):
    (content,) = response["result"]["content"]
    assert content["type"] == "text"
    return json.loads(content["text"])


def test_initialize_answers_with_the_clients_protocol_version_and_the_tools_capability():
    got = reply(ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}))
    result = got["result"]
    assert got["id"] == 1
    assert result["protocolVersion"] == "2025-06-18"
    assert result["serverInfo"]["name"] == "spantruth"
    assert "tools" in result["capabilities"]


def test_initialize_with_an_unknown_version_answers_with_the_latest_one():
    got = reply(ask("initialize", {"protocolVersion": "1999-01-01", "capabilities": {}}))
    assert got["result"]["protocolVersion"] == mcp.PROTOCOL_VERSIONS[0]


def test_a_notification_gets_no_answer():
    assert mcp.handle(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})) is None


def test_ping_answers_an_empty_result():
    assert reply(ask("ping", id=7)) == {"jsonrpc": "2.0", "id": 7, "result": {}}


def test_tools_list_names_doctor_and_bug_classes_with_input_schemas():
    tools = reply(ask("tools/list"))["result"]["tools"]
    assert [t["name"] for t in tools] == ["doctor", "bug_classes"]
    for t in tools:
        assert t["description"]
        assert t["inputSchema"]["type"] == "object"
    assert tools[0]["inputSchema"]["required"] == ["path"]


def test_bug_classes_lists_the_ten_classes_with_their_remedy():
    got = tool_text(reply(ask("tools/call", {"name": "bug_classes", "arguments": {}})))
    assert [c["id"] for c in got] == [c.id for c in bugclasses.CLASSES]
    assert len(got) == 10
    first = bugclasses.CLASSES[0]
    assert got[0] == {
        "id": first.id,
        "name": first.name,
        "summary": first.summary,
        "remedy": first.remedy,
    }


@pytest.mark.parametrize(
    ("line", "code"),
    [
        ("{not json", -32700),
        ("[]", -32600),
        ('{"jsonrpc": "2.0", "id": 3}', -32600),
        ('"a string"', -32600),
        (ask("resources/list"), -32601),
        (ask("tools/call", {"name": "rm", "arguments": {}}), -32602),
        (ask("tools/call", {"name": "doctor", "arguments": {}}), -32602),
        (ask("tools/call", {"name": "doctor", "arguments": {"path": 5}}), -32602),
    ],
)
def test_a_bad_request_gets_a_json_rpc_error(line, code):
    got = reply(line)
    assert got["error"]["code"] == code
    assert got["error"]["message"]


def call_doctor(path):
    return reply(ask("tools/call", {"name": "doctor", "arguments": {"path": str(path)}}))


def test_doctor_answers_from_the_version_table(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text(
        "openinference-instrumentation-anthropic==3.2.0\nanthropic==2.4.0\n"
    )
    monkeypatch.setattr(history, "load", lambda path=None: fast_table())
    monkeypatch.setattr(doctor, "grade", lambda *a, **k: pytest.fail("built an environment"))
    response = call_doctor(tmp_path)
    assert response["result"]["isError"] is False
    got = tool_text(response)
    assert got["source"] == "requirements.txt"
    assert got["exit_code"] == 1
    assert got["not_in_table"] == []
    (subject,) = got["answered"]
    (row,) = subject["packages"]
    assert row["failing"] == {"anthropic/stream-early-exit": {"span.ended": "ST01"}}


def test_doctor_names_what_the_table_lacks_and_never_runs_it(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("logfire==5.4.0\nanthropic==2.4.0\n")
    monkeypatch.setattr(history, "load", lambda path=None: fast_table())
    monkeypatch.setattr(doctor, "grade", lambda *a, **k: pytest.fail("built an environment"))
    got = tool_text(call_doctor(tmp_path))
    assert got["not_in_table"] == ["logfire"]
    assert got["exit_code"] == 3  # Not every library was checked, so this is no clean result.
    assert "spantruth doctor" in got["next"]


def test_doctor_with_nothing_to_check_says_so_with_exit_code_2(tmp_path):
    (tmp_path / "requirements.txt").write_text("rich==14.0.0\n")
    got = tool_text(call_doctor(tmp_path))
    assert got["exit_code"] == 2
    assert got["answered"] == [] and got["not_in_table"] == []


def test_doctor_on_a_missing_directory_is_a_tool_error_not_a_protocol_error(tmp_path):
    response = call_doctor(tmp_path / "nope")
    assert response["result"]["isError"] is True
    assert "no such file or directory" in response["result"]["content"][0]["text"]


def test_a_scripted_stdio_session_keeps_serving_after_a_bad_line(tmp_path):
    (tmp_path / "requirements.txt").write_text("rich==14.0.0\n")
    lines = [
        ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}}, id=1),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        ask("tools/list", id=2),
        "{this is not json",
        ask("tools/call", {"name": "bug_classes", "arguments": {}}, id=3),
        ask("no/such/method", id=4),
        "",
        ask("ping", id=5),
        ask("tools/call", {"name": "doctor", "arguments": {"path": str(tmp_path)}}, id=6),
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "spantruth.cli", "mcp"],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    out = [json.loads(line) for line in proc.stdout.splitlines()]
    assert len(out) == 7  # No answer to the notification or to the empty line.
    by_id = {m["id"]: m for m in out}
    assert by_id[1]["result"]["serverInfo"]["name"] == "spantruth"
    assert [t["name"] for t in by_id[2]["result"]["tools"]] == ["doctor", "bug_classes"]
    assert by_id[None]["error"]["code"] == -32700
    assert len(tool_text(by_id[3])) == 10
    assert by_id[4]["error"]["code"] == -32601
    assert by_id[5]["result"] == {}
    assert tool_text(by_id[6])["exit_code"] == 2


def test_deep_nesting_is_a_parse_error_not_a_crash() -> None:
    out = mcp.handle("[" * 100_000 + "]" * 100_000)
    assert out is not None
    answer = json.loads(out)
    assert answer["error"]["code"] == mcp.PARSE_ERROR


def test_a_batch_gets_an_array_of_answers() -> None:
    batch = [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "nope"},
    ]
    out = mcp.handle(json.dumps(batch))
    assert out is not None
    answers = json.loads(out)
    assert [a["id"] for a in answers] == [1, 2]
    assert "result" in answers[0] and answers[1]["error"]["code"] == mcp.METHOD_NOT_FOUND


def test_bytes_that_are_not_utf8_get_a_parse_error() -> None:
    raw = io.TextIOWrapper(io.BytesIO(b"\xff\xfe{\n"), encoding="utf-8", errors="replace")
    out = io.StringIO()
    mcp.serve(raw, out)
    assert json.loads(out.getvalue())["error"]["code"] == mcp.PARSE_ERROR
