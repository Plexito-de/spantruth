"""The repository is a Claude Code plugin marketplace that ships the spantruth skill."""

import json
import re
from pathlib import Path

import spantruth

REPO = Path(__file__).resolve().parents[1]
MARKETPLACE = json.loads((REPO / ".claude-plugin" / "marketplace.json").read_text())


def _plugin():
    (plugin,) = MARKETPLACE["plugins"]
    return plugin


def test_the_plugin_source_is_the_skill_directory():
    # A relative source with SKILL.md at its root loads as one skill, and an install copies only
    # that directory, not the whole repository.
    source = REPO / _plugin()["source"]
    assert source == REPO / "skills" / "spantruth"
    assert (source / "SKILL.md").is_file()


def test_the_plugin_version_is_the_package_version():
    # Claude Code keeps users on the version in the entry until it changes, so a release that
    # does not move it would never reach them.
    assert _plugin()["version"] == spantruth.__version__


def test_the_skill_states_the_version_it_runs_once():
    # The Claude plugin directory refuses commands in a plugin's text, so the skill names its
    # one command on one line, and an appeal defends that line.
    skill = (REPO / "skills" / "spantruth" / "SKILL.md").read_text()
    runner_lines = [line for line in skill.splitlines() if re.search(r"\buvx\b", line)]
    assert len(runner_lines) == 1, runner_lines
    assert re.findall(r"uvx spantruth@([0-9][^ ]*) ", skill) == [spantruth.__version__]


def test_the_install_names_are_the_documented_ones():
    # The docs tell users to run `/plugin install spantruth@spantruth`.
    assert MARKETPLACE["name"] == "spantruth"
    assert _plugin()["name"] == "spantruth"


def _keys(value, prefix=""):
    """Every key in a JSON value, alone and as a path with `[]` for a list item."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield f"{prefix}{key}"
            yield from _keys(inner, f"{prefix}{key}.")
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item, prefix.rstrip(".") + "[].")


def test_every_field_the_skill_names_is_in_the_doctor_json(monkeypatch):
    # The skill tells an agent which fields of `doctor --json` to read. A field that this version
    # does not print sends the agent after nothing.
    from test_doctor import FIXED, REPORTED, result_doc

    from spantruth import doctor, report

    monkeypatch.setattr(report, "known_issues", lambda: [FIXED, REPORTED])
    summary = doctor.summarize(result_doc())
    uncovered = doctor.uncovered({"crewai": "1.0"})
    assert uncovered, "the uncovered table has no crewai entry"
    document = {"source": "", "results": "", "exit_code": 1, "subjects": summary}
    printed = set(_keys({**document, "uncovered": uncovered}))
    assert "subjects[].classes[].upstream_issues[].status" in printed

    skill = (REPO / "skills" / "spantruth" / "SKILL.md").read_text()
    section = skill[skill.index("## A project that uses") : skill.index("## A wrapper")]
    named = set(re.findall(r"`([a-z_]+(?:\[\]\.[a-z_]+)*)`", section))
    assert named, "the skill names no field"
    assert named <= printed, sorted(named - printed)


SKILL_DIR = REPO / "skills" / "spantruth"


def _manifest():
    return json.loads((SKILL_DIR / ".claude-plugin" / "plugin.json").read_text())


def test_the_plugin_has_a_manifest_that_matches_its_marketplace_entry():
    # The plugin directory lists a plugin by its own manifest. Two copies of one fact drift, so
    # every field that both carry is equal.
    manifest = _manifest()
    shared = set(manifest) & set(_plugin())
    assert {"name", "description", "version", "author", "license"} <= shared
    assert {key: manifest[key] for key in shared} == {key: _plugin()[key] for key in shared}
    # The skill is SKILL.md at the plugin root, not in a skills/ directory under it.
    assert manifest["skills"] == ["."]


def _prose(markdown):
    return re.sub(r"(?ms)^```.*?^```", "", markdown)


def test_the_plugin_readme_says_what_the_plugin_runs():
    readme = (SKILL_DIR / "README.md").read_text()
    assert len(_prose(readme).split()) >= 40
    for fact in ("Python Package Index", "no API key", f"spantruth {spantruth.__version__} "):
        assert fact in readme, fact


def test_the_skill_names_the_issue_command():
    skill = (SKILL_DIR / "SKILL.md").read_text()
    section = skill[skill.index("## Reporting a finding upstream") :]
    assert "`issue` with that anchor" in section


# The Claude plugin directory refuses a plugin whose text has these, in any file. Its matcher is
# not public: this list is the words its refusal named, so a pass proves only that they are gone.
# The one pinned command line of SKILL.md is the exception, which an appeal defends.
DIRECTORY_FLAGS = {
    "install step": r"(?i)\binstall",
    "package manager": r"(?i)\b(npm|npx|pip|pipx|poetry|brew|uv)\b",
    "variable": r"\$\{?[A-Za-z_]",
    "settings file": (
        r"(?i)\.mcp\.json|pyproject\.toml|requirements|\.venv|\.env\b|uv\.toml|settings\.json"
    ),
    "agent file": r"CLAUDE\.md|AGENTS\.md",
    "hook name": r"SessionStart|PreToolUse|PostToolUse|UserPromptSubmit",
    "Claude Code option": r"--allowedTools|--dangerously",
    "character code": r"&#?\w+;",
    "slash command": r"(?m)(^|\s)/plugin\b",
    "link that is not [text](target)": r"<https?://|\]\([^)]*\s[^)]*\)",
}
LINK_FIELDS = {
    "url",
    "homepage",
    "repository",
    "documentationUrl",
    "supportUrl",
    "privacyPolicyUrl",
}


def _plugin_texts():
    texts = {
        path.relative_to(SKILL_DIR).as_posix(): path.read_text()
        for path in sorted(SKILL_DIR.rglob("*"))
        if path.suffix in {".md", ".json"}
    }
    assert {"SKILL.md", "README.md", ".claude-plugin/plugin.json"} <= set(texts)
    return texts


def _strings(value, key=""):
    """Every string in a JSON value, with the key it is under."""
    if isinstance(value, dict):
        for inner_key, inner in value.items():
            yield from _strings(inner, inner_key)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item, key)
    elif isinstance(value, str):
        yield key, value


def test_the_plugin_text_passes_the_directory_word_check():
    found = []
    for name, text in _plugin_texts().items():
        for line in text.splitlines():
            if name == "SKILL.md":
                # The one pinned command is exempt, and the rest of its line is not.
                line = re.sub(r"uvx spantruth@[0-9.]+ ", "", line)
            for flag, pattern in DIRECTORY_FLAGS.items():
                if re.search(pattern, line):
                    found.append(f"{name}: {flag}: {line.strip()}")
            if re.search(r"\buvx\b", line):
                found.append(f"{name}: package runner: {line.strip()}")
            if name.endswith(".md") and re.search(r"(?<![(<])https?://", line):
                found.append(f"{name}: bare web address: {line.strip()}")
    assert not found, "\n".join(found)


def test_the_plugin_has_web_addresses_only_where_an_update_allows_them():
    # Once the plugin is live, a web address can stop an update that changes its text, unless
    # it is in the top-level README or in a link field.
    texts = _plugin_texts()
    assert not re.search(r"https?://", texts["SKILL.md"])
    manifest = json.loads(texts[".claude-plugin/plugin.json"])
    outside = [(k, v) for k, v in _strings(manifest) if "http" in v and k not in LINK_FIELDS]
    assert not outside, outside
