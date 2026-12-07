from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError

from accounts.models import CountryMembership, MembershipChange, User
from accounts.services import set_membership, set_officer_membership_active
from core.exceptions import InvalidTransition
from countries.policy import is_hq, visible_countries
from records.models import AuditEvent

Role = CountryMembership.Role


@pytest.fixture
def team(make_country, make_user):
    westeros = make_country("WES", "Westeros")
    essos = make_country("ESS", "Essos")
    officer = make_user("officer", (westeros, Role.OFFICER), (essos, Role.OFFICER))
    return {
        "westeros": westeros,
        "essos": essos,
        "admin": make_user("wes-admin", (westeros, Role.ADMIN)),
        "officer": officer,
        "membership": officer.memberships.get(country=westeros),
        "make_user": make_user,
    }


def suspend(actor, membership, is_active=False):
    return set_officer_membership_active(
        actor=actor, membership_id=membership.pk, is_active=is_active
    )


def assert_no_change(*memberships, active=True):
    for membership in memberships:
        assert CountryMembership.objects.get(pk=membership.pk).is_active is active
    assert not AuditEvent.objects.exists()
    assert not MembershipChange.objects.exists()


@pytest.mark.django_db
def test_administrator_suspends_and_reactivates_an_officer(team):
    admin, officer, membership = team["admin"], team["officer"], team["membership"]
    groups = set(officer.groups.all())

    suspended = suspend(admin, membership)

    assert suspended.pk == membership.pk
    assert not CountryMembership.objects.get(pk=membership.pk).is_active
    # The officer's other assignment and the account itself are untouched.
    assert officer.memberships.get(country=team["essos"]).is_active
    officer.refresh_from_db()
    assert officer.is_active
    assert set(officer.groups.all()) == groups
    assert list(visible_countries(officer)) == [team["essos"]]
    event = AuditEvent.objects.get()
    assert (event.actor, event.country, event.action) == (
        admin,
        team["westeros"],
        "membership.suspended",
    )
    assert (event.object_type, event.object_id) == ("country_membership", membership.pk)
    assert event.metadata == {"user_id": officer.pk, "role": Role.OFFICER}
    change = MembershipChange.objects.get()
    assert (change.actor, change.membership_id) == (admin, membership.pk)
    assert (change.previous_active, change.is_active) == (True, False)
    assert change.previous_role == change.role == Role.OFFICER

    suspend(admin, membership, is_active=True)

    assert CountryMembership.objects.get(pk=membership.pk).is_active
    assert list(AuditEvent.objects.order_by("pk").values_list("action", flat=True)) == [
        "membership.suspended",
        "membership.reactivated",
    ]
    assert MembershipChange.objects.count() == 2


@pytest.mark.django_db
def test_repeating_the_current_state_is_an_invalid_transition(team):
    admin, membership = team["admin"], team["membership"]

    with pytest.raises(InvalidTransition):
        suspend(admin, membership, is_active=True)
    assert_no_change(membership)

    suspend(admin, membership)
    with pytest.raises(InvalidTransition):
        suspend(admin, membership)
    assert AuditEvent.objects.count() == MembershipChange.objects.count() == 1


@pytest.mark.django_db
def test_administrators_cannot_suspend_another_administrator_or_themselves(team):
    admin, westeros, make_user = team["admin"], team["westeros"], team["make_user"]
    other_admin = make_user("other-admin", (westeros, Role.ADMIN))
    targets = (
        other_admin.memberships.get(),
        admin.memberships.get(),
    )

    for target in targets:
        with pytest.raises(PermissionDenied):
            suspend(admin, target)
    assert_no_change(*targets)


@pytest.mark.django_db
def test_callers_without_local_administration_are_refused(team):
    membership, westeros, make_user = (
        team["membership"],
        team["westeros"],
        team["make_user"],
    )
    # HQ reads the directory but stays read-only, even with a local admin role.
    hq = make_user("hq", (westeros, Role.ADMIN), hq=True)
    inactive = make_user("inactive-admin", (westeros, Role.ADMIN), is_active=False)

    for actor in (hq, inactive, AnonymousUser()):
        with pytest.raises(PermissionDenied):
            suspend(actor, membership)
    assert_no_change(membership)


@pytest.mark.django_db
def test_memberships_outside_the_callers_directory_are_not_found(team, make_country):
    admin, membership, make_user = team["admin"], team["membership"], team["make_user"]
    essos_admin = make_user("ess-admin", (team["essos"], Role.ADMIN))
    officer = make_user("plain-officer", (team["westeros"], Role.OFFICER))
    closed = make_country("ULT", "Ulthos")
    closed_admin = make_user("ult-admin", (closed, Role.ADMIN))
    closed_officer = make_user("ult-officer", (closed, Role.OFFICER)).memberships.get()
    closed.is_active = False
    closed.save()

    for actor, membership_id in (
        (essos_admin, membership.pk),
        (officer, membership.pk),
        (closed_admin, closed_officer.pk),
        (admin, membership.pk + 1000),
        (admin, str(membership.pk)),
    ):
        with pytest.raises(CountryMembership.DoesNotExist):
            set_officer_membership_active(
                actor=actor, membership_id=membership_id, is_active=False
            )
    assert_no_change(membership, closed_officer)


@pytest.mark.django_db
def test_suspending_an_hq_readers_officer_role_keeps_hq_access(team):
    hq = team["make_user"]("hq-officer", (team["westeros"], Role.OFFICER), hq=True)

    suspend(team["admin"], hq.memberships.get())

    hq = User.objects.get(pk=hq.pk)
    assert not hq.memberships.get().is_active
    assert is_hq(hq)
    assert visible_countries(hq).count() == 2


@pytest.mark.django_db
def test_audit_failure_rolls_back_the_suspension(team):
    admin, membership = team["admin"], team["membership"]
    with patch(
        "accounts.services.AuditEvent.objects.create", side_effect=IntegrityError
    ):
        with pytest.raises(IntegrityError):
            suspend(admin, membership)
    assert_no_change(membership)

    suspend(admin, membership)
    assert AuditEvent.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_suspension_rechecks_the_role_after_waiting_for_the_row_lock(
    team, run_during_row_lock
):
    admin, officer, membership = team["admin"], team["officer"], team["membership"]
    operator = User.objects.create_superuser("promoting-operator")

    def promote():
        set_membership(
            actor=operator, user=officer, country=team["westeros"], role=Role.ADMIN
        )

    with pytest.raises(PermissionDenied):
        run_during_row_lock(membership, lambda: suspend(admin, membership), promote)
    stored = CountryMembership.objects.get(pk=membership.pk)
    assert (stored.role, stored.is_active) == (Role.ADMIN, True)
    assert not AuditEvent.objects.exists()
