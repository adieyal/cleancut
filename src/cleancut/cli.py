"""cleancut check | explain CA0nn | standard | init DIR --package NAME"""

import argparse
import keyword
import re
import shutil
import sys
from importlib.resources import as_file, files
from pathlib import Path

from . import __version__, checker, rules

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cleancut", description="Clean-architecture standard and checker")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="check the project configured in pyproject.toml")
    check.add_argument("--config", type=Path, default=Path("pyproject.toml"))
    explain = commands.add_parser("explain", help="show one rule of the standard")
    explain.add_argument("rule")
    commands.add_parser("standard", help="print the whole standard")
    start = commands.add_parser("init", help="create a new project from the starter")
    start.add_argument("destination", type=Path)
    start.add_argument("--package", required=True)
    args = parser.parse_args(argv)
    match args.command:
        case "check":
            return checker.run(args.config)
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
