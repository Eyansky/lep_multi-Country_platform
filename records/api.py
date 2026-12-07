from collections.abc import Mapping

from django.db.models import F
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import exceptions, status
from rest_framework.generics import (
    GenericAPIView,
    ListCreateAPIView,
    RetrieveAPIView,
)
from rest_framework.response import Response

from core.api import (
    PAGINATION_QUERY_PARAMS,
    RecordWriteRateThrottle,
    domain_errors,
    validate_query_params,
)
from core.api_schema import APIErrorSerializer
from countries.policy import scope_country_rows

from .models import BeneficiaryRecord
from .serializers import (
    RecordCreateSerializer,
    RecordFiltersSerializer,
    RecordReviewSerializer,
    RecordSerializer,
)
from .services import ReviewDecision, review_record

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

    @staticmethod
    def serialized_records():
        """Records with every relation the response needs, in one query."""
        return BeneficiaryRecord.objects.select_related(
            "country", "district", "program"
        ).annotate(reviewer_username=F("reviewed_by__username"))

    def get_queryset(self):
        return scope_country_rows(self.request.user, self.serialized_records())


class RecordWriteThrottleMixin:
    def get_throttles(self):
        throttles = super().get_throttles()
        if self.request.method == "POST":
            throttles.append(RecordWriteRateThrottle())
        return throttles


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
class RecordListCreateView(
    RecordWriteThrottleMixin, ScopedRecordQueryset, ListCreateAPIView
):
    def filter_queryset(self, queryset):
        serializer = RecordFiltersSerializer(data=self.request.query_params)
        validate_query_params(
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


def review_schema(decision):
    outcome = "active" if decision == ReviewDecision.APPROVE else "rejected"
    return extend_schema(
        summary=f"{decision.capitalize()} a pending record",
        description=(
            f"An administrator of the record's country {decision}s a pending "
            f"record, which becomes {outcome}. Returns the updated record with "
            "the reviewer and review time. Active and rejected records are "
            "final and return 409. Other visible callers receive 403, and a "
            "record outside the caller's countries returns 404."
        ),
        request=RecordReviewSerializer,
        responses={
            200: RecordSerializer,
            400: APIErrorSerializer,
            401: APIErrorSerializer,
            403: APIErrorSerializer,
            404: APIErrorSerializer,
            409: APIErrorSerializer,
            429: APIErrorSerializer,
        },
    )


class RecordReviewView(RecordWriteThrottleMixin, ScopedRecordQueryset, GenericAPIView):
    """Approve or reject one record. The URL pattern sets the decision."""

    decision = None

    def post(self, request, pk):
        # The body's shape is checked first; it says nothing about the record.
        # The note's value is checked by the review, after authority and state.
        if not isinstance(request.data, Mapping):
            raise exceptions.ValidationError(
                {"non_field_errors": ["Send a JSON object."]}
            )
        unknown = sorted(set(request.data) - set(RecordReviewSerializer().fields))
        if unknown:
            # A mistyped "note" must not be dropped silently.
            raise exceptions.ValidationError(
                {name: ["Unknown field."] for name in unknown}
            )
        with domain_errors():
            record = review_record(
                actor=request.user,
                record_id=pk,
                decision=self.decision,
                note=request.data.get("note", ""),
            )
        # The review itself proved the caller's authority, so the read-back is
        # not scoped again: a revocation committed in between cannot turn a
        # completed review into an error. The fields match GET /records/{id}/.
        record = self.serialized_records().get(pk=record.pk)
        return Response(self.get_serializer(record).data)


@extend_schema_view(post=review_schema(ReviewDecision.APPROVE))
class RecordApproveView(RecordReviewView):
    decision = ReviewDecision.APPROVE


@extend_schema_view(post=review_schema(ReviewDecision.REJECT))
class RecordRejectView(RecordReviewView):
    decision = ReviewDecision.REJECT
