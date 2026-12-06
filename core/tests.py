from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class HealthEndpointTests(TestCase):
    def test_health_endpoint_returns_ok(self):
        response = self.client.get(reverse("health"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})


class DashboardTests(TestCase):
    def test_signed_out_visitor_is_redirected_to_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertRedirects(response, f"{reverse('login')}?next=/")

    def test_signed_in_user_sees_starter_dashboard(self):
        user = get_user_model().objects.create_user("viewer", password="x-pass-123")
        self.client.force_login(user)
        response = self.client.get(reverse("dashboard"))
        self.assertTemplateUsed(response, "core/dashboard.html")
        for name, count in (("Westeros", 120), ("Essos", 85), ("Ulthos", 95)):
            self.assertContains(response, f'<h2 class="h5">{name}</h2>', html=True)
            self.assertContains(response, f'<div class="display-6">{count}</div>')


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
