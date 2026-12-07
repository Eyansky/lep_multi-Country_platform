from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.utils import timezone

from accounts.models import CountryMembership, User
from accounts.services import set_membership
from core.exceptions import InvalidTransition
from countries.apps import HQ_GROUP
from records.models import AuditEvent, BeneficiaryRecord
from records.services import review_record

Role = CountryMembership.Role
Status = BeneficiaryRecord.Status


@pytest.fixture
def review(record_fields, make_country):
    """A pending record in an approval country, its administrator and others."""
    country = record_fields["country"]
    country.config.requires_approval = True
    country.config.save()
    record = BeneficiaryRecord.objects.create(
        **(record_fields | {"status": Status.PENDING})
    )

    def member(username, role, member_country=country, **fields):
        user = User.objects.create_user(username, **fields)
        CountryMembership.objects.create(user=user, country=member_country, role=role)
        return user

    return {
        "record": record,
        "country": country,
        "admin": member("country-admin", Role.ADMIN),
        "member": member,
        "make_country": make_country,
    }


def assert_unchanged(record):
    stored = BeneficiaryRecord.objects.get(pk=record.pk)
    assert (stored.status, stored.reviewed_by_id, stored.reviewed_at) == (
        Status.PENDING,
        None,
        None,
    )
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "decision, status, action",
    [
        ("approve", Status.ACTIVE, "record.approved"),
        ("reject", Status.REJECTED, "record.rejected"),
    ],
)
def test_administrator_reviews_a_pending_record_and_audits_once(
    review, decision, status, action
):
    record, admin = review["record"], review["admin"]
    before = timezone.now()

    reviewed = review_record(
        actor=admin, record_id=record.pk, decision=decision, note="  Checked.  "
    )

    stored = BeneficiaryRecord.objects.get(pk=record.pk)
    assert reviewed.pk == record.pk
    assert stored.status == status
    assert stored.reviewed_by == admin
    assert before <= stored.reviewed_at <= timezone.now()
    event = AuditEvent.objects.get()
    assert (event.actor, event.country, event.action) == (
        admin,
        review["country"],
        action,
    )
    assert (event.object_type, event.object_id) == ("beneficiary_record", record.pk)
    assert event.metadata == {
        "from": "pending",
        "to": status,
        "note": "Checked.",
        "requires_approval": True,
    }


@pytest.mark.django_db
def test_unknown_decisions_are_a_programming_error(review):
    with pytest.raises(ValueError):
        review_record(
            actor=review["admin"], record_id=review["record"].pk, decision="hold"
        )
    assert_unchanged(review["record"])


@pytest.mark.django_db
def test_note_is_optional_and_limited_to_500_characters(review):
    record, admin = review["record"], review["admin"]

    for note in ("x" * 501, 12):
        with pytest.raises(ValidationError) as error:
            review_record(
                actor=admin, record_id=record.pk, decision="approve", note=note
            )
        assert set(error.value.message_dict) == {"note"}
    assert_unchanged(record)

    review_record(actor=admin, record_id=record.pk, decision="approve", note="x" * 500)
    assert AuditEvent.objects.get().metadata["note"] == "x" * 500


@pytest.mark.django_db
def test_missing_note_is_stored_as_empty(review):
    record = review["record"]
    review_record(
        actor=review["admin"], record_id=record.pk, decision="reject", note=None
    )
    assert AuditEvent.objects.get().metadata["note"] == ""


@pytest.mark.django_db
def test_authority_and_state_are_checked_before_the_note(review):
    record, member = review["record"], review["member"]
    officer = member("note-officer", Role.OFFICER)
    with pytest.raises(PermissionDenied):
        review_record(
            actor=officer, record_id=record.pk, decision="approve", note="x" * 501
        )
    review_record(actor=review["admin"], record_id=record.pk, decision="approve")
    with pytest.raises(InvalidTransition):
        review_record(
            actor=review["admin"], record_id=record.pk, decision="reject", note=12
        )


@pytest.mark.django_db
@pytest.mark.parametrize("final", [Status.ACTIVE, Status.REJECTED])
def test_final_records_cannot_be_reviewed_again(review, final):
    record, admin = review["record"], review["admin"]
    review_record(
        actor=admin,
        record_id=record.pk,
        decision="approve" if final == Status.ACTIVE else "reject",
    )
    reviewed = BeneficiaryRecord.objects.get(pk=record.pk)

    for decision in ("approve", "reject"):
        with pytest.raises(InvalidTransition):
            review_record(actor=admin, record_id=record.pk, decision=decision)

    stored = BeneficiaryRecord.objects.get(pk=record.pk)
    assert (stored.status, stored.reviewed_at) == (final, reviewed.reviewed_at)
    assert AuditEvent.objects.count() == 1


