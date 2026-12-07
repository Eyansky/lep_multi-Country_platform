from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from countries.models import Country
from records.models import AuditEvent, BeneficiaryRecord, District, Program

Role = CountryMembership.Role
Status = BeneficiaryRecord.Status
pytestmark = pytest.mark.django_db


@pytest.fixture
def payload(local_refs):
    country, district, program = local_refs
    return {
        "country": country.pk,
        "district": district.pk,
        "program": program.pk,
        "beneficiary_reference": "WES-001",
        "registration_date": "2026-01-01",
    }


@pytest.fixture
def officer(local_refs):
    country, _, _ = local_refs
    user = User.objects.create_user("api-officer", password="example-password")
    CountryMembership.objects.create(user=user, country=country, role=Role.OFFICER)
    return user


def sign_in_with_bearer(client, user):
    response = client.post(
        reverse("api_v1:token-obtain"),
        {"username": user.username, "password": "example-password"},
        format="json",
    )
    assert response.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")


def test_real_bearer_registration_and_hq_readback(
    api_client, officer, local_refs, payload, make_country
):
    country, district, program = local_refs
    foreign = make_country("ESS", "Essos", requires_approval=True)
    hq = User.objects.create_user("headquarters", password="example-password")
    hq.groups.add(Group.objects.get(name=HQ_GROUP))
    CountryMembership.objects.create(user=hq, country=country, role=Role.ADMIN)
    url = reverse("api_v1:record-list")

    sign_in_with_bearer(api_client, officer)
    response = api_client.post(
        url,
        {
            **payload,
            "status": Status.REJECTED,
            "created_by": hq.pk,
            "created_by_id": hq.pk,
            "reviewed_by": hq.pk,
            "reviewed_at": "2026-01-01T00:00:00Z",
            "verification_reference": "  private-value  ",
        },
        format="json",
    )
    assert response.status_code == 201
    record = BeneficiaryRecord.objects.get()
    assert response.data == {
        "id": record.pk,
        "beneficiary_reference": "WES-001",
        "status": Status.ACTIVE,
        "country": {"id": country.pk, "code": "WES", "name": "Westeros"},
        "district": {"id": district.pk, "name": district.name},
        "program": {"id": program.pk, "name": program.name},
        "registration_date": "2026-01-01",
        "has_verification_reference": True,
        "reviewed_by": None,
        "reviewed_at": None,
        "created_at": record.created_at.isoformat().replace("+00:00", "Z"),
    }
    assert record.created_by == officer
    assert record.reviewed_by is record.reviewed_at is None
    assert record.verification_reference == "private-value"
    event = AuditEvent.objects.get()
    assert (event.actor, event.country, event.action, event.object_id) == (
        officer,
        country,
        "record.created",
        record.pk,
    )
    assert event.metadata == {"status": Status.ACTIVE}

    for country_id in (foreign.pk, 100_000):
        # Other fields are deliberately malformed to verify country scope is checked first.
        denied = api_client.post(
            url, {"country": country_id, "district": "bad"}, format="json"
        )
        assert denied.status_code == 403
        assert denied.data["error"]["code"] == "permission_denied"
    officer.memberships.update(is_active=False)
    assert api_client.get(url).data["count"] == 0
    assert api_client.post(url, payload, format="json").status_code == 403

    sign_in_with_bearer(api_client, hq)
    assert api_client.get(url).data["results"] == [response.data]
    detail = api_client.get(reverse("api_v1:record-detail", args=[record.pk]))
    assert detail.data == response.data
    assert b"private-value" not in detail.content
    assert api_client.post(url, payload, format="json").status_code == 403
    assert BeneficiaryRecord.objects.count() == AuditEvent.objects.count() == 1


