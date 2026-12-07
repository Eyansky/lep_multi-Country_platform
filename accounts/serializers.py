from rest_framework import serializers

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
