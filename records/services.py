from datetime import date
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from accounts.services import lock_active_user
from core.exceptions import InvalidTransition
from countries.models import Country, CountryConfig
from countries.policy import visible_countries, writable_countries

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
    actor = lock_active_user(actor)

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


REVIEW_NOTE_MAX_LENGTH = 500


class ReviewDecision(models.TextChoices):
    """A reviewer's decision on a pending record. Labels are past tense."""

    APPROVE = "approve", "Approved"
    REJECT = "reject", "Rejected"


# Each review decision: the resulting status and its audit action.
REVIEW_OUTCOMES = {
    ReviewDecision.APPROVE: (BeneficiaryRecord.Status.ACTIVE, "record.approved"),
    ReviewDecision.REJECT: (BeneficiaryRecord.Status.REJECTED, "record.rejected"),
}


def _review_note(note):
    if note is None:
        return ""
    if not isinstance(note, str):
        raise ValidationError({"note": "Enter the note as text."})
    note = note.strip()
    if len(note) > REVIEW_NOTE_MAX_LENGTH:
        raise ValidationError(
            {"note": f"Enter at most {REVIEW_NOTE_MAX_LENGTH} characters."}
        )
    return note


@transaction.atomic
def review_record(*, actor, record_id, decision, note=""):
    """Approve or reject a pending record and audit the same transaction.

    Raises BeneficiaryRecord.DoesNotExist for a record outside the actor's
    visible countries, PermissionDenied unless the actor administers the
    record's country, and InvalidTransition unless the record is pending.
    The optional note is validated last, after authority and state.
    """
    status, action = REVIEW_OUTCOMES[ReviewDecision(decision)]
    actor = lock_active_user(actor)
    if type(record_id) is not int:
        raise BeneficiaryRecord.DoesNotExist
    visible = BeneficiaryRecord.objects.filter(
        pk=record_id, country__in=visible_countries(actor)
    )
    # A record's country never changes, so it can be read before locking.
    country_id = visible.values_list("country_id", flat=True).first()
    if country_id is None:
        raise BeneficiaryRecord.DoesNotExist

    # Wait for any country or configuration edit in progress, as registration
    # does. NO KEY UPDATE still lets registrations check their country keys.
    Country.objects.select_for_update(no_key=True).filter(pk=country_id).first()
    # Lock the record row alone. A join to the nullable reviewer cannot be
    # locked, and the review must not wait on unrelated rows. Scope is checked
    # again, now that any country change has committed.
    record = visible.select_for_update(of=("self",)).first()
    if record is None:
        raise BeneficiaryRecord.DoesNotExist
    if (
        not writable_countries(actor, administrator=True)
        .filter(pk=record.country_id)
        .exists()
    ):
        raise PermissionDenied
    if record.status != BeneficiaryRecord.Status.PENDING:
        raise InvalidTransition
    note = _review_note(note)

    # The approval rule decided the initial status at registration. A pending
    # record finishes review even if the country no longer requires approval.
    config = CountryConfig.objects.get(country_id=record.country_id)
    record.status = status
    record.reviewed_by = actor
    record.reviewed_at = timezone.now()
    record.save(update_fields=("status", "reviewed_by", "reviewed_at", "updated_at"))
    AuditEvent.objects.create(
        actor=actor,
        country_id=record.country_id,
        action=action,
        object_type="beneficiary_record",
        object_id=record.pk,
        metadata={
            "from": BeneficiaryRecord.Status.PENDING,
            "to": status,
            "note": note,
            "requires_approval": config.requires_approval,
        },
    )
    return record
