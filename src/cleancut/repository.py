"""What the repository checks share: cleancut.toml, and what git knows about the checkout."""

from __future__ import annotations

import os
import subprocess
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

CONFIG = "cleancut.toml"
DEFAULT_BASE = "origin/main"
BASE_VARIABLE = "CLEANCUT_BASE"
NO_BASE = "there is no commit {!r} to compare with; fetch it, or name another with --base"

# Variables that make git use another repository (`git rev-parse --local-env-vars`). Git hooks set some.
LOCAL_GIT_VARIABLES = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
})


class CannotRun(Exception):
    """The check could not run, so it says nothing about the project. Exit status 2."""


def git_environment() -> dict[str, str]:
    """The environment without variables that point git at another repository."""
    return {key: value for key, value in os.environ.items() if key not in LOCAL_GIT_VARIABLES}


@dataclass(frozen=True)
class Repository:
    root: Path

    @classmethod
    def containing(cls, start: Path) -> Repository:
        return cls(Path(cls(start).git("rev-parse", "--show-toplevel").strip()))

    def git(self, *args: str) -> str:
        found = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, check=False,
                               env=git_environment())
        if found.returncode:
            raise CannotRun(f"git {' '.join(args)} failed: {found.stderr.strip()}")
        return found.stdout

    def files(self, *, untracked: bool = False) -> list[str]:
        """Paths git tracks or has staged that still exist, optionally with new files it does not ignore."""
        others = ("--others", "--exclude-standard") if untracked else ()
        listed = self.git("ls-files", "-z", "--cached", *others).split("\0")
        return sorted({path for path in listed if path and self.has(path)})

    def has(self, path: str) -> bool:
        return (self.root / path).is_file()

    def read(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8")

    def has_commit(self, ref: str) -> bool:
        try:
            self.git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        except CannotRun:
            return False
        return True

    def merge_base(self, base: str) -> str:
        if not self.has_commit(base):
            raise CannotRun(NO_BASE.format(base))
        return self.git("merge-base", base, "HEAD").strip()

    def files_at(self, commit: str) -> list[str]:
        return [path for path in self.git("ls-tree", "-r", "-z", "--name-only", commit).split("\0") if path]

    def read_at(self, commit: str, path: str) -> str | None:
        """The file as it was in a commit, or None when it was not there."""
        return self.git("show", f"{commit}:{path}") if path in self.files_at(commit) else None


def settings(repository: Repository) -> Mapping[str, object]:
    """cleancut.toml at the repository's root; empty when there is none."""
    if not repository.has(CONFIG):
        return {}
    try:
        found = tomllib.loads(repository.read(CONFIG))
    except tomllib.TOMLDecodeError as error:
        raise CannotRun(f"{CONFIG}: {error}") from error
    only_known(found, {"base", "adr", "ratchet", "coverage", "red-first"}, "the top level")
    return found


def only_known(table: object, known: Collection[str], where: str) -> Mapping[str, object]:
    """The table, refused when it holds a key no check reads: a typing error must not switch a check off."""
    if not isinstance(table, Mapping):
        raise CannotRun(f"{CONFIG}: {where} must be a table")
    if unknown := sorted(table.keys() - set(known)):
        raise CannotRun(f"{CONFIG}: {where} has unknown settings: {', '.join(unknown)}")
    return table


def texts(value: object, where: str) -> tuple[str, ...]:
    """One text or a list of them."""
    values = [value] if isinstance(value, str) else value
    if not isinstance(values, list) or not all(isinstance(item, str) and item for item in values):
        raise CannotRun(f"{CONFIG}: {where} must be a text or a list of texts")
    return tuple(values)


def chosen_base(asked: str | None, config: Mapping[str, object]) -> str:
    """The commit to compare with: --base, else $CLEANCUT_BASE (for CI), else `base` in cleancut.toml."""
    return asked or os.environ.get(BASE_VARIABLE) or str(config.get("base", DEFAULT_BASE))
