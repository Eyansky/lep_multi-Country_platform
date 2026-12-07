"""Dashboard reporting shared by the browser views and the API.

Every figure is counted from stored records on request. Each function scopes
its data with the country policy before counting, so callers cannot obtain
figures for countries the user cannot see.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone

from countries.models import Country
from countries.policy import countries_with_roles, is_hq
from records.models import BeneficiaryRecord, District, Program

Status = BeneficiaryRecord.Status


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    definition: str


RECENT_DAYS = 30

REGISTRATIONS = Metric(
    "registrations", "Registrations", "All records that are not rejected."
)
ACTIVE_BENEFICIARIES = Metric(
    "active_beneficiaries", "Active beneficiaries", "Records with status active."
)
PENDING_REVIEWS = Metric(
    "pending_reviews", "Pending reviews", "Records with status pending."
)
REJECTED = Metric("rejected", "Rejected", "Records with status rejected.")
RECENT_REGISTRATIONS = Metric(
    "recent_registrations",
    f"Registrations in the last {RECENT_DAYS} days",
    f"Registrations dated within the last {RECENT_DAYS} days in the country's "
    "time zone, including today.",
)

HEADLINE_METRICS = (REGISTRATIONS, ACTIVE_BENEFICIARIES, PENDING_REVIEWS)
METRIC_DEFINITIONS = (*HEADLINE_METRICS, REJECTED, RECENT_REGISTRATIONS)
METRICS = {metric.key: metric for metric in METRIC_DEFINITIONS}

# Reverse path from a country, district or program to its records.
RECORDS = "beneficiaryrecord__"


def headline_counts(path=""):
    """Conditional counts for the headline metrics.

    ``path`` reaches the records from the queried model: empty on the record
    table itself, ``RECORDS`` from a country, district or program.
    """
    record, status = f"{path}id", f"{path}status"
    return {
        REGISTRATIONS.key: Count(record, filter=~Q(**{status: Status.REJECTED})),
        ACTIVE_BENEFICIARIES.key: Count(record, filter=Q(**{status: Status.ACTIVE})),
        PENDING_REVIEWS.key: Count(record, filter=Q(**{status: Status.PENDING})),
    }


def country_summaries(user):
    """The user's visible countries with their role and headline counts.

    One grouped query. Active, configured countries without records are kept
    with zero counts.
    """
    return (
        countries_with_roles(user)
        .annotate(**headline_counts(RECORDS))
        .order_by("name", "pk")
    )


@dataclass(frozen=True)
class Overview:
    totals: dict
    countries: list
    generated_at: datetime


def lep_overview(user):
    """Consolidated figures across every active country, for HQ only."""
    if not is_hq(user):
        raise PermissionDenied
    generated_at = timezone.now()
    countries = list(country_summaries(user))
    totals = {
        metric.key: sum(getattr(country, metric.key) for country in countries)
        for metric in HEADLINE_METRICS
    }
    return Overview(totals=totals, countries=countries, generated_at=generated_at)


@dataclass(frozen=True)
class RecentRegistrations:
    days: int
    start: date
    end: date
    count: int


@dataclass(frozen=True)
class CountryReport:
    country: Country
    totals: dict
    recent_registrations: RecentRegistrations
    by_program: list
    by_district: list
    generated_at: datetime


def _breakdown(model, country):
    return list(
        model.objects.filter(country=country)
        .annotate(**headline_counts(RECORDS))
        .order_by("name", "pk")
    )


def country_report(user, country_id):
    """One visible country's figures. Unavailable countries raise Http404."""
    country = get_object_or_404(countries_with_roles(user), pk=country_id)
    generated_at = timezone.now()
    end = timezone.localdate(generated_at, timezone=ZoneInfo(country.timezone))
    start = end - timedelta(days=RECENT_DAYS - 1)
    totals = BeneficiaryRecord.objects.filter(country=country).aggregate(
        **headline_counts(),
        **{
            REJECTED.key: Count("id", filter=Q(status=Status.REJECTED)),
            RECENT_REGISTRATIONS.key: Count(
                "id",
                filter=~Q(status=Status.REJECTED)
                & Q(registration_date__range=(start, end)),
            ),
        },
    )
    recent = RecentRegistrations(
        days=RECENT_DAYS,
        start=start,
        end=end,
        count=totals.pop(RECENT_REGISTRATIONS.key),
    )
    return CountryReport(
        country=country,
        totals=totals,
        recent_registrations=recent,
        by_program=_breakdown(Program, country),
        by_district=_breakdown(District, country),
        generated_at=generated_at,
    )
