"""Dashboard reporting shared by the browser views and the API.

Every figure is counted from stored records on request. Each function scopes
its data with the country policy before counting, so callers cannot obtain
figures for countries the user cannot see.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Value
from django.http import Http404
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


def _metric_rows(queryset, level, *, rejected, recent):
    # All three SELECTs project the same columns. Clear model ordering inside
    # each arm so the final ordering applies to the combined result on SQLite too.
    return (
        queryset.order_by()
        .values("id", "name")
        .annotate(
            level=Value(level),
            **headline_counts(RECORDS),
            rejected=rejected,
            recent=recent,
        )
        .values_list(
            "level",
            "id",
            "name",
            "registrations",
            "active_beneficiaries",
            "pending_reviews",
            "rejected",
            "recent",
            named=True,
        )
    )


def country_report(user, country_id):
    """One visible country's figures. Unavailable countries raise Http404."""
    scope = countries_with_roles(user).filter(pk=country_id)
    country = get_object_or_404(scope)
    generated_at = timezone.now()
    end = timezone.localdate(generated_at, timezone=ZoneInfo(country.timezone))
    start = end - timedelta(days=RECENT_DAYS - 1)
    rejected = Q(beneficiaryrecord__status=Status.REJECTED)
    summary = _metric_rows(
        scope,
        "country",
        rejected=Count("beneficiaryrecord", filter=rejected),
        recent=Count(
            "beneficiaryrecord",
            filter=~rejected
            & Q(beneficiaryrecord__registration_date__range=(start, end)),
        ),
    )
    # Scope all arms at the instant the database evaluates the report.
    visible_ids = scope.values("pk")
    programs = _metric_rows(
        Program.objects.filter(country__in=visible_ids),
        "program",
        rejected=Value(0),
        recent=Value(0),
    )
    districts = _metric_rows(
        District.objects.filter(country__in=visible_ids),
        "district",
        rejected=Value(0),
        recent=Value(0),
    )
    figures = summary.union(programs, districts, all=True).order_by(
        "level", "name", "id"
    )
    # "country" sorts first and exists even when the country has no records.
    rows = list(figures)
    if not rows:
        raise Http404
    total, *breakdowns = rows
    return CountryReport(
        country=country,
        totals={
            metric.key: getattr(total, metric.key)
            for metric in (*HEADLINE_METRICS, REJECTED)
        },
        recent_registrations=RecentRegistrations(
            days=RECENT_DAYS, start=start, end=end, count=total.recent
        ),
        by_program=[row for row in breakdowns if row.level == "program"],
        by_district=[row for row in breakdowns if row.level == "district"],
        generated_at=generated_at,
    )
