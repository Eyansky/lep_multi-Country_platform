from datetime import UTC, date, datetime
from unittest import mock

import pytest
from django.urls import reverse

from accounts.models import CountryMembership
from records.models import District, Program

from .helpers import Status, entries

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
NOW = datetime(2026, 3, 1, 9, 15, 2, tzinfo=UTC)
HQ_URL = reverse("api_v1:dashboard")


def country_url(country_id):
    return reverse("api_v1:country-dashboard", args=[country_id])


@pytest.fixture
def countries(make_country, add_records):
    westeros = make_country("WES", "Westeros")
    essos = make_country("ESS", "Essos", timezone="Africa/Nairobi")
    disabled = make_country("DIS", "Disabled", is_active=False)
    add_records(westeros, entries(active=3, pending=1, rejected=1))
    add_records(westeros, entries(active=1, registered=date(2026, 2, 20)))
    add_records(disabled, entries(active=2))
    return westeros, essos, disabled


def test_hq_dashboard_returns_consolidated_figures(api_client, countries, make_user):
    westeros, essos, _ = countries
    api_client.force_authenticate(user=make_user("headquarters", hq=True))

    with mock.patch("django.utils.timezone.now", return_value=NOW):
        response = api_client.get(HQ_URL)

    assert response.status_code == 200
    assert response.data == {
        "totals": {"registrations": 5, "active_beneficiaries": 4, "pending_reviews": 1},
        "countries": [
            {
                "id": essos.pk,
                "code": "ESS",
                "name": "Essos",
                "registrations": 0,
                "active_beneficiaries": 0,
                "pending_reviews": 0,
            },
            {
                "id": westeros.pk,
                "code": "WES",
                "name": "Westeros",
                "registrations": 5,
                "active_beneficiaries": 4,
                "pending_reviews": 1,
            },
        ],
        "generated_at": "2026-03-01T09:15:02Z",
    }
    assert "no-store" in response["Cache-Control"]


def test_hq_dashboard_refuses_every_other_caller(api_client, countries, make_user):
    westeros, essos, _ = countries
    callers = (
        make_user("officer", (westeros, Role.OFFICER)),
        make_user("country-admin", (essos, Role.ADMIN)),
        make_user("mixed", (essos, Role.ADMIN), (westeros, Role.OFFICER)),
        make_user("unassigned", is_staff=True),
    )
    for user in callers:
        api_client.force_authenticate(user=user)
        response = api_client.get(HQ_URL)
        assert response.status_code == 403
        assert response.data == {
            "error": {
                "code": "permission_denied",
                "message": "You do not have permission to perform this action.",
            }
        }

    api_client.force_authenticate(user=None)
    response = api_client.get(HQ_URL)
    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


def test_country_dashboard_returns_scoped_figures(api_client, countries, make_user):
    westeros, essos, _ = countries
    north = District.objects.create(country=westeros, name="North")
    education = Program.objects.create(country=westeros, name="Education")
    central = District.objects.get(country=westeros, name="Central")
    food = Program.objects.get(country=westeros, name="Food Assistance")
    api_client.force_authenticate(user=make_user("officer", (westeros, Role.OFFICER)))

    with mock.patch("django.utils.timezone.now", return_value=NOW):
        response = api_client.get(country_url(westeros.pk))

    assert response.status_code == 200
    assert response.data == {
        "country": {
            "id": westeros.pk,
            "code": "WES",
            "name": "Westeros",
            "timezone": "UTC",
        },
        "my_role": "country_officer",
        "totals": {
            "registrations": 5,
            "active_beneficiaries": 4,
            "pending_reviews": 1,
            "rejected": 1,
        },
        "recent_registrations": {
            "days": 30,
            "start": "2026-01-31",
            "end": "2026-03-01",
            "count": 1,
        },
        "by_program": [
            {
                "id": education.pk,
                "name": "Education",
                "registrations": 0,
                "active_beneficiaries": 0,
                "pending_reviews": 0,
            },
            {
                "id": food.pk,
                "name": "Food Assistance",
                "registrations": 5,
                "active_beneficiaries": 4,
                "pending_reviews": 1,
            },
        ],
        "by_district": [
            {
                "id": central.pk,
                "name": "Central",
                "registrations": 5,
                "active_beneficiaries": 4,
                "pending_reviews": 1,
            },
            {
                "id": north.pk,
                "name": "North",
                "registrations": 0,
                "active_beneficiaries": 0,
                "pending_reviews": 0,
            },
        ],
        "generated_at": "2026-03-01T09:15:02Z",
    }


def test_country_dashboard_reports_the_role_held_in_each_country(
    api_client, countries, make_user
):
    westeros, essos, _ = countries
    mixed = make_user("mixed", (essos, Role.ADMIN), (westeros, Role.OFFICER))
    hq_officer = make_user("hq-officer", (westeros, Role.OFFICER), hq=True)
    expected = {
        (mixed, essos): "country_admin",
        (mixed, westeros): "country_officer",
        (hq_officer, westeros): "lep_admin",
        (hq_officer, essos): "lep_admin",
    }
    for (user, country), role in expected.items():
        api_client.force_authenticate(user=user)
        response = api_client.get(country_url(country.pk))
        assert response.status_code == 200
        assert response.data["my_role"] == role

    api_client.force_authenticate(user=hq_officer)
    essos_data = api_client.get(country_url(essos.pk)).data
    assert essos_data["country"]["timezone"] == "Africa/Nairobi"
    assert essos_data["totals"] == dict.fromkeys(
        ("registrations", "active_beneficiaries", "pending_reviews", "rejected"), 0
    )
    assert essos_data["by_program"] == essos_data["by_district"] == []


def test_country_dashboard_hides_unavailable_countries(
    api_client, countries, make_user
):
    westeros, essos, disabled = countries
    officer = make_user("officer", (westeros, Role.OFFICER), (disabled, Role.ADMIN))
    hq = make_user("headquarters", hq=True)
    denials = [(officer, essos.pk), (officer, disabled.pk), (officer, 100_000)]
    denials += [(hq, disabled.pk), (hq, 100_000)]
    for user, country_id in denials:
        api_client.force_authenticate(user=user)
        response = api_client.get(country_url(country_id))
        assert response.status_code == 404
        assert response.data == {
            "error": {"code": "not_found", "message": "Not found."}
        }

    api_client.force_authenticate(user=None)
    assert api_client.get(country_url(westeros.pk)).status_code == 401


def test_dashboards_reject_unknown_query_parameters(api_client, countries, make_user):
    westeros, _, _ = countries
    api_client.force_authenticate(user=make_user("headquarters", hq=True))
    for url in (HQ_URL, country_url(westeros.pk)):
        response = api_client.get(url, {"country": westeros.pk})
        assert response.status_code == 400
        assert response.data["error"]["code"] == "validation_error"
        assert response.data["error"]["details"] == {
            "country": ["Unknown query parameter."]
        }


def test_rejected_records_never_count_as_registrations(
    api_client, make_country, make_user, add_records
):
    ulthos = make_country("ULT", "Ulthos")
    add_records(ulthos, [(Status.REJECTED, date(2026, 1, 1))] * 3)
    api_client.force_authenticate(user=make_user("headquarters", hq=True))

    assert api_client.get(HQ_URL).data["totals"] == {
        "registrations": 0,
        "active_beneficiaries": 0,
        "pending_reviews": 0,
    }
    assert api_client.get(country_url(ulthos.pk)).data["totals"]["rejected"] == 3
