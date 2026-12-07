"""Every public error status, from real requests, in the one API envelope."""

from unittest.mock import patch

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from core.api import ERROR_MESSAGES
from records.models import AuditEvent, BeneficiaryRecord

pytestmark = pytest.mark.django_db
TOKEN = reverse("api_v1:token-obtain")
RECORDS = reverse("api_v1:record-list")
COUNTRIES = reverse("api_v1:country-list")


def test_each_error_status_uses_the_envelope_and_its_headers(
    seeded_demo, bearer, demo_password, api_client
):
    essos = seeded_demo["ESS"]
    officer = bearer("essos_officer")
    admin = bearer("essos_admin")
    active = BeneficiaryRecord.objects.filter(country=essos, status="active").first()
    session = APIClient(enforce_csrf_checks=True)
    assert session.login(username="essos_officer", password=demo_password)
    records, audits = BeneficiaryRecord.objects.count(), AuditEvent.objects.count()

    responses = {
        "validation_error": api_client.post(RECORDS, {}, format="json", **officer),
        "bad_request": api_client.post(
            RECORDS, "{", content_type="application/json", **officer
        ),
        "not_authenticated": api_client.get(COUNTRIES),
        "token_not_valid": api_client.get(
            COUNTRIES, HTTP_AUTHORIZATION="Bearer not-a-token"
        ),
        "permission_denied": api_client.get(reverse("api_v1:dashboard"), **officer),
        "csrf_failed": session.post(RECORDS, {}, format="json"),
        "not_found": api_client.get(
            reverse("api_v1:record-detail", args=[10**9]), **officer
        ),
        "method_not_allowed": api_client.delete(RECORDS, **officer),
        "conflict": api_client.post(
            reverse("api_v1:record-approve", args=[active.pk]),
            {},
            format="json",
            **admin,
        ),
        "unsupported_media_type": api_client.post(
            RECORDS, "country=1", content_type="text/plain", **officer
        ),
    }
    # Two tokens were issued above; four failed attempts use up the budget.
    for _ in range(4):
        api_client.post(TOKEN, {"username": "x", "password": "y"}, format="json")
    responses["throttled"] = api_client.post(
        TOKEN, {"username": "essos_officer", "password": demo_password}, format="json"
    )
    with patch("countries.api.countries_with_roles", side_effect=RuntimeError):
        responses["server_error"] = api_client.get(COUNTRIES, **officer)

    statuses = {code: response.status_code for code, response in responses.items()}
    assert statuses == {
        "validation_error": 400,
        "bad_request": 400,
        "not_authenticated": 401,
        "token_not_valid": 401,
        "permission_denied": 403,
        "csrf_failed": 403,
        "not_found": 404,
        "method_not_allowed": 405,
        "conflict": 409,
        "unsupported_media_type": 415,
        "throttled": 429,
        "server_error": 500,
    }
    for code, response in responses.items():
        error = response.data["error"]
        assert set(response.data) == {"error"}
        assert error["code"] == code
        assert error["message"] == ERROR_MESSAGES[code]
        assert ("details" in error) is (code == "validation_error")
        assert "no-store" in response["Cache-Control"]
    assert set(responses["validation_error"].data["error"]["details"]) >= {
        "country",
        "beneficiary_reference",
    }
    for code in ("not_authenticated", "token_not_valid"):
        assert responses[code]["WWW-Authenticate"].startswith("Bearer ")
    assert "DELETE" not in responses["method_not_allowed"]["Allow"]
    assert int(responses["throttled"]["Retry-After"]) > 0
    # No refused write changed data or left an audit event.
    assert BeneficiaryRecord.objects.count() == records
    assert AuditEvent.objects.count() == audits
    assert BeneficiaryRecord.objects.get(pk=active.pk).reviewed_by is None
