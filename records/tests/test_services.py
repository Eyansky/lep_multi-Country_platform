from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.contrib.auth.models import AnonymousUser, Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, connections

from accounts.models import CountryMembership, User
from accounts.services import set_membership
from countries.apps import HQ_GROUP
from records.models import (
    REFERENCE_CONSTRAINT,
    AuditEvent,
    BeneficiaryRecord,
    District,
    Program,
)
from records.services import register

Role = CountryMembership.Role
Status = BeneficiaryRecord.Status


@pytest.fixture
def registration(local_refs):
    country, district, program = local_refs
    user = User.objects.create_user("officer")
    CountryMembership.objects.create(user=user, country=country, role=Role.OFFICER)
    return {
        "actor": user,
        "country_id": country.pk,
        "district_id": district.pk,
        "program_id": program.pk,
        "registration_date": date(2025, 4, 1),
        "beneficiary_reference": " LEP-001 ",
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "approval, requires_verification, value, status, stored",
    [
        (False, False, "  ", Status.ACTIVE, None),
        (True, False, None, Status.PENDING, None),
        (False, True, " LOCAL-ID ", Status.ACTIVE, "LOCAL-ID"),
        (True, True, " LOCAL-ID ", Status.PENDING, "LOCAL-ID"),
    ],
)
def test_registration_configures_status_and_audits_once(
    registration, local_refs, approval, requires_verification, value, status, stored
):
    country, district, program = local_refs
    country.config.requires_approval = approval
    country.config.requires_verification_reference = requires_verification
    country.config.save()

    record = register(**registration, verification_reference=value)
    assert record.pk
    assert record.status == status
    assert record.country == country
    assert record.district == district
    assert record.program == program
    assert record.created_by == registration["actor"]
    assert record.beneficiary_reference == "LEP-001"
    assert record.verification_reference == stored
    assert record.reviewed_at is record.reviewed_by is None
    assert not record.is_imported
    audit = AuditEvent.objects.get()
    assert audit.action == "record.created"
    assert audit.object_type == "beneficiary_record"
    assert audit.object_id == record.pk
    assert audit.actor == record.created_by
    assert audit.country == country
    assert audit.metadata == {"status": status}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "payload, field",
    [
        ({"district_id": "1"}, "district"),
        ({"district_id": -10}, "district"),
        ({"program_id": "1"}, "program"),
        ({"program_id": -10}, "program"),
        ({"beneficiary_reference": 541}, "beneficiary_reference"),
        ({"beneficiary_reference": "BüÐ"}, "beneficiary_reference"),
        ({"beneficiary_reference": "AB"}, "beneficiary_reference"),
        ({"beneficiary_reference": "X" * 41}, "beneficiary_reference"),
        ({"registration_date": "2025-04-01"}, "registration_date"),
        ({"verification_reference": 541}, "verification_reference"),
        ({"verification_reference": "bad\x00reference"}, "verification_reference"),
        ({"verification_reference": "X" * 65}, "verification_reference"),
    ],
)
def test_validates_direct_calls(registration, payload, field):
    with pytest.raises(ValidationError) as error:
        register(**(registration | payload))
    assert field in error.value.message_dict
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_rejects_foreign_and_inactive_refs(registration, local_refs, make_country):
    other = make_country("ULT", "Ulthos")
    foreign_district = District.objects.create(country=other, name="Foreign district")
    foreign_program = Program.objects.create(country=other, name="Foreign program")
    local_program = local_refs[2]
    local_program.is_active = False
    local_program.save(update_fields=("is_active",))
    for payload, field in (
        ({"district_id": foreign_district.pk}, "district"),
        ({"program_id": foreign_program.pk}, "program"),
        ({}, "program"),
    ):
        with pytest.raises(ValidationError) as error:
            register(**(registration | payload))
        assert field in error.value.message_dict
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("zone", ["Pacific/Honolulu", "Pacific/Auckland"])
def test_registration_date_follows_the_country_calendar_across_midnight(
    registration, local_refs, zone
):
    country = local_refs[0]
    country.timezone = zone
    country.save(update_fields=("timezone",))
    day = date(2026, 4, 3)
    midnight = datetime(2026, 4, 3, tzinfo=ZoneInfo(zone))

    # One second before local midnight, 3 April is still in the future there,
    # whatever the date in UTC.
    with time_machine.travel(midnight - timedelta(seconds=1), tick=False):
        with pytest.raises(ValidationError) as error:
            register(**(registration | {"registration_date": day}))
        assert "registration_date" in error.value.message_dict
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()

    with time_machine.travel(midnight, tick=False):
        record = register(**(registration | {"registration_date": day}))
    assert record.registration_date == day
    assert AuditEvent.objects.get().object_id == record.pk


