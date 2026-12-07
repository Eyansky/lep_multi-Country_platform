from datetime import UTC, date, datetime
from unittest import mock

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.http import Http404
from django.test.utils import CaptureQueriesContext

from accounts.models import CountryMembership
from records.models import District, Program
from reporting.services import (
    METRIC_DEFINITIONS,
    RECENT_DAYS,
    country_report,
    country_summaries,
    lep_overview,
)

from .helpers import Status, entries

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role


@pytest.fixture
def world(make_country, add_records):
    """Two active countries, one without records, plus two unavailable ones."""
    westeros = make_country("WES", "Westeros")
    essos = make_country("ESS", "Essos")
    disabled = make_country("DIS", "Disabled", is_active=False)
    unconfigured = make_country("UNC", "Unconfigured", configured=False)
    add_records(westeros, entries(active=3, pending=1, rejected=2))
    add_records(disabled, entries(active=5))
    # Unconfigured countries cannot be written through the domain operation.
    add_records(unconfigured, entries(active=7))
    return westeros, essos, disabled, unconfigured


def headline(country):
    return (
        country.name,
        country.registrations,
        country.active_beneficiaries,
        country.pending_reviews,
    )


def test_overview_counts_each_status_and_keeps_empty_active_countries(world, make_user):
    hq = make_user("headquarters", hq=True)
    overview = lep_overview(hq)

    assert [headline(country) for country in overview.countries] == [
        ("Essos", 0, 0, 0),
        ("Westeros", 4, 3, 1),
    ]
    assert {country.viewer_role for country in overview.countries} == {"hq"}
    assert overview.totals == {
        "registrations": 4,
        "active_beneficiaries": 3,
        "pending_reviews": 1,
    }
    assert overview.generated_at.tzinfo is not None


def test_overview_is_reserved_for_hq_and_takes_precedence(world, make_user):
    westeros, essos, *_ = world
    officer = make_user("officer", (westeros, Role.OFFICER))
    country_admin = make_user("country-admin", (essos, Role.ADMIN))
    unassigned = make_user("unassigned", is_staff=True)
    for user in (officer, country_admin, unassigned):
        with pytest.raises(PermissionDenied):
            lep_overview(user)

    hq_officer = make_user("hq-officer", (westeros, Role.OFFICER), hq=True)
    overview = lep_overview(hq_officer)
    assert [country.viewer_role for country in overview.countries] == ["hq", "hq"]


def test_summaries_follow_active_assignments_only(world, make_user):
    westeros, essos, disabled, _ = world
    user = make_user(
        "mixed",
        (westeros, Role.OFFICER),
        (essos, Role.ADMIN, False),
        (disabled, Role.ADMIN),
    )
    assert [
        (*headline(country), country.viewer_role) for country in country_summaries(user)
    ] == [("Westeros", 4, 3, 1, Role.OFFICER)]

    CountryMembership.objects.filter(user=user, country=essos).update(is_active=True)
    assert [
        (country.name, country.viewer_role) for country in country_summaries(user)
    ] == [("Essos", Role.ADMIN), ("Westeros", Role.OFFICER)]
    assert not country_summaries(make_user("unassigned")).exists()


def test_country_report_totals_and_breakdowns(world, make_user, add_records):
    westeros, essos, *_ = world
    north = District.objects.create(country=westeros, name="North")
    District.objects.create(country=westeros, name="Wall")
    education = Program.objects.create(country=westeros, name="Education")
    add_records(
        westeros,
        entries(active=1, pending=2, rejected=1),
        district=north,
        program=education,
    )
    add_records(essos, entries(active=1))
    officer = make_user("officer", (westeros, Role.OFFICER))

    report = country_report(officer, westeros.pk)

    assert report.country == westeros
    assert report.country.viewer_role == Role.OFFICER
    assert report.totals == {
        "registrations": 7,
        "active_beneficiaries": 4,
        "pending_reviews": 3,
        "rejected": 3,
    }
    assert [headline(program) for program in report.by_program] == [
        ("Education", 3, 1, 2),
        ("Food Assistance", 4, 3, 1),
    ]
    assert [headline(district) for district in report.by_district] == [
        ("Central", 4, 3, 1),
        ("North", 3, 1, 2),
        ("Wall", 0, 0, 0),
    ]


