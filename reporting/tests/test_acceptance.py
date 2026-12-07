"""The seeded dashboard figures through an Essos registration and its approval."""

from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse
from django.utils import timezone
from pytest_django.asserts import assertContains

from records.models import District, Program

pytestmark = pytest.mark.django_db
COUNTS = ("registrations", "active_beneficiaries", "pending_reviews")


def figures(data):
    return tuple(data[count] for count in COUNTS)


def hq_api_figures(api_client, token):
    response = api_client.get(reverse("api_v1:dashboard"), **token)
    assert response.status_code == 200
    rows = {row["code"]: figures(row) for row in response.data["countries"]}
    return figures(response.data["totals"]), rows


def assert_html_figures(client, url, labels, values):
    response = client.get(url)
    for label, value in zip(labels, values, strict=True):
        assertContains(
            response,
            f'<div class="stat card"><dt>{label}</dt>'
            f'<dd class="stat-value">{value}</dd></div>',
            html=True,
        )


def test_seeded_dashboards_follow_a_secure_country_registration(
    seeded_demo, bearer, demo_password, api_client, client
):
    essos = seeded_demo["ESS"]
    labels = ("Registrations", "Active beneficiaries", "Pending reviews")
    hq_token = bearer("lep_admin")
    officer_token = bearer("essos_officer")
    essos_api = reverse("api_v1:country-dashboard", args=[essos.pk])
    essos_page = reverse("country-dashboard", args=[essos.pk])
    unchanged = {"WES": (120, 120, 0), "ULT": (95, 95, 0)}

    # Seed: HQ 300/290/10 in the API and the page, Essos 85/75/10.
    assert hq_api_figures(api_client, hq_token) == (
        (300, 290, 10),
        {"ESS": (85, 75, 10), **unchanged},
    )
    assert client.login(username="lep_admin", password=demo_password)
    assert_html_figures(client, reverse("dashboard"), labels, (300, 290, 10))
    before = api_client.get(essos_api, **officer_token).data
    assert figures(before["totals"]) == (85, 75, 10)

    # An Essos officer registers a beneficiary with its own bearer token.
    response = api_client.post(
        reverse("api_v1:record-list"),
        {
            "country": essos.pk,
            "district": District.objects.filter(country=essos).first().pk,
            "program": Program.objects.filter(country=essos, is_active=True).first().pk,
            "beneficiary_reference": "ESS-API-0001",
            "registration_date": timezone.localdate(
                timezone=ZoneInfo(essos.timezone)
            ).isoformat(),
        },
        format="json",
        **officer_token,
    )
    assert response.status_code == 201
    assert response.data["status"] == "pending"

    # HQ reads the change with its own token: 301/290/11.
    assert hq_api_figures(api_client, hq_token) == (
        (301, 290, 11),
        {"ESS": (86, 75, 11), **unchanged},
    )
    assert_html_figures(client, reverse("dashboard"), labels, (301, 290, 11))
    for code, values in unchanged.items():
        assertContains(
            client.get(reverse("dashboard")),
            f'<tr><th scope="row"><a href="'
            f'{reverse("country-dashboard", args=[seeded_demo[code].pk])}">'
            f"{seeded_demo[code].name}</a></th>"
            + "".join(f'<td class="text-end">{value}</td>' for value in values)
            + "</tr>",
            html=True,
        )

    # The Essos dashboard agrees in the API and in the page.
    after = api_client.get(essos_api, **officer_token).data
    assert after["totals"] == {
        "registrations": 86,
        "active_beneficiaries": 75,
        "pending_reviews": 11,
        "rejected": 0,
    }
    assert after["recent_registrations"]["count"] == (
        before["recent_registrations"]["count"] + 1
    )
    assert client.login(username="essos_admin", password=demo_password)
    assert_html_figures(client, essos_page, (*labels, "Rejected"), (86, 75, 11, 0))

    # The country token cannot read the consolidated dashboard.
    denied = api_client.get(reverse("api_v1:dashboard"), **officer_token)
    assert denied.status_code == 403
    assert denied.data["error"]["code"] == "permission_denied"

    # essos_admin approves the registration in Django admin: 301/291/10.
    approved = client.post(
        reverse("admin:records_beneficiaryrecord_changelist"),
        {"action": "approve_selected", "_selected_action": [response.data["id"]]},
    )
    assert approved.status_code == 302
    assert hq_api_figures(api_client, hq_token) == (
        (301, 291, 10),
        {"ESS": (86, 76, 10), **unchanged},
    )
    assert_html_figures(client, essos_page, (*labels, "Rejected"), (86, 76, 10, 0))
    assert figures(api_client.get(essos_api, **officer_token).data["totals"]) == (
        86,
        76,
        10,
    )
    assert client.login(username="lep_admin", password=demo_password)
    assert_html_figures(client, reverse("dashboard"), labels, (301, 291, 10))
