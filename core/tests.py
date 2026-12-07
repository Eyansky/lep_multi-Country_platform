from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from accounts.models import CountryMembership, User
from core.api import api_exception_handler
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
        self.assertContains(response, '<h2 class="h5">Westeros</h2>', html=True)
        self.assertContains(response, "Country officer")
        self.assertNotContains(response, "Essos")
        self.assertNotContains(response, "Open Django admin")

    def test_signed_in_user_without_assignments_sees_guidance(self):
        user = get_user_model().objects.create_user("viewer", is_staff=True)
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertContains(response, "No country assigned")
        self.assertContains(response, "Contact your platform operator")
        self.assertContains(response, f'href="{reverse("admin:index")}"')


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
    assert access["exp"] - access["iat"] == timedelta(minutes=10).total_seconds()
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


def test_unexpected_errors_are_left_to_django():
    assert api_exception_handler(RuntimeError("internal"), {}) is None
