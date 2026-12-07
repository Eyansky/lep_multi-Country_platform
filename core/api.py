from django.conf import settings
from rest_framework import exceptions
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import exception_handler

ERROR_MESSAGES = {
    400: ("bad_request", "The request could not be parsed."),
    401: ("authentication_failed", "Valid authentication credentials are required."),
    403: ("permission_denied", "You do not have permission to perform this action."),
    404: ("not_found", "Not found."),
    405: ("method_not_allowed", "This method is not allowed."),
    406: ("not_acceptable", "The requested response format is unavailable."),
    415: ("unsupported_media_type", "The request content type is unsupported."),
    429: ("throttled", "Request limit reached. Try again after the indicated wait."),
}


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, exceptions.ValidationError):
        error = {
            "code": "validation_error",
            "message": "The request contains invalid data.",
            "details": response.data,
        }
    else:
        code, message = ERROR_MESSAGES.get(
            response.status_code,
            ("request_error", "The request could not be completed."),
        )
        error = {"code": code, "message": message}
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


class DevelopmentDocsOnly(BasePermission):
    def has_permission(self, request, view):
        if not settings.DEBUG or not settings.API_DOCS_ENABLED:
            raise exceptions.NotFound
        return True
