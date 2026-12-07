from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections, transaction
from django.test import (
    Client,
    RequestFactory,
    TestCase,
    TransactionTestCase,
    skipUnlessDBFeature,
)
from django.urls import reverse

from accounts.models import CountryMembership, MembershipChange, User
from accounts.services import set_membership
from countries.apps import HQ_GROUP, HQ_PERMISSION_CODENAME
from countries.models import Country, CountryConfig

Role = CountryMembership.Role


def delegated_operator():
    user = User.objects.create_user("delegated", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(
            codename="provision_platform", content_type__app_label="accounts"
        )
    )
    return user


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


class MembershipOperationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser("operator")
        cls.officer = User.objects.create_user("officer", is_staff=True)
        cls.country = Country.objects.create(name="Westeros", code="WES")

    def set_role(self, role=Role.OFFICER, **kwargs):
        return set_membership(
            actor=self.operator,
            user=self.officer,
            country=self.country,
            role=role,
            **kwargs,
        )

    def test_layer_validates_role_as_does_database(self):
        with self.assertRaises(ValidationError):
            self.set_role("manager")
        with self.assertRaises(IntegrityError), transaction.atomic():
            CountryMembership.objects.create(
                user=self.officer, country=self.country, role="manager"
            )
        self.assertFalse(CountryMembership.objects.exists())
        self.assertFalse(MembershipChange.objects.exists())

    def test_database_enforces_single_assignment(self):
        self.set_role()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CountryMembership.objects.create(
                user=self.officer, country=self.country, role=Role.ADMIN
            )
        self.assertEqual(CountryMembership.objects.count(), 1)
        self.assertEqual(MembershipChange.objects.count(), 1)

    def test_only_operators_can_change_memberships(self):
        membership = self.set_role()
        self.officer.groups.add(Group.objects.get(name=HQ_GROUP))
        for actor in (self.officer, User.objects.create_user("nonstaff")):
            with self.subTest(actor=actor), self.assertRaises(PermissionDenied):
                set_membership(
                    actor=actor,
                    user=self.officer,
                    country=self.country,
                    role=Role.ADMIN,
                )
        membership.refresh_from_db()
        self.assertEqual(membership.role, Role.OFFICER)
        self.assertEqual(MembershipChange.objects.count(), 1)

    def test_delegated_membership_operation_rejects_a_privileged_target(self):
        with self.assertRaises(PermissionDenied):
            set_membership(
                actor=delegated_operator(),
                user=self.operator,
                country=self.country,
                role=Role.ADMIN,
            )
        self.assertFalse(CountryMembership.objects.exists())
        self.assertFalse(MembershipChange.objects.exists())

    def test_audit_records_change_and_noop_has_no_extra_event(self):
        membership = self.set_role()
        self.assertEqual(self.set_role().pk, membership.pk)
        self.set_role(Role.ADMIN, is_active=False)
        events = membership.changes.order_by("pk")
        self.assertEqual(events.count(), 2)
        self.assertEqual(events[0].actor, self.operator)
        self.assertEqual(
            (events[0].previous_role, events[0].previous_active), ("", None)
        )
        self.assertEqual((events[0].role, events[0].is_active), (Role.OFFICER, True))
        self.assertEqual(
            (events[1].previous_role, events[1].previous_active), (Role.OFFICER, True)
        )
        self.assertEqual((events[1].role, events[1].is_active), (Role.ADMIN, False))
        self.assertIn("Westeros", str(events[1]))
        membership.refresh_from_db()
        self.assertFalse(membership.is_active)

    def test_audit_failure_rolls_back_membership(self):
        membership = self.set_role()
        with patch(
            "accounts.services.MembershipChange.objects.create",
            side_effect=IntegrityError,
        ):
            with self.assertRaises(IntegrityError):
                self.set_role(Role.ADMIN)
        membership.refresh_from_db()
        self.assertEqual(membership.role, Role.OFFICER)
        self.assertEqual(MembershipChange.objects.count(), 1)


class RoleAwareAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = User.objects.create_superuser(
            "operator", password="operator-password"
        )
        cls.demo = User.objects.create_user(
            "demo_user", password="demo-password", is_staff=True
        )
        cls.hq = Group.objects.get(name=HQ_GROUP)
        for name, code, active in (
            ("Westeros", "WES", True),
            ("Essos", "ESS", True),
            ("Ulthos", "ULT", True),
            ("Disabled country", "DIS", False),
        ):
            country = Country.objects.create(name=name, code=code, is_active=active)
            CountryConfig.objects.create(country=country)
            setattr(cls, code.lower(), country)
        cls.wes_assignment = CountryMembership.objects.create(
            user=cls.demo, country=cls.wes, role=Role.OFFICER
        )

    def set_assignment(self, country, role, active=True):
        return set_membership(
            actor=self.operator,
            user=self.demo,
            country=country,
            role=role,
            is_active=active,
        )

    def operator_form(self, rows, *, initial, groups=()):
        data = {
            "username": self.demo.username,
            "is_active": "on",
            "is_staff": "on",
            "date_joined_0": "2026-01-01",
            "date_joined_1": "00:00:00",
            "groups": list(groups),
            "memberships-TOTAL_FORMS": str(len(rows)),
            "memberships-INITIAL_FORMS": str(initial),
            "memberships-MIN_NUM_FORMS": "0",
            "memberships-MAX_NUM_FORMS": "1000",
        }
        for i, (assignment_pk, country, role, active) in enumerate(rows):
            data[f"memberships-{i}-id"] = assignment_pk
            data[f"memberships-{i}-country"] = country.pk
            data[f"memberships-{i}-role"] = role
            if active:
                data[f"memberships-{i}-is_active"] = "on"
        return data

    def test_live_admin_walkthrough_keeps_one_signed_in_session(self):
        operator_client = Client()
        operator_client.force_login(self.operator)
        change_user = reverse("admin:accounts_user_change", args=[self.demo.pk])
        form = operator_client.get(change_user)
        for label in ("Country assignments", "Country", "Role", "Active", HQ_GROUP):
            self.assertContains(form, label)
        inline = form.context["inline_admin_formsets"][0].formset
        self.assertTrue(inline.forms[0].fields["country"].disabled)
        response = self.client.post(
            reverse("admin:login"),
            {
                "username": self.demo.username,
                "password": "demo-password",
                "next": reverse("admin:index"),
            },
        )
        self.assertRedirects(response, reverse("admin:index"))
        session = self.client.session.session_key

        def verify(expected, directory_status):
            response = self.client.get(
                reverse("admin:countries_assignedcountry_changelist")
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                {country.name for country in response.context["cl"].result_list},
                set(expected),
            )
            dashboard = self.client.get(reverse("dashboard"))
            for name, role in expected.items():
                self.assertContains(dashboard, name)
                self.assertContains(dashboard, role)
            for name in {"Westeros", "Essos", "Ulthos", "Disabled country"} - set(
                expected
            ):
                self.assertNotContains(dashboard, name)
            if not expected:
                self.assertContains(dashboard, "No country assigned")
                self.assertEqual(response.context["cl"].result_count, 0)
            self.assertEqual(
                self.client.get(
                    reverse("admin:accounts_countrymembership_changelist")
                ).status_code,
                directory_status,
            )
            self.assertEqual(self.client.session.session_key, session)

        westeros_officer = (self.wes_assignment.pk, self.wes, Role.OFFICER, True)
        westeros_inactive = (self.wes_assignment.pk, self.wes, Role.OFFICER, False)
        verify({"Westeros": "Country officer"}, 403)
        form = [westeros_inactive, ("", self.ess, Role.ADMIN, True)]
        self.assertEqual(
            operator_client.post(
                change_user, self.operator_form(form, initial=1)
            ).status_code,
            302,
        )
        verify({"Essos": "Country administrator"}, 200)
        ess = self.demo.memberships.get(country=self.ess)
        ess_admin = (ess.pk, self.ess, Role.ADMIN, True)
        form = [westeros_officer, ess_admin]
        self.assertEqual(
            operator_client.post(
                change_user, self.operator_form(form, initial=2)
            ).status_code,
            302,
        )
        verify({"Westeros": "Country officer", "Essos": "Country administrator"}, 200)

        self.assertEqual(
            operator_client.post(
                change_user, self.operator_form(form, initial=2, groups=[self.hq.pk])
            ).status_code,
            302,
        )
        verify(
            dict.fromkeys(
                ("Westeros", "Essos", "Ulthos"), "LEP administrator (read only)"
            ),
            200,
        )
        form = [westeros_inactive, (ess.pk, self.ess, Role.ADMIN, False)]
        self.assertEqual(
            operator_client.post(
                change_user, self.operator_form(form, initial=2)
            ).status_code,
            302,
        )
        verify({}, 403)
        self.assertEqual(
            MembershipChange.objects.filter(actor=self.operator).count(), 5
        )

    def test_business_roles_cannot_reach_operator_editor_routes(self):
        for role in (Role.OFFICER, Role.ADMIN, "hq"):
            with self.subTest(role=role):
                if role == "hq":
                    self.demo.groups.add(self.hq)
                else:
                    self.set_assignment(self.wes, role)
                self.client.force_login(self.demo)
                for editor, pk in (
                    ("accounts_user", self.demo.pk),
                    ("auth_group", self.hq.pk),
                    ("countries_country", self.wes.pk),
                    ("countries_countryconfig", self.wes.config.pk),
                ):
                    for route in ("changelist", "add", "change", "history", "delete"):
                        with self.subTest(editor=editor, route=route):
                            args = [] if route in ("changelist", "add") else [pk]
                            response = self.client.get(
                                reverse(f"admin:{editor}_{route}", args=args)
                            )
                            self.assertIn(response.status_code, (302, 403))
                self.assertEqual(
                    self.client.get(
                        reverse("admin:auth_user_password_change", args=[self.demo.pk])
                    ).status_code,
                    403,
                )
                self.assertNotContains(
                    self.client.get(reverse("admin:index")), "Country configurations"
                )
                self.assertEqual(
                    self.client.post(
                        reverse("admin:accounts_user_change", args=[self.demo.pk]),
                        self.operator_form(
                            [(self.wes_assignment.pk, self.wes, Role.OFFICER, True)],
                            initial=1,
                        ),
                    ).status_code,
                    403,
                )

    def test_operator_permission_is_explicit_and_requires_staff(self):
        delegated = delegated_operator()
        self.client.force_login(delegated)
        self.assertEqual(
            self.client.get(reverse("admin:accounts_user_changelist")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("admin:auth_group_changelist")).status_code, 403
        )
        self.assertEqual(
            self.client.get(
                reverse("admin:auth_user_password_change", args=[self.demo.pk])
            ).status_code,
            200,
        )
        delegated.is_staff = False
        delegated.save(update_fields=["is_staff"])
        self.assertEqual(
            self.client.get(reverse("admin:accounts_user_changelist")).status_code, 302
        )

    def test_delegated_user_admin_hides_protected_users_and_denies_their_edits(self):
        staff = delegated_operator()
        direct = User.objects.create_user(
            "direct-grant", password="fixture-original-pass"
        )
        direct.user_permissions.add(
            self.hq.permissions.get(codename=HQ_PERMISSION_CODENAME)
        )
        grouped = User.objects.create_user(
            "grouped-grant", password="fixture-original-pass"
        )
        other_group = Group.objects.create(name="Other staff")
        grouped.groups.add(other_group)
        self.demo.groups.add(self.hq)

        self.client.force_login(staff)
        changelist = reverse("admin:accounts_user_changelist")
        response = self.client.get(changelist)
        self.assertQuerySetEqual(response.context["cl"].result_list, [self.demo])
        for user in (self.operator, staff, direct, grouped):
            with self.subTest(user=user):
                self.assertEqual(
                    self.client.get(changelist, {"q": user.username})
                    .context["cl"]
                    .result_count,
                    0,
                )
                current = User.objects.values().get(pk=user.pk)
                groups = set(user.groups.values_list("pk", flat=True))
                grants = set(user.user_permissions.values_list("pk", flat=True))
                for editor in ("change", "history", "delete"):
                    url = reverse(f"admin:accounts_user_{editor}", args=[user.pk])
                    self.assertEqual(self.client.get(url).status_code, 302)
                    self.assertEqual(
                        self.client.post(
                            url, {"post": "yes", "username": "changed"}
                        ).status_code,
                        302,
                    )
                password_url = reverse(
                    "admin:auth_user_password_change", args=[user.pk]
                )
                password_form = {
                    "usable_password": "true",
                    "password1": "fixture-replacement-pass",
                    "password2": "fixture-replacement-pass",
                }
                self.assertEqual(self.client.get(password_url).status_code, 404)
                self.assertEqual(
                    self.client.post(password_url, password_form).status_code, 404
                )
                self.assertEqual(User.objects.values().get(pk=user.pk), current)
                self.assertEqual(set(user.groups.values_list("pk", flat=True)), groups)
                self.assertEqual(
                    set(user.user_permissions.values_list("pk", flat=True)), grants
                )

        group_route = reverse("admin:auth_group_change", args=[self.hq.pk])
        self.assertEqual(self.client.get(group_route).status_code, 403)
        self.assertEqual(
            self.client.post(group_route, {"name": "changed"}).status_code, 403
        )
        self.hq.refresh_from_db()
        self.assertEqual(self.hq.name, HQ_GROUP)
        self.assertEqual(self.demo.memberships.get().role, Role.OFFICER)
        self.assertFalse(MembershipChange.objects.exists())

    def test_delegated_operator_can_provision_an_ordinary_account_and_assign_hq(self):
        staff = delegated_operator()
        self.client.force_login(staff)
        password = "fixture-first-pass"
        self.assertEqual(
            self.client.post(
                reverse("admin:accounts_user_add"),
                {
                    "username": "new-member",
                    "usable_password": "true",
                    "password1": password,
                    "password2": password,
                },
            ).status_code,
            302,
        )
        created = User.objects.get(username="new-member")
        self.assertTrue(created.check_password(password))
        self.assertFalse(created.is_superuser)

        password = "fixture-replacement-pass"
        self.assertEqual(
            self.client.post(
                reverse("admin:auth_user_password_change", args=[self.demo.pk]),
                {
                    "usable_password": "true",
                    "password1": password,
                    "password2": password,
                },
            ).status_code,
            302,
        )
        self.demo.refresh_from_db()
        self.assertTrue(self.demo.check_password(password))

        url = reverse("admin:accounts_user_change", args=[self.demo.pk])
        form = self.client.get(url).context["adminform"].form
        self.assertQuerySetEqual(form.fields["groups"].queryset, [self.hq])
        self.assertNotIn("is_superuser", form.fields)
        self.assertNotIn("user_permissions", form.fields)
        rows = [(self.wes_assignment.pk, self.wes, Role.ADMIN, True)]
        self.assertEqual(
            self.client.post(
                url, self.operator_form(rows, initial=1, groups=[self.hq.pk])
            ).status_code,
            302,
        )
        self.assertQuerySetEqual(self.demo.groups.all(), [self.hq])
        self.assertEqual(self.demo.memberships.get().role, Role.ADMIN)
        self.assertEqual(MembershipChange.objects.get().actor, staff)
        self.assertEqual(
            self.client.post(url, self.operator_form(rows, initial=1)).status_code, 302
        )
        self.assertFalse(self.demo.groups.exists())
        self.assertEqual(MembershipChange.objects.count(), 1)

    def test_delegated_operator_cannot_submit_privilege_fields_or_unsafe_groups(self):
        staff = delegated_operator()
        self.client.force_login(staff)
        url = reverse("admin:accounts_user_change", args=[self.demo.pk])
        rows = [(self.wes_assignment.pk, self.wes, Role.ADMIN, True)]
        data = self.operator_form(rows, initial=1)
        grant = staff.user_permissions.get()
        with self.subTest("privilege fields"):
            for field, value in (
                ("is_superuser", "on"),
                ("user_permissions", [grant.pk]),
            ):
                self.assertEqual(
                    self.client.post(url, {**data, field: value}).status_code, 403
                )
            self.assertEqual(
                self.client.post(
                    reverse("admin:accounts_user_add"),
                    {"username": "invalid-new", "groups": [self.hq.pk]},
                ).status_code,
                403,
            )
            self.assertFalse(User.objects.filter(username="invalid-new").exists())

        with self.subTest("unknown group"):
            foreign = Group.objects.create(name="Unrelated group")
            response = self.client.post(url, {**data, "groups": [foreign.pk]})
            self.assertContains(response, "Select a valid choice")

        with self.subTest("edited HQ permissions"):
            self.hq.permissions.add(grant)
            response = self.client.post(url, {**data, "groups": [self.hq.pk]})
            self.assertContains(response, "Select a valid choice")
            self.assertFalse(
                response.context["adminform"].form.fields["groups"].queryset.exists()
            )
            self.hq.permissions.remove(grant)
        with self.subTest("missing HQ group"):
            self.hq.name = "Retired group"
            self.hq.save(update_fields=["name"])
            response = self.client.post(url, {**data, "groups": [self.hq.pk]})
            self.assertContains(response, "Select a valid choice")

        self.demo.refresh_from_db()
        self.assertTrue(self.demo.check_password("demo-password"))
        self.assertFalse(self.demo.is_superuser)
        self.assertFalse(self.demo.user_permissions.exists())
        self.assertFalse(self.demo.groups.exists())
        self.assertEqual(self.demo.memberships.get().role, Role.OFFICER)
        self.assertFalse(MembershipChange.objects.exists())

    def test_superuser_retains_group_and_privileged_account_access(self):
        staff = delegated_operator()
        self.client.force_login(self.operator)
        response = self.client.get(
            reverse("admin:accounts_user_change", args=[staff.pk])
        )
        self.assertIn("is_superuser", response.context["adminform"].form.fields)
        self.assertIn("user_permissions", response.context["adminform"].form.fields)
        self.assertEqual(
            self.client.get(
                reverse("admin:auth_group_change", args=[self.hq.pk])
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                reverse("admin:auth_user_password_change", args=[staff.pk]),
                {
                    "password1": "fixture-privileged-pass",
                    "password2": "fixture-privileged-pass",
                },
            ).status_code,
            302,
        )
        staff.refresh_from_db()
        self.assertTrue(staff.check_password("fixture-privileged-pass"))

    def test_membership_detail_links_only_to_scoped_country(self):
        admin_membership = self.set_assignment(self.ess, Role.ADMIN)
        member = User.objects.create_user("visible-officer")
        membership = CountryMembership.objects.create(
            user=member, country=self.ess, role=Role.OFFICER
        )
        url = reverse("admin:accounts_countrymembership_change", args=[membership.pk])
        country_url = reverse(
            "admin:countries_assignedcountry_change", args=[self.ess.pk]
        )
        self.client.force_login(self.demo)
        for groups in ((), (self.hq,)):
            self.demo.groups.set(groups)
            with self.subTest(hq=bool(groups)):
                response = self.client.get(url)
                self.assertContains(
                    response,
                    f'<div class="readonly">{member.username}</div>',
                    html=True,
                )
                self.assertContains(
                    response, f'<a href="{country_url}">Essos</a>', html=True
                )
                for reserved, pk in (
                    ("accounts_user", member.pk),
                    ("countries_country", self.ess.pk),
                ):
                    self.assertNotContains(
                        response, reverse(f"admin:{reserved}_change", args=[pk])
                    )
                self.assertEqual(self.client.get(country_url).status_code, 200)
        self.demo.groups.remove(self.hq)
        admin_membership.is_active = False
        admin_membership.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(country_url).status_code, 302)

    def test_inline_invalid_posts_leave_membership_and_audit_unchanged(self):
        self.client.force_login(self.operator)
        url = reverse("admin:accounts_user_change", args=[self.demo.pk])
        valid = (self.wes_assignment.pk, self.wes, Role.OFFICER, True)
        response = self.client.post(
            url, self.operator_form([valid, ("", self.ess, "manager", True)], initial=1)
        )
        self.assertContains(response, "Select a valid choice")
        response = self.client.post(
            url,
            self.operator_form([valid, ("", self.wes, Role.ADMIN, True)], initial=1),
        )
        self.assertContains(response, "duplicate")
        self.assertEqual(self.demo.memberships.count(), 1)
        self.assertFalse(MembershipChange.objects.exists())
        # The submitted country for an existing row is ignored by the disabled field.
        response = self.client.post(
            url,
            self.operator_form(
                [(self.wes_assignment.pk, self.ult, Role.ADMIN, True)], initial=1
            ),
        )
        self.assertEqual(
            response.status_code,
            302,
            getattr(response, "context", None)
            and (
                response.context["adminform"].form.errors.as_data(),
                response.context["inline_admin_formsets"][0].formset.errors,
            ),
        )
        self.assertEqual(self.demo.memberships.get().country, self.wes)
        self.assertEqual(self.demo.memberships.get().role, Role.ADMIN)

    def test_admin_lists_search_filter_object_urls_and_writes_use_same_scope(self):
        own = self.set_assignment(self.ess, Role.ADMIN)
        related = User.objects.create_user("essos-local")
        hidden_user = User.objects.create_user("hidden-user")
        for country in (self.ess, self.ult, self.dis):
            CountryMembership.objects.create(
                user=related, country=country, role=Role.OFFICER
            )
        hidden = CountryMembership.objects.create(
            user=hidden_user, country=self.ult, role=Role.ADMIN
        )
        self.set_assignment(self.dis, Role.ADMIN)
        self.set_assignment(self.ult, Role.ADMIN, active=False)
        extra = Country.objects.create(name="Summer Isles", code="SUM", is_active=True)
        CountryConfig.objects.create(country=extra)
        self.set_assignment(extra, Role.ADMIN)
        self.client.force_login(self.demo)

        directory = reverse("admin:accounts_countrymembership_changelist")
        response = self.client.get(directory)
        self.assertContains(response, "essos-local")
        self.assertContains(response, ">Essos<", count=None)
        self.assertContains(response, ">Summer Isles<", count=None)
        self.assertNotContains(response, "Ulthos")
        self.assertNotContains(response, "Westeros")
        self.assertNotContains(response, "Disabled country")
        self.assertNotContains(response, "hidden-user")
        self.assertNotContains(response, "Delete selected")
        self.assertContains(
            self.client.get(directory, {"q": "essos-local"}), "essos-local"
        )
        searched = self.client.get(directory, {"q": "hidden-user"})
        self.assertEqual(searched.context["cl"].result_count, 0)
        self.assertNotContains(
            searched,
            reverse("admin:accounts_countrymembership_change", args=[hidden.pk]),
        )
        self.assertNotContains(
            self.client.get(directory, {"country__id__exact": self.dis.pk}),
            "essos-local",
        )

        for prefix, visible_pk, hidden_pk in (
            ("accounts_countrymembership", own.pk, hidden.pk),
            ("countries_assignedcountry", self.ess.pk, self.dis.pk),
        ):
            self.assertEqual(
                self.client.get(
                    reverse(f"admin:{prefix}_change", args=[visible_pk])
                ).status_code,
                200,
            )
            self.assertEqual(
                self.client.get(
                    reverse(f"admin:{prefix}_change", args=[hidden_pk])
                ).status_code,
                302,
            )
            self.assertEqual(
                self.client.post(
                    reverse(f"admin:{prefix}_change", args=[visible_pk])
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(
                    reverse(f"admin:{prefix}_delete", args=[visible_pk])
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(reverse(f"admin:{prefix}_add")).status_code, 403
            )
        self.assertEqual(self.demo.memberships.get(pk=own.pk).role, Role.ADMIN)
        self.assertEqual(MembershipChange.objects.filter(membership=own).count(), 1)

        lookup = {
            "app_label": "accounts",
            "model_name": "countrymembership",
            "field_name": "country",
            "term": "Ulthos",
        }
        self.assertEqual(
            self.client.get(reverse("admin:autocomplete"), lookup).status_code, 403
        )
        request = RequestFactory().get("/")
        request.user = self.demo
        model_admin = admin.site._registry[CountryMembership]
        country_field = model_admin.formfield_for_foreignkey(
            CountryMembership._meta.get_field("country"), request
        )
        self.assertCountEqual(country_field.queryset, [self.wes, self.ess, extra])
        user_field = model_admin.formfield_for_foreignkey(
            CountryMembership._meta.get_field("user"), request
        )
        self.assertIn(self.demo, user_field.queryset)

    def test_inactive_account_loses_existing_session(self):
        self.client.force_login(self.demo)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.demo.is_active = False
        self.demo.save(update_fields=["is_active"])
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.assertEqual(self.client.get(reverse("dashboard")).status_code, 302)


@skipUnlessDBFeature("has_select_for_update")
class DelegatedEditConcurrencyTests(TransactionTestCase):
    def post_during_privilege_change(
        self, locked_row, staff, url, data, grant_privilege
    ):
        row_model = type(locked_row)
        waiting_for_lock = Event()

        def observe_lock(execute, sql, params, many, context):
            if "FOR UPDATE" in sql and row_model._meta.db_table in sql:
                waiting_for_lock.set()
            return execute(sql, params, many, context)

        def delegated_request():
            try:
                client = Client()
                client.force_login(staff)
                with connection.execute_wrapper(observe_lock):
                    return client.post(url, data)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            with transaction.atomic():
                row_model.objects.select_for_update().get(pk=locked_row.pk)
                response = executor.submit(delegated_request)
                self.assertTrue(
                    waiting_for_lock.wait(timeout=5),
                    "Expected the delegated editor to lock the row",
                )
                grant_privilege()
            return response.result(timeout=10)

    def test_permission_committed_while_password_editor_waits_protects_target(self):
        staff = delegated_operator()
        target = User.objects.create_user(
            "pending-promotion", password="fixture-original-pass"
        )
        grant = staff.user_permissions.get()

        response = self.post_during_privilege_change(
            target,
            staff,
            reverse("admin:auth_user_password_change", args=[target.pk]),
            {
                "usable_password": "true",
                "password1": "fixture-replacement-pass",
                "password2": "fixture-replacement-pass",
            },
            lambda: target.user_permissions.add(grant),
        )

        self.assertEqual(response.status_code, 404)
        target.refresh_from_db()
        self.assertTrue(target.check_password("fixture-original-pass"))
        self.assertQuerySetEqual(target.user_permissions.all(), [grant])

    def test_unsafe_hq_group_permission_committed_while_editor_waits_blocks_assignment(
        self,
    ):
        staff = delegated_operator()
        target = User.objects.create_user("pending-assignment")
        hq = Group.objects.get(name=HQ_GROUP)
        data = {
            "username": target.username,
            "is_active": "on",
            "groups": [hq.pk],
            "date_joined_0": "2026-01-01",
            "date_joined_1": "00:00:00",
            "memberships-TOTAL_FORMS": "0",
            "memberships-INITIAL_FORMS": "0",
        }

        response = self.post_during_privilege_change(
            hq,
            staff,
            reverse("admin:accounts_user_change", args=[target.pk]),
            data,
            lambda: hq.permissions.add(staff.user_permissions.get()),
        )

        self.assertContains(response, "Select a valid choice")
        self.assertFalse(target.groups.exists())
        self.assertFalse(MembershipChange.objects.exists())
