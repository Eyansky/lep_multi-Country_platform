"""Render the README coverage badge from coverage.py's measured JSON report.

python scripts/badge.py           # write docs/coverage.svg
python scripts/badge.py --check   # exit 1 if the committed badge is stale
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT = ROOT / "coverage-report.json"
DEFAULT_OUTPUT = ROOT / "docs" / "coverage.svg"

TEMPLATE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="20" role="img"'
    ' aria-label="coverage: {value}">'
    "<title>coverage: {value}</title>"
    '<rect width="64" height="20" fill="#555"/>'
    '<rect x="64" width="56" height="20" fill="{colour}"/>'
    '<g fill="#fff" text-anchor="middle" font-family="Verdana,sans-serif"'
    ' font-size="11">'
    '<text x="32" y="14">coverage</text>'
    '<text x="92" y="14">{value}</text>'
    "</g></svg>\n"
)


def colour_for(percent: float) -> str:
    if percent >= 100:
        return "#2e7d32"
    if percent >= 90:
        return "#b58900"
    return "#c62828"


def render(report: dict) -> str:
    """Build the badge from the report's total (statements and branches)."""
    totals = report["totals"]
    value = totals["percent_covered_display"]
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return TEMPLATE.format(
        value=f"{value}%", colour=colour_for(totals["percent_covered"])
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    badge = render(json.loads(args.report.read_text()))
    if args.check:
        current = args.output.read_text() if args.output.exists() else ""
        if current != badge:
            print(
                f"{args.output} does not match the measured coverage. "
                "Run `python scripts/badge.py` and commit the result.",
                file=sys.stderr,
            )
            return 1
        print(f"{args.output} matches the measured coverage.")
        return 0
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(badge)
    print(f"Wrote {args.output}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
