# PLAN_FEAT: an upstream issue body for one finding, and a plugin manifest (2026-12-08)

Status: released in 0.8.0. 0.8.1, released on 2026-12-08, builds the source of a package from an
allow-list and cuts local paths (last items of "Found while building"). Parent plan:
[PLAN.md](../PLAN.md).

## Why

A finding from `doctor` or `run` is the start of a fix, and the fix lives in the library's tracker.
Today the user copies the expected and reported values, the versions, the scenario and the command
that reproduces it by hand, from the report or the results file. Each copy loses something: the
Python version, the rule, or the exact versions of the packages next to the library.

The skill ships as a Claude Code plugin without its own manifest. Claude Code loads it through the
marketplace entry, but `claude plugin validate ./skills/spantruth` and the plugin directory need
`.claude-plugin/plugin.json` in the plugin folder, a README there, and a license.

## Decisions

**`spantruth issue` prints, and never posts.** It writes the body to stdout and a short note to stderr
that names the tracker. Rejected: create the issue through the GitHub API, which needs a token, writes
to a repository the user does not own, and sends text the user has not read.

**It reads a results document and runs nothing.** The default is the file `doctor` writes,
`<cache>/results/doctor.json`, and `--results FILE` reads one from `spantruth run`. Rejected: run the
scenario again inside `issue`, which builds an environment and repeats work the user already did.

**A finding is named by its report anchor**, `subject--scenario--check`, which `report.finding_id`
already makes. A unique prefix is enough. With no name, the command lists the findings with their
anchors. Rejected: a number in the list, which changes when a new run adds a finding.

**The reproduce command repeats the command that made the results, at the same versions.**
`report.reproduce` gives `spantruth run --subject X --scenario Y`, which runs spantruth's own pins.
A finding from `doctor` ran at the project's versions and with the Anthropic SDK's own tracing on, as
in an app (`doctor.as_the_app_runs`), so that command can pass where the user's run failed. So:

- A results document records the command that made it: `doctor.grade` sets `"command": "doctor"`,
  and each subject that ran with `ANTHROPIC_OPEN_TELEMETRY` set records `env` with that one value.
  It is the only variable that comes from the user's shell and not from the versions. Both keys are
  additive in `schema/results.schema.json`.
- For a doctor result, the body writes the subject's installed versions as a `requirements.txt` and
  gives `uvx spantruth@X.Y.Z doctor requirements.txt --scenario Y`, with the recorded
  `ANTHROPIC_OPEN_TELEMETRY` value in front.
- For any other result, it gives `uvx spantruth@X.Y.Z run --subject X --scenario Y` with one
  `--with name==version` per installed package of the subject.
- The version is the one in the results document, because the maintainer runs it later, at a newer
  release. A version that is not a release (`0.8.0.dev1`, a local build) gets no pin and a note.
- A subject from a directory has no public command, so the body says that the subject is local.

Rejected: a new `run --env KEY=VALUE` flag, which widens `run` for one caller, when `doctor` on a
pinned requirements file already runs the cell the way the user ran it.

Rejected during the build: `runner.run_subject` records every `env` key of a subject. The base file
holds dummy AWS credentials, and a subject directory that a user wrote can hold a real key. The
body would copy them into a public issue, and the version of spantruth fixes them anyway.

**Only a graded finding of a library becomes an issue.** A control subject has no tracker, and an
`inconclusive` cell is a harness or setup failure, not a library bug. The list leaves both out and
says how many it left out. Naming one of them exits 2 and, for `inconclusive`, points to spantruth's
own tracker. A subject that did not run (it has `error` and no cells) is listed with its error.

**Every value that came from the library under test is in a code span or a code block**, with the
existing `report._code`, and `report._fence` for any text with a newline, because a blank line ends a
code span. A value such as `@name` or a backtick run then cannot mention a user or break the
Markdown. The body stays under GitHub's 65,536 characters: a long detail is cut, and the cut says so.

**The body carries what the maintainer needs and cannot get elsewhere**: the verdict, expected and
reported values (an absent value is written "absent", never a dash; a lost span, which has neither,
shows its detail instead), where the value was read from,
the provider truth of the scenario, the scenario title and provider, the rule and its link, the bug
class link, the subject's versions and env, the Python version, the semantic-conventions commit, and
the date of the results.

**The tracker is the subject's `homepage`.** For a `github.com/<owner>/<repo>` homepage, stderr names
`https://github.com/<owner>/<repo>/issues/new`. Otherwise it names the homepage.

