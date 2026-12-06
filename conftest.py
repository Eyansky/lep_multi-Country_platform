from django.db import connection


def pytest_report_header(config):
    """Show which database backend the suite runs against."""
    settings = connection.settings_dict
    return f"database: {connection.vendor} ({settings['ENGINE']}, {settings['NAME']})"
