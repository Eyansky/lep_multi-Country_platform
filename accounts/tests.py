from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.test import TestCase
from django.urls import reverse

from accounts.models import User


class CustomUserModelTests(TestCase):
    def test_project_uses_the_accounts_user_model(self):
        self.assertIs(get_user_model(), User)
        self.assertEqual(User._meta.db_table, "accounts_user")

    def test_manager_creates_users_with_hashed_passwords(self):
        user = User.objects.create_user("officer", password="a-strong-pass-123")
        user.refresh_from_db()
        self.assertTrue(user.check_password("a-strong-pass-123"))
        self.assertNotEqual(user.password, "a-strong-pass-123")
        self.assertFalse(user.is_staff or user.is_superuser)

    def test_manager_creates_superusers(self):
        user = User.objects.create_superuser("operator", password="a-strong-pass-123")
        self.assertTrue(user.is_staff and user.is_superuser)


class UserAdminTests(TestCase):
    def setUp(self):
        self.operator = User.objects.create_superuser(
            "operator", password="a-strong-pass-123"
        )
        self.client.force_login(self.operator)

    def test_user_is_registered_with_django_user_admin(self):
        self.assertIsInstance(admin.site._registry[User], UserAdmin)

    def test_operator_can_list_and_create_users_in_admin(self):
        changelist = self.client.get(reverse("admin:accounts_user_changelist"))
        self.assertContains(changelist, "operator")

        response = self.client.post(
            reverse("admin:accounts_user_add"),
            {
                "username": "new-officer",
                "password1": "a-strong-pass-123",
                "password2": "a-strong-pass-123",
                "usable_password": "true",
            },
        )
        self.assertEqual(response.status_code, 302)
        created = User.objects.get(username="new-officer")
        self.assertTrue(created.check_password("a-strong-pass-123"))

    def test_signed_out_visitor_is_sent_to_admin_login(self):
        self.client.logout()
        response = self.client.get(reverse("admin:accounts_user_changelist"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("admin:login"), response["Location"])
        self.assertFalse(User.objects.exclude(pk=self.operator.pk).exists())
