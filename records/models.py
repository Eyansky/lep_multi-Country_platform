from django.conf import settings
from django.core.validators import ProhibitNullCharactersValidator, RegexValidator
from django.db import models


class District(models.Model):
    country = models.ForeignKey("countries.Country", on_delete=models.PROTECT)
    name = models.CharField(max_length=100)

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("country", "name"), name="district_country_name_uniq"
            ),
            models.UniqueConstraint(
                fields=("id", "country"), name="district_id_country_uniq"
            ),
        ]

    def __str__(self):
        return self.name


class Program(models.Model):
    country = models.ForeignKey("countries.Country", on_delete=models.PROTECT)
    name = models.CharField(max_length=100)
    is_active = models.BooleanField("Active", default=True)

    class Meta:
        ordering = ("name", "pk")
        constraints = [
            models.UniqueConstraint(
                fields=("country", "name"), name="program_country_name_uniq"
            ),
            models.UniqueConstraint(
                fields=("id", "country"), name="program_id_country_uniq"
            ),
        ]

    def __str__(self):
        return self.name


REFERENCE_CONSTRAINT = "rec_country_ref_uniq"
validate_reference = RegexValidator(
    r"\A[A-Za-z0-9-]{3,40}\Z", "Enter 3–40 letters, digits or hyphens."
)


class BeneficiaryRecord(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACTIVE = "active", "Active"
        REJECTED = "rejected", "Rejected"

    country = models.ForeignKey("countries.Country", on_delete=models.PROTECT)
    beneficiary_reference = models.CharField(
        max_length=40, validators=[validate_reference]
    )
    district = models.ForeignKey(District, on_delete=models.PROTECT)
    program = models.ForeignKey(Program, on_delete=models.PROTECT)
    status = models.CharField(max_length=16, choices=Status)
    registration_date = models.DateField()
    # NULL represents a missing reference. Registration normalizes blanks to NULL.
    verification_reference = models.CharField(  # noqa: DJ001
        max_length=64,
        null=True,
        blank=True,
        validators=[ProhibitNullCharactersValidator()],
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="+",
        null=True,
        blank=True,
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    is_imported = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-registration_date", "-pk")
        constraints = [
            models.UniqueConstraint(
                fields=("country", "beneficiary_reference"), name=REFERENCE_CONSTRAINT
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=("pending", "active", "rejected")),
                name="rec_valid_status",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(reviewed_by__isnull=True, reviewed_at__isnull=True)
                    | models.Q(reviewed_by__isnull=False, reviewed_at__isnull=False)
                ),
                name="rec_review_fields_paired",
            ),
        ]
        indexes = [
            models.Index(
                fields=("country", "-registration_date"), name="rec_country_regdate_idx"
            ),
            models.Index(fields=("country", "status"), name="rec_country_status_idx"),
            models.Index(fields=("country", "program"), name="rec_country_program_idx"),
        ]

    def __str__(self):
        return self.beneficiary_reference

    @property
    def has_verification_reference(self):
        return bool(self.verification_reference)


class AuditEvent(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    country = models.ForeignKey("countries.Country", on_delete=models.PROTECT)
    action = models.CharField(max_length=40)
    object_type = models.CharField(max_length=40)
    object_id = models.PositiveBigIntegerField()
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(
                fields=("country", "-created_at"), name="audit_country_created_idx"
            )
        ]

    def __str__(self):
        return f"{self.action} · {self.object_type} {self.object_id}"
