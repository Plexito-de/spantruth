"""The site's pages beside the report: upstream fixes, one page per bug class, the sitemap."""

import json
import re
import struct
from html import escape
from pathlib import Path

from test_report import doc

from spantruth import bugclasses, cli, expectations, report, rules, site, subjects

HOSTILE = "<script>alert(1)</script>"


def fixed(**extra):
    return {
        "subject": "lib",
        "scenarios": ["anthropic/stream-early-exit"],
        "check": "span.ended",
        "status": "fixed-upstream",
        "url": "https://github.com/acme/lib/issues/12",
        "reported_by": "alice",
        "reported_on": "2026-10-04",
        "fix_url": "https://github.com/acme/lib/pull/15",
        "fixed_by": "bob",
        "fixed_on": "2026-10-12",
        "fixed_in": ["lib-anthropic>=3.1.0"],
        "note": "",
        **extra,
    }


def test_the_fixes_page_credits_who_reported_and_who_fixed():
    page = site.render_fixes([fixed()])
    assert "alice" in page and "bob" in page
    assert 'href="https://github.com/acme/lib/pull/15"' in page
    assert "lib#15" in page and "lib#12" in page
    assert "lib-anthropic 3.1.0" in page
    assert "8 days" in page
    assert "Ghost span" in page


def test_the_fixes_page_lists_only_fixed_issues_newest_first():
    older = fixed(url="https://github.com/acme/lib/issues/1", fixed_on="2026-10-05")
    open_issue = {**fixed(url="https://github.com/acme/lib/issues/9"), "status": "reported"}
    page = site.render_fixes([older, open_issue, fixed()])
    assert "lib#9" not in page
    assert page.index("lib#12") < page.index("lib#1<")


def test_the_fixes_page_says_one_day_and_escapes_every_value():
    page = site.render_fixes([fixed(fixed_by=HOSTILE, fixed_on="2026-10-05", note=HOSTILE)])
    assert HOSTILE not in page
    assert "1 day" in page and "1 days" not in page


def test_the_fixes_page_has_its_own_title_canonical_and_preview():
    page = site.render_fixes([fixed()])
    assert "<title>Telemetry bugs fixed upstream, with credit</title>" in page
    assert '<link rel="canonical" href="https://plexito-de.github.io/spantruth/fixes.html">' in page
    assert 'property="og:title"' in page and 'property="og:description"' in page
    assert 'property="og:url"' in page
    assert "<script" not in page and "src=" not in page


def test_the_shipped_fixes_render():
    page = site.render_fixes(report.known_issues())
    assert "PabloPardoGarcia" in page and "satyadevai" in page


def test_the_report_and_the_bug_page_link_the_fixes_page():
    assert 'href="fixes.html"' in report.html(doc())
    assert 'href="fixes.html"' in report.bugs_html(doc())


def test_the_bugs_option_writes_the_fixes_page_beside_the_bug_page(tmp_path):
    results = tmp_path / "r.json"
    results.write_text(json.dumps(doc()))
    assert cli.main(["report", str(results), "--bugs", str(tmp_path / "site" / "bugs.html")]) == 0
    assert "fixed upstream" in (tmp_path / "site" / "fixes.html").read_text()
    assert "Choose a library" in (tmp_path / "site" / "choose.html").read_text()
    assert "Streamed output tokens" in (tmp_path / "site/bugs/phantom-tokens.html").read_text()
    assert "bugs/ghost-span.html" in (tmp_path / "site" / "sitemap.xml").read_text()


def test_every_class_has_a_page_with_a_title_and_description_that_fit_a_search_result():
    assert set(bugclasses.PAGES) == set(bugclasses.BY_ID)
    for c in bugclasses.CLASSES:
        page = bugclasses.PAGES[c.id]
        assert 10 <= len(page.symptom) <= 60, page.symptom
        assert 70 <= len(site.class_description(c)) <= 160, c.id
        assert page.cause and page.fix


def test_a_class_page_names_each_library_and_version_that_shows_it():
    d = doc()
    d["subjects"]["lib"]["versions"] = {"lib-anthropic": "1.0", "x": HOSTILE}
    page = site.render_class(d, bugclasses.BY_ID["ST04"], [])
    assert "<title>Streamed output tokens too high in LLM traces</title>" in page
    assert "lib-anthropic 1.0" in page
    assert "In the run of October 10, 2026, at the pinned versions" in page
    assert HOSTILE not in page and "&lt;script&gt;" in page
    anchor = report.finding_id("lib", "anthropic/stream", "output_tokens")
    assert f'href="../index.html#{anchor}"' in page
    assert "uvx spantruth doctor" in page
    assert "rank" not in page.lower()


