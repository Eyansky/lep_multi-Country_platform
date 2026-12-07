import pytest
from django.core.cache import cache
from django.db import connection
from rest_framework.test import APIClient


@pytest.fixture
def api_client():
    cache.clear()
    yield APIClient(enforce_csrf_checks=True)
    cache.clear()


def pytest_report_header(config):
    """Show which database backend the suite runs against."""
    settings = connection.settings_dict
    return f"database: {connection.vendor} ({settings['ENGINE']}, {settings['NAME']})"
