from datetime import UTC

from rest_framework import serializers

from countries.serializers import CountryIdentitySerializer, PublicRole, public_role

from .services import (
    ACTIVE_BENEFICIARIES,
    HEADLINE_METRICS,
    PENDING_REVIEWS,
    RECENT_REGISTRATIONS,
    REGISTRATIONS,
    REJECTED,
)


def count_field(metric):
    return serializers.IntegerField(read_only=True, help_text=metric.definition)


class HeadlineCountsSerializer(serializers.Serializer):
    registrations = count_field(REGISTRATIONS)
    active_beneficiaries = count_field(ACTIVE_BENEFICIARIES)
    pending_reviews = count_field(PENDING_REVIEWS)


class CountryTotalsSerializer(HeadlineCountsSerializer):
    rejected = count_field(REJECTED)


class CountryHeadlineSerializer(CountryIdentitySerializer, HeadlineCountsSerializer):
    class Meta(CountryIdentitySerializer.Meta):
        fields = (
            *CountryIdentitySerializer.Meta.fields,
            *(metric.key for metric in HEADLINE_METRICS),
        )


class NamedRowSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)


class BreakdownRowSerializer(NamedRowSerializer, HeadlineCountsSerializer):
    """One program or district: identity first, then the headline counts."""


class DashboardCountrySerializer(CountryIdentitySerializer):
    class Meta(CountryIdentitySerializer.Meta):
        fields = (*CountryIdentitySerializer.Meta.fields, "timezone")


class RecentRegistrationsSerializer(serializers.Serializer):
    days = serializers.IntegerField(read_only=True)
    start = serializers.DateField(
        read_only=True, help_text="First day of the window, in country time."
    )
    end = serializers.DateField(
        read_only=True, help_text="Last day of the window: today in country time."
    )
    count = count_field(RECENT_REGISTRATIONS)


class LEPDashboardSerializer(serializers.Serializer):
    totals = HeadlineCountsSerializer(read_only=True)
    countries = CountryHeadlineSerializer(many=True, read_only=True)
    generated_at = serializers.DateTimeField(default_timezone=UTC, read_only=True)


class CountryDashboardSerializer(serializers.Serializer):
    country = DashboardCountrySerializer(read_only=True)
    my_role = serializers.SerializerMethodField()
    totals = CountryTotalsSerializer(read_only=True)
    recent_registrations = RecentRegistrationsSerializer(read_only=True)
    by_program = BreakdownRowSerializer(many=True, read_only=True)
    by_district = BreakdownRowSerializer(many=True, read_only=True)
    generated_at = serializers.DateTimeField(default_timezone=UTC, read_only=True)

    def get_my_role(self, report) -> PublicRole:
        return public_role(report.country.viewer_role)
