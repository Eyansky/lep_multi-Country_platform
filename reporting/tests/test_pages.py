import re
from datetime import UTC, date, datetime
from unittest import mock

import pytest
from django.urls import reverse
from pytest_django.asserts import assertContains, assertNotContains

from accounts.models import CountryMembership
from records.models import District, Program

from .helpers import entries

pytestmark = pytest.mark.django_db
Role = CountryMembership.Role
DASHBOARD = reverse("dashboard")


def page_url(country):
    return reverse("country-dashboard", args=[country.pk])


def row(name, *counts, link=None, role=None):
    """The exact markup of one summary table row."""
    heading = f'<a href="{link}">{name}</a>' if link else name
    if role:
        heading += (
            f'<span class="d-block small fw-normal text-body-secondary">{role}</span>'
        )
    values = "".join(f'<td class="text-end">{count}</td>' for count in counts)
    return f'<tr><th scope="row">{heading}</th>{values}</tr>'


def stat(label, value):
    return f'<div class="stat card"><dt>{label}</dt><dd class="stat-value">{value}</dd></div>'


@pytest.fixture
def countries(make_country, add_records):
    westeros = make_country("WES", "Westeros")
    essos = make_country("ESS", "Essos")
    disabled = make_country("DIS", "Disabled", is_active=False)
    add_records(westeros, entries(active=3, pending=1, rejected=1))
    add_records(disabled, entries(active=4))
    return westeros, essos, disabled


def test_hq_overview_shows_totals_and_one_linked_row_per_active_country(
    client, countries, make_user
):
    westeros, essos, _ = countries
    client.force_login(make_user("headquarters", is_staff=True, hq=True))
    response = client.get(DASHBOARD)

    assertContains(response, '<h1 class="h3 mb-0">LEP overview</h1>', html=True)
    assertContains(response, "Your role: LEP administrator (read only)")
    for label, value in (
        ("Registrations", 4),
        ("Active beneficiaries", 3),
        ("Pending reviews", 1),
    ):
        assertContains(response, stat(label, value), html=True)
    assertContains(response, row("Essos", 0, 0, 0, link=page_url(essos)), html=True)
    assertContains(
        response, row("Westeros", 4, 3, 1, link=page_url(westeros)), html=True
    )
    assertNotContains(response, "Disabled")
    assertContains(
        response,
        "<dt>Registrations</dt><dd>All records that are not rejected.</dd>",
        html=True,
    )

    # Every drill-down link opens that country's dashboard.
    links = re.findall(r'href="(/countries/\d+/)"', response.content.decode())
    assert links == [page_url(essos), page_url(westeros)]
    for link, name in zip(links, ("Essos", "Westeros"), strict=True):
        assertContains(client.get(link), f'<h1 class="h3 mb-0">{name}</h1>', html=True)


def test_country_users_see_only_their_assigned_rows(client, countries, make_user):
    westeros, essos, disabled = countries
    officer = make_user("officer", (westeros, Role.OFFICER), (disabled, Role.ADMIN))
    client.force_login(officer)
    response = client.get(DASHBOARD)

    assertContains(
        response,
        row("Westeros", 4, 3, 1, link=page_url(westeros), role="Country officer"),
        html=True,
    )
    for hidden in ("Essos", "Disabled", "LEP overview", 'class="stat card"'):
        assertNotContains(response, hidden)

    mixed = make_user("mixed", (essos, Role.ADMIN), (westeros, Role.OFFICER))
    client.force_login(mixed)
    response = client.get(DASHBOARD)
    assertContains(
        response,
        row("Essos", 0, 0, 0, link=page_url(essos), role="Country administrator"),
        html=True,
    )
    assertContains(
        response,
        row("Westeros", 4, 3, 1, link=page_url(westeros), role="Country officer"),
        html=True,
    )


def test_country_dashboard_shows_totals_breakdowns_and_window(
    client, countries, make_user, add_records
):
    westeros, *_ = countries
    north = District.objects.create(country=westeros, name="North")
    Program.objects.create(country=westeros, name="Education")
    add_records(
        westeros,
        entries(active=1, registered=date(2026, 2, 20)),
        district=north,
    )
    client.force_login(make_user("officer", (westeros, Role.OFFICER)))

    with mock.patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 3, 1, 9, 0, tzinfo=UTC),
    ):
        response = client.get(page_url(westeros))

    assertContains(
        response,
        '<li class="breadcrumb-item"><a href="/">Your countries</a></li>',
        html=True,
    )
    assertContains(response, "Your role: Country officer")
    for label, value in (
        ("Registrations", 5),
        ("Active beneficiaries", 4),
        ("Pending reviews", 1),
        ("Rejected", 1),
    ):
        assertContains(response, stat(label, value), html=True)
    assertContains(
        response,
        "<dt>Registrations in the last 30 days</dt>"
        '<dd class="stat-value">1</dd>'
        '<dd class="small text-body-secondary">31 Jan – 1 Mar 2026, UTC</dd>',
        html=True,
    )
    for column in ("Program", "District"):
        assertContains(response, f'<th scope="col">{column}</th>', html=True)
    for expected in (
        row("Education", 0, 0, 0),
        row("Food Assistance", 5, 4, 1),
        row("Central", 4, 3, 1),
        row("North", 1, 1, 0),
    ):
        assertContains(response, expected, html=True)
    # A non-staff member has no admin entry point.
    assertNotContains(response, "Work in Django admin")


