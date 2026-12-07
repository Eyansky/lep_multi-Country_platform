import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from accounts.models import CountryMembership, MembershipChange, User
from records.models import AuditEvent

Role = CountryMembership.Role
pytestmark = pytest.mark.django_db
PASSWORD = "example-password"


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
    }


def token(api_client, user):
    response = api_client.post(
        reverse("api_v1:token-obtain"),
        {"username": user.username, "password": PASSWORD},
        format="json",
    )
    return {"HTTP_AUTHORIZATION": f"Bearer {response.data['access']}"}


def change(api_client, verb, membership_id, headers):
    return api_client.post(
        reverse(f"api_v1:membership-{verb}", args=[membership_id]), **headers
    )


def assert_unchanged(membership, active=True):
    assert CountryMembership.objects.get(pk=membership.pk).is_active is active
    assert not AuditEvent.objects.exists()
    assert not MembershipChange.objects.exists()


def test_suspension_applies_to_the_officers_next_request(api_client, team):
    admin_token = token(api_client, team["admin"])
    officer_token = token(api_client, team["officer"])
    membership, westeros = team["membership"], team["westeros"]
    detail = reverse("api_v1:country-detail", args=[westeros.pk])
    countries = reverse("api_v1:country-list")
    assert api_client.get(detail, **officer_token).status_code == 200

    response = change(api_client, "suspend", membership.pk, admin_token)

    assert response.status_code == 200
    assert response.data == {
        "id": membership.pk,
        "country": {"id": westeros.pk, "code": "WES", "name": "Westeros"},
        "role": Role.OFFICER,
        "is_active": False,
    }
    # The officer's existing token loses Westeros at once and keeps Essos.
    assert api_client.get(detail, **officer_token).status_code == 404
    listed = api_client.get(countries, **officer_token).data["results"]
    assert [row["code"] for row in listed] == ["ESS"]
    assert AuditEvent.objects.get().action == "membership.suspended"

    restored = change(api_client, "reactivate", membership.pk, admin_token)
    assert restored.status_code == 200
    assert restored.data["is_active"] is True
    assert api_client.get(detail, **officer_token).status_code == 200


def test_repeating_the_current_state_returns_409(api_client, team):
    response = change(
        api_client,
        "reactivate",
        team["membership"].pk,
        token(api_client, team["admin"]),
    )

    assert response.status_code == 409
    assert response.data["error"]["code"] == "conflict"
    assert_unchanged(team["membership"])


def test_callers_and_targets_without_authority_receive_403(api_client, team, make_user):
    membership, westeros = team["membership"], team["westeros"]
    hq = make_user("hq", (westeros, Role.ADMIN), hq=True)
    admin_token = token(api_client, team["admin"])

    refused = [
        change(api_client, "suspend", membership.pk, token(api_client, user))
        for user in (team["officer"], hq)
    ]
    refused.append(
        change(
            api_client,
            "suspend",
            team["admin"].memberships.get().pk,
            admin_token,
        )
    )
    for response in refused:
        assert response.status_code == 403
        assert response.data["error"]["code"] == "permission_denied"
    assert_unchanged(membership)


def test_memberships_outside_the_directory_receive_the_same_404(
    api_client, team, make_user
):
    essos_admin = make_user("ess-admin", (team["essos"], Role.ADMIN))
    westeros_membership = team["membership"]

    responses = [
        change(
            api_client,
            "suspend",
            westeros_membership.pk,
            token(api_client, essos_admin),
        ),
        change(
            api_client,
            "suspend",
            westeros_membership.pk + 1000,
            token(api_client, team["admin"]),
        ),
    ]
    for response in responses:
        assert response.status_code == 404
        assert response.data == {
            "error": {"code": "not_found", "message": "Not found."}
        }
    assert_unchanged(westeros_membership)


def test_status_changes_require_authentication_post_and_csrf(api_client, team):
    membership = team["membership"]
    url = reverse("api_v1:membership-suspend", args=[membership.pk])

    assert api_client.post(url).status_code == 401
    assert api_client.get(url, **token(api_client, team["admin"])).status_code == 405

    login_url = reverse("login")
    api_client.get(login_url)
    api_client.post(
        login_url,
        {"username": team["admin"].username, "password": PASSWORD},
        HTTP_X_CSRFTOKEN=api_client.cookies["csrftoken"].value,
    )
    refused = api_client.post(url)
    assert refused.status_code == 403
    assert refused.data["error"]["code"] == "csrf_failed"
    assert_unchanged(membership)

    accepted = api_client.post(
        url, HTTP_X_CSRFTOKEN=api_client.cookies["csrftoken"].value
    )
    assert accepted.status_code == 200


def test_status_change_runs_a_fixed_number_of_queries(api_client, team):
    api_client.force_authenticate(user=User.objects.get(pk=team["admin"].pk))

    with CaptureQueriesContext(connection) as queries:
        response = api_client.post(
            reverse("api_v1:membership-suspend", args=[team["membership"].pk])
        )

    assert response.status_code == 200
    sql = [
        query["sql"]
        for query in queries.captured_queries
        if not query["sql"].startswith(("SAVEPOINT", "RELEASE SAVEPOINT"))
    ]
    # Directory permission (3), lock the administrator and load permissions
    # afresh (3), lock the membership with its country (1), check
    # administration (1), update, history and audit (3). The response needs
    # no further query.
    assert len(sql) == 11, sql
