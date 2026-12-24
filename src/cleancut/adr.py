"""Two checks on architecture decision records (ADRs), which live in any `docs/adr/` directory.

- `adr-check`: numbers are unique, also against the base branch, and the front matter has a known status.
- `adr-required`: a branch that changes a contract listed in cleancut.toml changes an ADR too, or says why
  not.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from .repository import CONFIG, NO_BASE, CannotRun, Repository, only_known, texts

STATUSES = ("proposed", "accepted", "rejected")
SUPERSEDED = re.compile(r"superseded by (?!0000)\d{4}")
NUMBERED = re.compile(r"(?!0000)(\d{4})-.+\.md")
FIELD = re.compile(r"([A-Za-z_][\w-]*):(?:\s+(.*))?")
TRAILER = "ADR"
SETTINGS = {"contracts", "duplicates"}


def directory_of(path: str) -> str | None:
    """The `docs/adr` directory that holds a Markdown file directly, or None for any other file."""
    parent = PurePosixPath(path).parent
    return parent.as_posix() if path.endswith(".md") and parent.parts[-2:] == ("docs", "adr") else None


# --- adr-check --------------------------------------------------------------------------------


def number_of(name: str) -> str | None:
    match = NUMBERED.fullmatch(name)
    return match[1] if match else None


def by_directory(paths: Iterable[str]) -> dict[str, list[str]]:
    """ADR file names by directory."""
    found: dict[str, list[str]] = {}
    for path in paths:
        if (directory := directory_of(path)) is not None:
            found.setdefault(directory, []).append(PurePosixPath(path).name)
    return found


def by_number(names: Iterable[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for name in names:
        if (number := number_of(name)) is not None:
            found.setdefault(number, []).append(name)
    return found


def number_problems(directory: str, names: Collection[str], base_names: Collection[str], base: str,
                    duplicates: Mapping[str, frozenset[str]]) -> Iterator[str]:
    """Names without a number, and numbers claimed twice here or already taken on the base branch."""
    taken = [int(number) for name in (*names, *base_names) if (number := number_of(name))]
    advice = f"the next free number in {directory} is {max(taken, default=0) + 1:04d}"
    for name in names:
        if number_of(name) is None:
            yield f"{directory}/{name}: the name must be NNNN-short-title.md, from 0001; {advice}"
    on_base = by_number(base_names)
    for number, claimed in sorted(by_number(names).items()):
        if len(claimed) > 1 and duplicates.get(f"{directory}/{number}") != frozenset(claimed):
            yield f"{directory}: number {number} is used twice: {', '.join(sorted(claimed))}; {advice}"
        for name in claimed:
            others = [other for other in on_base.get(number, ()) if other != name]
            if others and name not in base_names:
                yield f"{directory}/{name}: {base} already has {number} ({', '.join(others)}); {advice}"


def front_matter(text: str) -> dict[str, str]:
    """The top-level `key: value` lines between the first two `---`. Nested values are skipped, not read.
    Raises ValueError with what is wrong."""
    lines = text.splitlines()
    if not lines or lines[0].rstrip() != "---":
        raise ValueError("it needs front matter: `---` on line 1, `status: proposed`, then `---`")
    ends = [index for index, line in enumerate(lines) if index and line.rstrip() == "---"]
    if not ends:
        raise ValueError("the front matter has no closing `---`")
    fields: dict[str, str] = {}
    for line in lines[1:ends[0]]:
        if not line.strip() or line.lstrip().startswith("#") or (fields and line[0] in " \t-"):
            continue
        match = FIELD.fullmatch(line.rstrip())
        if match is None:
            raise ValueError(f"the front matter line {line.strip()!r} is not `key: value`")
        if match[1] in fields:
            raise ValueError(f"the front matter has {match[1]!r} twice")
        fields[match[1]] = re.sub(r"(^|\s+)#.*$", "", match[2] or "").strip()
    return fields


def status_problem(text: str) -> str | None:
    try:
        status = front_matter(text).get("status", "")
    except ValueError as error:
        return str(error)
    if len(status) > 1 and status[0] == status[-1] and status[0] in "'\"":
        status = status[1:-1]
    if status in STATUSES or SUPERSEDED.fullmatch(status):
        return None
    expected = f"{', '.join(STATUSES)} or `superseded by NNNN`"
    return f"its status is {status!r}; use {expected}" if status else f"it has no status; use {expected}"


def known_duplicates(config: Mapping[str, object]) -> dict[str, frozenset[str]]:
    """`<directory>/<number>` -> the files that shared that number before the project adopted the check."""
    table = only_known(config.get("adr", {}), SETTINGS, "[adr]").get("duplicates", {})
    if not isinstance(table, Mapping):
        raise CannotRun(f"{CONFIG}: [adr.duplicates] must be a table")
    return {key: frozenset(texts(names, f"adr.duplicates.{key}")) for key, names in table.items()}


def check(repository: Repository, config: Mapping[str, object], base: str, *,
          base_required: bool) -> list[str]:
    """Every problem with the repository's ADRs. Without the base commit, only this checkout is compared."""
    if base_required and not repository.has_commit(base):
        raise CannotRun(NO_BASE.format(base))
    here = by_directory(repository.files(untracked=True))
    on_base = by_directory(repository.files_at(base)) if repository.has_commit(base) else {}
    duplicates = known_duplicates(config)
    problems = []
    for directory, names in sorted(here.items()):
        problems += number_problems(directory, names, on_base.get(directory, ()), base, duplicates)
        problems += [f"{directory}/{name}: {problem}" for name in names
                     if (problem := status_problem(repository.read(f"{directory}/{name}")))]
    still_shared = {f"{directory}/{number}" for directory, names in here.items()
                    for number, claimed in by_number(names).items() if len(claimed) > 1}
    problems += [f"{CONFIG}: adr.duplicates {key!r} is no longer a duplicate; remove it"
                 for key in sorted(duplicates.keys() - still_shared)]
    return problems


