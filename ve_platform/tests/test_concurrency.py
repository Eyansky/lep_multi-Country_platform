"""Competing API writes, each on its own PostgreSQL connection.

The requests start together on separate connections. Exactly one succeeds and
writes one audit event. The other receives a clean error and changes nothing.
The tests using run_during_row_lock separately verify behavior after a wait.
"""

from datetime import date

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CountryMembership, MembershipChange
from records.models import AuditEvent, BeneficiaryRecord, District, Program
from records.services import register

Role = CountryMembership.Role
Status = BeneficiaryRecord.Status
PASSWORD = "example-password"
REGISTRATION_DATE = date(2026, 1, 15)
pytestmark = pytest.mark.django_db(transaction=True)


def bearer(user):
    response = APIClient().post(
        reverse("api_v1:token-obtain"),
        {"username": user.username, "password": PASSWORD},
        format="json",
        # Each account signs in from its own address, inside the sign-in budget.
        REMOTE_ADDR=f"192.0.2.{user.pk}",
    )
    assert response.status_code == 200
    return {"HTTP_AUTHORIZATION": f"Bearer {response.data['access']}"}


def post(url, headers, body=None):
    def send():
        return APIClient().post(url, body, format="json", **headers)

    return send


def split(responses, success):
    """Return the successful response and the other one."""
    statuses = sorted(response.status_code for response in responses)
    assert statuses[0] != statuses[1], statuses
    winner = next(r for r in responses if r.status_code == success)
    return winner, next(r for r in responses if r is not winner)


@pytest.fixture
def essos(make_country):
    country = make_country("ESS", "Essos")
    country.config.requires_approval = True
    country.config.save()
    District.objects.create(country=country, name="Meereen")
    Program.objects.create(country=country, name="Food Assistance")
    return country


def test_duplicate_registrations_commit_one_record_and_one_audit(
    essos, make_user, race
):
    officers = [
        make_user(f"officer-{number}", (essos, Role.OFFICER)) for number in (1, 2)
    ]
    body = {
        "country": essos.pk,
        "district": District.objects.get().pk,
        "program": Program.objects.get().pk,
        "beneficiary_reference": "ESS-RACE-1",
        "registration_date": REGISTRATION_DATE.isoformat(),
    }
    url = reverse("api_v1:record-list")

    responses = race(*(post(url, bearer(officer), body) for officer in officers))

    created, refused = split(responses, 201)
    assert refused.status_code == 400
    assert refused.data["error"]["code"] == "validation_error"
    assert set(refused.data["error"]["details"]) == {"beneficiary_reference"}
    record = BeneficiaryRecord.objects.get()
    assert record.pk == created.data["id"]
    audit = AuditEvent.objects.get()
    assert (audit.action, audit.object_id, audit.country_id) == (
        "record.created",
        record.pk,
        essos.pk,
    )
    winning_officer = officers[0] if created is responses[0] else officers[1]
    assert audit.actor_id == record.created_by_id == winning_officer.pk


def test_competing_reviews_record_one_decision_and_one_audit(essos, make_user, race):
    approver = make_user("approver", (essos, Role.ADMIN))
    rejecter = make_user("rejecter", (essos, Role.ADMIN))
    record = register(
        actor=approver,
        country_id=essos.pk,
        district_id=District.objects.get().pk,
        program_id=Program.objects.get().pk,
        beneficiary_reference="ESS-RACE-2",
        registration_date=REGISTRATION_DATE,
    )
    assert record.status == Status.PENDING
    outcomes = {
        approver.pk: (Status.ACTIVE, "record.approved"),
        rejecter.pk: (Status.REJECTED, "record.rejected"),
    }

    approval, rejection = race(
        post(reverse("api_v1:record-approve", args=[record.pk]), bearer(approver)),
        post(reverse("api_v1:record-reject", args=[record.pk]), bearer(rejecter)),
    )

    winner, refused = split([approval, rejection], 200)
    assert refused.status_code == 409
    assert refused.data["error"]["code"] == "conflict"
    reviewer = approver if winner is approval else rejecter
    status, action = outcomes[reviewer.pk]
    record.refresh_from_db()
    assert (record.status, record.reviewed_by) == (status, reviewer)
    assert winner.data["status"] == status
    audit = AuditEvent.objects.exclude(action="record.created").get()
    assert (audit.action, audit.actor_id, audit.object_id, audit.country_id) == (
        action,
        reviewer.pk,
        record.pk,
        essos.pk,
    )


def test_competing_suspensions_change_the_membership_once(essos, make_user, race):
    admins = [make_user(f"admin-{number}", (essos, Role.ADMIN)) for number in (1, 2)]
    membership = make_user("officer", (essos, Role.OFFICER)).memberships.get()
    url = reverse("api_v1:membership-suspend", args=[membership.pk])

    responses = race(*(post(url, bearer(admin)) for admin in admins))

    suspended, refused = split(responses, 200)
    assert refused.status_code == 409
    assert refused.data["error"]["code"] == "conflict"
    assert suspended.data["is_active"] is False
    membership.refresh_from_db()
    assert membership.is_active is False
    audit = AuditEvent.objects.get()
    change = MembershipChange.objects.get()
    assert (change.previous_active, change.is_active) == (True, False)
    winner = admins[0] if suspended is responses[0] else admins[1]
    assert audit.actor_id == change.actor_id == winner.pk
    assert (audit.action, audit.object_id, audit.country_id) == (
        "membership.suspended",
        membership.pk,
        essos.pk,
    )
    assert change.membership_id == membership.pk
