"""Tenant isolation across every caller and entry point, on the seeded demo.

The API acceptance table covers the four demo roles. This module adds an
account with no assignment and an account deactivated after signing in, and
runs the business admin pages (changelist, filters, change, history,
autocomplete and actions) for every kind of caller.
"""

import pytest
from django.test import Client
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CountryMembership, MembershipChange, User
from records.models import AuditEvent, BeneficiaryRecord

from .test_api_acceptance import registration

pytestmark = pytest.mark.django_db
Status = BeneficiaryRecord.Status

RECORDS = "records_beneficiaryrecord"
MEMBERSHIPS = "accounts_countrymembership"
COUNTRIES = "countries_assignedcountry"

# Countries whose rows each caller may see on each admin page. None: the page
# itself is refused.
ADMIN_SCOPE = {
    "lep_admin": {
        RECORDS: {"ESS", "ULT", "WES"},
        MEMBERSHIPS: {"ESS", "ULT", "WES"},
        COUNTRIES: {"ESS", "ULT", "WES"},
    },
    "essos_admin": {RECORDS: {"ESS"}, MEMBERSHIPS: {"ESS"}, COUNTRIES: {"ESS"}},
    "essos_officer": {RECORDS: {"ESS"}, MEMBERSHIPS: None, COUNTRIES: {"ESS"}},
    "mixed_role": {
        RECORDS: {"ESS", "WES"},
        # Its Westeros role is officer, so only Essos is in its directory.
        MEMBERSHIPS: {"ESS"},
        COUNTRIES: {"ESS", "WES"},
    },
    "unassigned": {RECORDS: set(), MEMBERSHIPS: None, COUNTRIES: set()},
}


@pytest.fixture
def demo(seeded_demo, demo_password):
    User.objects.create_user("unassigned", password=demo_password, is_staff=True)
    pending = BeneficiaryRecord.objects.filter(
        country=seeded_demo["ESS"], status=Status.PENDING
    ).first()
    return {
        "countries": seeded_demo,
        "password": demo_password,
        "pending": pending,
        # One object per admin page in each country, by country code.
        "objects": {
            RECORDS: {
                code: BeneficiaryRecord.objects.filter(country=country).first()
                for code, country in seeded_demo.items()
            },
            MEMBERSHIPS: {
                code: CountryMembership.objects.filter(country=country).first()
                for code, country in seeded_demo.items()
            },
            COUNTRIES: seeded_demo,
        },
    }


def signed_in(username, password):
    client = Client()
    assert client.login(username=username, password=password)
    return client


def admin_url(page, name, obj=None):
    return reverse(f"admin:{page}_{name}", args=[] if obj is None else [obj.pk])


def unchanged_state():
    return (
        list(BeneficiaryRecord.objects.values_list("pk", "status").order_by("pk")),
        list(CountryMembership.objects.values_list("pk", "is_active").order_by("pk")),
        AuditEvent.objects.count(),
        MembershipChange.objects.count(),
    )


def test_admin_pages_show_each_caller_only_its_countries(demo, subtests):
    countries = demo["countries"]
    for username, pages in ADMIN_SCOPE.items():
        client = signed_in(username, demo["password"])
        for page, visible in pages.items():
            objects = demo["objects"][page]
            with subtests.test(caller=username, page=page):
                changelist = client.get(admin_url(page, "changelist"))
                if visible is None:
                    assert changelist.status_code == 403
                    for obj in objects.values():
                        assert (
                            client.get(admin_url(page, "change", obj)).status_code
                            == 403
                        )
                    continue

                model = changelist.context["cl"].model
                expected = model.objects.filter(
                    **(
                        {"code__in": visible}
                        if page == COUNTRIES
                        else {"country__code__in": visible}
                    )
                )
                assert changelist.status_code == 200
                assert changelist.context["cl"].result_count == expected.count()
                for code, obj in objects.items():
                    for view in ("change", "history"):
                        response = client.get(admin_url(page, view, obj))
                        if code in visible:
                            assert response.status_code == 200, (code, view)
                        else:
                            # The standard "doesn't exist" redirect, the same
                            # as for an ID that was never used.
                            assert response.status_code == 302, (code, view)
                            assert response.url == reverse("admin:index")
                if page != COUNTRIES:
                    filtered = client.get(
                        admin_url(page, "changelist"),
                        {"country__id__exact": countries["ULT"].pk},
                    )
                    expected_count = expected.filter(country__code="ULT").count()
                    assert filtered.context["cl"].result_count == expected_count