def test_a_class_page_says_when_the_run_did_not_show_it():
    page = site.render_class(doc(), bugclasses.BY_ID["ST08"], [])
    assert "at the pinned versions, with spantruth 0.1.0, no library shows it" in page
    assert "control-honest" not in page


def test_a_class_page_has_its_canonical_address_and_link_preview():
    page = site.render_class(doc(), bugclasses.BY_ID["ST01"], [])
    url = "https://plexito-de.github.io/spantruth/bugs/ghost-span.html"
    assert f'<link rel="canonical" href="{url}">' in page
    assert f'<meta property="og:url" content="{url}">' in page
    assert 'name="description"' in page and 'property="og:image"' in page
    assert "<script" not in page and "src=" not in page


def test_a_class_page_links_the_upstream_fixes_of_its_class():
    page = site.render_class(doc(), bugclasses.BY_ID["ST01"], report.known_issues())
    assert 'href="../fixes.html#openinference-3930"' in page
    assert "openinference-instrumentation-anthropic 3.1.0" in page


def test_the_bug_page_links_each_class_page():
    page = report.bugs_html(doc())
    for c in bugclasses.CLASSES:
        assert f'href="bugs/{bugclasses.slug(c)}.html"' in page


def test_the_sitemap_lists_every_page_by_its_full_address():
    xml = site.sitemap()
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    for path in (
        "index.html",
        "bugs.html",
        "fixes.html",
        "choose.html",
        "method.html",
        "check.html",
        "receipts.html",
        "bugs/false-ok.html",
    ):
        assert f"<loc>https://plexito-de.github.io/spantruth/{path}</loc>" in xml


def test_the_method_page_explains_every_planted_fault():
    source = (subjects.SUBJECTS / "control-faulty" / "instrument.py").read_text()
    faults = re.findall(r'^\s+"([a-z-]+)",$', source, re.M)
    assert len(faults) >= 5
    assert set(faults) == set(site.FAULTS)
    expected = expectations.load(subjects.SUBJECTS / "control-faulty" / "expected.toml")
    planted = {c for found in expected.values() for c in found}
    assert planted == {c for _, checks in site.FAULTS.values() for c in checks}
    page = site.render_method(doc(), [])
    assert f"make {len(planted)} of the {len(rules.RULES)} checks fail on purpose" in page
    for fault in faults:
        assert f"<code>{fault}</code>" in page


def test_the_method_page_shows_the_rule_behind_every_check():
    page = site.render_method(doc(), [])
    for check, (_, url) in rules.RULES.items():
        assert f"<code>{check}</code>" in page
        if url:
            assert f'href="{url}"' in page


def test_the_method_page_counts_the_planted_faults_from_the_expectation_file():
    expected = expectations.load(subjects.SUBJECTS / "control-faulty" / "expected.toml")
    checks = sum(len(v) for v in expected.values())
    page = site.render_method(doc(), [])
    assert f"{checks} failing checks in {len(expected)} scenarios" in page


def _controls(honest_fails: bool = False, faulty: str = "exact") -> dict:
    d = doc()
    expected = expectations.load(subjects.SUBJECTS / "control-faulty" / "expected.toml")
    cells = {}
    for sid, checks in expected.items():
        cells[sid] = {
            "verdict": "wrong",
            "checks": [{"id": c, "verdict": v} for c, v in checks.items()],
        }
    if faulty == "moved":
        cells[next(iter(cells))] = {"verdict": "pass", "checks": []}
    d["subjects"]["control-faulty"] = {**d["subjects"]["control-honest"], "cells": cells}
    if honest_fails:
        d["subjects"]["control-honest"]["cells"]["anthropic/stream"] = {
            "verdict": "wrong",
            "checks": [{"id": "output_tokens", "verdict": "wrong"}],
        }
    return d


def test_the_method_page_reports_what_the_controls_did_in_this_run():
    page = site.render_method(_controls(), [])
    assert "control-honest passed every check in 1 scenario" in page
    assert "control-faulty failed exactly its planted faults" in page
    assert "moved" not in site.render_method(_controls(), [])
    assert "control-honest moved" in site.render_method(_controls(honest_fails=True), [])
    assert "control-faulty moved" in site.render_method(_controls(faulty="moved"), [])


