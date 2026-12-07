import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse
from rest_framework import exceptions
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from accounts.models import CountryMembership, User
from core.api import Conflict, api_exception_handler, domain_errors
from core.exceptions import InvalidTransition
from core.views import server_error
from countries.models import Country, CountryConfig


class HealthEndpointTests(TestCase):
    def test_health_endpoint_returns_ok(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class DashboardTests(TestCase):
    def test_signed_out_visitor_is_redirected_to_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

    def test_signed_in_user_sees_only_their_active_assignments(self):
        user = get_user_model().objects.create_user("viewer", password="x-pass-123")
        westeros = Country.objects.create(name="Westeros", code="WES", is_active=True)
        essos = Country.objects.create(name="Essos", code="ESS", is_active=True)
        CountryConfig.objects.create(country=westeros)
        CountryConfig.objects.create(country=essos)
        CountryMembership.objects.create(
            user=user, country=westeros, role=CountryMembership.Role.OFFICER
        )
        CountryMembership.objects.create(
            user=user, country=essos, role=CountryMembership.Role.ADMIN, is_active=False
        )
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertTemplateUsed(response, "core/dashboard.html")
        country_url = reverse("country-dashboard", args=[westeros.pk])
        self.assertContains(
            response,
            f'<tr><th scope="row"><a href="{country_url}">Westeros</a>'
            '<span class="d-block small fw-normal text-body-secondary">'
            "Country officer</span></th>"
            '<td class="text-end">0</td><td class="text-end">0</td>'
            '<td class="text-end">0</td></tr>',
            html=True,
        )
        self.assertNotContains(response, "Essos")
        self.assertNotContains(response, f'href="{reverse("admin:index")}"')

    def test_signed_in_user_without_assignments_sees_guidance(self):
        user = get_user_model().objects.create_user("viewer", is_staff=True)
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "No country assigned")
        self.assertContains(response, "Contact your platform operator")
        self.assertContains(response, f'href="{reverse("admin:index")}"')

    def test_admin_header_links_to_the_dashboard(self):
        user = get_user_model().objects.create_user(
            "viewer", password="x-pass-123", is_staff=True
        )
        self.client.force_login(user)
        for url in (
            reverse("admin:index"),
            reverse("admin:records_beneficiaryrecord_changelist"),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertContains(
                response, f'<a href="{reverse("dashboard")}">Dashboard</a>', html=True
            )
            self.assertNotContains(response, "View site")
            # The standard user links are kept.
            self.assertContains(response, "Change password")
            self.assertContains(response, 'id="logout-form"')


class SessionLoginTests(TestCase):
    def test_login_and_logout_round_trip(self):
        get_user_model().objects.create_user("viewer", password="x-pass-123")
        response = self.client.post(
            reverse("login"), {"username": "viewer", "password": "x-pass-123"}
        )
        self.assertRedirects(response, reverse("dashboard"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 200)

        response = self.client.post(reverse("logout"))
        self.assertRedirects(response, reverse("login"))
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)

    def test_wrong_password_is_rejected(self):
        get_user_model().objects.create_user("viewer", password="x-pass-123")
        response = self.client.post(
            reverse("login"), {"username": "viewer", "password": "wrong"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)


@pytest.mark.django_db
def test_valid_credentials_issue_access_and_refresh_tokens(api_client):
    user = User.objects.create_user("officer", password="example-password")
    response = api_client.post(
        reverse("api_v1:token-obtain"),
        {"username": user.username, "password": "example-password"},
        format="json",
    )

    assert response.status_code == 200
    access = AccessToken(response.data["access"])
    refresh = RefreshToken(response.data["refresh"])
    assert access["user_id"] == refresh["user_id"] == str(user.pk)
    # Simple JWT dates the access expiry from the pair's issue time, while the
    # access token's own iat can fall one second later.
    assert access["exp"] - refresh["iat"] == timedelta(minutes=10).total_seconds()
    assert refresh["exp"] - refresh["iat"] == timedelta(days=1).total_seconds()


@pytest.mark.django_db
def test_token_denials_do_not_reveal_account_state(api_client):
    User.objects.create_user("active", password="example-password")
    User.objects.create_user("disabled", password="example-password", is_active=False)
    url = reverse("api_v1:token-obtain")
    responses = [
        api_client.post(url, {"username": name, "password": password}, format="json")
        for name, password in (
            ("active", "incorrect-password"),
            ("disabled", "example-password"),
            ("unknown", "example-password"),
        )
    ]

    for response in responses:
        assert response.status_code == 401
        assert response["WWW-Authenticate"].startswith("Bearer ")
        assert response.data == responses[0].data
        assert response.data["error"]["code"] == "authentication_failed"


@pytest.mark.django_db
def test_token_budget_counts_invalid_attempts_by_peer_ip(api_client):
    url = reverse("api_v1:token-obtain")
    payload = {"username": "unknown", "password": "example-password"}
    for attempt in range(5):
        response = api_client.post(
            url, payload, format="json", HTTP_X_FORWARDED_FOR=f"192.0.2.{attempt + 1}"
        )
        assert response.status_code == 401

    response = api_client.post(url, payload, format="json")
    assert response.status_code == 429
    assert response.data["error"]["code"] == "throttled"
    assert int(response["Retry-After"]) > 0
    assert (
        api_client.post(
            url, payload, format="json", REMOTE_ADDR="192.0.2.22"
        ).status_code
        == 401
    )


def test_token_request_errors_use_the_api_envelope(api_client):
    url = reverse("api_v1:token-obtain")
    missing = api_client.post(url, {}, format="json")
    malformed = api_client.post(url, "{", content_type="application/json")
    method = api_client.get(url)

    assert missing.status_code == malformed.status_code == 400
    assert missing.data["error"]["code"] == "validation_error"
    assert set(missing.data["error"]["details"]) == {"username", "password"}
    assert malformed.data["error"]["code"] == "bad_request"
    assert method.status_code == 405
    assert method.data["error"]["code"] == "method_not_allowed"
    assert "POST" in method["Allow"]


@pytest.mark.django_db
def test_bearer_errors_separate_missing_and_invalid_tokens_only(api_client):
    url = reverse("api_v1:country-list")
    missing = api_client.get(url)
    api_client.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")
    malformed = api_client.get(url)

    assert missing.status_code == malformed.status_code == 401
    assert missing.data["error"]["code"] == "not_authenticated"
    assert malformed.data["error"]["code"] == "token_not_valid"
    for response in (missing, malformed):
        assert response["WWW-Authenticate"].startswith("Bearer ")

    disabled = User.objects.create_user("disabled", is_active=False)
    removed = User.objects.create_user("removed")
    removed_token = str(AccessToken.for_user(removed))
    removed.delete()
    responses = []
    for token in (str(AccessToken.for_user(disabled)), removed_token):
        api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        responses.append(api_client.get(url))

    # Inactive and deleted accounts must not be distinguishable.
    for response in responses:
        assert response.status_code == 401
        assert response.data == {
            "error": {
                "code": "authentication_failed",
                "message": "Valid authentication credentials are required.",
            }
        }


def test_conflict_uses_the_api_envelope():
    response = api_exception_handler(Conflict(), {})

    assert response.status_code == 409
    assert response.data == {
        "error": {
            "code": "conflict",
            "message": "This action is not allowed in the target's current state.",
        }
    }


@pytest.mark.parametrize(
    ("domain_error", "api_error", "detail"),
    [
        (User.DoesNotExist(), exceptions.NotFound, None),
        (InvalidTransition(), Conflict, None),
        (
            ValidationError({"note": "Too long."}),
            exceptions.ValidationError,
            {"note": ["Too long."]},
        ),
        (
            ValidationError("Not allowed."),
            exceptions.ValidationError,
            {"non_field_errors": ["Not allowed."]},
        ),
    ],
)
def test_domain_refusals_become_api_errors(domain_error, api_error, detail):
    with pytest.raises(api_error) as raised, domain_errors():
        raise domain_error

    assert raised.value.__cause__ is domain_error
    if detail is not None:
        assert raised.value.detail == detail


def test_domain_permission_refusals_pass_through_to_drf():
    with pytest.raises(PermissionDenied), domain_errors():
        raise PermissionDenied

    assert api_exception_handler(PermissionDenied(), {}).status_code == 403


SERVER_ERROR = {
    "error": {
        "code": "server_error",
        "message": "The server could not complete the request.",
    }
}


def test_unexpected_errors_get_a_generic_envelope_without_a_request(caplog):
    response = api_exception_handler(RuntimeError("internal detail"), {})

    assert response.status_code == 500
    assert response.data == SERVER_ERROR
    assert "Unexpected RuntimeError on - - (view -, user None)" in caplog.text
    assert "internal detail" not in caplog.text


@pytest.mark.django_db
def test_unexpected_api_errors_log_where_without_request_data(api_client, caplog):
    user = User.objects.create_user("officer")
    token = str(AccessToken.for_user(user))
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    failure = IntegrityError(
        "Key (country_id, beneficiary_reference)=(1, ESS-SECRET-1) already exists."
    )

    with patch("countries.api.countries_with_roles", side_effect=failure):
        response = api_client.get(
            reverse("api_v1:country-list"), {"search": "ESS-SECRET-2"}
        )

    assert response.status_code == 500
    assert response.data == SERVER_ERROR
    assert "no-store" in response["Cache-Control"]
    [record] = [r for r in caplog.records if r.name == "core.api"]
    message = record.getMessage()
    assert message.startswith(
        f"Unexpected IntegrityError on GET api/v1/countries/ "
        f"(view CountryListView, user {user.pk})"
    )
    assert "countries/api.py" in message
    assert record.exc_info is None
    for secret in ("ESS-SECRET", token, "Bearer"):
        assert secret not in caplog.text


def test_unknown_api_paths_answer_in_the_api_format(client):
    response = client.get("/api/v1/unknown/")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not found."}}
    page = client.get("/unknown/")
    assert page.status_code == 404
    assert page["Content-Type"].startswith("text/html")


def test_failures_outside_api_views_answer_api_paths_neutrally(rf):
    api = server_error(rf.get("/api/v1/records/"))
    page = server_error(rf.get("/"))

    assert api.status_code == page.status_code == 500
    assert json.loads(api.content) == SERVER_ERROR
    assert page["Content-Type"].startswith("text/html")


def test_swagger_uses_local_assets_and_the_versioned_schema(api_client, settings):
    settings.DEBUG = True
    settings.API_DOCS_ENABLED = True
    response = api_client.get(reverse("api_v1:docs"))
    css = "drf_spectacular_sidecar/swagger-ui-dist/swagger-ui.css"
    js = "drf_spectacular_sidecar/swagger-ui-dist/swagger-ui-bundle.js"

    assert response.status_code == 200
    for asset in (css, js):
        assert finders.find(asset)
        assert f"/static/{asset}".encode() in response.content
    assert reverse("api_v1:schema").encode() in response.content
    assert b'"persistAuthorization": false' in response.content
    assert b"cdn.jsdelivr.net" not in response.content


@pytest.mark.parametrize(("debug", "enabled"), [(False, True), (True, False)])
def test_api_docs_and_schema_are_disabled_outside_enabled_debug(
    api_client, settings, debug, enabled
):
    settings.DEBUG = debug
    settings.API_DOCS_ENABLED = enabled
    for name in ("api_v1:schema", "api_v1:docs"):
        assert api_client.get(reverse(name)).status_code == 404


def test_openapi_exposes_current_routes_and_separates_record_input_from_output(
    api_client, settings
):
    settings.DEBUG = True
    settings.API_DOCS_ENABLED = True
    response = api_client.get(
        reverse("api_v1:schema"), HTTP_ACCEPT="application/vnd.oai.openapi+json"
    )

    assert response.status_code == 200
    schema = response.json()
    assert {path: set(methods) for path, methods in schema["paths"].items()} == {
        "/api/v1/auth/token/": {"post"},
        "/api/v1/auth/token/blacklist/": {"post"},
        "/api/v1/auth/token/refresh/": {"post"},
        "/api/v1/countries/": {"get"},
        "/api/v1/countries/{id}/": {"get"},
        "/api/v1/countries/{id}/dashboard/": {"get"},
        "/api/v1/dashboard/": {"get"},
        "/api/v1/memberships/{id}/reactivate/": {"post"},
        "/api/v1/memberships/{id}/suspend/": {"post"},
        "/api/v1/records/": {"get", "post"},
        "/api/v1/records/{id}/": {"get"},
        "/api/v1/records/{id}/approve/": {"post"},
        "/api/v1/records/{id}/reject/": {"post"},
        "/api/v1/users/": {"get"},
    }
    directory = schema["paths"]["/api/v1/users/"]["get"]
    assert {parameter["name"] for parameter in directory["parameters"]} == {
        "country",
        "is_active",
        "membership_active",
        "page",
        "page_size",
        "role",
        "search",
    }
    assert set(directory["responses"]) >= {"200", "400", "401", "403", "429"}
    record_operations = schema["paths"]["/api/v1/records/"]
    assert set(record_operations["post"]["responses"]) >= {
        "201",
        "400",
        "401",
        "403",
        "429",
    }
    assert record_operations["post"]["security"] == [
        {"jwtAuth": []},
        {"cookieAuth": []},
    ]
    assert {
        parameter["name"] for parameter in record_operations["get"]["parameters"]
    } == {
        "country",
        "district",
        "ordering",
        "page",
        "page_size",
        "program",
        "registered_after",
        "registered_before",
        "search",
        "status",
    }
    components = schema["components"]["schemas"]
    write_fields = components["RecordCreateRequest"]["properties"]
    assert write_fields["verification_reference"]["writeOnly"] is True
    assert "status" not in write_fields
    read_fields = components["Record"]["properties"]
    assert read_fields["has_verification_reference"]["type"] == "boolean"
    assert "verification_reference" not in read_fields
    assert {"reviewed_by", "reviewed_at"} <= set(read_fields)

    for decision in ("approve", "reject"):
        review = schema["paths"][f"/api/v1/records/{{id}}/{decision}/"]["post"]
        assert set(review["responses"]) == {
            "200",
            "400",
            "401",
            "403",
            "404",
            "409",
            "429",
        }
    for verb in ("suspend", "reactivate"):
        status_change = schema["paths"][f"/api/v1/memberships/{{id}}/{verb}/"]["post"]
        assert "requestBody" not in status_change
        assert set(status_change["responses"]) == {
            "200",
            "401",
            "403",
            "404",
            "409",
            "429",
        }
    note = components["RecordReviewRequest"]["properties"]["note"]
    assert note["maxLength"] == 500
    assert "conflict" in components["CodeEnum"]["enum"]


@pytest.mark.django_db
def test_api_responses_are_never_cached(api_client):
    User.objects.create_user("officer", password="example-password")
    token = api_client.post(
        reverse("api_v1:token-obtain"),
        {"username": "officer", "password": "example-password"},
        format="json",
    )
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token.data['access']}")
    responses = (
        token,
        api_client.get(reverse("api_v1:country-list")),
        api_client.get(reverse("api_v1:country-detail", args=[100_000])),
    )

    assert [response.status_code for response in responses] == [200, 200, 404]
    for response in responses:
        assert "no-store" in response["Cache-Control"]
        assert "private" in response["Cache-Control"]


def test_non_api_pages_keep_their_own_cache_policy(client):
    response = client.get(reverse("health"))

    assert response.status_code == 200
    assert not response.has_header("Cache-Control")


def test_https_redirect_exempts_only_the_health_check(client, settings):
    settings.SECURE_SSL_REDIRECT = True

    assert client.get(reverse("health")).status_code == 200
    for path in (reverse("dashboard"), reverse("api_v1:country-list")):
        response = client.get(path)
        assert response.status_code == 301
        assert response["Location"] == f"https://testserver{path}"
    assert client.get(reverse("dashboard"), secure=True).status_code == 302
