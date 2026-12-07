from drf_spectacular.utils import extend_schema
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api import DashboardRateThrottle, RouteThrottleMixin, validate_query_params
from core.api_schema import APIErrorSerializer
from countries.policy import is_hq

from .serializers import CountryDashboardSerializer, LEPDashboardSerializer
from .services import country_report, lep_overview


class IsLEPAdministrator(BasePermission):
    def has_permission(self, request, view):
        return is_hq(request.user)


class DashboardView(RouteThrottleMixin, APIView):
    """Both dashboards share one read budget per user."""

    route_throttle_classes = (DashboardRateThrottle,)


class LEPDashboardView(DashboardView):
    permission_classes = (IsAuthenticated, IsLEPAdministrator)

    @extend_schema(
        summary="Get the consolidated LEP dashboard",
        description="Figures across every active country. LEP administrators only.",
        responses={
            200: LEPDashboardSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            403: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
    def get(self, request):
        validate_query_params(request.query_params, ())
        return Response(LEPDashboardSerializer(lep_overview(request.user)).data)


class CountryDashboardView(DashboardView):
    @extend_schema(
        summary="Get one country's dashboard",
        description="Figures for a country the caller can view.",
        responses={
            200: CountryDashboardSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            404: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
    def get(self, request, pk):
        validate_query_params(request.query_params, ())
        return Response(
            CountryDashboardSerializer(country_report(request.user, pk)).data
        )
