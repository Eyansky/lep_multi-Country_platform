from typing import Literal

from rest_framework import serializers

from .models import Country, CountryConfig

PublicRole = Literal["lep_admin", "country_admin", "country_officer"]


def public_role(viewer_role) -> PublicRole:
    """Name the HQ viewer role as API clients see it."""
    return "lep_admin" if viewer_role == "hq" else viewer_role


class CountryIdentitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Country
        fields = ("id", "code", "name")


class CountryListSerializer(CountryIdentitySerializer):
    my_role = serializers.SerializerMethodField()

    class Meta(CountryIdentitySerializer.Meta):
        fields = (*CountryIdentitySerializer.Meta.fields, "my_role")

    def get_my_role(self, country) -> PublicRole:
        return public_role(country.viewer_role)


class CountryConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = CountryConfig
        fields = ("workflow", "requires_approval", "requires_verification_reference")


class CountryDetailSerializer(CountryListSerializer):
    config = CountryConfigSerializer(read_only=True)

    class Meta(CountryListSerializer.Meta):
        fields = (
            *CountryListSerializer.Meta.fields,
            "is_active",
            "timezone",
            "currency",
            "config",
        )
