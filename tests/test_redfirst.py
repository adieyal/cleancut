"""red-first, run on real repositories."""

import sys

import pytest

CONFIG = f"""
[red-first]
links = ["installed"]

[[red-first.suites]]
code = ["*/src/*"]
tests = ["*/tests/*"]
run = ["test_*.py"]
project = "project.toml"
command = ["{sys.executable}", "{{test}}"]
environment = {{ PYTHONPATH = "{{tree}}/app/src:{{project}}/installed" }}
"""
BUG, FIXED = "def double(n):\n    return n + 2\n", "def double(n):\n    return n * 2\n"
CHECKS = "import sys\nfrom maths import double\nimport helper\nsys.exit(double(helper.THREE) != 6)\n"
PASSES_ANYWAY = "from maths import double\nassert double(2) == 4\n"


@pytest.fixture
def project(checkout):
    checkout.write("cleancut.toml", CONFIG)
    checkout.write(".gitignore", "installed/\n")
    checkout.write("app/project.toml", "")
    checkout.write("app/installed/helper.py", "THREE = 3\n")
    checkout.write("app/src/maths.py", BUG)
    checkout.write("app/tests/test_old.py", PASSES_ANYWAY)
    checkout.branch()
    return checkout


def test_a_test_that_fails_without_the_fix_proves_it(project):
    project.write("app/src/maths.py", FIXED)
    project.write("app/tests/test_double.py", CHECKS)
    project.commit("Fix doubling of three")
    status, said, found = project.run("red-first")
    assert (status, found) == (0, "")
    assert "app/tests/test_double.py fails without the fix and passes with it" in said
    assert list((project.root / ".cleancut").iterdir()) == [project.root / ".cleancut/.gitignore"]


def test_the_test_may_come_in_an_earlier_commit(project):
    project.write("app/tests/test_double.py", CHECKS)
    project.commit("Show that doubling three is wrong")
    project.write("app/src/maths.py", FIXED)
    project.commit("fix(maths): double three")
    assert project.run("red-first")[0] == 0


def test_a_fix_to_a_feature_of_the_same_branch_is_compared_with_that_feature(project):
    project.write("app/src/other.py", BUG)
    project.commit("Add another way to double")
    project.write("app/src/other.py", FIXED)
    project.write("app/tests/test_other.py", CHECKS.replace("maths", "other"))
    project.commit("Fix the other way to double")
    assert project.run("red-first")[0] == 0


@pytest.mark.parametrize("test, problem", [
    (None, "no test came with it"),
    (PASSES_ANYWAY, "passes without the fix too"),
    ("import sys\nsys.exit(1)\n", "does not pass with the fix"),
    ("import sys, maths\nsys.exit(0 if maths.double(3) == 6 else 2)\n", "cannot run without the fix (exit status 2)"),
])
def test_a_fix_without_proof_fails(project, test, problem):
    project.write("app/src/maths.py", FIXED)
    if test:
        project.write("app/tests/test_double.py", test)
    project.commit("Fixes doubling")
    status, _, found = project.run("red-first")
    assert status == 1 and "(Fixes doubling) is not proven" in found and problem in found


def test_a_reason_on_the_commit_passes_and_is_shown(project):
    project.write("app/src/maths.py", FIXED)
    project.commit("Fix doubling\n\nUnproven: it only fails on the real machine")
    status, said, _ = project.run("red-first")
    assert status == 0 and "Unproven trailer: it only fails on the real machine" in said


@pytest.mark.parametrize("path, subject", [
    ("app/src/maths.py", "Double by multiplying"),
    ("app/src/maths.py", "Fixture for doubling"),
    ("README.md", "Fix the introduction"),
    ("app/tests/test_old.py", "Fix a flaky test"),
])
def test_only_a_fix_to_code_needs_proof(project, path, subject):
    project.write(path, FIXED)
    project.commit(subject)
    assert project.run("red-first") == (0, "", "")


@pytest.mark.parametrize("old, new, problem", [
    ("[[red-first.suites]]", "[[red-first.suite]]", "unknown settings: suite"),
    ('project = "project.toml"\n', "", "needs project"),
    ('"{test}"', '"all"', "must hold {test}"),
    ('project = "project.toml"', 'project = "project.toml"\nfailed = [0]', "failed must be a list"),
    ("environment = {", "environment = { N = 1,", "environment must be a table of texts"),
    (f'"{sys.executable}"', '"no-such-program"', "did not start"),
    ('"project.toml"', '"absent.toml"', "no directory above it holds absent.toml"),
])
def test_settings_that_cannot_work_are_refused(project, old, new, problem):
    project.write("cleancut.toml", CONFIG.replace(old, new))
    project.write("app/src/maths.py", FIXED)
    project.write("app/tests/test_double.py", CHECKS)
    project.commit("Fix doubling")
    status, _, found = project.run("red-first")
    assert status == 2 and problem in found