@pytest.mark.parametrize(
    ("approval", "verification", "role", "submitted", "expected"),
    [
        (True, False, Role.ADMIN, {}, Status.PENDING),
        (
            False,
            True,
            Role.OFFICER,
            {"verification_reference": "ID-1234"},
            Status.ACTIVE,
        ),
        (False, True, Role.OFFICER, {"verification_reference": " "}, None),
        (False, True, Role.ADMIN, {"verification_reference": None}, None),
    ],
)
def test_record_api_uses_country_workflow(
    api_client,
    officer,
    local_refs,
    payload,
    approval,
    verification,
    role,
    submitted,
    expected,
):
    country, _, _ = local_refs
    country.config.requires_approval = approval
    country.config.requires_verification_reference = verification
    country.config.save()
    officer.memberships.update(role=role)
    api_client.force_authenticate(user=officer)

    response = api_client.post(
        reverse("api_v1:record-list"), {**payload, **submitted}, format="json"
    )

    if expected is None:
        assert response.status_code == 400
        assert set(response.data["error"]["details"]) == {"verification_reference"}
        assert not BeneficiaryRecord.objects.exists()
        assert not AuditEvent.objects.exists()
    else:
        assert response.status_code == 201
        assert response.data["status"] == expected
        assert response.data["has_verification_reference"] == verification
        assert "verification_reference" not in response.data
        assert BeneficiaryRecord.objects.get().status == expected
        assert AuditEvent.objects.get().metadata == {"status": expected}


def test_record_api_returns_neutral_validation_errors(
    api_client, officer, local_refs, payload, make_country
):
    country, _, inactive_program = local_refs
    inactive_program.is_active = False
    inactive_program.save(update_fields=["is_active"])
    foreign_country = make_country("ESS", "Essos")
    foreign_district = District.objects.create(
        country=foreign_country, name="Foreign district"
    )
    foreign_program = Program.objects.create(
        country=foreign_country, name="Foreign program"
    )
    local_program = Program.objects.create(country=country, name="Other program")
    payload["program"] = local_program.pk
    api_client.force_authenticate(user=officer)
    url = reverse("api_v1:record-list")

    for field, values in (
        ("district", (None, foreign_district.pk, 100_000)),
        ("program", (None, foreign_program.pk, inactive_program.pk, 100_000)),
    ):
        messages = []
        for value in values:
            body = {**payload, field: value}
            if value is None:
                del body[field]
            response = api_client.post(url, body, format="json")
            assert response.status_code == 400
            assert response.data["error"]["code"] == "validation_error"
            assert set(response.data["error"]["details"]) == {field}
            messages.append(response.json()["error"]["details"][field])
        assert all(message == messages[0] for message in messages)

    for field, value in (
        ("beneficiary_reference", "invalid reference"),
        ("registration_date", "9999-01-01"),
        ("verification_reference", 1234),
    ):
        response = api_client.post(url, {**payload, field: value}, format="json")
        assert response.status_code == 400
        assert set(response.data["error"]["details"]) == {field}
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()

    assert api_client.post(url, payload, format="json").status_code == 201
    duplicate = api_client.post(url, payload, format="json")
    assert duplicate.status_code == 400
    assert set(duplicate.data["error"]["details"]) == {"beneficiary_reference"}
    assert BeneficiaryRecord.objects.count() == AuditEvent.objects.count() == 1


@pytest.mark.parametrize("zone", ["Pacific/Honolulu", "Pacific/Auckland"])
def test_registration_date_limit_moves_at_the_countrys_local_midnight(
    api_client, officer, local_refs, payload, zone
):
    country = local_refs[0]
    country.timezone = zone
    country.save(update_fields=("timezone",))
    midnight = datetime(2026, 4, 3, tzinfo=ZoneInfo(zone))
    payload["registration_date"] = "2026-04-03"
    api_client.force_authenticate(user=officer)
    url = reverse("api_v1:record-list")

    with time_machine.travel(midnight - timedelta(seconds=1), tick=False):
        early = api_client.post(url, payload, format="json")
    with time_machine.travel(midnight, tick=False):
        on_time = api_client.post(url, payload, format="json")

    assert early.status_code == 400
    assert set(early.data["error"]["details"]) == {"registration_date"}
    assert on_time.status_code == 201
    assert on_time.data["registration_date"] == "2026-04-03"
    assert BeneficiaryRecord.objects.count() == AuditEvent.objects.count() == 1


def test_record_api_uses_browser_session_and_csrf(api_client, officer, payload):
    url = reverse("api_v1:record-list")
    anonymous = api_client.get(url)
    assert anonymous.status_code == 401
    assert anonymous.data["error"]["code"] == "not_authenticated"
    assert api_client.post(url, payload, format="json").status_code == 401
    assert api_client.get(reverse("api_v1:record-detail", args=[1])).status_code == 401

    login_url = reverse("login")
    assert api_client.get(login_url).status_code == 200
    session = api_client.post(
        login_url,
        {"username": officer.username, "password": "example-password"},
        HTTP_X_CSRFTOKEN=api_client.cookies["csrftoken"].value,
    )
    assert session.status_code == 302
    assert api_client.get(url).status_code == 200
    denied = api_client.post(url, payload, format="json")
    assert denied.status_code == 403
    assert denied.data["error"]["code"] == "csrf_failed"
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()
    created = api_client.post(
        url,
        payload,
        format="json",
        HTTP_X_CSRFTOKEN=api_client.cookies["csrftoken"].value,
    )
    assert created.status_code == 201
    assert BeneficiaryRecord.objects.get().created_by == officer


