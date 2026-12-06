import json
import runpy
import sys

import pytest

from scripts import badge

SCRIPT = badge.__file__


def write_report(path, display, percent):
    path.write_text(
        json.dumps(
            {"totals": {"percent_covered_display": display, "percent_covered": percent}}
        )
    )


@pytest.mark.parametrize(
    ("display", "percent", "label", "colour"),
    [
        ("100.00", 100.0, "100%", "#2e7d32"),
        ("95.50", 95.5, "95.5%", "#b58900"),
        ("82", 82.0, "82%", "#c62828"),
    ],
)
def test_render_uses_measured_total(display, percent, label, colour):
    report = {
        "totals": {"percent_covered_display": display, "percent_covered": percent}
    }
    svg = badge.render(report)
    assert f"coverage: {label}" in svg
    assert f'fill="{colour}"' in svg


def test_writes_then_verifies_badge(tmp_path, capsys):
    report, output = tmp_path / "report.json", tmp_path / "docs" / "coverage.svg"
    write_report(report, "100.00", 100.0)
    paths = ["--report", str(report), "--output", str(output)]

    assert badge.main(paths) == 0
    assert "coverage: 100%" in output.read_text()
    assert badge.main(["--check", *paths]) == 0
    assert "matches the measured coverage" in capsys.readouterr().out


@pytest.mark.parametrize("existing", [None, "stale"])
def test_check_fails_for_missing_or_stale_badge(tmp_path, capsys, existing):
    report, output = tmp_path / "report.json", tmp_path / "coverage.svg"
    write_report(report, "100.00", 100.0)
    if existing is not None:
        output.write_text(existing)

    assert (
        badge.main(["--check", "--report", str(report), "--output", str(output)]) == 1
    )
    assert "does not match the measured coverage" in capsys.readouterr().err


def test_script_entry_point_exits_with_status(tmp_path, monkeypatch):
    report, output = tmp_path / "report.json", tmp_path / "coverage.svg"
    write_report(report, "100.00", 100.0)
    argv = ["badge.py", "--check", "--report", str(report), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(SCRIPT, run_name="__main__")
    assert exit_info.value.code == 1
