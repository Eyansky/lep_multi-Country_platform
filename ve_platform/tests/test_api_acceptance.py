"""The required API operations and the country operations, run with real tokens
for each business role."""

from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import CountryMembership, User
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
        "review": 403,
        "officer_status": (403, 403),
    },
    "essos_admin": {
        "countries": ["ESS"],
        "westeros_detail": 404,
        "records": 85,
        "hq_dashboard": 403,
        "country_dashboards": {"ESS": 200, "WES": 404},
        "directory": (200, ESSOS_MEMBERS),
        "register": ("ESS", 201),
        "review": 200,
        "officer_status": (200, 200),
    },
    "essos_officer": {
        "countries": ["ESS"],
        "westeros_detail": 404,
        "records": 85,
        "hq_dashboard": 403,
        "country_dashboards": {"ESS": 200, "WES": 404},
        "directory": (403, None),
        "register": ("WES", 403),
        "review": 403,
        "officer_status": (403, 403),
    },
    "mixed_role": {
        "countries": ["ESS", "WES"],
        "westeros_detail": 200,
        "records": 205,
        "hq_dashboard": 403,
        "country_dashboards": {"ESS": 200, "WES": 200},
        "directory": (200, ESSOS_MEMBERS),
        "register": ("WES", 201),
        "review": 200,
        "officer_status": (200, 200),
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
    (
        "`POST /api/v1/records/{id}/approve/` for a pending Essos record",
        lambda e: str(e["review"]),
    ),
    (
        "`POST /api/v1/memberships/{id}/suspend/` then `/reactivate/` "
        "for `regional_officer` in Essos",
        lambda e: " / ".join(str(status) for status in e["officer_status"]),
    ),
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


def paginated_results(api_client, url, token, count, page_size, **filters):
    results = []
    page_count = max(1, (count + page_size - 1) // page_size)
    for page in range(1, page_count + 1):
        response = api_client.get(
            url, {**filters, "page_size": page_size, "page": page}, **token
        )
        assert response.status_code == 200
        assert response.data["count"] == count
        assert (response.data["next"] is not None) == (page < page_count)
        assert (response.data["previous"] is not None) == (page > 1)
        results.extend(response.data["results"])
    return results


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
            url = reverse("api_v1:record-list")
            visible = BeneficiaryRecord.objects.filter(
                country__code__in=expected["countries"]
            ).order_by("-registration_date", "-pk")
            rows = paginated_results(api_client, url, token, expected["records"], 50)
            assert [(row["id"], row["country"]["code"]) for row in rows] == list(
                visible.values_list("pk", "country__code")
            )
            for code in ("ESS", "ULT"):
                ids = list(
                    visible.filter(country__code=code).values_list("pk", flat=True)
                )
                rows = paginated_results(
                    api_client, url, token, len(ids), 50, country=seeded_demo[code].pk
                )
                assert [(row["id"], row["country"]["code"]) for row in rows] == [
                    (record_id, code) for record_id in ids
                ]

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
            url = reverse("api_v1:user-directory")
            if members is None:
                assert api_client.get(url, **token).status_code == status
                continue

            directory_countries = (
                expected["countries"] if username == "lep_admin" else ["ESS"]
            )
            assignments = CountryMembership.objects.filter(
                user__username__in=members, country__code__in=directory_countries
            ).order_by("country__name", "pk")
            user_ids = dict(
                User.objects.filter(username__in=members).values_list("username", "pk")
            )
            membership_ids = {member: [] for member in members}
            for member, pk, code in assignments.values_list(
                "user__username", "pk", "country__code"
            ):
                membership_ids[member].append((pk, code))

            queries = [({}, members)]
            for code in ("ESS", "ULT"):
                matching = [
                    member
                    for member in members
                    if any(
                        country_code == code
                        for _, country_code in membership_ids[member]
                    )
                ]
                queries.append(({"country": seeded_demo[code].pk}, matching))
            for filters, matching in queries:
                results = paginated_results(
                    api_client, url, token, len(matching), 2, **filters
                )
                assert [(row["username"], row["id"]) for row in results] == [
                    (member, user_ids[member]) for member in matching
                ]
                for row in results:
                    assert [
                        (m["id"], m["country"]["code"]) for m in row["memberships"]
                    ] == (membership_ids[row["username"]])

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

    # Each role tries to approve its own pending Essos record.
    pending = BeneficiaryRecord.objects.filter(
        country=seeded_demo["ESS"], status=BeneficiaryRecord.Status.PENDING
    ).order_by("pk")[: len(ROLES)]
    for (username, expected), record in zip(ROLES.items(), pending, strict=True):
        with check(username, "approve a record"):
            audits = AuditEvent.objects.count()
            response = api_client.post(
                reverse("api_v1:record-approve", args=[record.pk]),
                format="json",
                **tokens[username],
            )
            assert response.status_code == expected["review"]
            record.refresh_from_db()
            if expected["review"] == 200:
                assert record.status == BeneficiaryRecord.Status.ACTIVE
                assert response.data["reviewed_by"]["username"] == username
                assert AuditEvent.objects.count() == audits + 1
            else:
                assert record.status == BeneficiaryRecord.Status.PENDING
                assert AuditEvent.objects.count() == audits

    # Each role tries to suspend, then reactivate, the same Essos officer.
    regional = CountryMembership.objects.get(
        user=User.objects.get(username="regional_officer"), country=seeded_demo["ESS"]
    )
    for username, expected in ROLES.items():
        with check(username, "suspend and reactivate an officer"):
            audits = AuditEvent.objects.count()
            statuses = []
            for verb, active_after in (("suspend", False), ("reactivate", True)):
                response = api_client.post(
                    reverse(f"api_v1:membership-{verb}", args=[regional.pk]),
                    **tokens[username],
                )
                statuses.append(response.status_code)
                regional.refresh_from_db()
                assert regional.is_active is (
                    active_after if response.status_code == 200 else True
                )
            assert tuple(statuses) == expected["officer_status"]
            changed = expected["officer_status"] == (200, 200)
            assert AuditEvent.objects.count() == audits + (2 if changed else 0)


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
