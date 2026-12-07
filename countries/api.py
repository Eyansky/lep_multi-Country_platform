from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.generics import ListAPIView, RetrieveAPIView

from core.api import PAGINATION_QUERY_PARAMS, reject_unknown_query_params
from core.api_schema import APIErrorSerializer

from .models import Country
from .policy import countries_with_roles
from .serializers import CountryDetailSerializer, CountryListSerializer


class ScopedCountryQueryset:
    queryset = Country.objects.none()

    def get_queryset(self):
        return countries_with_roles(self.request.user)


@extend_schema_view(
    get=extend_schema(
        summary="List accessible countries",
        responses={
            200: CountryListSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            404: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
)
class CountryListView(ScopedCountryQueryset, ListAPIView):
    serializer_class = CountryListSerializer

    def filter_queryset(self, queryset):
        reject_unknown_query_params(self.request.query_params, PAGINATION_QUERY_PARAMS)
        return queryset


@extend_schema_view(
    get=extend_schema(
        summary="Get country details and workflow flags",
        responses={
            200: CountryDetailSerializer,
            401: APIErrorSerializer,
            404: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
)
class CountryDetailView(ScopedCountryQueryset, RetrieveAPIView):
    serializer_class = CountryDetailSerializer

    def get_queryset(self):
        return super().get_queryset().select_related("config")
