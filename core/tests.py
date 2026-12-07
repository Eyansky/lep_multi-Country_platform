from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import CountryMembership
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
