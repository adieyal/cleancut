"""cleancut check | explain CA0nn | standard | init DIR --package NAME | adr-check | adr-required | ratchet
| coverage REPORT... | red-first"""

import argparse
import keyword
import os
import re
import shutil
import sys
from importlib.resources import as_file, files
from pathlib import Path

from . import __version__, adr, checker, coverage, ratchet, redfirst, repository, rules

RENAMED = {"gitignore": ".gitignore", "pre-commit-config.yaml": ".pre-commit-config.yaml"}


def init(destination: Path, package: str) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_]*", package) or keyword.iskeyword(package):
        raise SystemExit("--package must be a lowercase Python identifier")
    if destination.exists():
        raise SystemExit(f"{destination} already exists")
    with as_file(files("cleancut").joinpath("template")) as template:
        destination.mkdir(parents=True)
        try:
            for source in sorted(Path(template).rglob("*")):
                relative = source.relative_to(template)
                if "__pycache__" in relative.parts or not source.is_file():
                    continue
                name = RENAMED.get(relative.as_posix(), relative.as_posix()).replace("starter_app", package)
                target = destination / name
                target.parent.mkdir(parents=True, exist_ok=True)
                text = source.read_text(encoding="utf-8")
                target.write_text(text.replace("starter_app", package).replace("{{version}}", __version__),
                                  encoding="utf-8")
        except BaseException:
            shutil.rmtree(destination)
            raise


def report(problems: list[str]) -> int:
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


def check_repository(args: argparse.Namespace) -> int:
    """Run one of the checks that cleancut.toml configures, on the repository of the working directory."""
    here = repository.Repository.containing(Path.cwd())
    config = repository.settings(here)
    base = repository.chosen_base(args.base, config)
    match args.command:
        case "adr-check":
            asked = args.base is not None or repository.BASE_VARIABLE in os.environ or "base" in config
            return report(adr.check(here, config, base, base_required=asked))
        case "adr-required":
            passed, missing = adr.required(here, config, base)
            for line in passed:
                print(line)
            return report(missing)
        case "coverage":
            levels, problems = coverage.check(here, config, base, args.reports)
            for line in levels:
                print(line)
            return report(problems)
        case "red-first":
            passed, problems = redfirst.check(here, config, base)
            for line in passed:
                print(line)
            return report(problems)
        case _:
            return report(ratchet.check(here, config, base, init=args.init, lower=args.lower))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cleancut", description="Clean-architecture standard and checker")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check the project configured in pyproject.toml")
    check.add_argument("--config", type=Path, default=Path("pyproject.toml"))
    output = check.add_mutually_exclusive_group()
    output.add_argument("--report", action="store_true", help="show scope and coverage on stdout")
    output.add_argument("--json", action="store_true", help="write one JSON report to stdout")
    check.add_argument("--baseline", type=Path, metavar="CONFIG",
                       help="compare excluded code with another snapshot's config (advisory)")
    explain = commands.add_parser("explain", help="show one rule of the standard")
    explain.add_argument("rule")
    commands.add_parser("standard", help="print the whole standard")
    start = commands.add_parser("init", help="create a new project from the starter")
    start.add_argument("destination", type=Path)
    start.add_argument("--package", required=True)
    for name, about in (("adr-check", "check that ADR numbers are unique and their status is known"),
                        ("adr-required", "check that a branch changing a contract also changes an ADR"),
                        ("ratchet", "check that the numbers in the limits file have not risen"),
                        ("coverage", "check that tests run the changed lines, from lcov reports"),
                        ("red-first", "check that each fix has a test that fails without it")):
        command = commands.add_parser(name, help=about)
        command.add_argument("--base", metavar="COMMIT", help="what to compare with (default: origin/main)")
        if name == "coverage":
            command.add_argument("reports", type=Path, nargs="+", metavar="REPORT", help="an lcov report")
        if name == "ratchet":
            writing = command.add_mutually_exclusive_group()
            writing.add_argument("--init", action="store_true", help="record numbers for new measures")
            writing.add_argument("--lower", action="store_true", help="record the numbers that fell")
    args = parser.parse_args(argv)
    match args.command:
        case "check":
            return checker.run(args.config, report=args.report, json_output=args.json,
                               baseline=args.baseline)
        case "explain":
            text = rules.explain(args.rule)
            if text is None:
                print(f"No rule {args.rule}; `cleancut standard` lists them all.", file=sys.stderr)
                return 2
            print(text)
        case "standard":
            print(rules.standard())
        case "init":
            init(args.destination, args.package)
            print(f"Created {args.destination}. Next: see its README.")
        case _:
            try:
                return check_repository(args)
            except repository.CannotRun as error:
                print(f"cleancut {args.command}: {error}", file=sys.stderr)
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
