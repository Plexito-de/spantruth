"""Tampered request: the provider receives something other than what the app sent."""

import json
import re
import subprocess
from pathlib import Path

import openai
import pytest

from spantruth import bugclasses, checks, scenarios
from spantruth.mockserver import MockServer, base_url


def body(**fields) -> bytes:
    return json.dumps(fields).encode()


ROOT = Path(__file__).resolve().parents[1]
PATH = "/v1/chat/completions"
SENT = body(model="gpt-5-mini", messages=[{"role": "user", "content": "hi"}], stream=True)


def test_the_same_request_passes():
    check = checks.request_check("openai", [(PATH, SENT)], [(PATH, SENT)])
    assert (check.id, check.verdict, check.detail) == ("request.unchanged", "pass", "")


def test_an_emptied_message_list_is_broken():
    emptied = body(model="gpt-5-mini", messages=[], stream=True)
    check = checks.request_check("openai", [(PATH, SENT)], [(PATH, emptied)])
    assert check.verdict == "broken"
    assert check.expected == [{"role": "user", "content": "hi"}] and check.got == []
    assert check.detail == "the library changed the messages that the provider received"


def test_a_field_the_model_does_not_read_is_a_note():
    usage = json.loads(SENT) | {"stream_options": {"include_usage": True}}
    check = checks.request_check("openai", [(PATH, SENT)], [(PATH, json.dumps(usage).encode())])
    assert check.verdict == "pass"
    assert "stream_options" in check.detail


def test_concurrent_calls_in_another_order_pass():
    other = body(model="gpt-5-mini", messages=[{"role": "user", "content": "two"}])
    check = checks.request_check(
        "openai", [(PATH, SENT), (PATH, other)], [(PATH, other), (PATH, SENT)]
    )
    assert check.verdict == "pass"


def test_another_path_is_broken_where_the_path_names_the_model():
    path = "/v1beta/models/gemini-3-flash:generateContent"
    sent = body(contents=[{"role": "user", "parts": [{"text": "hi"}]}])
    check = checks.request_check("gemini", [(path, sent)], [(path.replace("flash", "pro"), sent)])
    assert check.verdict == "broken"
    assert check.detail == "the library changed the path that the provider received"


@pytest.mark.parametrize(
    ("base", "cell"),
    [([], [(PATH, SENT)]), ([(PATH, SENT)], []), ([(PATH, SENT)], [(PATH, SENT), (PATH, SENT)])],
    ids=["no-baseline-request", "no-request", "another-count"],
)
def test_without_the_same_number_of_requests_nothing_is_graded(base, cell):
    assert checks.request_check("openai", base, cell).verdict == "n/a"


@pytest.mark.parametrize(
    ("provider", "field"),
    [
        ("openai", "input"),
        ("openai", "instructions"),
        ("azure", "messages"),
        ("anthropic", "system"),
        ("gemini", "systemInstruction"),
        ("bedrock", "toolConfig"),
    ],
)
def test_each_provider_grades_what_its_model_reads(provider, field):
    check = checks.request_check(
        provider, [(PATH, body(**{field: 1}))], [(PATH, body(**{field: 2}))]
    )
    assert check.verdict == "broken"


def test_every_provider_of_a_scenario_has_its_fields():
    assert {sc.provider for sc in scenarios.SCENARIOS.values()} <= set(checks.MODEL_INPUT)


def test_the_check_is_the_tampered_request_class():
    bug = bugclasses.classify({"id": "request.unchanged", "verdict": "broken"})
    assert bug is not None and (bug.id, bug.name) == ("ST11", "Tampered request")


def test_the_mock_keeps_the_requests_of_each_run_apart():
    sc = scenarios.get("openai/basic")
    with MockServer() as mock:
        for tag, text in (("aaa", "one"), ("bbb", "two")):
            client = openai.OpenAI(
                base_url=base_url(f"{mock.url}/t/{tag}", sc), api_key="x", max_retries=0
            )
            client.chat.completions.create(
                model=sc.request_model, messages=[{"role": "user", "content": text}]
            )
        ((path, sent),) = mock.take("aaa", sc.key)
        assert path == f"/s/{sc.key}/v1/chat/completions"
        assert json.loads(sent)["messages"][0]["content"] == "one"
        assert mock.take("aaa", sc.key) == []
        assert len(mock.take("bbb", sc.key)) == 1


def test_a_field_set_empty_counts_as_left_out():
    gemini = "/v1beta/models/gemini-3-flash:generateContent"
    sent = body(contents=[{"role": "user", "parts": [{"text": "hi"}]}])
    empty = json.dumps(json.loads(sent) | {"generationConfig": {}, "tools": None}).encode()
    check = checks.request_check("gemini", [(gemini, sent)], [(gemini, empty)])
    assert (check.verdict, check.detail) == ("pass", "")


def test_concurrent_calls_pair_up_by_content_for_the_notes():
    one = body(model="m", messages=[{"role": "user", "content": "one"}], user="a")
    two = body(model="m", messages=[{"role": "user", "content": "two"}], user="b")
    check = checks.request_check("openai", [(PATH, two), (PATH, one)], [(PATH, one), (PATH, two)])
    assert (check.verdict, check.detail) == ("pass", "")


def test_each_run_steps_through_its_own_responses():
    sc = next(sc for sc in scenarios.SCENARIOS.values() if len(sc.responses) > 1)
    with MockServer() as mock:
        assert mock.next_response(sc, tag="aaa") == sc.responses[0]
        assert mock.next_response(sc, tag="bbb") == sc.responses[0]
        assert mock.next_response(sc, tag="aaa") == sc.responses[1]


def test_a_sampling_field_is_a_note_not_a_finding():
    changed = json.loads(SENT) | {"stream": False, "temperature": 1, "n": 1}
    check = checks.request_check("openai", [(PATH, SENT)], [(PATH, json.dumps(changed).encode())])
    assert check.verdict == "pass"
    assert check.detail == "other fields changed, not graded: n, stream, temperature"


def test_a_call_that_never_reached_the_provider_says_so():
    check = checks.request_check("openai", [], [])
    assert (check.verdict, check.detail) == ("n/a", "no request reached the provider")


def test_no_text_counts_the_classes():
    # Each new class meant a sweep of "the ten bug classes" through 16 files. Name no count.
    words = re.compile(r"\b(the|one of the) (ten|eleven|twelve)\b|\bten (ways|bug classes)\b", re.I)
    tracked = subprocess.run(
        ["git", "ls-files", "src", "docs", "skills", "README.md"],
        capture_output=True,
        text=True,
        check=True,
        cwd=ROOT,
    ).stdout.split()
    assert len(tracked) > 50
    hits = [
        f"{path}: {m.group(0)}"
        for path in tracked
        if path.endswith((".py", ".md", ".html", ".txt", ".js"))
        for m in words.finditer((ROOT / path).read_text())
    ]
    assert hits == []


def test_a_body_that_is_not_json_is_not_graded():
    check = checks.request_check("openai", [(PATH, SENT)], [(PATH, b"\x1f\x8b gzip")])
    assert (check.verdict, check.detail) == ("n/a", "not compared: a body is not a JSON object")
