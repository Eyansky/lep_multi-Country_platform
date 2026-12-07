from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.generics import ListCreateAPIView, RetrieveAPIView
from rest_framework.response import Response

from core.api import (
    PAGINATION_QUERY_PARAMS,
    RecordWriteRateThrottle,
    reject_unknown_query_params,
)
from core.api_schema import APIErrorSerializer
from countries.policy import scope_country_rows

from .models import BeneficiaryRecord
from .serializers import (
    RecordCreateSerializer,
    RecordFiltersSerializer,
    RecordSerializer,
)

RECORD_FILTERS = {
    "country": "country_id",
    "status": "status",
    "district": "district_id",
    "program": "program_id",
    "registered_after": "registration_date__gte",
    "registered_before": "registration_date__lte",
    "search": "beneficiary_reference__istartswith",
}


class ScopedRecordQueryset:
    queryset = BeneficiaryRecord.objects.none()
    serializer_class = RecordSerializer

    def get_queryset(self):
        records = BeneficiaryRecord.objects.select_related(
            "country", "district", "program"
        )
        return scope_country_rows(self.request.user, records)


@extend_schema_view(
    get=extend_schema(
        summary="List accessible beneficiary records",
        parameters=[RecordFiltersSerializer],
        responses={
            200: RecordSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            404: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    ),
    post=extend_schema(
        summary="Register a beneficiary",
        request=RecordCreateSerializer,
        responses={
            201: RecordSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            403: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    ),
)
class RecordListCreateView(ScopedRecordQueryset, ListCreateAPIView):
    def get_throttles(self):
        throttles = super().get_throttles()
        if self.request.method == "POST":
            throttles.append(RecordWriteRateThrottle())
        return throttles

    def filter_queryset(self, queryset):
        serializer = RecordFiltersSerializer(data=self.request.query_params)
        reject_unknown_query_params(
            self.request.query_params, (*serializer.fields, *PAGINATION_QUERY_PARAMS)
        )
        serializer.is_valid(raise_exception=True)
        filters = serializer.validated_data
        lookups = {
            lookup: filters[key]
            for key, lookup in RECORD_FILTERS.items()
            if key in filters
        }
        ordering = filters["ordering"]
        tie_breaker = "-pk" if ordering.startswith("-") else "pk"
        return queryset.filter(**lookups).order_by(ordering, tie_breaker)

    def create(self, request, *args, **kwargs):
        serializer = RecordCreateSerializer(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        record = serializer.save()
        return Response(
            self.get_serializer(record).data, status=status.HTTP_201_CREATED
        )


@extend_schema_view(
    get=extend_schema(
        summary="Get a beneficiary record",
        responses={
            200: RecordSerializer,
            401: APIErrorSerializer,
            404: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )
)
class RecordDetailView(ScopedRecordQueryset, RetrieveAPIView):
    pass
