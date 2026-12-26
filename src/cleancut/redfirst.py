"""A commit that fixes a bug carries a test that fails on the commit before it.

A test that also passes without the fix does not show that the bug is gone, or that it will stay gone. Each
commit in the branch whose subject says it is a fix is judged alone: the tests that came with it, or earlier in
the branch, run on the commit before it and on the commit itself.
"""

from __future__ import annotations

import fnmatch
import io
import re
import shutil
import subprocess
import tarfile
import tempfile
from collections.abc import Collection, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .repository import CONFIG, CannotRun, Repository, git_environment, only_known, texts

FIX = re.compile(r"(?:bug|hot)?fix(?:es|ed)?(?:\([^)]*\))?!?:?\s", re.IGNORECASE)
TRAILER = "Unproven"
WORKSPACE = ".cleancut"  # on the repository's own disk, because a copy of it can be large
SUITE_SETTINGS = {"code", "tests", "run", "project", "command", "environment", "failed"}
OUTPUT_LINES = 15


@dataclass(frozen=True)
class Suite:
    code: tuple[str, ...]  # a fix that changes one of these needs a test
    tests: tuple[str, ...]  # tests and what they need, taken from the fix when they run without it
    run: tuple[str, ...]  # the names of the files among them that can be run
    project: str  # the command runs in the nearest directory above the test that holds this file
    command: tuple[str, ...]
    environment: Mapping[str, str]
    failed: tuple[int, ...]  # the exit statuses that mean a test failed, and not that it could not run

    def runs(self, path: str) -> bool:
        return matches(path, self.tests) and matches(PurePosixPath(path).name, self.run)


@dataclass(frozen=True)
class Fix:
    commit: str
    subject: str
    paths: tuple[str, ...]
    reasons: tuple[str, ...]

    def __str__(self) -> str:
        return f"{self.commit[:10]} ({self.subject})"


@dataclass(frozen=True)
class Result:
    status: int
    output: str


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


# --- settings ---------------------------------------------------------------------------------


def plan(config: Mapping[str, object]) -> tuple[tuple[Suite, ...], tuple[str, ...]]:
    """The suites, and the names of ignored directories that the copies borrow from the checkout."""
    section = only_known(config.get("red-first", {}), {"suites", "links"}, "[red-first]")
    listed = section.get("suites", [])
    if not isinstance(listed, list) or not listed:
        raise CannotRun(f"{CONFIG}: red-first needs at least one [[red-first.suites]]")
    return (tuple(suite(table, f"[[red-first.suites]] number {number}") for number, table in enumerate(listed, 1)),
            texts(section.get("links", [".venv", "node_modules"]), "[red-first] links"))


def suite(given: object, where: str) -> Suite:
    table = only_known(given, SUITE_SETTINGS, where)
    if absent := sorted({"code", "tests", "run", "project", "command"} - table.keys()):
        raise CannotRun(f"{CONFIG}: {where} needs {', '.join(absent)}")
    environment, failed = table.get("environment", {}), table.get("failed", [1])
    if not isinstance(environment, Mapping) or not all(isinstance(value, str) for value in environment.values()):
        raise CannotRun(f"{CONFIG}: {where} environment must be a table of texts")
    if not isinstance(failed, list) or not failed or not all(type(each) is int and each for each in failed):
        raise CannotRun(f"{CONFIG}: {where} failed must be a list of exit statuses other than 0")
    command = texts(table["command"], f"{where} command")
    if not any("{test}" in word for word in command):
        raise CannotRun(f"{CONFIG}: {where} command must hold {{test}}, the file to run")
    return Suite(code=texts(table["code"], f"{where} code"), tests=texts(table["tests"], f"{where} tests"),
                 run=texts(table["run"], f"{where} run"), project=str(table["project"]), command=command,
                 environment=environment, failed=tuple(failed))


# --- what the branch holds --------------------------------------------------------------------


def fixes(repository: Repository, start: str, suites: Collection[Suite]) -> list[Fix]:
    """The branch's fixes that change code, oldest first."""
    shown = f"--format=%H%x00%s%x00%(trailers:key={TRAILER},valueonly,unfold,separator=%x00)"
    found = []
    for line in repository.git("log", "--reverse", "--no-merges", shown, f"{start}..HEAD").splitlines():
        commit, subject, *reasons = line.split("\0")
        if FIX.match(subject):
            paths = changed(repository, f"{commit}^", commit)
            if any(matches(path, each.code) and not matches(path, each.tests) for path in paths for each in suites):
                found.append(Fix(commit, subject, paths, tuple(filter(None, map(str.strip, reasons)))))
    return found


def changed(repository: Repository, before: str, after: str) -> tuple[str, ...]:
    """Files added or changed between two commits."""
    listed = repository.git("diff", "--name-only", "-z", "--no-renames", "--diff-filter=AM", before, after)
    return tuple(path for path in listed.split("\0") if path)