**A finding that `known_issues.toml` already tracks gets a note on stderr** with the URL, the status
and the fixed version, so the user adds to that thread or upgrades. The body still prints, with the
known issue as a related link.

**An exact anchor wins over a prefix**, and a prefix that matches more than one finding lists the
candidates.

**The plugin manifest names the plugin root as the skill directory** (`"skills": ["."]`), so
`SKILL.md` stays where it is and the marketplace entry keeps working. Rejected: move `SKILL.md` to
`skills/spantruth/skills/spantruth/`, which changes the path that the docs and the tests name.

## Acceptance criteria

1. `spantruth issue` with no name lists every graded library finding of the default results file,
   one line each, with its anchor, bug class and library, under a header with the file and its
   date. It says how many control and inconclusive findings it left out, and lists a subject that
   did not run. Check: `uv run pytest -q tests/test_issue.py -k lists`
2. `spantruth issue <anchor or unique prefix>` prints a Markdown body with every item of the
   "carries what the maintainer needs" decision. Check: `uv run pytest -q tests/test_issue.py -k body`
3. The reproduce command of a doctor result runs `doctor` on the subject's versions with the
   recorded self-tracing value, and the one of a run result runs `run` with one `--with` per
   installed package. A development version gets no pin. Check:
   `uv run pytest -q tests/test_issue.py -k reproduce`
4. Text from the library under test cannot leave its code span or block, a blank line included,
   and the body stays under 65,536 characters. Check: `uv run pytest -q tests/test_issue.py -k untrusted`
5. An unknown or ambiguous name, a control or inconclusive finding, and a missing results file exit
   2 with a message that says what to do. The message for a missing file says that `doctor --fast`
   writes no results for the libraries it answers from the table. Check:
   `uv run pytest -q tests/test_issue.py -k "unknown or ambiguous or refuses or missing"`
6. A finding tracked in `known_issues.toml` names its upstream issue on stderr and in the body.
   Check: `uv run pytest -q tests/test_issue.py -k known`
7. `doctor.grade` records `"command": "doctor"` and, for a subject that ran with it set, the value
   of `ANTHROPIC_OPEN_TELEMETRY` in `env`, and the schema accepts both. Check:
   `uv run pytest -q tests/test_doctor.py tests/test_schema.py`
8. A results file from an older spantruth, without `command`, `env`, `overrides` or `ref`, still
   gives a body. Check: `uv run pytest -q tests/test_issue.py -k older`
9. A real results file gives a body for a real finding. Check: local run of
   `uv run spantruth issue --results results/2026-11-03-pinned.json <anchor>`, body read by eye, and
   one real `doctor` run on a small requirements file, then `spantruth issue` on its result.
10. `skills/spantruth/.claude-plugin/plugin.json` exists with name, description, version, author,
    license and `"skills": ["."]`, its version is the package version, and its shared fields equal
    the marketplace entry. Check: `claude plugin validate ./skills/spantruth` prints "Validation
    passed", and `uv run pytest -q tests/test_plugin.py tests/test_packaging.py`
11. The marketplace install still loads the skill. Check: `claude plugin marketplace add` of the
    clone and `claude plugin install spantruth@spantruth` in a throwaway config directory, then
    the installed plugin lists the `spantruth` skill.
12. `skills/spantruth/README.md` has at least 40 words outside code blocks and says what the plugin
    runs and downloads. Check: `uv run pytest -q tests/test_plugin.py -k readme`
13. `SKILL.md` and the doctor text name `spantruth issue`. Check:
    `uv run pytest -q tests/test_plugin.py tests/test_doctor.py`
14. The source of a package is in the body only as a commit of a repository that a built-in subject
    names as its homepage, rebuilt in one form. Every other source is left out. Check:
    `uv run pytest -q tests/test_issue.py -k "source or checkout or public"`
15. The home directory is `~` in every value from the library, also at the end of a sentence.
    Check: `uv run pytest -q tests/test_issue.py -k home`
16. A path into an environment starts at `site-packages` or `node_modules`: an absolute path, a
    relative one, a URL, each path of a list, and a path with a space when it is in quotes or in
    round brackets. A package directory inside an environment stays. Check:
    `uv run pytest -q tests/test_issue.py -k environment`

## Modules

- `src/spantruth/issue.py`: `select(findings, name)` picks one finding or raises with the candidates.
  `body(doc, finding)` renders the Markdown. `main(args)` loads the results, prints the list or the
  body, and returns the exit code.
