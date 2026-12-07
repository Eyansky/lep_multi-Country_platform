import os
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from accounts.models import CountryMembership, MembershipChange, User
from countries.apps import HQ_GROUP, HQ_PERMISSION_CODENAME
from countries.models import Country, CountryConfig
from countries.policy import countries_with_roles

Role = CountryMembership.Role


@override_settings(DEBUG=True)
class AccessDemoCommandTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser("operator")
        User.objects.create_user("staff", is_staff=True)

    def seed(self, operator="operator", **options):
        output = StringIO()
        call_command("seed_access_demo", operator=operator, stdout=output, **options)
        return output.getvalue()

    def test_seed_uses_configured_password_and_restores_start_without_resetting_password(
        self,
    ):
        with patch.dict(os.environ, DEMO_PASSWORD="local-test-password"):
            self.assertNotIn("Generated", self.seed())
        user = User.objects.get(username="demo_user")
        self.assertTrue(user.is_staff)
        self.assertTrue(user.is_demo_account)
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
        self.assertEqual(
            list(countries_with_roles(user).values_list("code", "viewer_role")),
            [("WES", Role.OFFICER)],
        )
        self.seed()
        self.assertEqual(MembershipChange.objects.count(), 2)

    def test_seed_generates_password_once(self):
        with patch.dict(os.environ, DEMO_PASSWORD=""):
            with patch(
                "accounts.management.demo.token_urlsafe",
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

    def test_seed_refuses_direct_or_indirect_hq_grants_without_changing_the_account(
        self,
    ):
        user = User.objects.create_user(
            "demo_user", is_staff=True, password="fixture-existing-pass"
        )
        canonical = Group.objects.get(name=HQ_GROUP)
        grant = canonical.permissions.get(codename=HQ_PERMISSION_CODENAME)
        competing = Group.objects.create(name="Other HQ grant")
        competing.permissions.add(grant)
        essos = Country.objects.create(code="ESS", name="Essos", is_active=True)
        CountryConfig.objects.create(country=essos)
        existing = CountryMembership.objects.create(
            user=user, country=essos, role=Role.ADMIN
        )
        user.groups.add(canonical)
        user.user_permissions.add(grant)
        with self.assertRaisesMessage(CommandError, "no direct permissions"):
            self.seed(adopt_demo_user=["demo_user"])
        self.assertQuerySetEqual(user.user_permissions.all(), [grant])
        self.assertQuerySetEqual(user.groups.all(), [canonical])

        user.user_permissions.remove(grant)
        user.groups.add(competing)
        with self.assertRaisesMessage(CommandError, "no direct permissions"):
            self.seed(adopt_demo_user=["demo_user"])
        self.assertCountEqual(user.groups.all(), [canonical, competing])
        self.assertTrue(user.check_password("fixture-existing-pass"))
        self.assertQuerySetEqual(Country.objects.all(), [essos])
        existing.refresh_from_db()
        self.assertEqual(existing.role, Role.ADMIN)
        self.assertTrue(existing.is_active)
        self.assertFalse(MembershipChange.objects.exists())

    def test_command_requires_adoption_before_resetting_a_legacy_user(self):
        user = User.objects.create_user("demo_user", is_staff=True, password="legacy")
        with self.assertRaisesMessage(CommandError, "--adopt-demo-user demo_user"):
            self.seed()
        with self.assertRaisesMessage(CommandError, "Unknown demo fixture"):
            self.seed(adopt_demo_user=["lep_admin"])
        self.assertFalse(Country.objects.exists())
        self.assertFalse(user.memberships.exists())
        user.refresh_from_db()
        self.assertFalse(user.is_demo_account)

        self.seed(adopt_demo_user=["demo_user"])
        user.refresh_from_db()
        self.assertTrue(user.is_demo_account)
        self.assertTrue(user.check_password("legacy"))
        self.assertEqual(user.memberships.get(is_active=True).country.code, "WES")
        self.seed()
        self.assertEqual(MembershipChange.objects.count(), 1)

    def test_seed_fails_cleanly_when_hq_group_is_missing_or_has_extra_permissions(self):
        group = Group.objects.get(name=HQ_GROUP)
        other = Permission.objects.get(
            codename="provision_platform", content_type__app_label="accounts"
        )
        group.permissions.add(other)
        with self.assertRaisesMessage(CommandError, "Set up LEP Administrators"):
            self.seed()
        group.delete()
        with self.assertRaisesMessage(CommandError, "Set up LEP Administrators"):
            self.seed()
        self.assertFalse(User.objects.filter(username="demo_user").exists())
        self.assertFalse(Country.objects.exists())
        self.assertFalse(MembershipChange.objects.exists())

    def test_seed_rolls_back_every_change_when_final_effective_access_differs(self):
        user = User.objects.create_user(
            "demo_user", is_staff=True, password="fixture-existing-pass"
        )
        group = Group.objects.get(name=HQ_GROUP)
        user.groups.add(group)
        essos = Country.objects.create(code="ESS", name="Essos", is_active=True)
        CountryConfig.objects.create(country=essos)
        membership = CountryMembership.objects.create(
            user=user, country=essos, role=Role.ADMIN
        )
        output = StringIO()

        with patch(
            "accounts.management.demo.countries_with_roles",
            return_value=countries_with_roles(user).none(),
        ):
            with self.assertRaisesMessage(
                CommandError, "Could not restore Westeros-only officer access"
            ):
                call_command(
                    "seed_access_demo",
                    operator=self.operator.username,
                    stdout=output,
                    adopt_demo_user=["demo_user"],
                )

        self.assertEqual(output.getvalue(), "")
        self.assertQuerySetEqual(Country.objects.all(), [essos])
        self.assertQuerySetEqual(user.groups.all(), [group])
        self.assertQuerySetEqual(user.memberships.all(), [membership])
        membership.refresh_from_db()
        self.assertTrue(membership.is_active)
        user.refresh_from_db()
        self.assertFalse(user.is_demo_account)
        self.assertFalse(MembershipChange.objects.exists())
