from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from records.models import AuditEvent, BeneficiaryRecord, District, Program

pytestmark = pytest.mark.django_db


def test_record_and_reference_labels(record_fields):
    record = BeneficiaryRecord.objects.create(**record_fields)
    assert str(record.district) == "North"
    assert str(record.program) == "Food Assistance"
    assert str(record) == "LEP-001"
    assert not record.has_verification_reference
    record.verification_reference = "example-verification"
    assert record.has_verification_reference


@pytest.mark.parametrize(
    "model, name", [(District, "North"), (Program, "Food Assistance")]
)
def test_reference_name_is_unique_within_country(model, name, local_refs, make_country):
    country, _, _ = local_refs
    with pytest.raises(IntegrityError), transaction.atomic():
        model.objects.create(country=country, name=name)
    other = make_country("ESS", "Essos")
    assert model.objects.create(country=other, name=name).pk


@pytest.mark.parametrize(
    "override",
    [{"status": "inactive"}, {"reviewed_at": timezone.now()}],
)
def test_database_checks_record_state(record_fields, override):
    with pytest.raises(IntegrityError), transaction.atomic():
        BeneficiaryRecord.objects.create(**(record_fields | override))


def test_database_checks_unique_reference(record_fields):
    BeneficiaryRecord.objects.create(**record_fields)
    with pytest.raises(IntegrityError), transaction.atomic():
        BeneficiaryRecord.objects.create(**record_fields)


def test_linked_records_protect_reference_data_and_actors(record_fields):
    record = BeneficiaryRecord.objects.create(
        **record_fields,
        reviewed_by=record_fields["created_by"],
        reviewed_at=timezone.now(),
    )
    audit = AuditEvent.objects.create(
        actor=record.created_by,
        country=record.country,
        action="record.created",
        object_type="beneficiary_record",
        object_id=record.pk,
    )
    assert str(audit) == f"record.created · beneficiary_record {record.pk}"
    for related in (record.country, record.district, record.program, record.created_by):
        with pytest.raises(ProtectedError):
            related.delete()


@pytest.mark.parametrize(
    "field, model, constraint",
    [
        ("district", District, "rec_district_country_fk"),
        ("program", Program, "rec_program_country_fk"),
    ],
)
def test_postgres_rejects_mismatched_country_on_direct_writes(
    field, model, constraint, record_fields, make_country
):
    if connection.vendor != "postgresql":
        pytest.skip("Composite foreign keys are specific to PostgreSQL.")
    other = make_country("ESS", "Essos")
    foreign = model.objects.create(country=other, name="Out of scope")
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        BeneficiaryRecord.objects.create(**(record_fields | {field: foreign}))
    assert error.value.__cause__.diag.constraint_name == constraint
    assert not BeneficiaryRecord.objects.exists()


@pytest.mark.parametrize("vendor, expected", [("sqlite", 0), ("postgresql", 4)])
def test_ownership_migration_dispatches_reversible_sql(vendor, expected):
    migration = import_module("records.migrations.0002_country_ownership")
    operation = migration.Migration.operations[0]
    editor = SimpleNamespace(
        connection=SimpleNamespace(vendor=vendor, alias="default"), execute=Mock()
    )
    operation.database_forwards("records", editor, None, None)
    operation.database_backwards("records", editor, None, None)
    assert editor.execute.call_count == expected


@pytest.mark.parametrize("vendor, expected", [("sqlite", 0), ("postgresql", 8)])
def test_immutability_migration_is_reversible_and_postgres_only(vendor, expected):
    migration = import_module("records.migrations.0003_immutable_country")
    editor = SimpleNamespace(connection=SimpleNamespace(vendor=vendor), execute=Mock())
    migration.protect_country(None, editor)
    migration.unprotect_country(None, editor)
    assert editor.execute.call_count == expected


def test_postgres_rejects_moving_a_record_with_matching_references(
    record_fields, make_country
):
    if connection.vendor != "postgresql":
        pytest.skip("Ownership triggers are specific to PostgreSQL.")
    record = BeneficiaryRecord.objects.create(**record_fields)
    audit = AuditEvent.objects.create(
        actor=record.created_by,
        country=record.country,
        object_type="beneficiary_record",
        object_id=record.pk,
        action="record.created",
    )
    other = make_country("ESS", "Essos")
    district = District.objects.create(country=other, name="Destination district")
    program = Program.objects.create(country=other, name="Destination program")
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        BeneficiaryRecord.objects.filter(pk=record.pk).update(
            country=other, district=district, program=program
        )
    assert (
        error.value.__cause__.diag.constraint_name
        == "records_beneficiaryrecord_country_immutable"
    )
    record.refresh_from_db()
    audit.refresh_from_db()
    assert record.country == audit.country == record_fields["country"]
    assert record.district == record_fields["district"]
    assert record.program == record_fields["program"]
    record.status = BeneficiaryRecord.Status.PENDING
    record.save()
    record.refresh_from_db()
    assert record.status == BeneficiaryRecord.Status.PENDING


@pytest.mark.parametrize("model", [District, Program])
def test_postgres_rejects_moving_unused_reference_data(model, make_country, local_refs):
    if connection.vendor != "postgresql":
        pytest.skip("Ownership triggers are specific to PostgreSQL.")
    own = local_refs[0]
    other = make_country("ESS", "Essos")
    reference = model.objects.create(country=own, name="Unused reference")
    with pytest.raises(IntegrityError) as error, transaction.atomic():
        model.objects.filter(pk=reference.pk).update(country=other)
    assert (
        error.value.__cause__.diag.constraint_name
        == f"{model._meta.db_table}_country_immutable"
    )
    reference.refresh_from_db()
    assert reference.country == own
    reference.name = "Renamed"
    reference.save()
    assert model.objects.get(pk=reference.pk).name == "Renamed"
