"""The seven required API operations, run with real tokens for each business role."""

from zoneinfo import ZoneInfo

import pytest
from django.urls import reverse
from django.utils import timezone

from records.models import AuditEvent, BeneficiaryRecord, District, Program

pytestmark = pytest.mark.django_db

ESSOS_MEMBERS = ["essos_admin", "essos_officer", "mixed_role", "regional_officer"]
ALL_MEMBERS = sorted(
    [
        "demo_user",
        "lep_admin",
        "mixed_role",
        "regional_officer",
        "essos_admin",
        "essos_officer",
        "ulthos_admin",
        "ulthos_officer",
        "westeros_admin",
        "westeros_officer",
    ]
)

# Expected outcome of each operation for each role, from the documented seed.
ROLES = {
    "lep_admin": {
        "countries": ["ESS", "ULT", "WES"],
        "westeros_detail": 200,
        "records": 300,
        "hq_dashboard": 200,
        "country_dashboards": {"ESS": 200, "WES": 200},
        "directory": (200, ALL_MEMBERS),
        "register": ("ESS", 403),
    },
    "essos_admin": {
        "countries": ["ESS"],
        "westeros_detail": 404,
        "records": 85,
        "hq_dashboard": 403,
        "country_dashboards": {"ESS": 200, "WES": 404},
        "directory": (200, ESSOS_MEMBERS),
        "register": ("ESS", 201),
    },
    "essos_officer": {
        "countries": ["ESS"],
        "westeros_detail": 404,
        "records": 85,
        "hq_dashboard": 403,
        "country_dashboards": {"ESS": 200, "WES": 404},
        "directory": (403, None),
        "register": ("WES", 403),
    },
    "mixed_role": {
        "countries": ["ESS", "WES"],
        "westeros_detail": 200,
        "records": 205,
        "hq_dashboard": 403,
        "country_dashboards": {"ESS": 200, "WES": 200},
        "directory": (200, ESSOS_MEMBERS),
        "register": ("WES", 201),
    },
}


def registration(country, reference):
    return {
        "country": country.pk,
        "district": District.objects.filter(country=country).first().pk,
        "program": Program.objects.filter(country=country, is_active=True).first().pk,
        "beneficiary_reference": reference,
        "registration_date": timezone.localdate(
            timezone=ZoneInfo(country.timezone)
        ).isoformat(),
    }


def test_each_role_gets_the_documented_outcome_of_every_required_operation(
    seeded_demo, bearer, api_client
):
    tokens = {username: bearer(username) for username in ROLES}
    westeros = seeded_demo["WES"]

    for username, expected in ROLES.items():
        token = tokens[username]

        response = api_client.get(reverse("api_v1:country-list"), **token)
        assert response.status_code == 200, username
        codes = [row["code"] for row in response.data["results"]]
        assert codes == expected["countries"], username

        response = api_client.get(
            reverse("api_v1:country-detail", args=[westeros.pk]), **token
        )
        assert response.status_code == expected["westeros_detail"], username

        response = api_client.get(reverse("api_v1:record-list"), **token)
        assert response.status_code == 200, username
        assert response.data["count"] == expected["records"], username

        response = api_client.get(reverse("api_v1:dashboard"), **token)
        assert response.status_code == expected["hq_dashboard"], username

        for code, status in expected["country_dashboards"].items():
            response = api_client.get(
                reverse("api_v1:country-dashboard", args=[seeded_demo[code].pk]),
                **token,
            )
            assert response.status_code == status, (username, code)

        status, members = expected["directory"]
        response = api_client.get(reverse("api_v1:user-directory"), **token)
        assert response.status_code == status, username
        if members is not None:
            results = response.data["results"]
            assert [row["username"] for row in results] == members, username
            visible = set(expected["countries"])
            assert {
                membership["country"]["code"]
                for row in results
                for membership in row["memberships"]
            } <= visible, username

    # Writes run after the reads, so every read above sees the seeded data.
    for username, expected in ROLES.items():
        code, status = expected["register"]
        before = (BeneficiaryRecord.objects.count(), AuditEvent.objects.count())
        response = api_client.post(
            reverse("api_v1:record-list"),
            registration(seeded_demo[code], f"{code}-ACC-{username[:5].upper()}"),
            format="json",
            **tokens[username],
        )
        assert response.status_code == status, username
        after = (BeneficiaryRecord.objects.count(), AuditEvent.objects.count())
        if status == 201:
            assert after == (before[0] + 1, before[1] + 1), username
            assert response.data["country"]["code"] == code
        else:
            assert response.data["error"]["code"] == "permission_denied"
            assert after == before, username


def test_mixed_role_directory_hides_its_own_role_in_the_other_country(
    seeded_demo, bearer, api_client
):
    response = api_client.get(reverse("api_v1:user-directory"), **bearer("mixed_role"))

    rows = {row["username"]: row for row in response.data["results"]}
    assert [
        (membership["country"]["code"], membership["role"])
        for membership in rows["mixed_role"]["memberships"]
    ] == [("ESS", "country_admin")]
    assert [
        membership["country"]["code"]
        for membership in rows["regional_officer"]["memberships"]
    ] == ["ESS"]
