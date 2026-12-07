from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.token_blacklist.models import (
    BlacklistedToken,
    OutstandingToken,
)
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from accounts.models import CountryMembership, User

Role = CountryMembership.Role
pytestmark = pytest.mark.django_db
PASSWORD = "example-password"
OBTAIN = reverse("api_v1:token-obtain")
REFRESH = reverse("api_v1:token-refresh")
REVOKE = reverse("api_v1:token-blacklist")
COUNTRIES = reverse("api_v1:country-list")


def obtain(api_client, username, **extra):
    return api_client.post(
        OBTAIN, {"username": username, "password": PASSWORD}, format="json", **extra
    )


def refresh(api_client, token, **extra):
    return api_client.post(REFRESH, {"refresh": token}, format="json", **extra)


def revoke(api_client, token, **extra):
    return api_client.post(REVOKE, {"refresh": token}, format="json", **extra)


def bearer(access):
    return {"HTTP_AUTHORIZATION": f"Bearer {access}"}


def test_refresh_rotates_the_pair_and_blacklists_the_token_used(api_client, make_user):
    user = make_user("officer")
    first = obtain(api_client, user.username).data

    response = refresh(api_client, first["refresh"])

    assert response.status_code == 200
    assert set(response.data) == {"access", "refresh"}
    rotated = RefreshToken(response.data["refresh"])
    access = AccessToken(response.data["access"])
    assert rotated["jti"] != RefreshToken(first["refresh"], verify=False)["jti"]
    assert rotated["user_id"] == access["user_id"] == str(user.pk)
    assert rotated["exp"] - rotated["iat"] == timedelta(days=1).total_seconds()
    assert access["exp"] - access["iat"] <= timedelta(minutes=10).total_seconds()
    renewed = bearer(response.data["access"])
    assert api_client.get(COUNTRIES, **renewed).status_code == 200

    reused = refresh(api_client, first["refresh"])

    assert reused.status_code == 401
    assert reused["WWW-Authenticate"].startswith("Bearer ")
    assert reused.data == {
        "error": {
            "code": "token_not_valid",
            "message": "The token is invalid or expired.",
        }
    }
    spent = RefreshToken(first["refresh"], verify=False)["jti"]
    assert BlacklistedToken.objects.get().token.jti == spent
    # The rotated token works once, then it is spent too.
    assert refresh(api_client, response.data["refresh"]).status_code == 200
    assert refresh(api_client, response.data["refresh"]).status_code == 401


def test_inactive_and_removed_accounts_cannot_refresh(api_client, make_user):
    disabled = make_user("disabled")
    removed = make_user("removed")
    disabled_refresh = obtain(api_client, disabled.username).data["refresh"]
    removed_refresh = obtain(api_client, removed.username).data["refresh"]
    User.objects.filter(pk=disabled.pk).update(is_active=False)
    removed.delete()

    responses = [
        refresh(api_client, disabled_refresh),
        refresh(api_client, removed_refresh),
    ]

    for response in responses:
        assert response.status_code == 401
        assert response.data == {
            "error": {
                "code": "authentication_failed",
                "message": "Valid authentication credentials are required.",
            }
        }
    assert not BlacklistedToken.objects.exists()


@pytest.mark.parametrize("use", [refresh, revoke], ids=["refresh", "sign-out"])
def test_a_refresh_token_without_an_outstanding_row_is_refused(
    api_client, make_user, use
):
    user = make_user("officer")
    token = obtain(api_client, user.username).data["refresh"]
    OutstandingToken.objects.get(jti=RefreshToken(token)["jti"]).delete()

    response = use(api_client, token)

    assert response.status_code == 401
    assert response["WWW-Authenticate"].startswith("Bearer ")
    assert response.data["error"]["code"] == "token_not_valid"
    assert not OutstandingToken.objects.exists()
    assert not BlacklistedToken.objects.exists()


def test_existing_and_refreshed_tokens_lose_a_revoked_membership(
    api_client, make_country, make_user
):
    westeros = make_country("WES", "Westeros")
    essos = make_country("ESS", "Essos")
    user = make_user("officer", (westeros, Role.OFFICER), (essos, Role.OFFICER))
    pair = obtain(api_client, user.username).data
    essos_detail = reverse("api_v1:country-detail", args=[essos.pk])
    user.memberships.filter(country=essos).update(is_active=False)

    renewed = refresh(api_client, pair["refresh"]).data["access"]

    for access in (pair["access"], renewed):
        assert api_client.get(essos_detail, **bearer(access)).status_code == 404
        listed = api_client.get(COUNTRIES, **bearer(access)).data["results"]
        assert [row["code"] for row in listed] == ["WES"]


def test_refresh_errors_use_the_api_envelope(api_client):
    missing = api_client.post(REFRESH, {}, format="json")
    malformed = refresh(api_client, "not-a-token")
    method = api_client.get(REFRESH)

    assert missing.status_code == 400
    assert missing.data["error"]["code"] == "validation_error"
    assert set(missing.data["error"]["details"]) == {"refresh"}
    assert malformed.status_code == 401
    assert malformed.data["error"]["code"] == "token_not_valid"
    assert method.status_code == 405


