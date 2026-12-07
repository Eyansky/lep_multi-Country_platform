from types import SimpleNamespace

from django.urls import get_resolver

GLOBAL = {"anon", "user"}
# Throttle scopes per route and method. A route budget is always added to
# the global anonymous and user budgets, never in place of them.
ROUTE_SCOPES = {
    ("token-obtain", "POST"): GLOBAL | {"auth"},
    ("token-refresh", "POST"): GLOBAL | {"auth"},
    ("token-blacklist", "POST"): GLOBAL | {"auth"},
    ("country-list", "GET"): GLOBAL,
    ("country-detail", "GET"): GLOBAL,
    ("country-dashboard", "GET"): GLOBAL,
    ("dashboard", "GET"): GLOBAL,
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
