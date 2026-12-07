import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.messages import get_messages
from django.test import Client
from django.urls import reverse
from pytest_django.asserts import assertNotContains

from accounts.models import CountryMembership
from records.models import AuditEvent

Role = CountryMembership.Role
pytestmark = pytest.mark.django_db
CHANGELIST = "admin:accounts_countrymembership_changelist"


@pytest.fixture
def team(make_country, make_user):
    westeros = make_country("WES", "Westeros")
    essos = make_country("ESS", "Essos")

    def staff(username, *assignments, **fields):
        return make_user(username, *assignments, is_staff=True, **fields)

    officer = staff("officer", (westeros, Role.OFFICER), (essos, Role.OFFICER))
    return {
        "admin": staff("wes-admin", (westeros, Role.ADMIN)),
        "other_admin": staff("other-admin", (westeros, Role.ADMIN)),
        "officer": officer,
        "westeros_officer": officer.memberships.get(country=westeros),
        "essos_officer": officer.memberships.get(country=essos),
        "hq": staff("hq", (westeros, Role.ADMIN), hq=True),
        "staff": staff,
        "westeros": westeros,
    }


def run_action(client, action, memberships):
    return client.post(
        reverse(CHANGELIST),
        {"action": action, "_selected_action": [m.pk for m in memberships]},
    )


def messages_of(response):
    return [str(message) for message in get_messages(response.wsgi_request)]


def active(*memberships):
    return [CountryMembership.objects.get(pk=m.pk).is_active for m in memberships]


def test_a_country_filter_applies_when_one_country_is_in_scope(client, team):
    client.force_login(team["admin"])
    changelist = reverse(CHANGELIST)

    foreign = client.get(
        changelist, {"country__id__exact": team["essos_officer"].country_id}
    )
    own = client.get(changelist, {"country__id__exact": team["westeros"].pk})

    assert foreign.status_code == own.status_code == 200
    assert foreign.context["cl"].result_count == 0
    assert own.context["cl"].result_count == 4
    assert {row.country for row in own.context["cl"].result_list} == {team["westeros"]}


def test_administrator_suspends_and_reactivates_officers_from_the_changelist(
    client, team
):
    client.force_login(team["admin"])
    officer = team["westeros_officer"]
    admin_row = team["other_admin"].memberships.get()

    suspended = run_action(client, "suspend_selected", [officer, admin_row])

    assert suspended.status_code == 302
    assert messages_of(suspended) == [
        "Suspended 1 officer membership.",
        "Skipped 1 membership: only another person's officer membership in a "
        "country you administer can change, and it must not already be suspended.",
    ]
    assert active(officer, admin_row, team["essos_officer"]) == [False, True, True]
    client.get(reverse(CHANGELIST))

    reactivated = run_action(client, "reactivate_selected", [officer])
    assert messages_of(reactivated) == ["Reactivated 1 officer membership."]
    assert active(officer) == [True]
    assert list(
        AuditEvent.objects.order_by("pk").values_list("action", "actor__username")
    ) == [
        ("membership.suspended", "wes-admin"),
        ("membership.reactivated", "wes-admin"),
    ]
    assert list(
        LogEntry.objects.order_by("pk").values_list("object_id", "change_message")
    ) == [(str(officer.pk), "Suspended"), (str(officer.pk), "Reactivated")]
    history = client.get(
        reverse("admin:accounts_countrymembership_history", args=[officer.pk])
    )
    assert history.status_code == 200
    assert b"Suspended" in history.content


def test_already_active_officers_are_reported_as_skipped(client, team):
    client.force_login(team["admin"])

    response = run_action(client, "reactivate_selected", [team["westeros_officer"]])

    assert messages_of(response) == [
        "Skipped 1 membership: only another person's officer membership in a "
        "country you administer can change, and it must not already be active."
    ]
    assert not AuditEvent.objects.exists()


def test_hq_reads_the_membership_list_without_officer_actions(client, team):
    client.force_login(team["hq"])
    page = client.get(reverse(CHANGELIST))

    assert page.status_code == 200
    assertNotContains(page, "suspend_selected")
    assertNotContains(page, "reactivate_selected")


@pytest.mark.parametrize("user", ["hq", "officer"])
def test_forged_officer_actions_change_nothing(client, team, user):
    client.force_login(team[user])

    run_action(client, "suspend_selected", [team["westeros_officer"]])
    assert active(team["westeros_officer"]) == [True]
    assert not AuditEvent.objects.exists()


def test_officer_actions_require_csrf(team):
    client = Client(enforce_csrf_checks=True)
    client.force_login(team["admin"])

    response = run_action(client, "suspend_selected", [team["westeros_officer"]])

    assert response.status_code == 403
    assert active(team["westeros_officer"]) == [True]