def test_record_api_filters_after_scoping_and_orders_ties(
    api_client, officer, record_fields, make_country
):
    country = record_fields["country"]
    district = record_fields["district"]
    program = record_fields["program"]
    first = BeneficiaryRecord.objects.create(
        **{**record_fields, "beneficiary_reference": "WES-001"}
    )
    second = BeneficiaryRecord.objects.create(
        **{**record_fields, "beneficiary_reference": "WES-002"}
    )
    other_district = District.objects.create(country=country, name="East")
    other_program = Program.objects.create(
        country=country, name="Health", is_active=False
    )
    third = BeneficiaryRecord.objects.create(
        **{
            **record_fields,
            "beneficiary_reference": "ARC-001",
            "registration_date": date(2025, 4, 2),
            "status": Status.PENDING,
            "district": other_district,
            "program": other_program,
        }
    )
    foreign_country = make_country("ESS", "Essos")
    foreign = BeneficiaryRecord.objects.create(
        **{
            **record_fields,
            "country": foreign_country,
            "district": District.objects.create(
                country=foreign_country, name="Meereen"
            ),
            "program": Program.objects.create(country=foreign_country, name="Food"),
            "beneficiary_reference": "WES-001",
        }
    )
    api_client.force_authenticate(user=officer)
    url = reverse("api_v1:record-list")
    page = api_client.get(url, {"page_size": 1})
    assert page.data["count"] == 3
    assert page.data["results"][0]["id"] == third.pk
    next_page = api_client.get(page.data["next"])
    assert next_page.data["previous"] == f"http://testserver{url}?page_size=1"
    assert next_page.data["results"][0]["id"] == second.pk
    assert api_client.get(next_page.data["next"]).data["results"][0]["id"] == first.pk

    for params, ids in (
        ({"country": foreign_country.pk}, []),
        ({"district": foreign.district_id}, []),
        ({"program": foreign.program_id}, []),
        ({"status": Status.PENDING}, [third.pk]),
        ({"district": district.pk}, [second.pk, first.pk]),
        ({"program": program.pk}, [second.pk, first.pk]),
        ({"search": "wes-", "ordering": "registration_date"}, [first.pk, second.pk]),
        ({"search": "ES-"}, []),
        ({"ordering": "created_at"}, [first.pk, second.pk, third.pk]),
        ({"ordering": "-created_at"}, [third.pk, second.pk, first.pk]),
        ({"registered_after": "2025-04-02"}, [third.pk]),
        ({"registered_before": "2025-04-01"}, [second.pk, first.pk]),
        (
            {
                "country": country.pk,
                "status": Status.ACTIVE,
                "district": district.pk,
                "program": program.pk,
                "registered_after": "2025-04-01",
                "registered_before": "2025-04-01",
                "search": "wes-001",
                "ordering": "registration_date",
            },
            [first.pk],
        ),
    ):
        response = api_client.get(url, params)
        assert response.status_code == 200
        assert response.data["count"] == len(ids)
        assert [row["id"] for row in response.data["results"]] == ids

    for record_id in (foreign.pk, 100_000):
        denied = api_client.get(reverse("api_v1:record-detail", args=[record_id]))
        assert denied.status_code == 404
        assert denied.data == {"error": {"code": "not_found", "message": "Not found."}}
    assert (
        api_client.get(reverse("api_v1:record-detail", args=[first.pk])).status_code
        == 200
    )


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"country": "nope"}, "country"),
        ({"district": 0}, "district"),
        ({"program": "none"}, "program"),
        ({"status": "inactive"}, "status"),
        ({"registered_after": "2025-02-30"}, "registered_after"),
        (
            {"registered_after": "2025-03-01", "registered_before": "2025-01-01"},
            "registered_before",
        ),
        ({"ordering": "verification_reference"}, "ordering"),
    ],
)
def test_record_api_rejects_invalid_filters(api_client, officer, params, field):
    api_client.force_authenticate(user=officer)
    response = api_client.get(reverse("api_v1:record-list"), params)
    assert response.status_code == 400
    assert set(response.data["error"]["details"]) == {field}