def test_country_dashboard_states_its_time_in_the_country_zone(
    client, make_country, make_user
):
    # At 10:30 UTC on 1 March it is already 2 March, 00:30 in Kiritimati
    # (UTC+14), while the server zone (Africa/Kigali) shows 12:30 on 1 March.
    kiritimati = make_country("KIR", "Kiritimati", timezone="Pacific/Kiritimati")
    client.force_login(make_user("headquarters", hq=True))

    with mock.patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 3, 1, 10, 30, tzinfo=UTC),
    ):
        response = client.get(page_url(kiritimati))

    assertContains(response, "1 Feb – 2 Mar 2026, Pacific/Kiritimati")
    assertContains(
        response,
        '<time datetime="2026-03-02T00:30:00+14:00">2 Mar 2026, 00:30 +14</time>',
        html=True,
    )
    assertNotContains(response, "CAT")


def test_dashboard_pages_are_never_cached_and_only_read(client, countries, make_user):
    westeros, *_ = countries
    client.force_login(make_user("headquarters", hq=True))
    for url in (DASHBOARD, page_url(westeros)):
        for method in (client.get, client.head):
            response = method(url)
            assert response.status_code == 200, (method, url)
            cache_control = response["Cache-Control"]
            assert "no-store" in cache_control and "private" in cache_control
        response = client.post(url)
        assert response.status_code == 405
        assert response["Allow"] == "GET, HEAD"


def test_a_country_without_records_shows_zeros(client, countries, make_user):
    _, essos, _ = countries
    client.force_login(make_user("headquarters", hq=True))
    response = client.get(page_url(essos))

    assertContains(
        response,
        '<li class="breadcrumb-item"><a href="/">LEP overview</a></li>',
        html=True,
    )
    for label in (
        "Registrations",
        "Active beneficiaries",
        "Pending reviews",
        "Rejected",
    ):
        assertContains(response, stat(label, 0), html=True)
    assertContains(
        response, '<tr><td colspan="4">None set up yet.</td></tr>', html=True, count=2
    )


@pytest.mark.parametrize(
    ("role", "hq", "expected"),
    [
        (
            Role.OFFICER,
            False,
            ["View records", "Pending records", "Register a beneficiary"],
        ),
        (
            Role.ADMIN,
            False,
            [
                "View records",
                "Review pending records",
                "Register a beneficiary",
                "Country memberships",
            ],
        ),
        (
            Role.OFFICER,
            True,
            ["View records", "Pending records", "Country memberships"],
        ),
    ],
)
def test_admin_links_match_what_the_user_may_open(
    client, countries, make_user, role, hq, expected
):
    westeros, *_ = countries
    user = make_user("staff", (westeros, role), is_staff=True, hq=hq)
    client.force_login(user)
    response = client.get(page_url(westeros))

    links = re.findall(
        r'<a class="btn btn-sm btn-outline-primary" href="([^"]+)">([^<]+)</a>',
        response.content.decode(),
    )
    assert [label for _, label in links] == expected
    records = reverse("admin:records_beneficiaryrecord_changelist")
    in_country = f"country__id__exact={westeros.pk}"
    assert dict((label, url) for url, label in links)["View records"] == (
        f"{records}?{in_country}"
    )
    for url, label in links:
        url = url.replace("&amp;", "&")
        opened = client.get(url)
        assert opened.status_code == 200, (label, url)
        if label in ("Pending records", "Review pending records"):
            assert {r.status for r in opened.context["cl"].result_list} == {"pending"}
        if label == "Register a beneficiary":
            assert opened.context["country"] == westeros


def test_unavailable_country_dashboards_are_not_found(client, countries, make_user):
    westeros, essos, disabled = countries
    officer = make_user("officer", (westeros, Role.OFFICER), (disabled, Role.ADMIN))
    client.force_login(officer)
    for country_id in (essos.pk, disabled.pk, 100_000):
        assert (
            client.get(reverse("country-dashboard", args=[country_id])).status_code
            == 404
        )

    client.logout()
    url = page_url(westeros)
    response = client.get(url)
    assert response.status_code == 302
    assert response["Location"] == f"{reverse('login')}?next={url}"


def test_tables_use_scoped_headings_and_text_labels(client, countries, make_user):
    westeros, *_ = countries
    client.force_login(make_user("headquarters", hq=True))
    for url in (DASHBOARD, page_url(westeros)):
        html = client.get(url).content.decode()
        headings = re.findall(r"<th\b[^>]*>", html)
        assert headings
        assert all('scope="' in heading for heading in headings), headings
        assert html.count("<caption") == html.count("<table")
        assert 'href="#main"' in html and 'id="main"' in html
