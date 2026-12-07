from rest_framework import exceptions
from rest_framework.authentication import SessionAuthentication


class CSRFSessionAuthentication(SessionAuthentication):
    """Session authentication whose CSRF denial carries its own error code."""

    def enforce_csrf(self, request):
        try:
            super().enforce_csrf(request)
        except exceptions.PermissionDenied as error:
            raise exceptions.PermissionDenied(code="csrf_failed") from error
