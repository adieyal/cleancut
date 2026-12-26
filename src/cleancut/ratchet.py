"""Numbers that may fall but not rise, such as long files, lint suppressions or type errors.

cleancut.toml says what to measure. The limits live in a JSON file, as measure -> name -> limit; a name that
is absent has the measure's default limit. When a number falls, `cleancut ratchet --lower` records it. To
raise one, write its limit as `{"limit": 59, "adr": "docs/adr/0009-why.md"}`: the ADR must exist, and one ADR
allows one raise.
Raises are judged against the limits at the merge base with the base branch.
"""

from __future__ import annotations

import fnmatch
import json
import re
import subprocess
import tomllib
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import PurePosixPath

from .adr import directory_of
from .repository import CONFIG, CannotRun, Repository, only_known, texts

CODE = frozenset({".py", ".ts", ".tsx", ".mts", ".cts", ".mjs", ".js", ".jsx", ".cjs"})
TEST_DIRECTORIES = frozenset({"test", "tests"})
SUPPRESSION = re.compile(r"(?:#|//|/\*)\s*(?:noqa\b|ruff:\s*noqa|(?:type|pyright|mypy):\s*ignore|arch:"
                         r"|pragma:\s*no cover|(?:v8|c8|istanbul)\s+ignore|node:coverage\s+(?:ignore|disable)"
                         r"|eslint-disable|@ts-ignore|@ts-expect-error|@ts-nocheck)")
LOWER = "run `cleancut ratchet --lower`"
TOTAL = "total"  # the name of a measure's only number
MEASURE_SETTINGS = {
    "file-lines": {"builtin", "advice", "may-rise", "exclude", "over", "step"},
    "suppressions": {"builtin", "advice", "may-rise", "exclude"},
    "words": {"builtin", "advice", "may-rise", "exclude", "words"},
    None: {"command", "read", "exits", "default", "step", "advice", "may-rise"},
}
ADVICE = {"file-lines": "split the file", "suppressions": "fix what it hides",
          "words": "take the listed words out"}

Numbers = Mapping[str, int]


@dataclass(frozen=True)
class Entry:
    limit: int
    adr: str | None = None

    @classmethod
    def parse(cls, value: object, where: str) -> Entry:
        found = cls(value) if is_count(value) else cls(value.get("limit"), value.get("adr")) \
            if isinstance(value, dict) and value.keys() <= {"limit", "adr"} else None
        if found is None or not is_count(found.limit) or not isinstance(found.adr, str | None):
            raise CannotRun(f"{where} must be a whole number, or an object with `limit` and `adr`")
        return found

    def dump(self) -> object:
        return self.limit if self.adr is None else {"limit": self.limit, "adr": self.adr}


Limits = Mapping[str, Mapping[str, Entry]]


