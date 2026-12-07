import pytest
from django.conf import settings

from reporting.services import METRIC_DEFINITIONS


@pytest.mark.parametrize("path", ["docs/API.md", "docs/TECHNICAL_DECISIONS.md"])
def test_docs_state_each_metric_exactly_as_the_dashboards_do(path):
    text = (settings.BASE_DIR / path).read_text()
    for metric in METRIC_DEFINITIONS:
        assert f"| {metric.label} | {metric.definition} |" in text, metric.key
