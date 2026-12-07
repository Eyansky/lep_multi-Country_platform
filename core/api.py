import logging
import traceback
from contextlib import contextmanager

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import exceptions, status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import BasePermission
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.throttling import SimpleRateThrottle, UserRateThrottle
from rest_framework.views import exception_handler
from rest_framework_simplejwt.exceptions import InvalidToken

from .exceptions import InvalidTransition

STATUS_ERROR_CODES = {
    400: "bad_request",
    401: "authentication_failed",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    409: "conflict",
    415: "unsupported_media_type",
    429: "throttled",
    500: "server_error",
}

# Each public code has one fixed message, so internal detail text never leaks.
ERROR_MESSAGES = {
    "validation_error": "The request contains invalid data.",
    "bad_request": "The request could not be parsed.",
    "not_authenticated": "Authentication credentials were not provided.",
    "token_not_valid": "The token is invalid or expired.",
    "authentication_failed": "Valid authentication credentials are required.",
    "csrf_failed": "CSRF verification failed. Send the csrftoken value as X-CSRFToken.",
    "permission_denied": "You do not have permission to perform this action.",
    "not_found": "Not found.",
    "method_not_allowed": "This method is not allowed.",
    "not_acceptable": "The requested response format is unavailable.",
    "conflict": "This action is not allowed in the target's current state.",
    "unsupported_media_type": "The request content type is unsupported.",
    "throttled": "Request limit reached. Try again after the indicated wait.",
    "request_error": "The request could not be completed.",
    "server_error": "The server could not complete the request.",
}
ERROR_CODES = tuple(ERROR_MESSAGES)

logger = logging.getLogger(__name__)


def error_body(code):
    return {"error": {"code": code, "message": ERROR_MESSAGES[code]}}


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


def log_unexpected_error(exc, request, view):
    """Log where an unexpected error happened, without request data.

    The exception's message is left out: database errors quote the values
    involved, such as beneficiary references. The URL route pattern stands
    in for the path and query string, and no headers or body are logged.
    """
    match = getattr(request, "resolver_match", None)
    # The user authenticated for this request, if authentication ran.
    user = getattr(request, "_user", None)
    logger.error(
        "Unexpected %s on %s %s (view %s, user %s)\n%s",
        type(exc).__qualname__,
        getattr(request, "method", "-"),
        match.route if match else "-",
        type(view).__qualname__ if view else "-",
        getattr(user, "pk", None),
        "".join(traceback.format_tb(exc.__traceback__)).rstrip(),
    )


def api_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        log_unexpected_error(exc, context.get("request"), context.get("view"))
        return Response(error_body("server_error"), status=500)

    code = _error_code(exc, response.status_code)
    body = error_body(code)
    if code == "validation_error":
        body["error"]["details"] = response.data
    response.data = body
    return response


class Conflict(exceptions.APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"
    default_detail = ERROR_MESSAGES["conflict"]


@contextmanager
def domain_errors():
    """Translate a domain operation's refusals into API errors.

    Django's PermissionDenied passes through: DRF already answers it with 403.
    """
    try:
        yield
    except ObjectDoesNotExist as error:
        raise exceptions.NotFound from error
    except InvalidTransition as error:
        raise Conflict from error
    except DjangoValidationError as error:
        # Keep the documented details shape: field names map to message lists.
        details = (
            error.message_dict
            if hasattr(error, "error_dict")
            else {api_settings.NON_FIELD_ERRORS_KEY: error.messages}
        )
        raise exceptions.ValidationError(details) from error


class AuthRateThrottle(SimpleRateThrottle):
    """One budget per client IP, shared by every token route.

    It keys on the client IP whatever the authentication state, so the
    budget does not depend on the token views having no authentication
    classes, as the anonymous throttle's would.
    """

    scope = "auth"

    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": self.get_ident(request),
        }


class RecordWriteRateThrottle(UserRateThrottle):
    scope = "records_write"


class DashboardRateThrottle(UserRateThrottle):
    scope = "dashboard"


class RouteThrottleMixin:
    """Add a route's own budgets on top of the global anonymous and user ones.

    Setting ``throttle_classes`` on a view would replace the global budgets;
    this keeps them and appends ``route_throttle_classes``, optionally only
    for the HTTP methods in ``route_throttle_methods``.
    """

    route_throttle_classes = ()
    route_throttle_methods = None

    def get_throttles(self):
        throttles = super().get_throttles()
        methods = self.route_throttle_methods
        if methods is None or self.request.method in methods:
            throttles.extend(throttle() for throttle in self.route_throttle_classes)
        return throttles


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
