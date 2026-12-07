"""The seven required API operations, run with real tokens for each business role."""

from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from records.models import AuditEvent, BeneficiaryRecord, District, Program

pytestmark = pytest.mark.django_db

ESSOS_MEMBERS = ["essos_admin", "essos_officer", "mixed_role", "regional_officer"]
ALL_MEMBERS = [
    "demo_user",
    "essos_admin",
    "essos_officer",
    "lep_admin",
    "mixed_role",
    "regional_officer",
    "ulthos_admin",
    "ulthos_officer",
    "westeros_admin",
    "westeros_officer",
]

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


COUNTRY_NAMES = {"ESS": "Essos", "ULT": "Ulthos", "WES": "Westeros"}


def directory_cell(expected):
    status, members = expected["directory"]
    return f"{status}: {len(members)} people" if members else str(status)


# How docs/API.md states each expected outcome, one table row per operation.
DOC_ROWS = (
    (
        "`GET /api/v1/countries/`",
        lambda e: "200: " + ", ".join(COUNTRY_NAMES[code] for code in e["countries"]),
    ),
    ("`GET /api/v1/countries/{id}/` for Westeros", lambda e: str(e["westeros_detail"])),
    ("`GET /api/v1/records/`", lambda e: f"200: {e['records']} records"),
    (
        "`POST /api/v1/records/`",
        lambda e: f"{e['register'][1]} in {COUNTRY_NAMES[e['register'][0]]}",
    ),
    ("`GET /api/v1/dashboard/`", lambda e: str(e["hq_dashboard"])),
    (
        "`GET /api/v1/countries/{id}/dashboard/` for Essos / Westeros",
        lambda e: " / ".join(str(e["country_dashboards"][c]) for c in ("ESS", "WES")),
    ),
    ("`GET /api/v1/users/`", directory_cell),
)


def documented_rows():
    return [
        f"| {operation} | "
        + " | ".join(cell(expected) for expected in ROLES.values())
        + " |"
        for operation, cell in DOC_ROWS
    ]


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
    seeded_demo, bearer, api_client, subtests
):
    tokens = {username: bearer(username) for username in ROLES}
    westeros = seeded_demo["WES"]

    def check(username, operation):
        # Each role and operation reports on its own, so one failure does not
        # hide the rest of the table.
        return subtests.test(role=username, operation=operation)

    for username, expected in ROLES.items():
        token = tokens[username]

        with check(username, "list countries"):
            response = api_client.get(reverse("api_v1:country-list"), **token)
            assert response.status_code == 200
            codes = [row["code"] for row in response.data["results"]]
            assert codes == expected["countries"]

        with check(username, "country detail"):
            response = api_client.get(
                reverse("api_v1:country-detail", args=[westeros.pk]), **token
            )
            assert response.status_code == expected["westeros_detail"]

        with check(username, "list records"):
            response = api_client.get(reverse("api_v1:record-list"), **token)
            assert response.status_code == 200
            assert response.data["count"] == expected["records"]

        with check(username, "HQ dashboard"):
            response = api_client.get(reverse("api_v1:dashboard"), **token)
            assert response.status_code == expected["hq_dashboard"]

        for code, status in expected["country_dashboards"].items():
            with check(username, f"{code} dashboard"):
                response = api_client.get(
                    reverse("api_v1:country-dashboard", args=[seeded_demo[code].pk]),
                    **token,
                )
                assert response.status_code == status

        with check(username, "user directory"):
            status, members = expected["directory"]
            response = api_client.get(reverse("api_v1:user-directory"), **token)
            assert response.status_code == status
            if members is not None:
                results = response.data["results"]
                assert [row["username"] for row in results] == members
                assert {
                    membership["country"]["code"]
                    for row in results
                    for membership in row["memberships"]
                } <= set(expected["countries"])

    # Writes run after the reads, so every read above sees the seeded data.
    for username, expected in ROLES.items():
        with check(username, "register a record"):
            code, status = expected["register"]
            before = (BeneficiaryRecord.objects.count(), AuditEvent.objects.count())
            response = api_client.post(
                reverse("api_v1:record-list"),
                registration(seeded_demo[code], f"{code}-ACC-{username[:5].upper()}"),
                format="json",
                **tokens[username],
            )
            assert response.status_code == status
            after = (BeneficiaryRecord.objects.count(), AuditEvent.objects.count())
            if status == 201:
                assert after == (before[0] + 1, before[1] + 1)
                assert response.data["country"]["code"] == code
            else:
                assert response.data["error"]["code"] == "permission_denied"
                assert after == before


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


def test_api_reference_states_the_tested_outcome_for_each_role():
    text = (settings.BASE_DIR / "docs/API.md").read_text()
    header = "| Operation | " + " | ".join(f"`{name}`" for name in ROLES) + " |"
    assert header in text
    for row in documented_rows():
        assert row in text, row
