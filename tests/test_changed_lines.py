"""coverage, run on real repositories with real lcov reports."""

import pytest

CONFIG = """
[coverage]
changed = 75
exclude = ["*/generated/*"]

[coverage.levels]
app = 50
"""


def lcov(source: str, hits: dict[int, int]) -> str:
    return "\n".join(["TN:", f"SF:{source}", *(f"DA:{line},{count}" for line, count in hits.items()),
                      "end_of_record", ""])


@pytest.fixture
def project(checkout):
    checkout.write("cleancut.toml", CONFIG)
    checkout.write("app/src/a.py", "a = 1\nb = 2\nc = 3\nd = 4\n")
    checkout.branch()
    return checkout


def test_untested_changed_lines_are_named(project):
    project.write("app/src/a.py", "a = 1\nb = 20\nc = 30\nd = 4\n")
    project.write("app/coverage.lcov", lcov("src/a.py", {1: 1, 2: 1, 3: 0, 4: 1}))
    status, levels, found = project.run("coverage", "app/coverage.lcov")
    assert status == 1
    assert "app/src/a.py: no test runs the changed lines 3" in found
    assert "tests run 50% of the changed lines; at least 75% is needed" in found
    assert levels == "app: 75% (level 50%)\n"


def test_tested_changes_pass_whatever_the_old_lines_have(project):
    project.write("app/src/a.py", "a = 1\nb = 2\nc = 3\nd = 40\n")
    project.write("app/coverage.lcov", lcov("src/a.py", {1: 0, 2: 0, 3: 1, 4: 1}))
    assert project.run("coverage", "app/coverage.lcov")[::2] == (0, "")


@pytest.mark.parametrize("staged", [True, False])
def test_every_line_of_a_new_file_is_changed(project, staged):
    project.write("app/src/new.py", "a = 1\nb = 2\nc = 3\nd = 4\n")
    if staged:
        project.commit()
    project.write("app/coverage.lcov", lcov("src/new.py", {1: 1, 2: 0, 3: 0, 4: 1}))
    status, _, found = project.run("coverage", "app/coverage.lcov")
    assert status == 1 and "app/src/new.py: no test runs the changed lines 2-3" in found


def test_a_line_that_any_report_ran_is_tested(project):
    project.write("app/src/a.py", "a = 10\nb = 2\nc = 3\nd = 4\n")
    project.write("app/one.lcov", lcov("src/a.py", {1: 0, 2: 1}))
    project.write("two.lcov", lcov(str(project.root / "app/src/a.py"), {1: 3, 2: 0}))
    assert project.run("coverage", "app/one.lcov")[0] == 1
    assert project.run("coverage", "app/one.lcov", "two.lcov")[::2] == (0, "")


def test_a_project_below_its_level_fails_without_any_change(project):
    project.write("app/coverage.lcov", lcov("src/a.py", {1: 1, 2: 0, 3: 0, 4: 0}))
    status, _, found = project.run("coverage", "app/coverage.lcov")
    assert status == 1 and "app: tests run 25% of its lines, below its level of 50%" in found


@pytest.mark.parametrize("directory", [".", "./app", "app/"])
def test_a_level_holds_however_its_directory_is_written(project, directory):
    project.write("cleancut.toml", f'[coverage.levels]\n"{directory}" = 50\n')
    project.write("app/coverage.lcov", lcov("src/a.py", {1: 1, 2: 0, 3: 0, 4: 0}))
    status, _, found = project.run("coverage", "app/coverage.lcov")
    assert status == 1 and "tests run 25% of its lines, below its level of 50%" in found


def test_excluded_files_do_not_count(project):
    project.write("app/generated/b.py", "b = 1\n")
    project.write("app/coverage.lcov", lcov("src/a.py", {1: 1}) + lcov("generated/b.py", {1: 0}))
    assert project.run("coverage", "app/coverage.lcov") == (0, "app: 100% (level 50%)\n", "")


@pytest.mark.parametrize("report, problem", [
    (None, "not a readable lcov report"),
    ("", "names no file of this repository"),
    (lcov("/elsewhere/a.py", {1: 1}), "names no file of this repository"),
    ("SF:src/a.py\nDA:one,1\n", "not a readable lcov report"),
])
def test_a_report_that_proves_nothing_is_not_a_pass(project, report, problem):
    if report is not None:
        project.write("app/coverage.lcov", report)
    status, _, found = project.run("coverage", "app/coverage.lcov")
    assert status == 2 and problem in found


@pytest.mark.parametrize("config, problem", [
    ("[coverage]\nchange = 90\n", "unknown settings: change"),
    ("[coverage]\nchanged = 101\n", "from 0 to 100"),
    ('[coverage.levels]\napp = "high"\n', "from 0 to 100"),
    ("[coverage]\nlevels = 3\n", "must be a table"),
])
def test_wrong_settings_are_refused(project, config, problem):
    project.write("cleancut.toml", config)
    project.write("app/coverage.lcov", lcov("src/a.py", {1: 1}))
    status, _, found = project.run("coverage", "app/coverage.lcov")
    assert status == 2 and problem in found
