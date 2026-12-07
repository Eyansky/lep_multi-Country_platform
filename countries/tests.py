from io import StringIO

import pytest
from django.contrib.auth.models import AnonymousUser, Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from accounts.models import CountryMembership, User

from .apps import HQ_GROUP, HQ_PERMISSION_CODENAME
from .models import Country, CountryConfig
from .policy import (
    active_memberships,
    can_view_directory,
    countries_with_roles,
    directory_memberships,
    scope_country_rows,
    visible_countries,
    writable_countries,
)
from .services import save_config, save_country
from .workflows import DEFAULT_WORKFLOW

Role = CountryMembership.Role


@pytest.mark.django_db
def test_country_api_scopes_list_detail_and_role_on_every_bearer_request(api_client):
    user = User.objects.create_user("api-viewer", password="example-password")
    westeros = Country.objects.create(code="WES", name="Westeros", is_active=True)
    essos = Country.objects.create(
        code="ESS",
        name="Essos",
        is_active=True,
        timezone="Africa/Nairobi",
        currency="KES",
    )
    ulthos = Country.objects.create(code="ULT", name="Ulthos", is_active=True)
    disabled = Country.objects.create(code="DIS", name="Disabled")
    unknown = Country.objects.create(code="UNK", name="Unknown", is_active=True)
    missing = Country.objects.create(code="MIS", name="Missing config", is_active=True)
    CountryConfig.objects.create(country=westeros)
    CountryConfig.objects.create(country=essos, requires_approval=True)
    CountryConfig.objects.create(country=ulthos, requires_verification_reference=True)
    CountryConfig.objects.create(country=disabled)
    CountryConfig.objects.create(country=unknown, workflow="unregistered")
    CountryMembership.objects.bulk_create(
        [
            CountryMembership(user=user, country=westeros, role=Role.OFFICER),
            CountryMembership(user=user, country=essos, role=Role.ADMIN),
            CountryMembership(
                user=user, country=ulthos, role=Role.ADMIN, is_active=False
            ),
            CountryMembership(user=user, country=disabled, role=Role.ADMIN),
            CountryMembership(user=user, country=unknown, role=Role.ADMIN),
            CountryMembership(user=user, country=missing, role=Role.ADMIN),
        ]
    )
    tokens = api_client.post(
        reverse("api_v1:token-obtain"),
        {"username": user.username, "password": "example-password"},
        format="json",
    )
    assert tokens.status_code == 200
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens.data['access']}")
    list_url = reverse("api_v1:country-list")
    page = api_client.get(list_url, {"page_size": 1})
    assert page.status_code == 200
    assert page.data == {
        "count": 2,
        "next": f"http://testserver{list_url}?page=2&page_size=1",
        "previous": None,
        "results": [
            {"id": essos.pk, "code": "ESS", "name": "Essos", "my_role": Role.ADMIN}
        ],
    }
    second = api_client.get(page.data["next"])
    assert second.data["results"] == [
        {"id": westeros.pk, "code": "WES", "name": "Westeros", "my_role": Role.OFFICER}
    ]
    detail = api_client.get(reverse("api_v1:country-detail", args=[essos.pk]))
    assert detail.status_code == 200
    assert detail.data == {
        **page.data["results"][0],
        "is_active": True,
        "timezone": "Africa/Nairobi",
        "currency": "KES",
        "config": {
            "workflow": "standard",
            "requires_approval": True,
            "requires_verification_reference": False,
        },
    }
    for country_id in (ulthos.pk, disabled.pk, unknown.pk, missing.pk, 100_000):
        response = api_client.get(reverse("api_v1:country-detail", args=[country_id]))
        assert response.status_code == 404
        assert response.data == {
            "error": {"code": "not_found", "message": "Not found."}
        }

    user.memberships.filter(country=essos).update(is_active=False)
    assert api_client.get(list_url).data["count"] == 1
    user.groups.add(Group.objects.get(name=HQ_GROUP))
    hq_list = api_client.get(list_url)
    assert [(row["code"], row["my_role"]) for row in hq_list.data["results"]] == [
        ("ESS", "lep_admin"),
        ("ULT", "lep_admin"),
        ("WES", "lep_admin"),
    ]
    user.is_active = False
    user.save(update_fields=["is_active"])
    assert api_client.get(list_url).status_code == 401


