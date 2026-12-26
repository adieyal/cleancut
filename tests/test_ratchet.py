"""ratchet, run on real repositories."""

import json
import sys

import pytest

CONFIG = f"""
[ratchet]
limits = "tools/ratchet.json"

[ratchet.measures.file_lines]
builtin = "file-lines"
over = 10
step = 5
exclude = ["generated/*"]

[ratchet.measures.suppressions]
builtin = "suppressions"

[ratchet.measures.errors]
command = ["{sys.executable}", "count.py"]
read = "summary.errors"
exits = [0, 1]
advice = "fix the type"

[ratchet.measures.imports]
command = ["{sys.executable}", "-c", "print(open('imports.json').read())"]
may-rise = false
"""
NOQA = "import y  # " + "noqa\n"


def lines(count: int) -> str:
    return "x = 1\n" * count


def errors(count: int, status: int = 1) -> str:
    return f"import json, sys\nprint(json.dumps({{'summary': {{'errors': {count}}}}}))\nsys.exit({status})\n"


@pytest.fixture
def project(checkout):
    checkout.write("cleancut.toml", CONFIG)
    checkout.write("long.py", lines(12))
    checkout.write("short.py", lines(10))
    checkout.write("generated/a.py", lines(99))
    checkout.write("tests/test_a.py", lines(99) + NOQA)
    checkout.write("hides.py", NOQA)
    checkout.write("count.py", errors(3))
    checkout.write("imports.json", '{"a -> b": 1}')
    checkout.write("docs/adr/0001-why.md")
    checkout.git("add", "-A")
    checkout.git("commit", "-qm", "before the ratchet")
    assert checkout.run("ratchet", "--init") == (0, "", "")
    checkout.branch()
    return checkout


def limits(project, path: str = "tools/ratchet.json") -> dict:
    return json.loads((project.root / path).read_text())


def limit(project, measure: str, name: str, value: object) -> None:
    changed = limits(project)
    changed[measure][name] = value
    project.write("tools/ratchet.json", json.dumps(changed))


def test_init_records_todays_numbers(project):
    assert limits(project) == {"file_lines": {"long.py": 15}, "suppressions": {"total": 1},
                               "errors": {"total": 3}, "imports": {"a -> b": 1}}
    assert project.run("ratchet") == (0, "", "")


def test_a_number_over_its_limit_fails(project):
    project.write("short.py", lines(11))
    project.write("hides.py", NOQA * 2)
    project.write("count.py", errors(4))
    project.git("add", "-A")
    status, _, found = project.run("ratchet")
    assert status == 1
    assert "file_lines: short.py is 11, over its limit of 10; split the file." in found
    assert "suppressions: total is 2, over its limit of 1" in found
    assert "errors: total is 4, over its limit of 3; fix the type." in found


def test_a_number_that_fell_must_be_recorded_and_lower_does_so(project):
    project.write("count.py", errors(0, status=0))
    project.write("long.py", lines(9))
    status, _, found = project.run("ratchet")
    assert status == 1 and found.count("cleancut ratchet --lower") == 2
    assert project.run("ratchet", "--lower") == (0, "", "")
    assert limits(project)["errors"] == {} and limits(project)["file_lines"] == {}


def test_a_small_edit_inside_the_step_changes_nothing(project):
    for length in (11, 15):
        project.write("long.py", lines(length))
        assert project.run("ratchet")[0] == 0


def test_lower_and_init_never_raise(project):
    project.write("count.py", errors(9))
    for option in ("--lower", "--init"):
        assert project.run("ratchet", option)[0] == 1
        assert limits(project)["errors"] == {"total": 3}


def test_a_raise_needs_an_adr_and_each_adr_allows_one(project):
    project.write("count.py", errors(4))
    for adr in (None, "docs/adr/0009-missing.md", "short.py"):
        limit(project, "errors", "total", {"limit": 4, "adr": adr})
        assert "rises from 3 to 4 without naming an ADR that exists" in project.run("ratchet")[2]
    limit(project, "errors", "total", {"limit": 4, "adr": "docs/adr/0001-why.md"})
    assert project.run("ratchet") == (0, "", "")
    project.commit()
    project.git("branch", "-f", "main")
    project.write("count.py", errors(5))
    limit(project, "errors", "total", {"limit": 5, "adr": "docs/adr/0001-why.md"})
    assert "it needs its own ADR" in project.run("ratchet")[2]


def test_deleting_the_limits_does_not_reset_them(project):
    project.write("count.py", errors(9))
    project.remove("tools/ratchet.json")
    assert "it has no limits yet" in project.run("ratchet")[2]
    assert "rises from 3 to 9" in project.run("ratchet", "--init")[2]


def test_a_measure_that_may_not_rise_refuses_even_an_adr(project):
    project.write("imports.json", '{"a -> b": 1, "a -> c": 1}')
    limit(project, "imports", "a -> c", {"limit": 1, "adr": "docs/adr/0001-why.md"})
    assert "imports: a -> c may not rise" in project.run("ratchet")[2]


