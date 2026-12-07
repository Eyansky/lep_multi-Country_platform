import os
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.conf import settings
from django.core.cache.backends.redis import RedisCache
from django.urls import get_resolver, reverse
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from core.api import AuthRateThrottle
from ve_platform import env

GLOBAL = {"anon", "user"}
# Throttle scopes per route and method. A route budget is always added to
# the global anonymous and user budgets, never in place of them.
ROUTE_SCOPES = {
    ("token-obtain", "POST"): GLOBAL | {"auth"},
    ("token-refresh", "POST"): GLOBAL | {"auth"},
    ("token-blacklist", "POST"): GLOBAL | {"auth"},
    ("country-list", "GET"): GLOBAL,
    ("country-detail", "GET"): GLOBAL,
    ("country-dashboard", "GET"): GLOBAL | {"dashboard"},
    ("dashboard", "GET"): GLOBAL | {"dashboard"},
    ("membership-suspend", "POST"): GLOBAL,
    ("membership-reactivate", "POST"): GLOBAL,
    ("record-list", "GET"): GLOBAL,
    ("record-list", "POST"): GLOBAL | {"records_write"},
    ("record-detail", "GET"): GLOBAL,
    ("record-approve", "POST"): GLOBAL | {"records_write"},
    ("record-reject", "POST"): GLOBAL | {"records_write"},
    ("user-directory", "GET"): GLOBAL,
}
# Documentation routes are served only in development and are not throttled
# by the business budgets.
UNTHROTTLED_ROUTES = {"schema", "docs"}


def api_views():
    namespace = get_resolver().namespace_dict["api_v1"][1]
    for pattern in namespace.url_patterns:
        if pattern.name not in UNTHROTTLED_ROUTES:
            yield pattern.name, pattern.callback.view_class


def test_every_api_route_keeps_the_global_budgets():
    scopes = {}
    for name, view_class in api_views():
        for method in view_class().allowed_methods:
            if method == "OPTIONS":
                continue
            view = view_class()
            view.request = SimpleNamespace(method=method)
            scopes[name, method] = {throttle.scope for throttle in view.get_throttles()}

    assert scopes == ROUTE_SCOPES


def assert_throttled(response):
    assert response.status_code == 429
    assert response.data["error"]["code"] == "throttled"
    assert int(response["Retry-After"]) > 0


@pytest.mark.django_db
def test_dashboards_share_a_read_budget_within_the_user_budget(
    api_client, make_country, make_user
):
    westeros = make_country("WES", "Westeros")
    hq = make_user("hq", hq=True)
    api_client.force_authenticate(hq)
    overview = reverse("api_v1:dashboard")
    country = reverse("api_v1:country-dashboard", args=[westeros.pk])

    for attempt in range(60):
        response = api_client.get(overview if attempt % 2 else country)
        assert response.status_code == 200

    assert_throttled(api_client.get(overview))
    assert_throttled(api_client.get(country))
    # Other routes still have this user's general budget, and other users
    # have their own dashboard budget.
    assert api_client.get(reverse("api_v1:country-list")).status_code == 200
    api_client.force_authenticate(make_user("other-hq", hq=True))
    assert api_client.get(overview).status_code == 200


@pytest.mark.django_db
def test_the_user_budget_still_applies_to_dashboards(api_client, make_user):
    api_client.force_authenticate(make_user("hq", hq=True))
    for _ in range(120):
        assert api_client.get(reverse("api_v1:country-list")).status_code == 200

    assert_throttled(api_client.get(reverse("api_v1:dashboard")))


def test_tests_count_in_an_isolated_cache():
    assert settings.CACHES["default"]["BACKEND"].endswith("LocMemCache")


@pytest.mark.skipif(
    not os.environ.get("TEST_REDIS_URL"), reason="Set TEST_REDIS_URL to use Redis."
)
def test_separate_processes_share_one_counter_through_redis():
    config = env.cache_config({"REDIS_URL": os.environ["TEST_REDIS_URL"]})
    params = {"KEY_PREFIX": config["KEY_PREFIX"], "OPTIONS": config["OPTIONS"]}
    # Two clients with their own connection pools stand in for two processes.
    processes = [RedisCache(config["LOCATION"], params) for _ in range(2)]

    class ProbeThrottle(AuthRateThrottle):
        scope = f"probe-{uuid4().hex}"
        rate = "3/minute"

    request = Request(APIRequestFactory().post("/", REMOTE_ADDR="192.0.2.60"))
    allowed = []
    for attempt in range(4):
        throttle = ProbeThrottle()
        throttle.cache = processes[attempt % 2]
        allowed.append(throttle.allow_request(request, None))

    processes[0].delete(throttle.get_cache_key(request, None))
    assert allowed == [True, True, True, False]


@pytest.mark.django_db
def test_behind_a_trusted_proxy_the_client_address_is_counted(api_client, settings):
    settings.REST_FRAMEWORK = {**settings.REST_FRAMEWORK, "NUM_PROXIES": 1}
    url = reverse("api_v1:token-obtain")
    payload = {"username": "unknown", "password": "example-password"}

    def attempt(client_ip):
        # The proxy appends the address it saw to the client's own header.
        forwarded = f"203.0.113.9, {client_ip}"
        return api_client.post(
            url, payload, format="json", HTTP_X_FORWARDED_FOR=forwarded
        )

    for _ in range(5):
        assert attempt("198.51.100.1").status_code == 401
    assert_throttled(attempt("198.51.100.1"))
    # Same proxy, another client: its own budget. The spoofed first entry
    # is ignored.
    assert attempt("198.51.100.2").status_code == 401