# --- running ----------------------------------------------------------------------------------


@contextmanager
def copies(repository: Repository) -> Iterator[Path]:
    """A directory for copies of commits, which git ignores."""
    home = repository.root / WORKSPACE
    home.mkdir(exist_ok=True)
    (home / ".gitignore").write_text("*\n", encoding="utf-8")
    made = Path(tempfile.mkdtemp(dir=home))
    try:
        yield made
    finally:
        shutil.rmtree(made, ignore_errors=True)


def copy(repository: Repository, commit: str, target: Path, only: Collection[str] = ()) -> None:
    """Write a commit's files to a directory, or only some of them."""
    literal = [f":(literal){path}" for path in only]
    packed = subprocess.run(["git", "archive", "--format=tar", commit, "--", *literal], cwd=repository.root,
                            capture_output=True, check=False, env=git_environment())
    if packed.returncode:
        raise CannotRun(f"git archive {commit} failed: {packed.stderr.decode(errors='replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(packed.stdout)) as files:
        files.extractall(target, filter="tar")


def link(repository: Repository, target: Path, names: Collection[str]) -> None:
    """Lend a copy the checkout's installed dependencies."""
    ignored = repository.git("ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory")
    for path in map(PurePosixPath, filter(None, ignored.split("\0"))):
        place = target / path
        if path.name in names and place.parent.is_dir() and not place.exists():
            place.symlink_to(repository.root / path)


def run(tree: Path, test: str, asked: Suite) -> Result:
    project = next((parent for parent in (tree / test).parents
                    if parent.is_relative_to(tree) and (parent / asked.project).is_file()), None)
    if project is None:
        raise CannotRun(f"{test}: no directory above it holds {asked.project}")
    values = {"{tree}": str(tree), "{project}": str(project), "{test}": str((tree / test).relative_to(project))}

    def filled(text: str) -> str:
        for name, value in values.items():
            text = text.replace(name, value)
        return text
    command = [filled(word) for word in asked.command]
    try:
        done = subprocess.run(command, cwd=project, capture_output=True, text=True, check=False, errors="replace",
                              env={**git_environment(), **{key: filled(value)
                                                           for key, value in asked.environment.items()}})
    except OSError as error:
        raise CannotRun(f"{test}: `{' '.join(command)}` did not start in {project.name}: {error}") from error
    return Result(done.returncode, done.stdout + done.stderr)


# --- the rule ---------------------------------------------------------------------------------


def verdict(test: str, before: Result, after: Result, asked: Suite) -> tuple[bool, str]:
    """Whether the test shows the bug and its fix, and what happened."""
    if after.status:
        last = "\n    ".join(after.output.strip().splitlines()[-OUTPUT_LINES:])
        return False, f"{test} does not pass with the fix:\n    {last}"
    if before.status in asked.failed:
        return True, f"{test} fails without the fix and passes with it"
    if before.status:
        return False, f"{test} cannot run without the fix (exit status {before.status}), so it shows nothing"
    return False, f"{test} passes without the fix too"


def judge(repository: Repository, start: str, fix: Fix, suites: Collection[Suite],
          links: Collection[str]) -> tuple[bool, list[str]]:
    """Whether one of the fix's tests proves it, and what each of them showed."""
    branch = changed(repository, start, fix.commit)
    own = [path for path in fix.paths if any(each.runs(path) for each in suites)]
    tests = own or [path for path in branch if any(each.runs(path) for each in suites)]
    if not tests:
        return False, ["no test came with it"]
    support = [path for path in branch if any(matches(path, each.tests) for each in suites)]
    seen = []
    with copies(repository) as room:
        before, after = room / "before", room / "after"
        for tree, commit in ((before, f"{fix.commit}^"), (after, fix.commit)):
            tree.mkdir()
            copy(repository, commit, tree)
            link(repository, tree, links)
        copy(repository, fix.commit, before, only=support)
        for test in tests:
            asked = next(each for each in suites if each.runs(test))
            proves, said = verdict(test, run(before, test, asked), run(after, test, asked), asked)
            if proves:
                return True, [said]
            seen.append(said)
    return False, seen


def check(repository: Repository, config: Mapping[str, object], base: str) -> tuple[list[str], list[str]]:
    """The fixes that are proven or excused, and those that are not."""
    suites, links = plan(config)
    start = repository.merge_base(base)
    passed, problems = [], []
    for fix in fixes(repository, start, suites):
        if fix.reasons:
            passed.append(f"{fix}: {TRAILER} trailer: {'; '.join(fix.reasons)}")
            continue
        proven, seen = judge(repository, start, fix, suites, links)
        if proven:
            passed.append(f"{fix}: {seen[0]}")
        else:
            advice = ("Put a test that fails without the fix in the same commit, or give that commit the trailer "
                      f"`{TRAILER}: <why>`")
            problems.append("\n  ".join([f"{fix} is not proven:", *seen, advice]))
    return passed, problems