@pytest.fixture
def allowance(project):
    """The project with a measure that allows 10 of anything, and one name held to 5."""
    project.write("cleancut.toml", CONFIG + "default = 10\n")
    limit(project, "imports", "a -> b", 5)
    project.write("imports.json", '{"a -> b": 5}')
    project.commit()
    project.git("branch", "-f", "main")
    return project


def test_removing_a_limit_below_the_default_is_a_raise(allowance):
    allowance.write("imports.json", '{"a -> b": 9}')
    changed = limits(allowance)
    del changed["imports"]["a -> b"]
    allowance.write("tools/ratchet.json", json.dumps(changed))
    assert "imports: a -> b may not rise" in allowance.run("ratchet")[2]


@pytest.mark.parametrize("left", ['{"a -> b": 0}', "{}"])
def test_lower_keeps_a_limit_below_the_default_at_zero(allowance, left):
    allowance.write("imports.json", left)
    assert allowance.run("ratchet", "--lower") == (0, "", "")
    assert limits(allowance)["imports"] == {"a -> b": 0}


def test_a_measure_added_or_dropped_later_is_noticed(project):
    project.write("cleancut.toml", CONFIG.replace("measures.errors", "measures.mistakes"))
    found = project.run("ratchet")[2]
    assert "mistakes: it has no limits yet" in found and "errors: it has limits but" in found


def test_suppressions_count_comments_and_ignored_rules_outside_tests(project):
    project.write("pyproject.toml",
                  '[tool.ruff.lint.per-file-ignores]\n"x.py" = ["E1", "E2"]\n"tests/**" = ["E3"]\n'
                  '"**/test_*.py" = ["E4"]\n"src/latest.py" = ["E5"]\n')
    project.write("b.ts", "// @ts-" + "expect-error\nf();\n")
    project.write("c.py", "z = 1  # type: " + "ignore[assignment]\n")
    project.git("add", "-A")
    assert "suppressions: total is 6" in project.run("ratchet")[2]


def test_coverage_exclusions_are_suppressions(project):
    project.write("d.py", "if x:  # pragma: " + "no cover\n    y()\n")
    project.write("e.ts", "/* v8 " + "ignore next */\nf();\n// node:coverage " + "disable\n")
    project.git("add", "-A")
    assert "suppressions: total is 4" in project.run("ratchet")[2]


WORDS = '[ratchet.measures.names]\nbuiltin = "words"\nwords = ["Ada", "engine-1"]\nexclude = ["docs/*"]\n'


def test_listed_words_are_counted_in_every_file_that_ships(checkout):
    checkout.write("cleancut.toml", WORDS)
    checkout.write("deploy/service.toml", "host = 'engine-1'\n")
    checkout.write("adapter.py", "adapt = 'Canada, engine-12'\n")
    checkout.write("docs/story.md", "Ada\n")
    checkout.write("tests/test_a.py", "name = 'Ada'\n")
    (checkout.root / "picture.bin").write_bytes(b"\xff\xfeAda")
    checkout.commit()
    assert checkout.run("ratchet", "--init") == (0, "", "")
    assert limits(checkout, "ratchet.json") == {"names": {"deploy/service.toml": 1}}
    checkout.branch()
    checkout.write("page.html", "<p>Hello ADA, from engine-1</p>\n")
    checkout.git("add", "-A")
    assert "names: page.html is 2, over its limit of 0; take the listed words out" in checkout.run("ratchet")[2]


def test_the_limits_do_not_count_the_file_names_they_record(checkout):
    checkout.write("cleancut.toml", WORDS)
    checkout.write("ada.py", "name = 'Ada'\n")
    checkout.commit()
    assert checkout.run("ratchet", "--init") == (0, "", "")
    checkout.branch()
    assert checkout.run("ratchet") == (0, "", "")


@pytest.mark.parametrize("script, problem", [
    ("import sys; sys.exit(2)", "exited with 2"),
    ("print('oops')", "printed no JSON with summary.errors"),
    ("print('{}')", "printed no JSON with summary.errors"),
    ("print('{\"summary\": {\"errors\": -1}}')", "must give a whole number"),
])
def test_a_command_that_fails_is_not_a_zero(project, script, problem):
    project.write("count.py", script)
    status, _, found = project.run("ratchet")
    assert status == 2 and problem in found


@pytest.mark.parametrize("config, problem", [
    ("", "needs at least one"),
    ("[ratchet.measures.a]\n", "needs `builtin` or `command`"),
    ('[ratchet.measures.a]\nbuiltin = "lines"\n', "has no builtin 'lines'"),
    ('[ratchet.measures.a]\nbuiltin = "words"\n', "needs `words`"),
    ('[ratchet.measures.a]\nbuiltin = "file-lines"\nabove = 5\n', "unknown settings: above"),
    ('[ratchet.measures.a]\nbuiltin = "file-lines"\nstep = 0\n', "at least 1"),
    ('[ratchet.measures.a]\ncommand = ["no-such-program"]\n', "did not start"),
])
def test_settings_that_would_measure_nothing_are_refused(checkout, config, problem):
    checkout.write("cleancut.toml", config)
    checkout.branch()
    status, _, found = checkout.run("ratchet")
    assert status == 2 and problem in found
