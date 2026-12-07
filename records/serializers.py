from datetime import UTC

from django.core.exceptions import ValidationError as DjangoValidationError
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from countries.policy import writable_countries
from countries.serializers import CountryIdentitySerializer

from .models import BeneficiaryRecord
from .services import (
    DISTRICT_SELECTION_ERROR,
    PROGRAM_SELECTION_ERROR,
    REVIEW_NOTE_MAX_LENGTH,
    register,
)

RECORD_ORDERINGS = (
    "registration_date",
    "-registration_date",
    "created_at",
    "-created_at",
)


class NamedReferenceSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ReviewerSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()


class RecordSerializer(serializers.ModelSerializer):
    country = CountryIdentitySerializer(read_only=True)
    district = NamedReferenceSerializer(read_only=True)
    program = NamedReferenceSerializer(read_only=True)
    has_verification_reference = serializers.BooleanField(read_only=True)
    reviewed_by = serializers.SerializerMethodField(
        help_text="The administrator who approved or rejected the record."
    )
    reviewed_at = serializers.DateTimeField(default_timezone=UTC, read_only=True)
    created_at = serializers.DateTimeField(default_timezone=UTC, read_only=True)

    class Meta:
        model = BeneficiaryRecord
        fields = (
            "id",
            "beneficiary_reference",
            "country",
            "district",
            "program",
            "status",
            "registration_date",
            "has_verification_reference",
            "reviewed_by",
            "reviewed_at",
            "created_at",
        )

    @extend_schema_field(ReviewerSerializer(allow_null=True))
    def get_reviewed_by(self, record):
        # The scoped queryset annotates the username, so the reviewer's
        # account row (with its credentials) is never loaded.
        if record.reviewed_by_id is None:
            return None
        return {"id": record.reviewed_by_id, "username": record.reviewer_username}


class RecordTextField(serializers.CharField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class RecordCreateSerializer(serializers.Serializer):
    # Check writable country scope before processing the other fields.
    country = serializers.IntegerField(min_value=1, source="country_id")
    district = serializers.IntegerField(
        source="district_id",
        error_messages={
            "required": DISTRICT_SELECTION_ERROR,
            "null": DISTRICT_SELECTION_ERROR,
        },
    )
    program = serializers.IntegerField(
        source="program_id",
        error_messages={
            "required": PROGRAM_SELECTION_ERROR,
            "null": PROGRAM_SELECTION_ERROR,
        },
    )
    beneficiary_reference = RecordTextField(
        min_length=3,
        max_length=40,
        help_text="Letters, digits and hyphens. Unique within the country.",
    )
    registration_date = serializers.DateField(
        help_text="Today or earlier in the selected country's timezone."
    )
    verification_reference = RecordTextField(
        max_length=64,
        required=False,
        allow_null=True,
        allow_blank=True,
        write_only=True,
        help_text="Required when the country requires verification.",
    )

    def validate_country(self, country_id):
        if (
            not writable_countries(self.context["request"].user)
            .filter(pk=country_id)
            .exists()
        ):
            raise PermissionDenied
        return country_id

    def create(self, validated_data):
        try:
            return register(actor=self.context["request"].user, **validated_data)
        except DjangoValidationError as error:
            raise serializers.ValidationError(error.message_dict) from error


class RecordReviewSerializer(serializers.Serializer):
    """Documents the review request body. The review operation validates it."""

    note = serializers.CharField(
        max_length=REVIEW_NOTE_MAX_LENGTH,
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text="Optional reason, kept with the audit event.",
    )


class RecordFiltersSerializer(serializers.Serializer):
    country = serializers.IntegerField(min_value=1, required=False)
    status = serializers.ChoiceField(choices=BeneficiaryRecord.Status, required=False)
    district = serializers.IntegerField(min_value=1, required=False)
    program = serializers.IntegerField(min_value=1, required=False)
    registered_after = serializers.DateField(
        required=False, help_text="Inclusive lower bound."
    )
    registered_before = serializers.DateField(
        required=False, help_text="Inclusive upper bound."
    )
    search = serializers.CharField(
        max_length=40,
        required=False,
        help_text="Case-insensitive beneficiary-reference prefix.",
    )
    ordering = serializers.ChoiceField(
        choices=RECORD_ORDERINGS, default="-registration_date"
    )

    def validate(self, attrs):
        after, before = attrs.get("registered_after"), attrs.get("registered_before")
        if after is not None and before is not None and after > before:
            raise serializers.ValidationError(
                {"registered_before": "Enter a date on or after registered_after."}
            )
        return attrs