@pytest.mark.django_db
def test_visible_callers_without_local_administration_are_refused(review):
    record, member = review["record"], review["member"]
    officer = member("country-officer", Role.OFFICER)
    # An HQ reader can see the record and also holds a local admin role,
    # but HQ access stays read-only.
    hq = member("hq-reader", Role.ADMIN)
    hq.groups.add(Group.objects.get(name=HQ_GROUP))
    suspended = member("suspended-account", Role.ADMIN, is_active=False)

    for actor in (officer, hq, suspended, AnonymousUser()):
        with pytest.raises(PermissionDenied):
            review_record(actor=actor, record_id=record.pk, decision="approve")
    assert_unchanged(record)


@pytest.mark.django_db
def test_records_outside_the_callers_scope_are_not_found(review):
    record, member = review["record"], review["member"]
    other = review["make_country"]("ESS", "Essos")
    foreign_admin = member("foreign-admin", Role.ADMIN, other)
    revoked_admin = member("revoked-admin", Role.ADMIN)
    revoked_admin.memberships.update(is_active=False)
    admin = review["admin"]

    for actor, record_id in (
        (foreign_admin, record.pk),
        (revoked_admin, record.pk),
        (admin, record.pk + 1000),
        (admin, str(record.pk)),
    ):
        with pytest.raises(BeneficiaryRecord.DoesNotExist):
            review_record(actor=actor, record_id=record_id, decision="approve")
    assert_unchanged(record)


@pytest.mark.django_db
def test_deactivated_country_records_cannot_be_reviewed(review):
    record, country = review["record"], review["country"]
    country.is_active = False
    country.save()

    with pytest.raises(BeneficiaryRecord.DoesNotExist):
        review_record(actor=review["admin"], record_id=record.pk, decision="approve")
    assert_unchanged(record)


@pytest.mark.django_db
def test_pending_record_finishes_review_after_approval_is_no_longer_required(review):
    record, country = review["record"], review["country"]
    country.config.requires_approval = False
    country.config.save()

    review_record(actor=review["admin"], record_id=record.pk, decision="approve")

    assert BeneficiaryRecord.objects.get(pk=record.pk).status == Status.ACTIVE
    assert AuditEvent.objects.get().metadata["requires_approval"] is False


@pytest.mark.django_db
def test_audit_failure_rolls_back_the_review_and_allows_retry(review):
    record, admin = review["record"], review["admin"]
    with patch(
        "records.services.AuditEvent.objects.create", side_effect=IntegrityError
    ):
        with pytest.raises(IntegrityError):
            review_record(actor=admin, record_id=record.pk, decision="approve")
    assert_unchanged(record)

    review_record(actor=admin, record_id=record.pk, decision="approve")
    assert AuditEvent.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_review_rechecks_state_after_waiting_for_the_record_lock(
    review, run_during_row_lock
):
    record, admin = review["record"], review["admin"]
    other_admin = review["member"]("other-admin", Role.ADMIN)

    def competing_review():
        BeneficiaryRecord.objects.filter(pk=record.pk).update(
            status=Status.REJECTED,
            reviewed_by=other_admin,
            reviewed_at=timezone.now() - timedelta(seconds=1),
        )

    with pytest.raises(InvalidTransition):
        run_during_row_lock(
            record,
            lambda: review_record(actor=admin, record_id=record.pk, decision="approve"),
            competing_review,
        )
    stored = BeneficiaryRecord.objects.get(pk=record.pk)
    assert (stored.status, stored.reviewed_by) == (Status.REJECTED, other_admin)
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_review_observes_a_demotion_made_while_it_waits(review, run_during_row_lock):
    record, admin, country = review["record"], review["admin"], review["country"]
    operator = User.objects.create_superuser("demoting-operator")

    def demote():
        set_membership(actor=operator, user=admin, country=country, role=Role.OFFICER)

    with pytest.raises(PermissionDenied):
        run_during_row_lock(
            admin,
            lambda: review_record(actor=admin, record_id=record.pk, decision="approve"),
            demote,
        )
    assert_unchanged(record)


@pytest.mark.django_db(transaction=True)
def test_review_waits_for_a_country_deactivation_in_progress(
    review, run_during_row_lock
):
    record, country = review["record"], review["country"]

    def deactivate():
        country.is_active = False
        country.save(update_fields=("is_active",))

    with pytest.raises(BeneficiaryRecord.DoesNotExist):
        run_during_row_lock(
            country,
            lambda: review_record(
                actor=review["admin"], record_id=record.pk, decision="approve"
            ),
            deactivate,
        )
    assert_unchanged(record)