def test_sign_out_revokes_the_refresh_token_but_not_issued_access(
    api_client, make_user
):
    user = make_user("officer")
    pair = obtain(api_client, user.username).data

    response = revoke(api_client, pair["refresh"])

    assert response.status_code == 200
    assert response.data == {}
    for repeat in (
        refresh(api_client, pair["refresh"]),
        revoke(api_client, pair["refresh"]),
    ):
        assert repeat.status_code == 401
        assert repeat.data["error"]["code"] == "token_not_valid"
    # An access token issued before sign-out works until it expires.
    assert api_client.get(COUNTRIES, **bearer(pair["access"])).status_code == 200
    expired = AccessToken(pair["access"])
    expired.set_exp(from_time=timezone.now() - timedelta(minutes=11))
    response = api_client.get(COUNTRIES, **bearer(str(expired)))
    assert response.status_code == 401
    assert response.data["error"]["code"] == "token_not_valid"


def test_sign_out_errors_use_the_api_envelope(api_client):
    missing = api_client.post(REVOKE, {}, format="json")
    malformed = revoke(api_client, "not-a-token")

    assert missing.status_code == 400
    assert set(missing.data["error"]["details"]) == {"refresh"}
    assert malformed.status_code == 401
    assert malformed.data["error"]["code"] == "token_not_valid"
    assert api_client.get(REVOKE).status_code == 405


def test_sign_in_routes_share_one_budget_per_client_ip(api_client, make_user):
    make_user("officer")
    pair = obtain(api_client, "officer").data
    assert revoke(api_client, pair["refresh"]).status_code == 200
    pair = obtain(api_client, "officer").data
    pair = refresh(api_client, pair["refresh"]).data
    assert obtain(api_client, "officer").status_code == 200

    # The sixth request in the minute, whichever route it uses, is refused.
    response = revoke(api_client, pair["refresh"])

    assert response.status_code == 429
    assert int(response["Retry-After"]) > 0
    other_ip = revoke(api_client, "not-a-token", REMOTE_ADDR="192.0.2.50")
    assert other_ip.status_code == 401


def test_obtain_and_refresh_share_one_budget_per_client_ip(api_client, make_user):
    make_user("officer")
    token = obtain(api_client, "officer").data["refresh"]
    for attempt in range(4):
        if attempt % 2:
            assert obtain(api_client, "officer").status_code == 200
        else:
            response = refresh(api_client, token)
            assert response.status_code == 200
            token = response.data["refresh"]

    for response in (refresh(api_client, token), obtain(api_client, "officer")):
        assert response.status_code == 429
        assert response.data["error"]["code"] == "throttled"
        assert int(response["Retry-After"]) > 0
    # Another client address has its own budget.
    assert refresh(api_client, token, REMOTE_ADDR="192.0.2.40").status_code == 200


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("use", [refresh, revoke], ids=["refresh", "sign-out"])
def test_a_refresh_token_waiting_for_another_request_sees_it_spent(
    api_client, make_user, run_during_row_lock, use
):
    make_user("officer")
    token = obtain(api_client, "officer").data["refresh"]
    outstanding = OutstandingToken.objects.get(jti=RefreshToken(token)["jti"])

    # While this request waits for the token's row, another use of the same
    # token commits and blacklists it.
    response = run_during_row_lock(
        outstanding,
        lambda: use(APIClient(), token),
        lambda: BlacklistedToken.objects.create(token=outstanding),
    )

    assert response.status_code == 401
    assert response.data["error"]["code"] == "token_not_valid"
    assert BlacklistedToken.objects.count() == 1
    assert OutstandingToken.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_refreshes_of_one_token_issue_one_new_pair(
    api_client, make_user, race
):
    make_user("officer")
    token = obtain(api_client, "officer").data["refresh"]

    responses = race(*(lambda: refresh(APIClient(), token) for _ in range(2)))

    assert sorted(response.status_code for response in responses) == [200, 401]
    winner = next(response for response in responses if response.status_code == 200)
    loser = next(response for response in responses if response.status_code == 401)
    assert loser.data["error"]["code"] == "token_not_valid"
    # Only the winner's new token was issued, and it works once.
    assert OutstandingToken.objects.count() == 2
    assert BlacklistedToken.objects.count() == 1
    assert refresh(api_client, winner.data["refresh"]).status_code == 200


@pytest.mark.django_db(transaction=True)
def test_sign_out_and_a_refresh_of_one_token_cannot_both_succeed(
    api_client, make_user, race
):
    make_user("officer")
    token = obtain(api_client, "officer").data["refresh"]

    signed_out, refreshed = race(
        lambda: revoke(APIClient(), token), lambda: refresh(APIClient(), token)
    )

    assert sorted([signed_out.status_code, refreshed.status_code]) == [200, 401]
    assert BlacklistedToken.objects.count() == 1
    if refreshed.status_code == 200:
        # The refresh came first, so the token it issued is the live one.
        assert OutstandingToken.objects.count() == 2
    else:
        assert OutstandingToken.objects.count() == 1


def test_admin_offers_no_page_that_shows_refresh_tokens(client):
    client.force_login(User.objects.create_superuser("operator"))

    index = client.get(reverse("admin:index"))

    assert index.status_code == 200
    assert b"token_blacklist" not in index.content
    for path in ("outstandingtoken", "blacklistedtoken"):
        assert client.get(f"/admin/token_blacklist/{path}/").status_code == 404
