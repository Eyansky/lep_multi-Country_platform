"""Render the README badge from coverage.py's measured report."""

import json
import sys
from pathlib import Path


def main(arguments):
    value = (
        json.loads(Path("coverage-report.json").read_text())["totals"][
            "percent_covered_display"
        ]
        .rstrip("0")
        .rstrip(".")
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="128" height="22" role="img" aria-label="Coverage {value}%"><rect width="128" height="22" rx="3" fill="#25483b"/><text x="64" y="15" text-anchor="middle" font-family="sans-serif" font-size="12" fill="white">Coverage {value}%</text></svg>\n'
    path = Path("docs/coverage.svg")
    if "--check" in arguments:
        return int(path.read_text() != svg)
    path.write_text(svg)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
