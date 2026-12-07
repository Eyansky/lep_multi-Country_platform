from drf_spectacular.authentication import SessionScheme
from rest_framework import serializers

from .api import ERROR_CODES


class ErrorDetailSerializer(serializers.Serializer):
    code = serializers.ChoiceField(choices=ERROR_CODES)
    message = serializers.CharField()
    details = serializers.DictField(
        child=serializers.ListField(child=serializers.CharField()), required=False
    )


class APIErrorSerializer(serializers.Serializer):
    error = ErrorDetailSerializer()


class CSRFSessionScheme(SessionScheme):
    """Document the CSRF-aware session class as the standard cookie scheme."""

    target_class = "core.authentication.CSRFSessionAuthentication"
