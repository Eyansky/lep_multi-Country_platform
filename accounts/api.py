from functools import cached_property

from django.db.models import Prefetch
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.generics import ListAPIView
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.throttling import AnonRateThrottle
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from rest_framework_simplejwt.views import TokenObtainPairView

from core.api import (
    PAGINATION_QUERY_PARAMS,
    TokenObtainRateThrottle,
    reject_unknown_query_params,
)
from core.api_schema import APIErrorSerializer
from countries.policy import can_view_directory, directory_memberships

from .models import User
from .serializers import DirectoryFiltersSerializer, DirectoryUserSerializer

# Filters that must all match the same membership row.
MEMBERSHIP_FILTERS = {
    "country": "country_id",
    "role": "role",
    "membership_active": "is_active",
}


@extend_schema_view(
    post=extend_schema(
        summary="Obtain a token pair",
        description="Use the access token as a bearer credential on API requests.",
        responses={
            200: TokenObtainPairSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
)
class TokenObtainView(TokenObtainPairView):
    throttle_classes = [AnonRateThrottle, TokenObtainRateThrottle]


class CanViewDirectory(BasePermission):
    def has_permission(self, request, view):
        return can_view_directory(request.user)


@extend_schema_view(
    get=extend_schema(
        summary="List users in the caller's directory",
        description=(
            "LEP administrators see users with a membership in any active country. "
            "Country administrators see users with a membership in a country they "
            "administer. Each user lists only those memberships. Officers receive 403."
        ),
        parameters=[DirectoryFiltersSerializer],
        responses={
            200: DirectoryUserSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            403: APIErrorSerializer,
            404: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
)
class UserDirectoryView(ListAPIView):
    permission_classes = (IsAuthenticated, CanViewDirectory)
    queryset = User.objects.none()
    serializer_class = DirectoryUserSerializer

    # Fields the response needs; credentials and privilege flags are never loaded.
    USER_FIELDS = ("id", "username", "first_name", "last_name", "is_active")

    @cached_property
    def scoped_memberships(self):
        # The same scoped membership rows select, count and describe users,
        # so no membership outside the caller's scope can show or be counted.
        return directory_memberships(self.request.user)

    def get_queryset(self):
        memberships = self.scoped_memberships
        return (
            User.objects.filter(pk__in=memberships.values("user_id"))
            .only(*self.USER_FIELDS)
            .prefetch_related(
                Prefetch(
                    "memberships",
                    queryset=memberships.select_related("country").order_by(
                        "country__name", "pk"
                    ),
                    to_attr="directory_memberships",
                )
            )
        )

    def filter_queryset(self, queryset):
        params = self.request.query_params
        reject_unknown_query_params(
            params, (*DirectoryFiltersSerializer().fields, *PAGINATION_QUERY_PARAMS)
        )
        # A plain dict keeps omitted booleans unset rather than false.
        serializer = DirectoryFiltersSerializer(data=params.dict())
        serializer.is_valid(raise_exception=True)
        filters = serializer.validated_data

        row_lookups = {
            lookup: filters[key]
            for key, lookup in MEMBERSHIP_FILTERS.items()
            if key in filters
        }
        if row_lookups:
            matching = self.scoped_memberships.filter(**row_lookups)
            queryset = queryset.filter(pk__in=matching.values("user_id"))
        if "is_active" in filters:
            queryset = queryset.filter(is_active=filters["is_active"])
        if "search" in filters:
            queryset = queryset.filter(username__istartswith=filters["search"])
        return queryset.order_by("username", "pk")