def test_the_method_page_counts_disputed_cells():
    disputed = {**fixed(), "status": "disputed"}
    assert "Cells marked disputed today: 1." in site.render_method(doc(), [disputed, fixed()])
    assert "Cells marked disputed today: 0." in site.render_method(doc(), [])


def test_the_method_page_is_linked_and_written_beside_the_bug_page():
    assert 'href="method.html"' in report.html(doc())
    assert 'href="method.html"' in report.bugs_html(doc())
    page = report.bug_pages(doc())["method.html"]
    assert (
        '<link rel="canonical" href="https://plexito-de.github.io/spantruth/method.html">' in page
    )
    assert "<script" not in page and "src=" not in page


CARDS = Path(__file__).resolve().parents[1] / "docs" / "assets" / "cards"


def test_every_class_has_a_committed_preview_card_of_1200_by_630():
    for c in bugclasses.CLASSES:
        data = (CARDS / f"{bugclasses.slug(c)}.png").read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR"
        assert struct.unpack(">II", data[16:24]) == (1200, 630), c.id


def test_a_class_page_shows_its_own_card_as_the_link_preview():
    page = site.render_class(doc(), bugclasses.BY_ID["ST04"], [])
    assert (
        '<meta property="og:image" content="https://raw.githubusercontent.com/Plexito-de/'
        'spantruth/main/docs/assets/cards/phantom-tokens.png">'
    ) in page
    assert '<meta property="og:image:width" content="1200">' in page
    alt = page.split('property="og:image:alt" content="')[1].split('"')[0]
    assert "Streamed output tokens too high" in alt and "The span reports more tokens" in alt


def test_a_finding_credits_its_reporter_and_fixer():
    issue = fixed(subject="lib", scenarios=["anthropic/stream"], check="output_tokens")
    (f,) = report.findings(doc(), [issue])
    page = site._finding(f, [])
    assert 'href="https://github.com/alice">@alice</a>' in page
    assert 'href="https://github.com/bob">@bob</a>' in page
    (f,) = report.findings(doc(), [{**issue, "reported_by": HOSTILE, "fixed_by": None}])
    page = site._finding(f, [])
    assert HOSTILE not in page and "fixed by" not in page


def choose_doc():
    """Two libraries and a control. `lib` has a ghost span on OpenAI and an inconclusive cell on
    Anthropic. `beta` ran nothing on OpenAI. `zeta` did not run."""
    d = doc()
    d["scenarios"] = {
        "anthropic/stream": {"title": "S", "catches": "", "provider": "anthropic"},
        "openai/stream": {"title": "S", "catches": "", "provider": "openai"},
        "weird/x": {"title": "W", "catches": "", "provider": "Bad Name!"},
    }
    ghost = {"id": "span.ended", "verdict": "lost", "expected": True, "got": False}
    stuck = {"id": "output_tokens", "verdict": "inconclusive", "expected": 1, "got": None}
    double = {"id": "tokens.single-report", "verdict": "wrong", "expected": 1, "got": 2}
    lib = d["subjects"]["lib"]
    lib["cells"] = {
        "anthropic/stream": {"verdict": "inconclusive", "checks": [stuck]},
        "openai/stream": {"verdict": "lost", "checks": [ghost]},
        "weird/x": {"verdict": "wrong", "checks": [double]},
    }
    d["subjects"]["beta"] = {
        **lib,
        "title": "Beta",
        "versions": {"beta": "2.0"},
        "cells": {
            "anthropic/stream": {"verdict": "pass", "checks": []},
            "openai/stream": {"verdict": "n/a", "checks": []},
        },
    }
    d["subjects"]["zeta"] = {**lib, "title": "Zeta", "error": "install failed", "cells": {}}
    return d


def lib_item(page: str, name: str) -> str:
    """The class attribute of one library's item on the choose page."""
    match = re.search(rf'<li class="([^"]*)" id="lib-{name}">', page)
    assert match, name
    return match[1]


def test_choose_lists_libraries_alphabetically_without_controls():
    page = site.render_choose(choose_doc())
    assert page.index('id="lib-beta"') < page.index('id="lib-lib"') < page.index('id="lib-zeta"')
    assert "control-honest" not in page