@dataclass(frozen=True)
class Measure:
    """One thing to count, by a builtin or a command, and the rules for its limits."""

    builtin: str | None = None
    command: tuple[str, ...] = ()
    read: str | None = None
    exits: tuple[int, ...] = (0,)
    exclude: tuple[str, ...] = ()
    words: tuple[str, ...] = ()
    default: int = 0
    step: int = 1
    may_rise: bool = True
    advice: str = "bring it down"

    def limit_for(self, number: int) -> int:
        return -(-number // self.step) * self.step


@dataclass(frozen=True)
class Plan:
    limits: str
    measures: Mapping[str, Measure]


def is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


# --- cleancut.toml ----------------------------------------------------------------------------


def plan(config: Mapping[str, object]) -> Plan:
    section = only_known(config.get("ratchet", {}), {"limits", "measures"}, "[ratchet]")
    listed = section.get("measures", {})
    if not isinstance(listed, Mapping) or not listed:
        raise CannotRun(f"{CONFIG}: ratchet needs at least one [ratchet.measures.<name>]")
    return Plan(limits=str(section.get("limits", "ratchet.json")),
                measures={name: measure(name, table) for name, table in listed.items()})


def measure(name: str, table: object) -> Measure:
    where = f"[ratchet.measures.{name}]"
    builtin = table.get("builtin") if isinstance(table, Mapping) else None
    if builtin is not None and builtin not in ADVICE:
        known = ", ".join(sorted(ADVICE))
        raise CannotRun(f"{CONFIG}: {where} has no builtin {builtin!r}; use {known}, or `command`")
    given = only_known(table, MEASURE_SETTINGS[builtin], where)
    if builtin is None and "command" not in given:
        raise CannotRun(f"{CONFIG}: {where} needs `builtin` or `command`")
    if builtin == "words" and not given.get("words"):
        raise CannotRun(f"{CONFIG}: {where} needs `words`")

    def number(key: str, otherwise: int, least: int = 0) -> int:
        value = given.get(key, otherwise)
        if not is_count(value) or value < least:
            raise CannotRun(f"{CONFIG}: {where} {key} must be a whole number of at least {least}")
        return value

    exits = given.get("exits", [0])
    if not isinstance(exits, list) or not exits or not all(map(is_count, exits)):
        raise CannotRun(f"{CONFIG}: {where} exits must be a list of exit statuses")
    if not isinstance(given.get("may-rise", True), bool):
        raise CannotRun(f"{CONFIG}: {where} may-rise must be true or false")
    long_files = builtin == "file-lines"
    return Measure(
        builtin=builtin,
        command=texts(given["command"], f"{where} command") if builtin is None else (),
        read=str(given["read"]) if "read" in given else None,
        exits=tuple(exits),
        exclude=texts(given.get("exclude", []), f"{where} exclude"),
        words=texts(given.get("words", []), f"{where} words"),
        default=number("over", 800) if long_files else number("default", 0),
        step=number("step", 50 if long_files else 1, least=1),
        may_rise=bool(given.get("may-rise", True)),
        advice=str(given.get("advice", ADVICE.get(str(builtin), "bring it down"))),
    )


# --- measuring --------------------------------------------------------------------------------


def is_test(path: str) -> bool:
    """A test's path, or a pattern that matches only tests."""
    pure = PurePosixPath(path)
    return (bool(TEST_DIRECTORIES.intersection(pure.parts)) or pure.name.startswith("test_")
            or ".test." in pure.name or ".spec." in pure.name)


def is_source(path: str) -> bool:
    """Code that ships or runs, not a test."""
    return PurePosixPath(path).suffix in CODE and not is_test(path)


def sources(repository: Repository, exclude: tuple[str, ...]) -> Iterator[str]:
    return (path for path in repository.files()
            if is_source(path) and not any(fnmatch.fnmatchcase(path, pattern) for pattern in exclude))


def long_files(repository: Repository, asked: Measure) -> Numbers:
    lengths = {path: len(repository.read(path).splitlines()) for path in sources(repository, asked.exclude)}
    return {path: length for path, length in lengths.items() if length > asked.default}


def suppressions(repository: Repository, asked: Measure) -> Numbers:
    """Suppression comments, plus each rule a pyproject.toml ignores for files that are not tests."""
    comments = sum(len(SUPPRESSION.findall(repository.read(path)))
                   for path in sources(repository, asked.exclude))
    ignored = 0
    for path in repository.files():
        if PurePosixPath(path).name != "pyproject.toml":
            continue
        try:
            lint = tomllib.loads(repository.read(path)).get("tool", {}).get("ruff", {}).get("lint", {})
        except tomllib.TOMLDecodeError as error:
            raise CannotRun(f"{path}: {error}") from error
        ignored += sum(len(rules) for files, rules in lint.get("per-file-ignores", {}).items()
                       if not is_test(files))
    return {TOTAL: comments + ignored}


def listed_words(repository: Repository, asked: Measure, settings: Collection[str]) -> Numbers:
    """How often each file that is not a test holds one of the words, whole and in any case. Every text file
    counts, not only code, because settings and pages ship too. cleancut's own settings, which name the words and the files, do not."""
    pattern = re.compile(rf"(?<![A-Za-z0-9])(?:{'|'.join(map(re.escape, asked.words))})(?![A-Za-z0-9])",
                         re.IGNORECASE)
    found = {}
    for path in repository.files():
        if path in settings or is_test(path) or any(fnmatch.fnmatchcase(path, each) for each in asked.exclude):
            continue
        try:
            found[path] = len(pattern.findall(repository.read(path)))
        except UnicodeDecodeError:
            continue
    return {path: number for path, number in found.items() if number}


def commanded(repository: Repository, name: str, asked: Measure) -> Numbers:
    """What the command prints as JSON: a number, or an object of names and numbers. `read` picks it from
    inside a larger object."""
    shown = " ".join(asked.command)
    try:
        ran = subprocess.run(asked.command, cwd=repository.root, capture_output=True, text=True, check=False)
    except OSError as error:
        raise CannotRun(f"{name}: `{shown}` did not start: {error}") from error
    if ran.returncode not in asked.exits:
        raise CannotRun(f"{name}: `{shown}` exited with {ran.returncode}: {ran.stderr.strip()[-500:]}")
    try:
        value = json.loads(ran.stdout)
        for key in asked.read.split(".") if asked.read else ():
            value = value[key]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        wanted = f" with {asked.read}" if asked.read else ""
        raise CannotRun(f"{name}: `{shown}` printed no JSON{wanted}") from error
    numbers = value if isinstance(value, dict) else {TOTAL: value}
    if not all(map(is_count, numbers.values())):
        raise CannotRun(f"{name}: `{shown}` must give a whole number, or an object of them")
    return numbers


def measured(repository: Repository, asked: Plan) -> dict[str, Numbers]:
    settings = {CONFIG, PurePosixPath(asked.limits).as_posix()}
    builtins = {"file-lines": long_files, "suppressions": suppressions,
                "words": partial(listed_words, settings=settings)}
    return {name: builtins[measure.builtin](repository, measure) if measure.builtin
            else commanded(repository, name, measure) for name, measure in asked.measures.items()}


# --- the rules --------------------------------------------------------------------------------


def parse(text: str, where: str) -> Limits:
    try:
        sections = json.loads(text)
    except json.JSONDecodeError as error:
        raise CannotRun(f"{where}: {error}") from error
    if not isinstance(sections, dict) or not all(isinstance(entries, dict) for entries in sections.values()):
        raise CannotRun(f"{where} must map each measure to its limits")
    return {section: {name: Entry.parse(value, f"{where}: {section}: {name}")
                      for name, value in entries.items()} for section, entries in sections.items()}


def unmatched(limits: Limits, measures: Mapping[str, Measure]) -> Iterator[str]:
    """Measures without limits, and limits for something no longer measured."""
    yield from (f"{name}: it has no limits yet; run `cleancut ratchet --init`" for name in measures
                if name not in limits)
    yield from (f"{name}: it has limits but {CONFIG} does not measure it; remove them" for name in limits
                if name not in measures)


def over_or_stale(limits: Limits, numbers: Mapping[str, Numbers],
                  measures: Mapping[str, Measure]) -> Iterator[str]:
    """Numbers above their limit, and limits that no longer fit their number."""
    for name, asked in measures.items():
        entries = limits.get(name)
        if entries is None:
            continue
        for key in sorted(entries.keys() | numbers[name].keys()):
            number = numbers[name].get(key, 0)
            limit = entries[key].limit if key in entries else asked.default
            if number > limit:
                raising = " To raise the limit, name an ADR in its entry." if asked.may_rise else ""
                yield f"{name}: {key} is {number}, over its limit of {limit}; {asked.advice}.{raising}"
            elif key in entries and asked.limit_for(number) != limit:
                yield f"{name}: {key} fell to {number}, so its limit of {limit} is out of date; {LOWER}"


def raised(limits: Limits, before: Limits, measures: Mapping[str, Measure],
           repository: Repository) -> Iterator[str]:
    """Limits above the merge base's that do not name a new ADR. A measure the base did not have is new."""
    for name, asked in measures.items():
        if name not in before:
            continue
        entries, default = limits.get(name, {}), Entry(asked.default)
        for key in sorted(entries.keys() | before[name].keys()):
            entry, old = entries.get(key, default), before[name].get(key, default)
            if entry.limit <= old.limit:
                continue
            if not asked.may_rise:
                yield f"{name}: {key} may not rise; {asked.advice}"
            elif entry.adr is None or directory_of(entry.adr) is None or not repository.has(entry.adr):
                yield (f"{name}: {key} rises from {old.limit} to {entry.limit} without naming an ADR "
                       "that exists")
            elif entry.adr == old.adr:
                yield (f"{name}: {key} rises again on {entry.adr}, which already allowed {old.limit}; "
                       "it needs its own ADR")


def lowered(limits: Limits, numbers: Mapping[str, Numbers], measures: Mapping[str, Measure]) -> Limits:
    """The limits with every number that fell recorded. Nothing is raised or added. An entry that reached
    zero goes, unless the default that would replace it is higher."""
    return {name: {key: Entry(min(entry.limit, measures[name].limit_for(numbers[name].get(key, 0))), entry.adr)
                   for key, entry in entries.items()
                   if numbers[name].get(key, 0) or entry.limit < measures[name].default}
            if name in measures else entries
            for name, entries in limits.items()}


def adopted(limits: Limits, numbers: Mapping[str, Numbers], measures: Mapping[str, Measure]) -> Limits:
    """The limits with today's numbers for each measure that has none yet."""
    return {**limits, **{name: {key: Entry(asked.limit_for(number)) for key, number in numbers[name].items()
                                if number > asked.default}
                         for name, asked in measures.items() if name not in limits}}


def dump(limits: Limits) -> str:
    shaped = {name: {key: entry.dump() for key, entry in sorted(entries.items())}
              for name, entries in limits.items()}
    return json.dumps(shaped, indent=2) + "\n"


def check(repository: Repository, config: Mapping[str, object], base: str, *, init: bool = False,
          lower: bool = False) -> list[str]:
    """Every problem with the project's numbers, after recording new or lower limits when asked to."""
    asked = plan(config)
    start = repository.merge_base(base)
    limits = parse(repository.read(asked.limits), asked.limits) if repository.has(asked.limits) else {}
    numbers = measured(repository, asked)
    if init:
        limits = adopted(limits, numbers, asked.measures)
    if lower:
        limits = lowered(limits, numbers, asked.measures)
    if init or lower:
        target = repository.root / asked.limits
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(dump(limits), encoding="utf-8")
    old = repository.read_at(start, asked.limits)
    before = parse(old, f"{asked.limits} at {base}") if old is not None else {}
    return [*unmatched(limits, asked.measures), *over_or_stale(limits, numbers, asked.measures),
            *raised(limits, before, asked.measures, repository)]