- `src/spantruth/cli.py`: an `issue` subparser with `name` (optional) and `--results`.
- `skills/spantruth/.claude-plugin/plugin.json` and `skills/spantruth/README.md`.

## Tests

- `tests/test_issue.py`:
  - `test_no_name_lists_the_findings_with_their_anchors`: one line per finding, anchors match.
  - `test_the_body_has_values_versions_rule_and_reproduce`: every section, pinned version.
  - `test_untrusted_library_text_stays_in_code`: a backtick run and `@name` in `detail` and `got`.
  - `test_unknown_name_exits_2`, `test_ambiguous_prefix_lists_the_candidates`,
    `test_missing_results_file_says_to_run_doctor`.
  - `test_known_issue_is_named_on_stderr_and_in_the_body`.
  - `test_a_directory_subject_has_no_public_reproduce_command`.
- `tests/test_plugin.py`: the manifest's version, its shared fields equal the marketplace entry, the
  skills path, and the README length.

## Docs

- `docs/for-app-engineers.md`: a short section after `doctor`, "Report a finding upstream".
- `CHANGELOG.md`, Unreleased: the command and the manifest.
- `CONTRIBUTING.md`, release step 2: the manifest version.

## Found while building, 2026-12-08

- `issue.py` reads results and changes no verdict, so it is in `history.PRESENTATION`. Without
  that, the fingerprint of every library changes, and every entry of the shipped version table
  reads as stale. Checked: with it, 0 of 16 entries read stale.
- The reproduce block of a real body was run in an empty directory, with spantruth 0.7.2 from
  PyPI, and gave the same finding (ST02 on `anthropic/basic`, expected 1, reported 2).
- The code review asked for these, and each has a test that a mutation of the fix turns red:
  - The doctor command runs in `mktemp -d`, so the maintainer's own `requirements.txt` stays.
  - A git install is pinned by its commit (`name @ git+...@sha`). A local checkout is named with no
    path, because the path is on the user's machine, and the command installs the subject's pin.
  - A Node subject from a `latest` run gets `--latest` and a note that today's latest can differ.
  - A spantruth version before 0.3.0, the first one on PyPI, gets no pin and a note.
  - A run of backticks cannot grow a value past `FIELD_LIMIT`: the value is cut to a quarter.
  - An exact anchor wins in every group, so an exact inconclusive anchor refuses.
  - `doctor` records `ANTHROPIC_OPEN_TELEMETRY` for every subject when an Anthropic scenario ran,
    with the base value when doctor did not set it.
- An automated security review of the feature commit found three sources that still reached the
  body: the path of a `git+file` checkout, the user and password of an ssh URL, and a token in a
  URL whose scheme is in capitals. Each source URL is now parsed. One with the scheme http, https,
  ssh or git, with or without a VCS prefix, loses its user and password. Any other source is named
  with no URL, as a local checkout is.
- An independent judge of the 0.8.0 release found three more: a token in a URL query (a presigned
  link), the path of a directory subject, and the home directory in a traceback from the library.
  Fixed in 0.8.1: such a URL is left out, a directory subject is "a local directory", and the home
  directory becomes `~`. Each has a test that a mutation of the fix turns red.
- A second judge found that a directory subject still named the project through its title, its
  packages and its homepage, and that a URL on a company's own git host passed in full. So 0.8.1
  refuses a finding of a directory subject, as it refuses a control (both have no upstream tracker),
  keeps a URL only on a public forge (github.com, gitlab.com, bitbucket.org, codeberg.org,
  files.pythonhosted.org), and replaces the home directory only as a whole path part.
- A third judge said FIX again, and the loop stops after three FIX rounds. Three items are open:
  1. A URL on github.com that carried a token still names a private organization, repository and
     commit after the user and password are gone. A token in the URL suggests a private repository.
  2. Removing the `git` user of an ssh URL breaks the install command in the reproduce block.
  3. An automated security review of 3ef83cd: the home directory at the end of a sentence
     (`/home/ann.`) is not replaced, because the pattern stops at a following dot.
  Three rounds of new holes show that a deny-list is the wrong approach for a source URL. Proposed
  next step: keep a URL only when it points at a repository that a built-in subject names as its
  homepage (each is a public GitHub repository), keep the `git` user of an ssh URL, and withhold
  every other URL. Replace the home directory unless a path character follows it, where a dot or
  hyphen counts only when another path character comes after it.
