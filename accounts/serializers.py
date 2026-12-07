from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import (
    TokenBlacklistSerializer as BaseTokenBlacklistSerializer,
)
from rest_framework_simplejwt.serializers import (
    TokenRefreshSerializer as BaseTokenRefreshSerializer,
)
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken

from countries.serializers import CountryIdentitySerializer

from .models import CountryMembership, User


class DirectoryMembershipSerializer(serializers.ModelSerializer):
    country = CountryIdentitySerializer(read_only=True)

    class Meta:
        model = CountryMembership
        fields = ("id", "country", "role", "is_active")


class DirectoryUserSerializer(serializers.ModelSerializer):
    display_name = serializers.SerializerMethodField()
    memberships = DirectoryMembershipSerializer(
        source="directory_memberships",
        many=True,
        read_only=True,
        help_text="Only memberships in countries the caller may administer or oversee.",
    )

    class Meta:
        model = User
        fields = ("id", "username", "display_name", "is_active", "memberships")

    def get_display_name(self, user) -> str:
        return user.get_full_name() or user.get_username()


class DirectoryFiltersSerializer(serializers.Serializer):
    country = serializers.IntegerField(
        min_value=1,
        required=False,
        help_text="Users with a membership in this country.",
    )
    role = serializers.ChoiceField(
        choices=CountryMembership.Role,
        required=False,
        help_text="Users with this role. Combined filters match one membership.",
    )
    membership_active = serializers.BooleanField(
        required=False,
        help_text="Users whose matching membership is active (true) or suspended.",
    )
    is_active = serializers.BooleanField(
        required=False,
        help_text="Users whose account is active (true) or deactivated.",
    )
    search = serializers.CharField(
        max_length=150,
        required=False,
        help_text="Case-insensitive username prefix.",
    )


class SpendOnceMixin:
    """Let only one request at a time use a given refresh token.

    Simple JWT checks the blacklist and adds the token to it in separate
    queries, so two requests carrying the same token could both pass the check
    and both receive a new pair. Each request first locks the token's
    outstanding row. A second request waits for the lock, then the blacklist
    check repeated under it sees the first request's entry and refuses.
    """

    def validate(self, attrs):
        # Verify the signature, expiry and blacklist before locking anything.
        token = self.token_class(attrs["refresh"])
        with transaction.atomic():
            try:
                OutstandingToken.objects.select_for_update().values_list(
                    "pk", flat=True
                ).get(jti=token[api_settings.JTI_CLAIM])
            except OutstandingToken.DoesNotExist as error:
                raise TokenError("Refresh token is not outstanding.") from error
            return super().validate(attrs)


class TokenRefreshSerializer(SpendOnceMixin, BaseTokenRefreshSerializer):
    """Refuse a deleted account's token exactly like an inactive account's."""

    def validate(self, attrs):
        try:
            return super().validate(attrs)
        except User.DoesNotExist as error:
            raise AuthenticationFailed(
                self.error_messages["no_active_account"], "no_active_account"
            ) from error


class TokenBlacklistSerializer(SpendOnceMixin, BaseTokenBlacklistSerializer):
    """Sign out under the same lock, so a refresh cannot run at the same time."""