def test_record_api_rejects_unknown_query_parameters(api_client, officer):
    api_client.force_authenticate(user=officer)
    url = reverse("api_v1:record-list")

    response = api_client.get(url, {"statuss": "pending", "Search": "WES"})
    assert response.status_code == 400
    assert response.data["error"]["details"] == {
        "Search": ["Unknown query parameter."],
        "statuss": ["Unknown query parameter."],
    }
    known = {
        "country": 1,
        "status": "active",
        "district": 1,
        "program": 1,
        "registered_after": "2026-01-01",
        "registered_before": "2026-01-02",
        "search": "WES",
        "ordering": "created_at",
        "page": 1,
        "page_size": 5,
    }
    assert api_client.get(url, known).status_code == 200


def test_record_api_rejects_repeated_query_parameters(api_client, officer):
    api_client.force_authenticate(user=officer)
    url = reverse("api_v1:record-list")

    response = api_client.get(f"{url}?status=active&status=pending&page_size=5")
    assert response.status_code == 400
    assert response.data["error"]["details"] == {
        "status": ["Send this parameter once."]
    }


def test_record_api_caps_pagination_and_does_not_expose_staff_data(
    api_client, officer, record_fields
):
    BeneficiaryRecord.objects.bulk_create(
        [
            BeneficiaryRecord(
                **{**record_fields, "beneficiary_reference": f"WES-{index:03}"}
            )
            for index in range(102)
        ]
    )
    url = reverse("api_v1:record-list")
    api_client.force_authenticate(user=officer)
    default = api_client.get(url)
    assert default.data["count"] == 102
    assert len(default.data["results"]) == 25
    capped = api_client.get(url, {"page_size": 500})
    assert capped.data["count"] == 102
    assert len(capped.data["results"]) == 100
    assert len(api_client.get(capped.data["next"]).data["results"]) == 2
    assert api_client.get(url, {"page": 500}).status_code == 404
    assert api_client.get(url, {"page": "last"}).status_code == 404

    unassigned = User.objects.create_user("unassigned-staff", is_staff=True)
    api_client.force_authenticate(user=unassigned)
    assert api_client.get(url).data == {
        "count": 0,
        "next": None,
        "previous": None,
        "results": [],
    }


def test_record_write_budget_applies_in_addition_to_the_user_budget(
    api_client, officer
):
    api_client.force_authenticate(user=officer)
    url = reverse("api_v1:record-list")
    for _ in range(30):
        assert api_client.post(url, {}, format="json").status_code == 400
    write_denied = api_client.post(url, {}, format="json")
    assert write_denied.status_code == 429
    assert int(write_denied["Retry-After"]) > 0
    for _ in range(89):
        assert api_client.get(url).status_code == 200
    read_denied = api_client.get(url)
    assert read_denied.status_code == 429
    assert read_denied.data["error"]["code"] == "throttled"
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


def captured_sql(client, url):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert response.status_code == 200
    return response, [query["sql"] for query in queries.captured_queries]


def test_record_list_and_detail_fetch_references_with_the_record_query(
    api_client, officer, record_fields
):
    api_client.force_authenticate(user=officer)
    list_url = reverse("api_v1:record-list")
    first = BeneficiaryRecord.objects.create(**record_fields)
    # Warm the user's permission cache so only per-request queries are compared.
    api_client.get(list_url)
    _, one_record = captured_sql(api_client, list_url)

    country = record_fields["country"]
    for number in range(2, 6):
        BeneficiaryRecord.objects.create(
            **{
                **record_fields,
                "beneficiary_reference": f"LEP-{number:03d}",
                "district": District.objects.create(
                    country=country, name=f"District {number}"
                ),
                "program": Program.objects.create(
                    country=country, name=f"Program {number}"
                ),
            }
        )
    response, five_records = captured_sql(api_client, list_url)
    _, detail = captured_sql(
        api_client, reverse("api_v1:record-detail", args=[first.pk])
    )

    assert response.data["count"] == 5
    assert len(five_records) == len(one_record)
    reference_tables = {
        f'"{model._meta.db_table}"' for model in (Country, District, Program)
    }
    for sql in (*five_records, *detail):
        # Nested references must be joined, never loaded by a query of their own.
        primary_table = sql.split(" FROM ", 1)[1].split(" ", 1)[0]
        assert primary_table not in reference_tables, sql