def test_choose_marks_findings_by_provider_and_class_and_skips_inconclusive():
    page = site.render_choose(choose_doc())
    tokens = lib_item(page, "lib").split()
    assert {"lib", "c-st01", "f-openai-st01", "has-openai"} <= set(tokens)
    # The inconclusive output count is no finding. The cell ran, so a ticked Anthropic keeps it.
    assert "c-st05" not in tokens and "c-st04" not in tokens and "has-anthropic" in tokens
    # A provider name that is no CSS token is dropped, and its finding still marks the class.
    assert "c-st02" in tokens and not any("bad" in t.lower() for t in tokens)


def test_choose_marks_providers_with_cells_and_libraries_that_did_not_run():
    page = site.render_choose(choose_doc())
    assert lib_item(page, "beta").split() == ["lib", "has-anthropic"]
    assert "not-run" in lib_item(page, "zeta").split()
    assert "install failed" in page


def test_choose_css_hides_by_ticked_criteria():
    page = site.render_choose(choose_doc())
    assert 'id="p-openai"' in page and 'id="c-st01"' in page and 'id="p-bad' not in page.lower()
    assert "main:has(#p-openai:checked):has(#c-st01:checked) .lib.f-openai-st01" in page
    assert "main:not(:has(.prov:checked)):has(#c-st01:checked) .lib.c-st01" in page
    assert "main:has(#p-openai:checked) .lib:not(.has-openai)" in page
    assert "main:has(input:checked) .lib.not-run" in page
    assert "@supports selector(:has(a))" in page


def test_choose_escapes_every_value_and_ships_no_script():
    d = choose_doc()
    d["subjects"]["lib"]["versions"] = {"lib": HOSTILE}
    d["subjects"]["zeta"]["error"] = HOSTILE
    d["subjects"][HOSTILE] = {**d["subjects"]["beta"]}
    d["scenarios"]["openai/stream"]["provider"] = HOSTILE
    d["scenarios"]["anthropic/stream"]["provider"] = "ok;}x"
    page = site.render_choose(d)
    assert HOSTILE not in page and "ok;}x" not in "".join(
        re.findall(r"<style>.*?</style>", page, re.S)
    )
    assert "has-ok" not in page and "p-ok" not in page
    assert "<script" not in page and "src=" not in page


def test_choose_folds_a_library_to_its_greyed_name():
    css = re.findall(r"<style>.*?</style>", site.render_choose(choose_doc()), re.S)[-1]
    last = "main:has(input:checked) .lib.not-run"
    assert f"{last}{{{site.FOLDED}}}" in css
    assert f"{last}>:not(h2){{display:none}}" in css
    assert f"{last} h2::after{{{site.FOLDED_NOTE}}}" in css


def test_choose_keeps_the_findings_of_a_library_with_an_error():
    d = choose_doc()
    d["subjects"]["lib"]["error"] = "one provider failed to install"
    page = site.render_choose(d)
    tokens = lib_item(page, "lib").split()
    assert "not-run" not in tokens and "c-st01" in tokens
    item = page[page.index('id="lib-lib"') :]
    item = item[: item.index("</li>\n") if "</li>\n" in item else len(item)]
    assert "Ghost span" in item and "one provider failed to install" in item


def test_choose_shows_no_count_per_library():
    page = site.render_choose(choose_doc())
    assert not re.search(r"\d+ (of|/) \d+", page)
    assert "/1 pass" not in page


def test_the_report_and_the_bug_page_link_the_choose_page():
    assert 'href="choose.html"' in report.html(doc())
    assert 'href="choose.html"' in report.bugs_html(doc())
    assert "choose.html" in report.bug_pages(doc())


def latest_doc(verdict: str = "pass") -> dict:
    """The same library at its latest release, where the finding of `doc()` may be gone."""
    d = doc()
    d["mode"] = "latest"
    d["subjects"]["lib"]["versions"] = {"lib": "2.0"}
    cell = d["subjects"]["lib"]["cells"]["anthropic/stream"]
    cell["verdict"] = verdict
    if verdict == "pass":
        cell["checks"] = []
    return d


ENDPOINT = "https://plexito-de.github.io/spantruth/badges/lib.json"


def test_one_library_page_per_library_and_none_for_a_control():
    pages = report.library_pages(doc(), latest_doc())
    assert set(pages) == {"libraries/lib.html"}


def test_a_directory_subject_or_an_unsafe_name_gets_no_library_page():
    d = doc()
    d["subjects"]["lib"]["ref"] = "./my-lib"
    d["subjects"]["../x"] = {**doc()["subjects"]["lib"], "ref": "../x"}
    d["subjects"]["Bad Name"] = {**doc()["subjects"]["lib"], "ref": "Bad Name"}
    assert report.library_pages(d) == {}


