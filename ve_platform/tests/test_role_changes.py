"""Role changes made in the admin reach a signed-in session and an issued token.

`demo_user` signs in to the admin once and obtains one access token. The
operator then changes its assignments through the real user change form, and
an Essos administrator suspends and reactivates it from the membership list.
After every change the same session and the same token show the new scope on
their next request, and the Westeros assignment is never touched.
"""

import pytest
from django.contrib.auth.models import Group
from django.test import Client
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from records.models import BeneficiaryRecord

from .test_api_acceptance import registration

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
Status = BeneficiaryRecord.Status


def user_form(user, rows, *, groups=()):
    """POST data for the operator's user change form with its assignment rows."""
    data = {
        "username": user.username,
        "is_active": "on",
        "is_staff": "on",
        "date_joined_0": "2026-01-01",
        "date_joined_1": "00:00:00",
        "groups": list(groups),
        "memberships-TOTAL_FORMS": str(len(rows)),
        "memberships-INITIAL_FORMS": str(sum(1 for row in rows if row[0])),
        "memberships-MIN_NUM_FORMS": "0",
        "memberships-MAX_NUM_FORMS": "1000",
    }
    for index, (membership_pk, country, role, active) in enumerate(rows):
        data[f"memberships-{index}-id"] = membership_pk
        data[f"memberships-{index}-country"] = country.pk
        data[f"memberships-{index}-role"] = role
        if active:
            data[f"memberships-{index}-is_active"] = "on"
    return data


def test_admin_role_changes_apply_to_the_live_session_and_token(
    seeded_demo, demo_password, bearer
):
    essos, westeros = seeded_demo["ESS"], seeded_demo["WES"]
    demo = User.objects.get(username="demo_user")
    westeros_row = demo.memberships.get()
    westeros_before = (westeros_row.pk, westeros_row.role, westeros_row.is_active)
    pending = list(
        BeneficiaryRecord.objects.filter(country=essos, status=Status.PENDING)
    )

    operator = Client()
    operator.force_login(User.objects.get(username="operator"))
    change_user = reverse("admin:accounts_user_change", args=[demo.pk])
    essos_admin = Client()
    assert essos_admin.login(username="essos_admin", password=demo_password)

    session = Client()
    signed_in = session.post(
        reverse("admin:login"),
        {
            "username": demo.username,
            "password": demo_password,
            "next": reverse("admin:index"),
        },
    )
    assert signed_in.status_code == 302
    session_key = session.session.session_key
    token = bearer(demo.username)
    api = APIClient(enforce_csrf_checks=True)

    def operator_saves(rows, groups=()):
        response = operator.post(change_user, user_form(demo, rows, groups=groups))
        # A saved form redirects; an invalid one renders again with errors.
        assert response.status_code == 302

    def essos_admin_runs(action):
        response = essos_admin.post(
            reverse("admin:accounts_countrymembership_changelist"),
            {"action": action, "_selected_action": [essos_row().pk]},
        )
        assert response.status_code == 302

    def essos_row():
        return demo.memberships.get(country=essos)

    def api_get(name, *args):
        return api.get(reverse(f"api_v1:{name}", args=args), **token)

    def approve(record):
        return api.post(
            reverse("api_v1:record-approve", args=[record.pk]), format="json", **token
        )

    def register(country, reference):
        return api.post(
            reverse("api_v1:record-list"),
            registration(country, reference),
            format="json",
            **token,
        )

    def check(countries, *, directory, hq_dashboard=403):
        listed = api_get("country-list")
        assert [row["code"] for row in listed.data["results"]] == countries
        assert api_get("user-directory").status_code == directory
        assert api_get("dashboard").status_code == hq_dashboard
        essos_dashboard = api_get("country-dashboard", essos.pk).status_code
        assert essos_dashboard == (200 if "ESS" in countries else 404)
        # The same browser session follows the change without signing in again.
        records = session.get(reverse("admin:records_beneficiaryrecord_changelist"))
        assert records.context["cl"].result_count == (
            BeneficiaryRecord.objects.filter(country__code__in=countries).count()
        )
        members = session.get(reverse("admin:accounts_countrymembership_changelist"))
        assert members.status_code == directory
        assert session.session.session_key == session_key
        westeros_row.refresh_from_db()
        assert (
            westeros_row.pk,
            westeros_row.role,
            westeros_row.is_active,
        ) == westeros_before

    westeros_officer = (westeros_row.pk, westeros, Role.OFFICER, True)
    check(["WES"], directory=403)
    assert approve(pending[0]).status_code == 404

    # Promotion: the operator adds an Essos administrator assignment.
    operator_saves([westeros_officer, ("", essos, Role.ADMIN, True)])
    check(["ESS", "WES"], directory=200)
    assert approve(pending[0]).status_code == 200

    # Demotion: the Essos assignment becomes an officer role.
    operator_saves([westeros_officer, (essos_row().pk, essos, Role.OFFICER, True)])
    check(["ESS", "WES"], directory=403)
    assert approve(pending[1]).status_code == 403
    assert register(essos, "ESS-LIVE-1").status_code == 201

    # Suspension and reactivation by an Essos administrator in the admin.
    essos_admin_runs("suspend_selected")
    assert essos_row().is_active is False
    check(["WES"], directory=403)
    assert register(essos, "ESS-LIVE-2").status_code == 403
    essos_admin_runs("reactivate_selected")
    assert essos_row().is_active is True
    check(["ESS", "WES"], directory=403)

    # HQ precedence: the LEP group makes every local role read only.
    hq = Group.objects.get(name=HQ_GROUP).pk
    essos_officer = (essos_row().pk, essos, Role.OFFICER, True)
    operator_saves([westeros_officer, essos_officer], groups=[hq])
    check(["ESS", "ULT", "WES"], directory=200, hq_dashboard=200)
    assert register(westeros, "WES-LIVE-1").status_code == 403
    assert approve(pending[1]).status_code == 403

    # Removing HQ restores the local roles, still in the same session.
    operator_saves([westeros_officer, essos_officer])
    check(["ESS", "WES"], directory=403)
    assert register(westeros, "WES-LIVE-2").status_code == 201