@pytest.mark.django_db
def test_country_api_requires_auth_and_accepts_unassigned_sessions(api_client):
    list_url = reverse("api_v1:country-list")
    detail_url = reverse("api_v1:country-detail", args=[1])
    for url in (list_url, detail_url):
        response = api_client.get(url)
        assert response.status_code == 401
        assert response["WWW-Authenticate"].startswith("Bearer ")
    api_client.credentials(HTTP_AUTHORIZATION="Bearer malformed")
    assert api_client.get(list_url).status_code == 401

    user = User.objects.create_user(
        "unassigned", is_staff=True, password="example-password"
    )
    api_client.credentials()
    assert api_client.login(username=user.username, password="example-password")
    response = api_client.get(list_url)
    assert response.status_code == 200
    assert response.data == {"count": 0, "next": None, "previous": None, "results": []}
    assert api_client.get(detail_url).status_code == 404


@pytest.mark.django_db
def test_country_api_rejects_expired_access_tokens(api_client):
    user = User.objects.create_user("expired")
    token = AccessToken.for_user(user)
    token["exp"] = 0
    api_client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    response = api_client.get(reverse("api_v1:country-list"))
    assert response.status_code == 401
    assert response.data["error"] == {
        "code": "token_not_valid",
        "message": "The access token is invalid or expired.",
    }


class CountryPolicyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.officer = User.objects.create_user("officer", is_staff=True)
        cls.hq = User.objects.create_user("hq", is_staff=True)
        cls.hq.groups.add(Group.objects.get(name=HQ_GROUP))
        cls.no_role = User.objects.create_user("staff", is_staff=True)
        cls.inactive_user = User.objects.create_user(
            "inactive", is_staff=True, is_active=False
        )
        cls.inactive_user.groups.add(Group.objects.get(name=HQ_GROUP))

        for name, code, active in (
            ("Westeros", "WES", True),
            ("Essos", "ESS", True),
            ("Ulthos", "ULT", True),
            ("Disabled", "DIS", False),
            ("Missing", "MIS", True),
            ("Invalid", "INV", True),
        ):
            country = Country.objects.create(name=name, code=code, is_active=active)
            if code != "MIS":
                CountryConfig.objects.create(country=country)
            if code == "INV":
                CountryConfig.objects.filter(country=country).update(
                    workflow="unregistered"
                )
            setattr(cls, code.lower(), country)

        for country, role, active in (
            (cls.wes, Role.OFFICER, True),
            (cls.ess, Role.ADMIN, True),
            (cls.ult, Role.ADMIN, False),
            (cls.dis, Role.ADMIN, True),
            (cls.mis, Role.ADMIN, True),
            (cls.inv, Role.ADMIN, True),
        ):
            CountryMembership.objects.create(
                user=cls.officer, country=country, role=role, is_active=active
            )
        CountryMembership.objects.create(user=cls.hq, country=cls.wes, role=Role.ADMIN)
        CountryMembership.objects.create(
            user=cls.inactive_user, country=cls.ess, role=Role.ADMIN
        )

    def test_mixed_roles_and_directory_are_scoped_by_membership_row(self):
        self.assertCountEqual(visible_countries(self.officer), [self.wes, self.ess])
        self.assertCountEqual(writable_countries(self.officer), [self.wes, self.ess])
        self.assertQuerySetEqual(
            writable_countries(self.officer, administrator=True), [self.ess]
        )
        self.assertCountEqual(
            directory_memberships(self.officer).values_list("user_id", "country_id"),
            [(self.officer.pk, self.ess.pk), (self.inactive_user.pk, self.ess.pk)],
        )
        records = scope_country_rows(
            self.officer, CountryMembership.objects.filter(user=self.officer)
        )
        self.assertCountEqual(
            records.values_list("country_id", flat=True), [self.wes.pk, self.ess.pk]
        )
        self.assertEqual(
            dict(countries_with_roles(self.officer).values_list("name", "viewer_role")),
            {"Westeros": Role.OFFICER, "Essos": Role.ADMIN},
        )

    def test_directory_access_needs_hq_or_an_active_local_admin_membership(self):
        officer_only = User.objects.create_user("officer-only", is_staff=True)
        CountryMembership.objects.create(
            user=officer_only, country=self.wes, role=Role.OFFICER
        )
        unusable_admin = User.objects.create_user("unusable-admin", is_staff=True)
        for country, active in (
            (self.ult, False),
            (self.dis, True),
            (self.mis, True),
            (self.inv, True),
        ):
            CountryMembership.objects.create(
                user=unusable_admin, country=country, role=Role.ADMIN, is_active=active
            )

        for user, allowed in (
            (self.hq, True),
            (self.officer, True),
            (officer_only, False),
            (unusable_admin, False),
            (self.no_role, False),
            (self.inactive_user, False),
            (AnonymousUser(), False),
        ):
            with self.subTest(user=user):
                self.assertIs(can_view_directory(user), allowed)

    def test_hq_is_read_only_even_with_local_membership(self):
        self.assertCountEqual(
            visible_countries(self.hq), [self.wes, self.ess, self.ult]
        )
        self.assertFalse(writable_countries(self.hq).exists())
        self.assertFalse(writable_countries(self.hq, administrator=True).exists())
        self.assertCountEqual(
            set(directory_memberships(self.hq).values_list("country_id", flat=True)),
            [self.wes.pk, self.ess.pk, self.ult.pk],
        )
        self.assertEqual(
            set(countries_with_roles(self.hq).values_list("viewer_role", flat=True)),
            {"hq"},
        )

    def test_staff_status_anonymous_and_inactive_users_grant_no_authority(self):
        for user in (self.no_role, AnonymousUser(), self.inactive_user):
            with self.subTest(user=user):
                self.assertFalse(active_memberships(user).exists())
                self.assertFalse(visible_countries(user).exists())
                self.assertFalse(writable_countries(user).exists())
                self.assertFalse(directory_memberships(user).exists())

    def test_scope_reflects_revocation(self):
        self.assertIn(self.ess, visible_countries(self.officer))
        CountryMembership.objects.filter(user=self.officer, country=self.ess).update(
            is_active=False
        )
        self.assertQuerySetEqual(visible_countries(self.officer), [self.wes])
        self.assertFalse(directory_memberships(self.officer).exists())


class CountryProvisioningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser("operator")
        cls.officer = User.objects.create_user("officer", is_staff=True)

    def save_country(self, actor, country, *, workflow=DEFAULT_WORKFLOW):
        return save_country(
            actor=actor,
            country=country,
            workflow=workflow,
            requires_approval=True,
            requires_verification_reference=True,
        )

    def test_fourth_country_can_be_provisioned_from_data(self):
        for code in ("WES", "ESS", "ULT", "SUM"):
            country = self.save_country(
                self.operator,
                Country(
                    name=code,
                    code=code,
                    timezone="Africa/Nairobi",
                    currency="KES",
                    is_active=True,
                ),
            )
        self.assertEqual(Country.objects.count(), 4)
        self.assertEqual(str(country.config), "SUM")
        self.assertEqual(country.config.workflow, DEFAULT_WORKFLOW)
        self.assertTrue(country.config.requires_approval)
        self.assertTrue(country.config.requires_verification_reference)
        CountryMembership.objects.create(
            user=self.officer, country=country, role=Role.OFFICER
        )
        self.assertQuerySetEqual(visible_countries(self.officer), [country])

    def test_invalid_configuration_rolls_back_country_creation(self):
        with self.assertRaises(ValidationError):
            self.save_country(
                self.operator,
                Country(name="Invalid", code="INV", is_active=True),
                workflow="bad",
            )
        self.assertFalse(Country.objects.exists())
        self.assertFalse(CountryConfig.objects.exists())

    def test_timezone_code_and_currency_validation(self):
        with self.assertRaises(ValidationError) as caught:
            self.save_country(
                self.operator,
                Country(
                    name="Invalid", code="no", timezone="Not/A_Time_Zone", currency="12"
                ),
            )
        self.assertEqual(
            set(caught.exception.message_dict), {"code", "timezone", "currency"}
        )
        self.assertFalse(Country.objects.exists())

    def test_staff_cannot_provision_or_update_config_without_operator_permission(self):
        with self.assertRaises(PermissionDenied):
            self.save_country(self.officer, Country(name="Westeros", code="WES"))
        self.assertFalse(Country.objects.exists())
        country = self.save_country(self.operator, Country(name="Westeros", code="WES"))
        config = country.config
        config.requires_approval = False
        with self.assertRaises(PermissionDenied):
            save_config(actor=self.officer, config=config)
        self.assertTrue(CountryConfig.objects.get(country=country).requires_approval)

    def test_operator_country_editor_provisions_and_validates_configuration(self):
        self.client.force_login(self.operator)
        data = {
            "name": "Summer Isles",
            "code": "SUM",
            "timezone": "UTC",
            "currency": "USD",
            "is_active": "on",
            "workflow": "bad",
            "requires_approval": "on",
        }
        response = self.client.post(reverse("admin:countries_country_add"), data)
        self.assertContains(response, "Select a valid choice")
        self.assertFalse(Country.objects.exists())

        data["workflow"] = DEFAULT_WORKFLOW
        self.assertEqual(
            self.client.post(reverse("admin:countries_country_add"), data).status_code,
            302,
        )
        country = Country.objects.get()
        self.assertTrue(country.config.requires_approval)
        self.assertTrue(country.is_active)

        country_url = reverse("admin:countries_country_change", args=[country.pk])
        self.assertContains(self.client.get(country_url), "Standard workflow")
        data.pop("is_active")
        self.assertEqual(self.client.post(country_url, data).status_code, 302)
        country.refresh_from_db()
        self.assertFalse(country.is_active)
        self.assertEqual(CountryConfig.objects.count(), 1)

        config_url = reverse(
            "admin:countries_countryconfig_change", args=[country.config.pk]
        )
        config_data = {
            "workflow": DEFAULT_WORKFLOW,
            "requires_verification_reference": "on",
        }
        self.assertEqual(self.client.post(config_url, config_data).status_code, 302)
        country.config.refresh_from_db()
        self.assertFalse(country.config.requires_approval)
        self.assertTrue(country.config.requires_verification_reference)
        self.assertEqual(
            self.client.get(reverse("admin:countries_countryconfig_add")).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                reverse(
                    "admin:countries_countryconfig_delete", args=[country.config.pk]
                )
            ).status_code,
            403,
        )


