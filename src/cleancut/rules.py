"""The standard's text, and the lines that define one rule."""

import re
from functools import cache
from importlib.resources import files


def standard() -> str:
    return files("cleancut").joinpath("standard.md").read_text(encoding="utf-8")


@cache
def rule_ids() -> frozenset[str]:
    return frozenset(re.findall(r"^\| (CA[0-9]{3}) \|", standard(), re.MULTILINE))


def explain(rule: str) -> str | None:
    """The rule's index entry and every line of the standard that cites it, under its heading."""
    rule = rule.upper()
    if rule not in rule_ids():
        return None
    text = standard()
    summary = re.search(rf"^\| {rule} \| (.+?) \|$", text, re.MULTILINE)
    if summary is None:
        return None
    lines, heading, shown = [f"{rule}: {summary.group(1)}"], "", None
    for line in text.splitlines():
        if line.startswith("#"):
            heading = line.lstrip("# ")
        elif f"[{rule}]" in line:
            if heading != shown:
                lines.extend(["", heading])
                shown = heading
            lines.append(f"  {line.strip()}")
    return "\n".join(lines)