def test_a_library_page_has_its_question_as_title_and_a_description_naming_it():
    d = doc()
    d["subjects"]["lib"]["title"] = "OpenLLMetry"
    page = report.library_pages(d)["libraries/lib.html"]
    assert "<title>Does OpenLLMetry report the right token counts?</title>" in page
    assert re.search(r'<meta name="description" content="[^"]*OpenLLMetry', page)
    assert (
        '<link rel="canonical" href="https://plexito-de.github.io/spantruth/libraries/lib.html">'
        in page
    )


def test_a_library_page_shows_the_findings_at_pinned_and_at_latest_versions():
    page = report.library_pages(doc(), latest_doc("wrong"))["libraries/lib.html"]
    anchor = report.finding_id("lib", "anthropic/stream", "output_tokens")
    assert f'href="../index.html#{anchor}"' in page
    assert f'href="../latest.html#{anchor}"' in page
    assert "lib 1.0" in page and "lib 2.0" in page


def test_a_library_page_says_when_the_latest_release_passes_or_did_not_run():
    page = report.library_pages(doc(), latest_doc())["libraries/lib.html"]
    assert "../latest.html#" not in page
    assert "1 of 1 graded cells pass" in page
    assert "No results at the latest releases" in report.library_pages(doc())["libraries/lib.html"]


def test_a_library_page_links_the_bug_classes_it_shows():
    page = report.library_pages(doc(), latest_doc())["libraries/lib.html"]
    (bug,) = {f["bug_class"] for f in report.findings(doc(), [])}
    assert f'href="../bugs/{bugclasses.slug(bug)}.html"' in page


def test_a_library_page_credits_its_upstream_fixes():
    page = site.render_library("lib", doc(), latest_doc(), [fixed(), fixed(subject="other")])
    assert "alice" in page and "bob" in page
    assert 'href="../fixes.html#lib-12"' in page
    assert page.count("lib-anthropic 3.1.0") == 1


def test_a_fix_that_several_checks_link_to_is_listed_once():
    two = [fixed(check="input_tokens"), fixed(check="output_tokens")]
    page = site.render_fixes(two)
    assert page.count('id="lib-12"') == 1
    assert "1 fix ·" in page
    for other in (
        site.render_class(doc(), bugclasses.BY_ID["ST05"], two),
        site.render_library("lib", doc(), latest_doc(), two),
    ):
        assert other.count("lib-anthropic 3.1.0") == 1


def test_two_fixes_of_one_thread_are_both_listed():
    pull = "https://github.com/acme/lib/pull/16"
    page = site.render_fixes([fixed(), fixed(fix_url=pull), fixed(fixed_in=["lib-openai>=2.0"])])
    assert "3 fixes ·" in page
    assert pull in page and "lib-openai 2.0" in page


def test_a_library_page_lists_an_open_thread_once():
    two = [{**fixed(check=c), "status": "reported"} for c in ("input_tokens", "output_tokens")]
    page = site.render_library("lib", doc(), latest_doc(), two)
    assert page.count(">lib#12</a>") == 1


def test_a_library_page_escapes_every_value_and_has_the_site_footer():
    d = doc()
    d["subjects"]["lib"]["notes"] = HOSTILE
    d["subjects"]["lib"]["versions"] = {HOSTILE: HOSTILE}
    d["subjects"]["lib"]["error"] = HOSTILE
    page = site.render_library("lib", d, latest_doc(), [fixed(fixed_by="x", note=HOSTILE)])
    assert HOSTILE not in page
    assert "<script" not in page
    assert 'href="https://github.com/Plexito-de/spantruth">source</a>' in page
    assert "star it on GitHub</a>" in page


def test_the_badge_snippet_names_the_endpoint_of_its_subject():
    snippet = report.badge_markdown("lib")
    assert f"https://img.shields.io/endpoint?url={ENDPOINT}" in snippet
    assert snippet.startswith("[![spantruth](")
    assert "libraries/lib.html" in snippet


def test_a_library_page_shows_the_badge_and_its_snippet():
    page = report.library_pages(doc(), latest_doc())["libraries/lib.html"]
    assert f'<img src="https://img.shields.io/endpoint?url={ENDPOINT}"' in page
    assert f"<code>{escape(report.badge_markdown('lib'))}</code>" in page