class HeadquartersSetupTests(TestCase):
    def test_migrate_rerun_restores_hq_permission_without_duplication(self):
        group = Group.objects.get(name=HQ_GROUP)
        permission = Permission.objects.get(
            codename=HQ_PERMISSION_CODENAME, content_type__app_label="countries"
        )
        self.assertIn(permission, group.permissions.all())
        group.permissions.remove(permission)
        for _ in range(2):
            call_command(
                "migrate",
                database=connection.alias,
                interactive=False,
                stdout=StringIO(),
            )
        self.assertEqual(Group.objects.filter(name=HQ_GROUP).count(), 1)
        self.assertQuerySetEqual(group.permissions.all(), [permission])

    def test_signal_can_run_before_country_permission_exists(self):
        from django.apps import apps

        from .apps import setup_hq_group

        Permission.objects.filter(
            codename=HQ_PERMISSION_CODENAME, content_type__app_label="countries"
        ).delete()
        Group.objects.filter(name=HQ_GROUP).delete()
        setup_hq_group(
            apps.get_app_config("countries"), apps=apps, using=connection.alias
        )
        self.assertFalse(Group.objects.filter(name=HQ_GROUP).exists())


@pytest.mark.django_db
def test_country_list_rejects_unknown_query_parameters(api_client):
    api_client.force_authenticate(User.objects.create_user("viewer"))
    url = reverse("api_v1:country-list")

    response = api_client.get(url, {"search": "Wes"})
    assert response.status_code == 400
    assert response.data["error"]["details"] == {"search": ["Unknown query parameter."]}
    assert api_client.get(url, {"page": 1, "page_size": 5}).status_code == 200


@pytest.mark.django_db
def test_country_list_and_detail_query_counts_do_not_grow_with_results(api_client):
    user = User.objects.create_user("query-viewer")
    api_client.force_authenticate(user)

    def add_country(code, role):
        country = Country.objects.create(code=code, name=code, is_active=True)
        CountryConfig.objects.create(country=country)
        CountryMembership.objects.create(user=user, country=country, role=role)
        return country

    def query_count(url):
        with CaptureQueriesContext(connection) as queries:
            assert api_client.get(url).status_code == 200
        return len(queries.captured_queries)

    list_url = reverse("api_v1:country-list")
    first = add_country("AAA", Role.OFFICER)
    detail_url = reverse("api_v1:country-detail", args=[first.pk])
    # Warm the user's permission cache so only per-request queries are compared.
    api_client.get(list_url)
    one = (query_count(list_url), query_count(detail_url))
    add_country("BBB", Role.ADMIN)
    add_country("CCC", Role.OFFICER)
    three = (query_count(list_url), query_count(detail_url))

    assert api_client.get(list_url).data["count"] == 3
    assert three == one