# --- adr-required -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Contract:
    """Paths other code or people rely on. `adr` names the directories whose ADRs can record a change to them,
    or is empty when any ADR will do."""

    label: str
    paths: tuple[str, ...]
    adr: tuple[str, ...] = ()

    def holds(self, path: str) -> bool:
        return any(fnmatch.fnmatchcase(path, pattern) for pattern in self.paths)

    def recorded_by(self, adr: str) -> bool:
        return not self.adr or directory_of(adr) in self.adr


# Whoever can edit the configuration can switch the checks off, so changing it is always a contract change.
OWN_CONFIG = Contract("guardrails", (CONFIG,))


def contracts(config: Mapping[str, object]) -> tuple[Contract, ...]:
    listed = only_known(config.get("adr", {}), SETTINGS, "[adr]").get("contracts", [])
    if not isinstance(listed, list) or not listed:
        raise CannotRun(f"{CONFIG}: adr-required needs at least one [[adr.contracts]]")
    found = [OWN_CONFIG]
    for number, item in enumerate(listed, 1):
        where = f"[[adr.contracts]] number {number}"
        table = only_known(item, {"label", "paths", "adr"}, where)
        if not isinstance(table.get("label"), str) or "paths" not in table:
            raise CannotRun(f"{CONFIG}: {where} needs a `label` and `paths`")
        directories = tuple(path.rstrip("/") for path in texts(table.get("adr", []), f"{where} adr"))
        if wrong := [path for path in directories if directory_of(f"{path}/x.md") is None]:
            raise CannotRun(f"{CONFIG}: {where}: {wrong[0]} is not a docs/adr directory")
        found.append(Contract(str(table["label"]), texts(table["paths"], f"{where} paths"), directories))
    return tuple(found)


def judge(paths: Collection[str], adrs: Collection[str], reasons: Collection[str],
          listed: Iterable[Contract]) -> tuple[list[str], list[str]]:
    """What passed and what is missing, given a branch's changed paths, its new or changed ADRs and its
    trailers."""
    passed, missing = [], []
    for contract in listed:
        touched = sorted(path for path in paths if contract.holds(path))
        if not touched:
            continue
        change = f"{contract.label} ({', '.join(touched)})"
        if recorded := sorted(adr for adr in adrs if contract.recorded_by(adr)):
            passed.append(f"{change}: {', '.join(recorded)}")
        elif reasons:
            passed.append(f"{change}: {TRAILER} trailer: {'; '.join(reasons)}")
        else:
            place = " or ".join(contract.adr) or "a docs/adr directory"
            missing.append(f"{change} changed without an ADR. Add or update one in {place}, or give a commit "
                           f"the trailer `{TRAILER}: <path or reason>`")
    return passed, missing


def changes(repository: Repository, base: str) -> tuple[list[str], list[str]]:
    """Paths changed between the merge base and the working tree, new files included, and the ADR trailers."""
    start = repository.merge_base(base)
    listed = (repository.git("diff", "--name-only", "--no-renames", "-z", start)
              + repository.git("ls-files", "--others", "--exclude-standard", "-z"))
    trailers = repository.git("log", "--format=%(trailers:only,unfold)", f"{start}..HEAD").splitlines()
    reasons = [value.strip() for line in trailers for key, _, value in [line.partition(":")]
               if key.strip().lower() == TRAILER.lower() and value.strip()]
    return sorted({path for path in listed.split("\0") if path}), reasons


def required(repository: Repository, config: Mapping[str, object], base: str) -> tuple[list[str], list[str]]:
    listed = contracts(config)
    paths, reasons = changes(repository, base)
    # A deleted ADR records nothing.
    adrs = [path for path in paths if directory_of(path) is not None and repository.has(path)]
    return judge(paths, adrs, reasons, listed)