def test_the_latest_report_shows_each_library_badge_and_links_its_page():
    page = report.html(latest_doc("wrong"))
    assert f'<img src="https://img.shields.io/endpoint?url={ENDPOINT}"' in page
    assert f"<code>{escape(report.badge_markdown('lib'))}</code>" in page
    assert "badges/control-honest.json" not in page
    assert 'href="https://plexito-de.github.io/spantruth/libraries/lib.html"' in page


def test_the_pinned_report_links_each_library_page_and_loads_no_badge():
    page = report.html(doc())
    assert 'href="https://plexito-de.github.io/spantruth/libraries/lib.html"' in page
    assert "src=" not in page


def test_a_long_word_wraps_so_a_phone_does_not_scroll_sideways():
    # A library's note holds names and addresses without a space. One of them made the report 852
    # pixels wide on a phone of 412. The body hands its rule to every paragraph and list.
    (body,) = re.findall(r"\bbody{([^}]*)}", site.CSS)
    assert "overflow-wrap:break-word" in body


def test_the_sitemap_lists_each_library_page_and_the_span_checker():
    xml = site.sitemap(["lib", "other"])
    for path in ("spans.html", "libraries/lib.html", "libraries/other.html"):
        assert f"<loc>https://plexito-de.github.io/spantruth/{path}</loc>" in xml
    assert "libraries/lib.html" in report.bug_pages(doc())["sitemap.xml"]


def test_the_report_command_writes_the_library_pages(tmp_path):
    pinned, latest = tmp_path / "pinned.json", tmp_path / "latest.json"
    pinned.write_text(json.dumps(doc()))
    latest.write_text(json.dumps(latest_doc()))
    out = tmp_path / "site"
    args = ["report", str(pinned), "--libraries", str(out), "--latest-results", str(latest)]
    assert cli.main(args) == 0
    page = (out / "libraries" / "lib.html").read_text()
    assert "lib 2.0" in page
    assert not (out / "libraries" / "control-honest.html").exists()


def test_the_nightly_job_writes_the_library_pages_from_both_runs():
    import yaml

    workflow = Path(__file__).parent.parent / ".github" / "workflows" / "report.yml"
    steps = yaml.safe_load(workflow.read_text())["jobs"]["run"]["steps"]
    (render,) = [s for s in steps if s.get("name") == "Render"]
    command = " ".join(render["run"].replace("\\\n", " ").split())
    assert (
        "spantruth report site/pinned.json --html site/index.html --bugs site/bugs.html "
        "--libraries site --latest-results site/latest.json" in command
    )


def test_a_node_library_page_gives_the_run_command_not_doctor():
    """doctor reads Python projects only, so it would answer "nothing to check" for this one."""
    page = site.render_library("lib", doc(), latest_doc(), [], node=True)
    assert "uvx spantruth run --subject lib" in page
    assert "uvx spantruth doctor" not in page
    assert "uvx spantruth doctor" in site.render_library("lib", doc(), latest_doc(), [])


def test_the_library_pages_know_which_built_in_subject_runs_on_node():
    def named(name: str) -> dict:
        d = doc()
        d["subjects"] = {name: d["subjects"]["lib"]}
        return d

    node = report.library_pages(named("vercel-ai"))["libraries/vercel-ai.html"]
    assert "uvx spantruth run --subject vercel-ai" in node
    python = report.library_pages(named("openllmetry"))["libraries/openllmetry.html"]
    assert "uvx spantruth doctor" in python
    assert "uvx spantruth doctor" in report.library_pages(doc())["libraries/lib.html"]


def test_an_empty_value_reads_as_an_empty_list_not_as_nothing_at_all():
    # request.unchanged reports [] when the provider got no messages, and "" read as a typo.
    from spantruth import doctor

    finding = {"scenario": "s", "expected": [{"role": "user"}], "got": [], "detail": "d"}
    assert "reported an empty list: d" in site._gist(finding)
    assert "reported an empty list: d" in doctor._example(finding)


def test_a_list_of_records_keeps_its_brackets_and_a_list_of_words_does_not():
    # One message shown without brackets read as a record compared with a list.
    records = {"scenario": "s", "expected": [{"role": "user"}], "got": []}
    words = {"scenario": "s", "expected": ["stop"], "got": ["length", "stop"]}
    assert site._gist(records) == "expected [{'role': 'user'}], reported an empty list"
    assert site._gist(words) == "expected stop, reported length, stop"
