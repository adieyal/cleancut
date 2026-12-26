"""Changed lines have tests, and no part of the project falls below its level.

It reads the lcov reports the test runners wrote, so any language will do. A report's relative paths start at
the directory the report is in. A line counts as tested when any of the reports ran it.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .repository import CONFIG, CannotRun, Repository, only_known, texts

HUNK = re.compile(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@")
CHANGED = 90

Lines = Mapping[int, bool]  # each line that holds code, and whether a test ran it


@dataclass(frozen=True)
class Plan:
    changed: int  # percent of the changed lines that tests must run
    levels: Mapping[str, int]  # directory -> percent of its lines that tests must run
    exclude: tuple[str, ...]


def plan(config: Mapping[str, object]) -> Plan:
    section = only_known(config.get("coverage", {}), {"changed", "levels", "exclude"}, "[coverage]")
    levels = section.get("levels", {})
    if not isinstance(levels, Mapping):
        raise CannotRun(f"{CONFIG}: [coverage.levels] must be a table")
    return Plan(changed=percent(section.get("changed", CHANGED), "[coverage] changed"),
                levels={directory.rstrip("/"): percent(level, f"[coverage.levels] {directory!r}")
                        for directory, level in levels.items()},
                exclude=texts(section.get("exclude", []), "[coverage] exclude"))


def percent(value: object, where: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
        raise CannotRun(f"{CONFIG}: {where} must be a whole number from 0 to 100")
    return value


# --- reading ----------------------------------------------------------------------------------


def parse(text: str) -> Iterator[tuple[str, int, bool]]:
    """Each file, line and whether it ran, from an lcov report."""
    source = None
    for line in text.splitlines():
        field, _, value = line.partition(":")
        if field == "SF":
            source = value
        elif field == "DA" and source is not None:
            number, hits = value.split(",")[:2]
            yield source, int(number), int(hits) > 0


def tested(repository: Repository, reports: Iterable[Path]) -> dict[str, dict[int, bool]]:
    """What the reports say about the repository's own files, by path."""
    known, found = frozenset(repository.files(untracked=True)), {}
    for report in reports:
        try:
            rows = list(parse(report.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise CannotRun(f"{report}: not a readable lcov report: {error}") from error
        ours = [(path, number, ran) for source, number, ran in rows
                if (path := inside(repository.root, report, source)) in known]
        if not ours:
            raise CannotRun(f"{report}: it names no file of this repository, so it proves nothing")
        for path, number, ran in ours:
            lines = found.setdefault(path, {})
            lines[number] = lines.get(number, False) or ran
    return found


def inside(root: Path, report: Path, source: str) -> str | None:
    path = (report.resolve().parent / source).resolve()
    return path.relative_to(root.resolve()).as_posix() if path.is_relative_to(root.resolve()) else None


def changed_lines(repository: Repository, start: str, paths: Collection[str]) -> dict[str, set[int]]:
    """The lines of these files that differ from a commit. Every line of a new file does."""
    tracked = frozenset(repository.files())
    return {path: added(repository.git("diff", "--unified=0", "--no-renames", "--no-color", "--no-ext-diff", start,
                                       "--", f":(literal){path}")) if path in tracked
            else set(range(1, len(repository.read(path).splitlines()) + 1)) for path in paths}


def added(diff: str) -> set[int]:
    return {number for line in diff.splitlines() if (hunk := HUNK.match(line))
            for number in range(int(hunk[1]), int(hunk[1]) + int(hunk[2] or 1))}


# --- the rules --------------------------------------------------------------------------------


def share(lines: Collection[bool]) -> int:
    """Percent that ran, rounded down."""
    return 100 * sum(lines) // len(lines)


def inside_of(found: Mapping[str, Lines], directory: str) -> list[bool]:
    """Whether each line of the directory's files ran. `.` is the whole repository."""
    return [ran for path, numbers in found.items() if PurePosixPath(path).is_relative_to(directory)
            for ran in numbers.values()]


def ranges(numbers: Iterable[int]) -> str:
    """1, 2, 3, 7 -> `1-3, 7`."""
    spans: list[list[int]] = []
    for number in sorted(numbers):
        if spans and number == spans[-1][1] + 1:
            spans[-1][1] = number
        else:
            spans.append([number, number])
    return ", ".join(str(first) if first == last else f"{first}-{last}" for first, last in spans)


def untested_changes(found: Mapping[str, Lines], changed: Mapping[str, set[int]], wanted: int) -> Iterator[str]:
    touched = {path: {number: ran for number, ran in lines.items() if number in changed.get(path, ())}
               for path, lines in found.items()}
    ran = [hit for lines in touched.values() for hit in lines.values()]
    if not ran or share(ran) >= wanted:
        return
    for path, lines in sorted(touched.items()):
        if missed := [number for number, hit in lines.items() if not hit]:
            yield f"{path}: no test runs the changed lines {ranges(missed)}"
    yield f"tests run {share(ran)}% of the changed lines; at least {wanted}% is needed"


def below_level(found: Mapping[str, Lines], levels: Mapping[str, int]) -> Iterator[str]:
    for directory, level in levels.items():
        lines = inside_of(found, directory)
        if lines and share(lines) < level:
            yield f"{directory}: tests run {share(lines)}% of its lines, below its level of {level}%; add tests"


def summary(found: Mapping[str, Lines], levels: Mapping[str, int]) -> Iterator[str]:
    """What each reported directory with a level has now, so that a level can follow it up."""
    for directory, level in levels.items():
        if lines := inside_of(found, directory):
            yield f"{directory}: {share(lines)}% (level {level}%)"


def check(repository: Repository, config: Mapping[str, object], base: str,
          reports: Collection[Path]) -> tuple[list[str], list[str]]:
    """What the levels are at, and every problem."""
    asked = plan(config)
    start = repository.merge_base(base)
    found = {path: lines for path, lines in tested(repository, reports).items()
             if not any(fnmatch.fnmatchcase(path, pattern) for pattern in asked.exclude)}
    changed = changed_lines(repository, start, found)
    return list(summary(found, asked.levels)), [*untested_changes(found, changed, asked.changed),
                                                *below_level(found, asked.levels)]