def test_autocomplete_lists_no_country_or_reference_data(demo, subtests):
    lookups = [
        ("records", "beneficiaryrecord", "country"),
        ("records", "beneficiaryrecord", "district"),
        ("records", "beneficiaryrecord", "program"),
        ("accounts", "countrymembership", "country"),
        ("accounts", "countrymembership", "user"),
    ]
    for username in ADMIN_SCOPE:
        client = signed_in(username, demo["password"])
        for app_label, model_name, field_name in lookups:
            with subtests.test(caller=username, field=f"{model_name}.{field_name}"):
                response = client.get(
                    reverse("admin:autocomplete"),
                    {
                        "app_label": app_label,
                        "model_name": model_name,
                        "field_name": field_name,
                        "term": "",
                    },
                )
                assert response.status_code == 403


def test_admin_actions_on_foreign_rows_change_nothing(demo, subtests):
    ulthos = demo["countries"]["ULT"]
    # A pending Ulthos record and an Ulthos officer, outside every local scope.
    record = BeneficiaryRecord.objects.filter(country=ulthos).first()
    BeneficiaryRecord.objects.filter(pk=record.pk).update(status=Status.PENDING)
    officer = CountryMembership.objects.get(
        country=ulthos, role=CountryMembership.Role.OFFICER
    )
    before = unchanged_state()

    for username in ADMIN_SCOPE:
        client = signed_in(username, demo["password"])
        for page, action, target in (
            (RECORDS, "approve_selected", record),
            (RECORDS, "reject_selected", record),
            (MEMBERSHIPS, "suspend_selected", officer),
        ):
            with subtests.test(caller=username, action=action):
                response = client.post(
                    admin_url(page, "changelist"),
                    {"action": action, "_selected_action": [target.pk]},
                )
                assert response.status_code in (200, 302, 403)
                assert unchanged_state() == before


def test_an_unassigned_account_sees_nothing_and_changes_nothing(
    demo, bearer, api_client
):
    countries = demo["countries"]
    token = bearer("unassigned")
    before = unchanged_state()
    regional = CountryMembership.objects.get(
        user__username="regional_officer", country=countries["ESS"]
    )

    def get(name, *args):
        return api_client.get(reverse(f"api_v1:{name}", args=args), **token)

    def post(name, *args, body=None):
        return api_client.post(
            reverse(f"api_v1:{name}", args=args), body, format="json", **token
        )

    listed = get("country-list")
    records = get("record-list")
    assert (listed.status_code, listed.data["count"]) == (200, 0)
    assert (records.status_code, records.data["count"]) == (200, 0)
    for response, status in (
        (get("country-detail", countries["WES"].pk), 404),
        (get("dashboard"), 403),
        (get("country-dashboard", countries["ESS"].pk), 404),
        (get("user-directory"), 403),
        (post("record-list", body=registration(countries["ESS"], "ESS-NONE-1")), 403),
        (post("record-approve", demo["pending"].pk), 404),
        (post("membership-suspend", regional.pk), 403),
    ):
        assert response.status_code == status
        assert set(response.data) == {"error"}
    assert unchanged_state() == before


def test_a_deactivated_account_loses_its_token_and_session_at_once(
    demo, bearer, api_client
):
    countries = demo["countries"]
    token = bearer("essos_admin")
    session = signed_in("essos_admin", demo["password"])
    assert api_client.get(reverse("api_v1:record-list"), **token).status_code == 200
    assert session.get(admin_url(RECORDS, "changelist")).status_code == 200
    User.objects.filter(username="essos_admin").update(is_active=False)
    before = unchanged_state()
    regional = CountryMembership.objects.get(
        user__username="regional_officer", country=countries["ESS"]
    )

    requests = [
        ("get", "country-list", ()),
        ("get", "country-detail", (countries["ESS"].pk,)),
        ("get", "record-list", ()),
        ("get", "dashboard", ()),
        ("get", "country-dashboard", (countries["ESS"].pk,)),
        ("get", "user-directory", ()),
        ("post", "record-list", ()),
        ("post", "record-approve", (demo["pending"].pk,)),
        ("post", "membership-suspend", (regional.pk,)),
    ]
    for method, name, args in requests:
        body = (
            registration(countries["ESS"], "ESS-GONE-1") if method == "post" else None
        )
        response = getattr(APIClient(), method)(
            reverse(f"api_v1:{name}", args=args), body, format="json", **token
        )
        assert response.status_code == 401, name
        assert response.data["error"]["code"] == "authentication_failed", name

    for page in (RECORDS, MEMBERSHIPS, COUNTRIES):
        response = session.get(admin_url(page, "changelist"))
        assert response.status_code == 302
        assert response.url.startswith(reverse("admin:login"))
    assert unchanged_state() == before