- 0.8.1 takes that step, in a stricter form. Measured first: the 0.8.0 release from PyPI, run on
  seven crafted results files, printed the token of a URL query, a body for a directory subject, the
  home directory, the name of a private organization and of a company host, and an ssh URL without
  its `git` user.
  - **The source is rebuilt, never copied.** `_public_repos` reads the homepage of every built-in
    subject. A source stays only when it is `git+https` or `git+ssh` on github.com, names one of
    those repositories, and pins a commit in hex, with at most a `subdirectory`. The body then
    writes `git+https://github.com/<owner>/<repository>@<commit>`, with the owner and the
    repository from spantruth's own table. So the only text of the user in it is a commit hash and
    a directory of a public repository. An ssh source becomes the https form of the same commit,
    which anybody can install. `uv pip freeze` prints a git source with its full commit
    (measured with uv on `pypa/sampleproject@main`), so a branch name never arrives here.
  - Every other source is left out: a fork, another host, an archive link, a wheel link, a query, a
    port. The package is then named alone, as a local checkout is. A version with a local label
    (`1.2.3+acme.7`) is left out the same way: it marks a private build.
  - **The home directory** becomes `~` unless a letter, a digit or an underscore follows it, so
    `/home/ann.` and `/home/ann-old` lose the name and `/home/anna` stays. The resolved home
    directory is replaced too, for a home directory behind a symbolic link.
  - **A path into an environment starts at `site-packages` or `node_modules`.** The cache can be
    outside the home directory (`--cache`, `XDG_CACHE_HOME`), and the directories in front of an
    environment say where it is, never what the library did.
  - Rejected: a longer deny-list (three rounds found a new hole each time), and a copy of the
    user's URL after a check of each part (one unchecked part is a new hole; a rebuilt URL has no
    unchecked part).
  - The docs say what is left: a traceback can name another directory of the machine, for example
    a temporary directory, and the body is printed for the user to read before it is filed.
  - A fourth judge, fresh, answered `JUDGE: SHIP` on that state (`b4c4ae6`) after its own inputs and
    after three mutations of the fix each turned tests red. Two of its wishes are closed after
    it: a quoted path with a space, and each path of a list (`a:b`), are cut at the environment
    too. Two stay open: a Windows `file:///C:/Users/...` address is not replaced (no Windows
    support is claimed), and no test fails when `doctor` starts to record a git source, which its
    requirements reader would treat as unpinned in the reproduce block.
  - A fifth judge, fresh, answered `JUDGE: SHIP` on `7839a90` and found that its split at every
    colon kept the host of a URL with a port and left a Windows drive in front of the cut. A
    reading of the same code found more: the cut started at the first slash of a word, so a
    relative path lost its slash (`venv/lib/site-packages` became `venvsite-packages`), and a
    quoted path was cut twice, which joined two nested `node_modules`.
  - **The cut is now one rule, applied once.** A text is read as paths in quotes, paths in round
    brackets and words. For each package directory, the cut starts at the first path start in
    front of it (`/`, `~/`, a drive, the first slash of a URL), else after the last separator,
    else at the start of a relative path. With none of them between two package directories, the
    second one is inside the first and stays. On the 2,288 strings of the 32 recorded results the
    output is the same as before.
  - Rejected: a walk back over white space to the last absolute path of the line. It covers a
    path with a space outside quotes, and it also removes the text between an endpoint
    (`POST /v1/messages`) and a relative path after it.
  - Not covered: a path with a space outside quotes and brackets keeps the directories in front
    of the space (`/opt/Acme site-packages/x.py`). The docs say that a traceback can name another
    directory.
  - A sixth judge, fresh, answered `JUDGE: SHIP` on `8cb4009` after 31 inputs of its own (Python
    tracebacks and warnings, pytest lines, pip and npm errors, Node.js stacks, Windows and UNC
    paths). 9 of the 12 new cases fail on the code before. Three of its wishes stay open, and each
    removes too much or is rare: in quotes, the text in front of the path goes with the
    directories; a path with a round bracket in a name (`/srv/a (copy)/node_modules`) keeps the
    part in front of the bracket; so does a path with an apostrophe in double quotes.
  - **0.8.1 is released** (tag `v0.8.1` on `8cb4009`). The proof ran on the wheel from PyPI: seven
    results files, each with one private thing in it (the token of a URL query, a private
    organization, a company host, the home directory in two forms, an ssh source, a directory
    subject), gave 0 lines with that thing, and the directory subject gave exit 2. The 0.8.0 wheel
    prints the private thing for each of the files. One real run with a package from a commit of
    a built-in repository gave a body whose reproduce command found the same two findings in a
    fresh cache.

