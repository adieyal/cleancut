"""Render configured checks and optionally compare two source snapshots."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from . import __version__
from .checker import (
    Config,
    Finding,
    Scan,
    check,
    classify,
    is_excluded,
    load_config,
    module_parts,
    scan,
    sources,
)


def revision(root: Path) -> str | None:
    try:
        return subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            text=True, stderr=subprocess.DEVNULL, timeout=5,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def diagnostic(config: Config, finding: Finding) -> dict:
    path = finding.path
    if path.is_relative_to(config.root):
        path = path.relative_to(config.root)
    place = classify(module_parts(finding.path, config), config)
    return {
        "path": str(path), "line": finding.line, "rule": finding.rule, "message": finding.message,
        "layer": place.role or place.kind, "symbol": finding.symbol,
        "explain": f"cleancut explain {finding.rule}",
    }


def render(item: dict) -> str:
    return (f"{item['path']}:{item['line']}: {item['rule']} {item['message']} "
            f"[{item['layer']}, {item['explain']}]")


def excluded_findings(config: Config, excluded: set[Path]) -> dict[tuple, list[Finding]]:
    groups = defaultdict(list)
    for finding in check(replace(config, exclude=())):
        relative = finding.path.relative_to(config.package_dir)
        if relative in excluded or (finding.path.is_dir() and is_excluded(finding.path, config)):
            key = (relative, finding.symbol, finding.rule, finding.syntax, finding.message)
            groups[key].append(finding)
    return groups


def compare(config: Config, result: Scan, baseline: Path) -> dict:
    base = load_config(baseline)
    if base.package != config.package:
        raise ValueError(f"{baseline}: expected package {config.package}, found {base.package}")
    before = {path.relative_to(base.package_dir) for path in sources(base) if is_excluded(path, base)}
    after = {path.relative_to(config.package_dir) for path in result.excluded}
    # Use the same paths on both sides even when a file just entered or left the exclusion list.
    old = excluded_findings(base, before | after)
    new = excluded_findings(config, before | after)
    added, removed = [], []
    existing = 0
    for key in sorted(old.keys() | new.keys()):
        shared = min(len(old[key]), len(new[key]))
        existing += shared
        added.extend(diagnostic(config, f) for f in new[key][shared:])
        removed.extend(diagnostic(base, f) for f in old[key][shared:])
    return {
        "baseline": str(baseline.resolve()), "revision": revision(base.root),
        "newly_excluded": sorted(map(str, after - before)),
        "existing": existing, "added": added, "removed": removed,
    }


def print_advisory(delta: dict) -> None:
    print(f"Advisory against {delta['baseline']} ({delta['revision'] or 'unknown revision'}), "
          f"{delta['existing']} existing, {len(delta['added'])} added, {len(delta['removed'])} removed")
    for path in delta["newly_excluded"]:
        print(f"Newly excluded {path}")
    for label in ("added", "removed"):
        for item in delta[label]:
            print(f"{label} {render(item)}")


def run_check(path: Path, *, report: bool, json_output: bool, baseline: Path | None) -> int:
    try:
        config = load_config(path)
        result = scan(config)
        delta = compare(config, result, baseline) if baseline and result.checked else None
    except (OSError, SyntaxError, ValueError, SystemExit) as error:
        if json_output:
            print(json.dumps({"config": str(path.resolve()), "error": str(error)}))
        else:
            print(error, file=sys.stderr)
        return 2

    findings = sorted(set(result.findings), key=lambda f: (f.path, f.line, f.rule, f.message))
    items = [diagnostic(config, f) for f in findings]
    checked, excluded = len(result.checked), len(result.excluded)
    error = None if checked else f"{config.package_dir}: 0 checked, {excluded} excluded"
    if report or json_output or baseline:
        head = revision(config.root)
        if json_output:
            print(json.dumps({
                "version": __version__, "revision": head, "config": str(path.resolve()),
                "package": config.package, "source": str(config.source),
                "package_dir": str(config.package_dir), "checked": checked, "excluded": excluded,
                "excluded_paths": [str(p.relative_to(config.package_dir)) for p in result.excluded],
                "suppressions": result.suppressions, "suppressed_findings": result.suppressed_findings,
                "findings": items, "advisory": delta, "error": error,
            }))
        else:
            print(f"cleancut {__version__} | HEAD {head or 'unknown'} | {path.resolve()} | "
                  f"source {config.source} | package {config.package}")
            print(f"{checked} checked, {excluded} excluded, {result.suppressions} suppressions "
                  f"({result.suppressed_findings} raw findings suppressed), {len(items)} findings")
            if delta:
                print_advisory(delta)
    if not json_output:
        if error:
            print(error, file=sys.stderr)
        for item in items:
            print(render(item), file=sys.stderr)
        if items:
            print(f"{len(items)} architecture finding(s).", file=sys.stderr)
    return 2 if error else int(bool(items))
