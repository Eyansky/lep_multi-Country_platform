import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection, connections, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from countries.models import Country, CountryConfig

PASSWORD = "example-password"
DEMO_PASSWORD = "local-demo-test"


@pytest.fixture
def api_client():
    cache.clear()
    yield APIClient(enforce_csrf_checks=True)
    cache.clear()


@pytest.fixture
def make_country():
    def create(code, name, *, configured=True, **fields):
        country = Country.objects.create(
            code=code, name=name, **{"is_active": True, **fields}
        )
        if configured:
            CountryConfig.objects.create(country=country)
        return country

    return create


@pytest.fixture
def make_user():
    """Create a user with (country, role) or (country, role, active) assignments."""

    def create(username, *assignments, hq=False, **fields):
        user = User.objects.create_user(username, password=PASSWORD, **fields)
        for country, role, *active in assignments:
            CountryMembership.objects.create(
                user=user, country=country, role=role, is_active=active != [False]
            )
        if hq:
            user.groups.add(Group.objects.get(name=HQ_GROUP))
        return user

    return create


@pytest.fixture
def demo_password():
    return DEMO_PASSWORD


@pytest.fixture
def seeded_demo(settings, django_capture_on_commit_callbacks):
    """Run the documented demo seed and return its countries by code."""
    settings.DEBUG = True
    operator = User.objects.create_superuser("operator")
    with (
        patch.dict("os.environ", {"DEMO_PASSWORD": DEMO_PASSWORD}),
        django_capture_on_commit_callbacks(execute=True),
    ):
        call_command("seed_demo", operator=operator.username, stdout=None)
    return {country.code: country for country in Country.objects.all()}


@pytest.fixture
def bearer(api_client):
    """Obtain a real access token for a seeded account as request headers."""

    def obtain(username):
        response = api_client.post(
            reverse("api_v1:token-obtain"),
            {"username": username, "password": DEMO_PASSWORD},
            format="json",
        )
        assert response.status_code == 200
        return {"HTTP_AUTHORIZATION": f"Bearer {response.data['access']}"}

    return obtain


@pytest.fixture
def run_during_row_lock():
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks.")

    row_lock = re.compile(r"FOR (NO KEY )?UPDATE")

    def run(row, operation, before_commit):
        model = type(row)
        waiting = Event()

        def observe_lock(execute, sql, params, many, context):
            if row_lock.search(sql) and f'FROM "{model._meta.db_table}"' in sql:
                waiting.set()
            return execute(sql, params, many, context)

        def worker():
            try:
                with connection.execute_wrapper(observe_lock):
                    return operation()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                model.objects.select_for_update().get(pk=row.pk)
                result = executor.submit(worker)
                assert waiting.wait(5), f"Expected a lock on {model._meta.label}."
                before_commit()
            return result.result(timeout=10)

    return run


@pytest.fixture
def race():
    """Start calls at the same moment, each on its own database connection.

    Returns each call's result in the order given.
    """
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks.")

    def run(*calls):
        start = Barrier(len(calls))

        def worker(call):
            try:
                start.wait(timeout=5)
                return call()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(calls)) as executor:
            futures = [executor.submit(worker, call) for call in calls]
            return [future.result(timeout=15) for future in futures]

    return run


def pytest_report_header(config):
    """Show which database backend the suite runs against."""
    settings = connection.settings_dict
    return f"database: {connection.vendor} ({settings['ENGINE']}, {settings['NAME']})"
