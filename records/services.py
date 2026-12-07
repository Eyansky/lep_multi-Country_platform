from datetime import date
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import User
from countries.policy import writable_countries

from .models import (
    REFERENCE_CONSTRAINT,
    AuditEvent,
    BeneficiaryRecord,
    District,
    Program,
)

DISTRICT_SELECTION_ERROR = "Choose a district in this country."
PROGRAM_SELECTION_ERROR = "Choose an active program in this country."


def _lock_registration_scope(actor, country_id):
    if not actor.is_authenticated or type(country_id) is not int:
        raise PermissionDenied

    # Membership provisioning locks this same user row before making changes.
    actor = User.objects.select_for_update().filter(pk=actor.pk, is_active=True).first()
    if actor is None:
        raise PermissionDenied

    allowed = writable_countries(actor).filter(pk=country_id)
    country = allowed.select_for_update().first()
    # Recheck after taking the lock shared with the country configuration editor.
    if country is None or not allowed.exists():
        raise PermissionDenied
    return actor, country


def _duplicate_reference():
    return ValidationError(
        {
            "beneficiary_reference": ValidationError(
                "This beneficiary reference is already registered in this country.",
                code="duplicate",
            )
        }
    )


def _save_registration(record):
    if BeneficiaryRecord.objects.filter(
        country=record.country, beneficiary_reference=record.beneficiary_reference
    ).exists():
        raise _duplicate_reference()

    try:
        with transaction.atomic():
            record.save(force_insert=True)
    except IntegrityError as error:
        diagnostics = getattr(error.__cause__, "diag", None)
        if getattr(diagnostics, "constraint_name", None) != REFERENCE_CONSTRAINT:
            raise
        raise _duplicate_reference() from error


@transaction.atomic
def register(
    *,
    actor,
    country_id,
    district_id,
    program_id,
    beneficiary_reference,
    registration_date,
    verification_reference=None,
):
    """Register a beneficiary in a writable country and audit the same transaction."""
    actor, country = _lock_registration_scope(actor, country_id)

    district = (
        District.objects.filter(pk=district_id, country=country).first()
        if type(district_id) is int
        else None
    )
    if district is None:
        raise ValidationError({"district": DISTRICT_SELECTION_ERROR})
    program = (
        Program.objects.select_for_update()
        .filter(pk=program_id, country=country, is_active=True)
        .first()
        if type(program_id) is int
        else None
    )
    if program is None:
        raise ValidationError({"program": PROGRAM_SELECTION_ERROR})

    if not isinstance(beneficiary_reference, str):
        raise ValidationError(
            {"beneficiary_reference": "Enter a beneficiary reference."}
        )
    if type(registration_date) is not date:
        raise ValidationError({"registration_date": "Enter a valid registration date."})
    if registration_date > timezone.localdate(timezone=ZoneInfo(country.timezone)):
        raise ValidationError(
            {
                "registration_date": "The registration date cannot be in the future in this country."
            }
        )
    if verification_reference is not None and not isinstance(
        verification_reference, str
    ):
        raise ValidationError(
            {"verification_reference": "Enter a verification reference."}
        )
    verification_reference = (verification_reference or "").strip() or None
    config = country.config
    if config.requires_verification_reference and verification_reference is None:
        raise ValidationError(
            {
                "verification_reference": "A verification reference is required in this country."
            }
        )

    record = BeneficiaryRecord(
        country=country,
        district=district,
        program=program,
        beneficiary_reference=beneficiary_reference.strip(),
        registration_date=registration_date,
        verification_reference=verification_reference,
        status=(
            BeneficiaryRecord.Status.PENDING
            if config.requires_approval
            else BeneficiaryRecord.Status.ACTIVE
        ),
        created_by=actor,
    )
    record.full_clean(validate_unique=False, validate_constraints=False)
    _save_registration(record)
    AuditEvent.objects.create(
        actor=actor,
        country=country,
        action="record.created",
        object_type="beneficiary_record",
        object_id=record.pk,
        metadata={"status": record.status},
    )
    return record