@pytest.mark.django_db
def test_verification_required_when_country_config_says_so(registration, local_refs):
    country = local_refs[0]
    country.config.requires_verification_reference = True
    country.config.save()
    for value in (None, " \t "):
        with pytest.raises(ValidationError) as error:
            register(**registration, verification_reference=value)
        assert "verification_reference" in error.value.message_dict
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_country_access_is_checked_fresh(registration, local_refs, make_country):
    officer = registration["actor"]
    country = local_refs[0]
    foreign = make_country("ESS", "Essos")

    for override in (
        {"actor": AnonymousUser()},
        {"actor": User(username="unsaved")},
        {"country_id": str(country.pk)},
        {"country_id": foreign.pk},
        {"country_id": -100},
    ):
        with pytest.raises(PermissionDenied):
            register(**(registration | override))

    membership = officer.memberships.get()
    membership.is_active = False
    membership.save(update_fields=("is_active",))
    with pytest.raises(PermissionDenied):
        register(**registration)
    membership.is_active = True
    membership.save(update_fields=("is_active",))

    assert not officer.has_perm("countries.view_all_countries")  # Cache the old grant.
    officer.groups.add(Group.objects.get(name=HQ_GROUP))
    with pytest.raises(PermissionDenied):
        register(**registration)
    officer.groups.clear()

    country.is_active = False
    country.save(update_fields=("is_active",))
    with pytest.raises(PermissionDenied):
        register(**registration)
    country.is_active = True
    country.save(update_fields=("is_active",))
    country.config.workflow = "invalid"
    country.config.save(update_fields=("workflow",))
    with pytest.raises(PermissionDenied):
        register(**registration)
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_scope_is_rechecked_after_locking_country(registration, local_refs):
    with patch("records.services.writable_countries") as writable:
        allowed = writable.return_value.filter.return_value
        allowed.select_for_update.return_value.first.return_value = local_refs[0]
        allowed.exists.return_value = False
        with pytest.raises(PermissionDenied):
            register(**registration)
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_reference_unique_per_country_for_a_mixed_role_user(registration, make_country):
    record = register(**registration)
    with pytest.raises(ValidationError) as duplicate:
        register(**registration)
    assert duplicate.value.error_dict["beneficiary_reference"][0].code == "duplicate"

    other = make_country("ESS", "Essos", requires_approval=True)
    CountryMembership.objects.create(
        user=record.created_by, country=other, role=Role.ADMIN
    )
    district = District.objects.create(country=other, name="North")
    program = Program.objects.create(country=other, name="Education")
    data = registration | {
        "country_id": other.pk,
        "district_id": district.pk,
        "program_id": program.pk,
    }
    assert register(**data).status == Status.PENDING
    assert BeneficiaryRecord.objects.count() == AuditEvent.objects.count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize("constraint", [REFERENCE_CONSTRAINT, "unrelated", None])
def test_only_the_reference_constraint_maps_to_a_field_error(registration, constraint):
    error = IntegrityError("test insert error")
    if constraint is not None:
        cause = RuntimeError("database diagnostics")
        cause.diag = SimpleNamespace(constraint_name=constraint)
        error.__cause__ = cause
    with patch.object(BeneficiaryRecord, "save", side_effect=error):
        if constraint == REFERENCE_CONSTRAINT:
            with pytest.raises(ValidationError) as caught:
                register(**registration)
            assert (
                caught.value.error_dict["beneficiary_reference"][0].code == "duplicate"
            )
        else:
            with pytest.raises(IntegrityError) as caught:
                register(**registration)
            assert caught.value is error
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db
def test_audit_failure_rolls_back_the_record_and_allows_retry(registration):
    with patch(
        "records.services.AuditEvent.objects.create", side_effect=IntegrityError
    ):
        with pytest.raises(IntegrityError):
            register(**registration)
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()
    assert register(**registration).pk


@pytest.mark.django_db(transaction=True)
def test_competing_registrations_commit_exactly_one_record_and_audit(
    registration, local_refs
):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks.")
    country = local_refs[0]
    second_user = User.objects.create_user("second-officer")
    CountryMembership.objects.create(
        user=second_user, country=country, role=Role.OFFICER
    )
    ready = Barrier(2)

    def submit(user):
        try:
            ready.wait(timeout=5)
            try:
                register(**(registration | {"actor": user}))
            except ValidationError as error:
                return error.error_dict["beneficiary_reference"][0].code
            return "created"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as executor:
        calls = [
            executor.submit(submit, user)
            for user in (registration["actor"], second_user)
        ]
        assert sorted(call.result(timeout=10) for call in calls) == [
            "created",
            "duplicate",
        ]
    assert BeneficiaryRecord.objects.count() == AuditEvent.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_registration_observes_membership_revocation_while_waiting(
    registration, local_refs, run_during_row_lock
):
    officer = registration["actor"]
    operator = User.objects.create_superuser("revoking-operator")

    def revoke_membership():
        set_membership(
            actor=operator,
            user=officer,
            country=local_refs[0],
            role=Role.OFFICER,
            is_active=False,
        )

    with pytest.raises(PermissionDenied):
        run_during_row_lock(
            officer, lambda: register(**registration), revoke_membership
        )
    assert not officer.memberships.get().is_active
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_registration_observes_program_deactivation_while_waiting(
    registration, local_refs, run_during_row_lock
):
    program = local_refs[2]

    def deactivate_program():
        program.is_active = False
        program.save(update_fields=("is_active",))

    with pytest.raises(ValidationError) as error:
        run_during_row_lock(
            program, lambda: register(**registration), deactivate_program
        )
    assert error.value.message_dict == {
        "program": ["Choose an active program in this country."]
    }
    program.refresh_from_db()
    assert not program.is_active
    assert not BeneficiaryRecord.objects.exists()
    assert not AuditEvent.objects.exists()
