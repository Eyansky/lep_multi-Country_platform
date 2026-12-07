import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from accounts.models import CountryMembership, MembershipChange, User
from countries.apps import HQ_GROUP
from countries.models import Country, CountryConfig

Role = CountryMembership.Role


@override_settings(DEBUG=True)
class AccessDemoCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser("operator")
        User.objects.create_user("staff", is_staff=True)

    def seed(self, operator="operator"):
        output = StringIO()
        call_command("seed_access_demo", operator=operator, stdout=output)
        return output.getvalue()

    def test_seed_uses_configured_password_and_restores_start_without_resetting_password(
        self,
    ):
        with patch.dict(os.environ, DEMO_PASSWORD="local-test-password"):
            self.assertNotIn("Generated", self.seed())
        user = User.objects.get(username="demo_user")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.check_password("local-test-password"))
        self.assertQuerySetEqual(
            Country.objects.order_by("code").values_list("code", flat=True),
            ["ESS", "ULT", "WES"],
        )
        self.assertTrue(
            CountryConfig.objects.get(country__code="ESS").requires_approval
        )
        self.assertTrue(
            CountryConfig.objects.get(
                country__code="ULT"
            ).requires_verification_reference
        )
        group = Group.objects.get(name=HQ_GROUP)
        user.groups.add(group)
        essos = Country.objects.get(code="ESS")
        CountryMembership.objects.create(user=user, country=essos, role=Role.ADMIN)
        self.assertNotIn("Generated", self.seed())
        user.refresh_from_db()
        self.assertFalse(user.groups.filter(pk=group.pk).exists())
        self.assertTrue(user.check_password("local-test-password"))
        self.assertEqual(user.memberships.get(is_active=True).country.code, "WES")
        self.assertEqual(user.memberships.get(is_active=True).role, Role.OFFICER)
        self.assertEqual(MembershipChange.objects.count(), 2)

    def test_seed_generates_password_once(self):
        with patch.dict(os.environ, DEMO_PASSWORD=""):
            with patch(
                "accounts.management.commands.seed_access_demo.token_urlsafe",
                return_value="generated-local-password",
            ):
                self.assertIn("Generated demo_user password:", self.seed())
            self.assertNotIn("Generated", self.seed())
        self.assertTrue(
            User.objects.get(username="demo_user").check_password(
                "generated-local-password"
            )
        )

    def test_seed_is_disabled_in_production_or_without_operator(self):
        with override_settings(DEBUG=False), self.assertRaises(CommandError):
            self.seed()
        for username in ("missing", "staff"):
            with self.subTest(username=username), self.assertRaises(CommandError):
                self.seed(username)
        self.assertFalse(Country.objects.exists())

    def test_seed_refuses_invalid_existing_country_and_privileged_demo_account(self):
        country = Country.objects.create(name="Essos", code="ESS")
        with self.assertRaises(CommandError):
            self.seed()
        self.assertQuerySetEqual(Country.objects.all(), [country])
        country.delete()
        User.objects.create_superuser("demo_user")
        with self.assertRaises(CommandError):
            self.seed()
        self.assertFalse(Country.objects.exists())
