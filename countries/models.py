from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models

from .workflows import DEFAULT_WORKFLOW, WORKFLOWS


def validate_timezone(value):
    try:
        ZoneInfo(value)
    except (ValueError, ZoneInfoNotFoundError) as error:
        raise ValidationError("Enter a valid IANA time zone.") from error


class Country(models.Model):
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(
        max_length=3,
        unique=True,
        validators=[RegexValidator(r"\A[A-Z]{3}\Z", "Enter three uppercase letters.")],
    )
    timezone = models.CharField(
        max_length=64, default="UTC", validators=[validate_timezone]
    )
    currency = models.CharField(
        max_length=3,
        default="USD",
        validators=[RegexValidator(r"\A[A-Z]{3}\Z", "Enter three uppercase letters.")],
    )
    is_active = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name",)
        verbose_name_plural = "Countries"
        permissions = [("view_all_countries", "View all active countries")]

    def __str__(self):
        return self.name


class CountryConfig(models.Model):
    country = models.OneToOneField(
        Country, related_name="config", on_delete=models.CASCADE
    )
    workflow = models.CharField(
        max_length=32, choices=WORKFLOWS, default=DEFAULT_WORKFLOW
    )
    requires_approval = models.BooleanField(default=False)
    requires_verification_reference = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Country configuration"
        verbose_name_plural = "Country configurations"

    def __str__(self):
        return str(self.country)


class AssignedCountry(Country):
    """Read-only business entry point, separate from the operator editor."""

    class Meta:
        proxy = True
        verbose_name = "Assigned country"
        verbose_name_plural = "Assigned countries"