def test_country_report_hides_unavailable_countries(world, make_user):
    westeros, essos, disabled, unconfigured = world
    officer = make_user(
        "officer",
        (westeros, Role.OFFICER),
        (disabled, Role.ADMIN),
        (unconfigured, Role.ADMIN),
    )
    for country_id in (essos.pk, disabled.pk, unconfigured.pk, 100_000):
        with pytest.raises(Http404):
            country_report(officer, country_id)

    hq = make_user("headquarters", hq=True)
    report = country_report(hq, essos.pk)
    assert report.country.viewer_role == "hq"
    assert report.totals == dict.fromkeys(
        ("registrations", "active_beneficiaries", "pending_reviews", "rejected"), 0
    )
    assert report.by_program == report.by_district == []
    for country in (disabled, unconfigured):
        with pytest.raises(Http404):
            country_report(hq, country.pk)


def test_recent_registrations_use_each_countrys_local_calendar(
    make_country, make_user, add_records
):
    # At 10:30 UTC it is already 2 March in Kiritimati (UTC+14) and still
    # 28 February in Pago Pago (UTC-11).
    now = datetime(2026, 3, 1, 10, 30, tzinfo=UTC)
    dates = [date(2026, 1, 30), date(2026, 1, 31), date(2026, 2, 1), date(2026, 3, 2)]
    east = make_country("KIR", "Kiritimati", timezone="Pacific/Kiritimati")
    west = make_country("PAG", "Pago Pago", timezone="Pacific/Pago_Pago")
    for country in (east, west):
        add_records(country, [(Status.ACTIVE, registered) for registered in dates])
        add_records(country, [(Status.REJECTED, date(2026, 2, 15))])
    hq = make_user("headquarters", hq=True)

    with mock.patch("django.utils.timezone.now", return_value=now):
        east_report = country_report(hq, east.pk)
        west_report = country_report(hq, west.pk)

    recent = east_report.recent_registrations
    assert (recent.days, recent.start, recent.end, recent.count) == (
        RECENT_DAYS,
        date(2026, 2, 1),
        date(2026, 3, 2),
        2,
    )
    recent = west_report.recent_registrations
    assert (recent.start, recent.end, recent.count) == (
        date(2026, 1, 30),
        date(2026, 2, 28),
        3,
    )
    assert east_report.generated_at == west_report.generated_at == now


def count_queries(function, *args):
    with CaptureQueriesContext(connection) as queries:
        function(*args)
    return len(queries.captured_queries)


def test_report_queries_do_not_grow_with_countries_or_records(
    make_country, make_user, add_records
):
    westeros = make_country("WES", "Westeros")
    add_records(westeros, entries(active=1))
    hq = make_user("headquarters", hq=True)
    # Warm the permission cache so only reporting queries are compared.
    lep_overview(hq)
    small = (
        count_queries(lep_overview, hq),
        count_queries(country_report, hq, westeros.pk),
    )

    for number in range(2, 6):
        country = make_country(f"C{number}X", f"Country {number}")
        add_records(country, entries(active=2, pending=1))
        add_records(
            westeros,
            entries(active=1, rejected=1),
            district=District.objects.create(country=westeros, name=f"D{number}"),
            program=Program.objects.create(country=westeros, name=f"P{number}"),
        )
    large = (
        count_queries(lep_overview, hq),
        count_queries(country_report, hq, westeros.pk),
    )

    assert large == small == (1, 4)


def test_every_metric_has_a_label_and_a_one_sentence_definition():
    assert [metric.key for metric in METRIC_DEFINITIONS] == [
        "registrations",
        "active_beneficiaries",
        "pending_reviews",
        "rejected",
        "recent_registrations",
    ]
    for metric in METRIC_DEFINITIONS:
        assert metric.label
        assert metric.definition.endswith(".")
        assert metric.definition.count(". ") == 0
