from django.conf import settings
from rest_framework import exceptions
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import exception_handler
from rest_framework_simplejwt.exceptions import InvalidToken

STATUS_ERROR_CODES = {
    400: "bad_request",
    401: "authentication_failed",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    415: "unsupported_media_type",
    429: "throttled",
}

# Each public code has one fixed message, so internal detail text never leaks.
ERROR_MESSAGES = {
    "validation_error": "The request contains invalid data.",
    "bad_request": "The request could not be parsed.",
    "not_authenticated": "Authentication credentials were not provided.",
    "token_not_valid": "The access token is invalid or expired.",
    "authentication_failed": "Valid authentication credentials are required.",
    "csrf_failed": "CSRF verification failed. Send the csrftoken value as X-CSRFToken.",
    "permission_denied": "You do not have permission to perform this action.",
    "not_found": "Not found.",
    "method_not_allowed": "This method is not allowed.",
    "not_acceptable": "The requested response format is unavailable.",
    "unsupported_media_type": "The request content type is unsupported.",
    "throttled": "Request limit reached. Try again after the indicated wait.",
    "request_error": "The request could not be completed.",
}
ERROR_CODES = tuple(ERROR_MESSAGES)


def _error_code(exc, status_code):
    if isinstance(exc, exceptions.ValidationError):
        return "validation_error"
    if isinstance(exc, InvalidToken):
        return "token_not_valid"
    if isinstance(exc, exceptions.NotAuthenticated):
        return "not_authenticated"
    if (
        isinstance(exc, exceptions.PermissionDenied)
        and exc.get_codes() == "csrf_failed"
    ):
        return "csrf_failed"
    # Other authentication failures, such as an inactive account, share one code.
    return STATUS_ERROR_CODES.get(status_code, "request_error")


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    code = _error_code(exc, response.status_code)
    error = {"code": code, "message": ERROR_MESSAGES[code]}
    if code == "validation_error":
        error["details"] = response.data
    response.data = {"error": error}
    return response


class TokenObtainRateThrottle(AnonRateThrottle):
    scope = "auth"


class RecordWriteRateThrottle(UserRateThrottle):
    scope = "records_write"


class BusinessPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 100
    last_page_strings = ()


PAGINATION_QUERY_PARAMS = (
    BusinessPagination.page_query_param,
    BusinessPagination.page_size_query_param,
)


def validate_query_params(query_params, allowed):
    """Reject unknown or repeated query parameters.

    A mistyped filter must not silently return the unfiltered list, and a
    repeated one must not silently apply only its last value.
    """
    errors = {}
    for name in sorted(query_params):
        if name not in allowed:
            errors[name] = ["Unknown query parameter."]
        elif len(query_params.getlist(name)) > 1:
            errors[name] = ["Send this parameter once."]
    if errors:
        raise exceptions.ValidationError(errors)


class DevelopmentDocsOnly(BasePermission):
    def has_permission(self, request, view):
        if not settings.DEBUG or not settings.API_DOCS_ENABLED:
            raise exceptions.NotFound
        return True
