from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import CountryMembership, User
from countries.apps import HQ_GROUP
from records.models import AuditEvent, BeneficiaryRecord
from records.services import review_record

Role = CountryMembership.Role
Status = BeneficiaryRecord.Status
pytestmark = pytest.mark.django_db
PASSWORD = "example-password"


@pytest.fixture
def pending(record_fields):
    country = record_fields["country"]
    country.config.requires_approval = True
    country.config.save()
    return BeneficiaryRecord.objects.create(
        **(record_fields | {"status": Status.PENDING})
    )


@pytest.fixture
def member(pending):
    def create(username, role, country=None, *, hq=False):
        user = User.objects.create_user(username, password=PASSWORD)
        CountryMembership.objects.create(
            user=user, country=country or pending.country, role=role
        )
        if hq:
            user.groups.add(Group.objects.get(name=HQ_GROUP))
        return user

    return create


@pytest.fixture
def admin(member):
    return member("records-admin", Role.ADMIN)


def bearer(api_client, user):
    response = api_client.post(
        reverse("api_v1:token-obtain"),
        {"username": user.username, "password": PASSWORD},
        format="json",
    )
    return {"HTTP_AUTHORIZATION": f"Bearer {response.data['access']}"}


def review(api_client, record_id, decision, user=None, body=None):
    headers = bearer(api_client, user) if user is not None else {}
    return api_client.post(
        reverse(f"api_v1:record-{decision}", args=[record_id]),
        body if body is not None else {},
        format="json",
        **headers,
    )


@pytest.mark.parametrize(
    "decision, status, action",
    [
        ("approve", Status.ACTIVE, "record.approved"),
        ("reject", Status.REJECTED, "record.rejected"),
    ],
)
def test_administrator_reviews_with_a_bearer_token(
    api_client, pending, admin, decision, status, action
):
    response = review(
        api_client, pending.pk, decision, admin, {"note": "Documents checked."}
    )

    assert response.status_code == 200
    stored = BeneficiaryRecord.objects.get(pk=pending.pk)
    assert response.data["status"] == status
    assert response.data["reviewed_by"] == {"id": admin.pk, "username": admin.username}
    assert response.data["reviewed_at"] == stored.reviewed_at.isoformat().replace(
        "+00:00", "Z"
    )
    detail = api_client.get(
        reverse("api_v1:record-detail", args=[pending.pk]), **bearer(api_client, admin)
    )
    assert detail.data == response.data
    event = AuditEvent.objects.get()
    assert (event.actor, event.action, event.object_id) == (admin, action, pending.pk)
    assert event.metadata["note"] == "Documents checked."


def test_a_revocation_after_the_review_commits_does_not_fail_the_response(
    api_client, pending, admin
):
    headers = bearer(api_client, admin)

    def review_then_revoke(**kwargs):
        record = review_record(**kwargs)
        admin.memberships.update(is_active=False)
        return record

    with patch("records.api.review_record", side_effect=review_then_revoke):
        response = api_client.post(
            reverse("api_v1:record-approve", args=[pending.pk]), **headers
        )

    assert response.status_code == 200
    assert response.data["status"] == Status.ACTIVE
    assert response.data["reviewed_by"] == {"id": admin.pk, "username": admin.username}


def test_an_empty_body_reviews_without_a_note(api_client, pending, admin):
    response = api_client.post(
        reverse("api_v1:record-approve", args=[pending.pk]),
        **bearer(api_client, admin),
    )
    assert response.status_code == 200
    assert AuditEvent.objects.get().metadata["note"] == ""


def test_final_records_return_409(api_client, pending, admin):
    assert review(api_client, pending.pk, "approve", admin).status_code == 200

    for decision in ("approve", "reject"):
        response = review(api_client, pending.pk, decision, admin)
        assert response.status_code == 409
        assert response.data == {
            "error": {
                "code": "conflict",
                "message": "This action is not allowed in the target's current state.",
            }
        }
    assert BeneficiaryRecord.objects.get(pk=pending.pk).status == Status.ACTIVE
    assert AuditEvent.objects.count() == 1


def test_visible_callers_without_local_administration_receive_403(
    api_client, pending, member
):
    officer = member("records-officer", Role.OFFICER)
    hq = member("records-hq", Role.ADMIN, hq=True)

    for user in (officer, hq):
        for decision in ("approve", "reject"):
            response = review(api_client, pending.pk, decision, user)
            assert response.status_code == 403
            assert response.data["error"]["code"] == "permission_denied"
    assert BeneficiaryRecord.objects.get(pk=pending.pk).status == Status.PENDING
    assert not AuditEvent.objects.exists()


