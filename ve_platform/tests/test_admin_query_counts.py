"""Business admin pages run a fixed number of queries whatever the data size."""

from datetime import date

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import CountryMembership, User
from records.models import BeneficiaryRecord, District, Program

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role

PAGES = (
    ("records", "admin:records_beneficiaryrecord_changelist", None),
    ("record", "admin:records_beneficiaryrecord_change", BeneficiaryRecord),
    ("memberships", "admin:accounts_countrymembership_changelist", None),
    ("membership", "admin:accounts_countrymembership_change", CountryMembership),
    ("countries", "admin:countries_assignedcountry_changelist", None),
)

# PostgreSQL budgets for the three changelists, in addition to the growth check.
CHANGELIST_QUERY_LIMITS = {
    "lep_admin": {"records": 11, "memberships": 9, "countries": 8},
    "essos_admin": {"records": 21, "memberships": 19, "countries": 11},
}


def page_queries(client, essos):
    counts = {}
    for name, route, model in PAGES:
        args = [] if model is None else [model.objects.filter(country=essos).first().pk]
        url = reverse(route, args=args)
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url)
        assert response.status_code == 200, name
        counts[name] = len(queries)
    return counts


def add_essos_rows(essos, count):
    creator = User.objects.get(username="essos_officer")
    for number in range(count):
        BeneficiaryRecord.objects.create(
            country=essos,
            # New reference data too, so each row has its own related objects.
            district=District.objects.create(country=essos, name=f"Extra {number}"),
            program=Program.objects.create(country=essos, name=f"Extra {number}"),
            beneficiary_reference=f"ESS-EXTRA-{number}",
            registration_date=date(2026, 1, 1),
            status=BeneficiaryRecord.Status.ACTIVE,
            created_by=creator,
        )
        CountryMembership.objects.create(
            user=User.objects.create_user(f"extra-{number}", is_staff=True),
            country=essos,
            role=Role.OFFICER,
        )


@pytest.mark.parametrize("username", ["lep_admin", "essos_admin"])
def test_admin_pages_keep_their_query_count_as_rows_grow(
    seeded_demo, demo_password, username
):
    essos = seeded_demo["ESS"]
    client = Client()
    assert client.login(username=username, password=demo_password)
    before = page_queries(client, essos)

    add_essos_rows(essos, 10)

    after = page_queries(client, essos)
    assert after == before
    if connection.vendor == "postgresql":
        for page, limit in CHANGELIST_QUERY_LIMITS[username].items():
            assert after[page] <= limit, f"{username} {page} exceeded {limit} queries"