def test_unavailable_records_receive_the_same_404(
    api_client, pending, member, make_country
):
    foreign_admin = member("foreign-admin", Role.ADMIN, make_country("ESS", "Essos"))
    admin = member("local-admin", Role.ADMIN)

    responses = [
        review(api_client, pending.pk, "approve", foreign_admin),
        review(api_client, pending.pk + 1000, "approve", admin),
    ]
    for response in responses:
        assert response.status_code == 404
        assert response.data == {
            "error": {"code": "not_found", "message": "Not found."}
        }
    assert not AuditEvent.objects.exists()


def test_invalid_review_bodies_receive_400_without_changes(api_client, pending, admin):
    too_long = review(api_client, pending.pk, "approve", admin, {"note": "x" * 501})
    not_text = review(api_client, pending.pk, "approve", admin, {"note": 5})
    not_object = review(api_client, pending.pk, "approve", admin, ["note"])

    assert too_long.status_code == not_text.status_code == not_object.status_code == 400
    assert too_long.data["error"]["details"] == {
        "note": ["Enter at most 500 characters."]
    }
    assert not_text.data["error"]["details"] == {"note": ["Enter the note as text."]}
    assert not_object.data["error"]["details"] == {
        "non_field_errors": ["Send a JSON object."]
    }
    assert BeneficiaryRecord.objects.get(pk=pending.pk).status == Status.PENDING
    assert not AuditEvent.objects.exists()


def test_unknown_review_fields_are_rejected_instead_of_ignored(
    api_client, pending, admin
):
    response = review(
        api_client,
        pending.pk,
        "reject",
        admin,
        {"notes": "Duplicate household.", "status": "active"},
    )

    assert response.status_code == 400
    assert response.data["error"]["details"] == {
        "notes": ["Unknown field."],
        "status": ["Unknown field."],
    }
    assert BeneficiaryRecord.objects.get(pk=pending.pk).status == Status.PENDING
    assert not AuditEvent.objects.exists()


def test_review_requires_authentication_and_post(api_client, pending, admin):
    anonymous = review(api_client, pending.pk, "approve")
    assert anonymous.status_code == 401
    assert anonymous.data["error"]["code"] == "not_authenticated"

    read = api_client.get(
        reverse("api_v1:record-approve", args=[pending.pk]),
        **bearer(api_client, admin),
    )
    assert read.status_code == 405
    assert not AuditEvent.objects.exists()


def test_session_reviews_require_csrf(api_client, pending, admin):
    login_url = reverse("login")
    api_client.get(login_url)
    signed_in = api_client.post(
        login_url,
        {"username": admin.username, "password": PASSWORD},
        HTTP_X_CSRFTOKEN=api_client.cookies["csrftoken"].value,
    )
    assert signed_in.status_code == 302
    url = reverse("api_v1:record-approve", args=[pending.pk])

    refused = api_client.post(url, {}, format="json")
    assert refused.status_code == 403
    assert refused.data["error"]["code"] == "csrf_failed"
    assert not AuditEvent.objects.exists()

    token = api_client.cookies["csrftoken"].value
    accepted = api_client.post(url, {}, format="json", HTTP_X_CSRFTOKEN=token)
    assert accepted.status_code == 200


def test_reviews_share_the_record_write_budget(api_client, pending, admin):
    api_client.force_authenticate(user=admin)
    url = reverse("api_v1:record-reject", args=[pending.pk + 1000])
    for _ in range(30):
        assert api_client.post(url, {}, format="json").status_code == 404
    throttled = api_client.post(url, {}, format="json")
    assert throttled.status_code == 429
    assert int(throttled["Retry-After"]) > 0


def statements(queries):
    """SQL run by the request, without the test transaction's savepoints."""
    return [
        query["sql"]
        for query in queries.captured_queries
        if not query["sql"].startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))
    ]


def test_review_runs_a_fixed_number_of_queries(api_client, pending, admin):
    api_client.force_authenticate(user=User.objects.get(pk=admin.pk))

    with CaptureQueriesContext(connection) as queries:
        response = api_client.post(
            reverse("api_v1:record-approve", args=[pending.pk]), {}, format="json"
        )

    assert response.status_code == 200
    # Lock the reviewer and load their permissions afresh (3), find the record's
    # country, lock the country and then the record (3), check administration,
    # read the configuration (2), update and audit (2), read the response (1).
    assert len(statements(queries)) == 11, statements(queries)
